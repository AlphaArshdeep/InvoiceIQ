"""InvoiceIQ · Upload-first accounts payable workspace."""
import os

import streamlit as st

from src.batch import prepare, process, vision_key
from src.decision import decide_batch
from src.extraction import extract_gemini
from src.flags import flag_summary, review_result
from src.repository import load_repository
from src.review import correction_panel, reading_error_panel
from src.views import (dashboard, decision_summary, document_view, history,
                       invoice_tabs, procurement)


def setting(name):
    if os.getenv(name):
        return os.getenv(name)
    try:
        return st.secrets.get(name)
    except FileNotFoundError:
        return None


def request_vision(tokens):
    # Only this explicit click can queue files. Widget reruns never retry requests.
    st.session_state["vision_request"] = tokens


def active_entries(files, model):
    """Keep each upload's extraction until the user removes it or changes the model."""
    previous = st.session_state.get("active_invoices", {})
    current = {}
    for uploaded in files:
        identity = (uploaded.file_id, model)
        entry = previous.get(identity)
        if entry is None:
            entry = prepare(uploaded.name, uploaded.getvalue())
        # Streamlit keeps existing upload objects across code reloads. New dataclass
        # defaults only run when an entry is first constructed.
        if not hasattr(entry, "resolutions"):
            entry.resolutions = []
        if not hasattr(entry, "reading_mismatch"):
            entry.reading_mismatch = False
        current[identity] = entry
    st.session_state["active_invoices"] = current
    return list(current.values())


def extract_batch(files, model, key, verified):
    entries = active_entries(files, model)
    cache = st.session_state.setdefault("vision_results", {})
    errors = st.session_state.setdefault("batch_errors", {})
    pending = {vision_key(e, model): e.name for e in entries
               if e.needs_vision and vision_key(e, model) not in cache}
    requested = st.session_state.pop("vision_request", ())
    send = bool(key and model and requested and requested == tuple(pending))
    if requested and not send:
        st.warning("The upload or configuration changed. Check the files before sending again.")
    progress = st.empty()

    def on_start(entry, index):
        progress.info(f"Reading PDF {index} of {len(pending)}. Please keep this tab open.")

    if send:
        with st.spinner("Extracting invoice details…", show_time=True):
            process(entries, model, key, cache, errors, True, extract_gemini, on_start=on_start)
        progress.empty()
        # Open the processed scan even when the first file is a digital invoice.
        st.session_state["inspect_index"] = next(
            i for i, entry in enumerate(entries) if entry.doc and vision_key(entry, model) in requested)
    elif any(e.needs_vision and vision_key(e, model) in cache for e in entries):
        # A file removed and re-added in this session may already have a result.
        process(entries, model, key, cache, errors, False, extract_gemini)

    for entry in entries:
        if entry.error:
            st.error(f"{entry.name} · {entry.error}")
    results = [e for e in entries if e.requires_verification and e.doc.digest not in verified]
    if results:
        count = len(results)
        st.success(f"Image extraction complete for {count} {'PDF' if count == 1 else 'PDFs'}.")
        for entry in results:
            inv = entry.invoice
            total = f"{inv.currency or ''} {inv.gross_total:,.2f}" if inv.gross_total is not None else "Total missing"
            st.text(f"{entry.name}  ·  {inv.invoice_number or 'Number missing'}  ·  "
                    f"{inv.vendor_name or 'Supplier missing'}  ·  {total}")

    pending = {token: name for token, name in pending.items() if token not in cache}
    if pending:
        with st.container(border=True):
            st.markdown(f"**Ready for image extraction · {len(pending)} {'PDF' if len(pending) == 1 else 'PDFs'}**")
            st.text(", ".join(pending.values()))
            if key and model:
                st.caption("Only the listed PDFs will be sent to an external image extraction service. Use synthetic data only.")
                retry = all(token in errors for token in pending)
                action = "Retry image extraction" if retry else "Send for image extraction"
                st.button(action, type="primary", icon=":material/document_scanner:",
                          on_click=request_vision, args=(tuple(pending),))
            else:
                st.warning("Image extraction is unavailable. Check the API key and model in Streamlit secrets.")
    return entries


def review_batch(entries, repo, ledger, verified):
    active = {item.doc.digest for item in entries if item.requires_verification}
    verified.intersection_update(active)
    additions = decide_batch(entries, repo, ledger, verified)

    st.subheader("Batch review", anchor=False)
    decision_summary(entries)
    rows = []
    for index, item in enumerate(entries, 1):
        inv = item.invoice
        total = "—"
        if inv and inv.gross_total is not None:
            total = f"{inv.currency or ''} {inv.gross_total:,.2f}"
        rows.append({"#": index, "Invoice": inv.invoice_number if inv else item.name,
                     "Vendor": inv.vendor_name if inv else None, "Status": item.status,
                     "PO": item.decision["po_id"] or (inv.po_reference if inv else None), "Gross incl. GST": total,
                     "Flags": len(item.decision["reasons"]), "Review needed": flag_summary(item.decision),
                     "Last action": item.resolutions[-1]["action"] if item.resolutions else "—",
                     "Recorded": item.recorded, "Source": item.method, "File": item.name})
    st.dataframe(rows, hide_index=True, width="stretch", height="auto",
                 column_config={"#": st.column_config.NumberColumn(width=42),
                                "Flags": st.column_config.NumberColumn(width=60),
                                "Review needed": st.column_config.TextColumn(width="medium")})
    st.caption("Invoices use available PO balances in upload order. Only recorded approvals carry over to another batch.")
    if additions and st.button("Record approved invoices in this session", type="primary"):
        ledger.extend(additions)
        for entry in entries:
            if entry.status == "APPROVED":
                entry.recorded = True
        st.rerun()
    recorded = sum(e.recorded for e in entries)
    if recorded:
        st.success(f"Recorded approvals in this batch · {recorded}. You can still correct unrecorded invoices.")


def verification_panel(entry, verified, posted):
    digest = entry.doc.digest
    if digest in verified:
        st.success("Invoice details confirmed.", icon=":material/verified:")
        if not posted:
            st.button("Undo confirmation", key="undo_" + digest, icon=":material/undo:",
                      on_click=verified.discard, args=(digest,))
        return
    with st.container(border=True):
        st.markdown("**Check the extracted details**")
        st.write("Compare **Fields** with the PDF. Confirm only if they match. "
                 "If a value was misread, turn on **A field was read incorrectly** above.")
        st.button("Confirm invoice details", type="primary", width="stretch",
                  icon=":material/fact_check:", key="confirm_" + digest,
                  on_click=verified.add, args=(digest,))
        st.caption("Confirm once to see the decision. Your extracted details are saved for this session.")


def inspect_entry(entry, repo, verified, upload_id):
    if not entry.doc:
        return
    left, right = st.columns([5, 6], gap="medium", border=True)
    with left:
        st.subheader("Invoice source", anchor=False)
        if entry.invoice:
            invoice_tabs(entry, repo)
        else:
            document_view(entry)
    with right:
        st.subheader("Review and resolve", anchor=False)
        inv = entry.invoice
        if not inv:
            if not entry.error:
                st.info("Select **Send for image extraction** above to read this PDF.")
            return
        st.text(f"{inv.vendor_name or 'Unknown supplier'}  /  {inv.invoice_number or 'No invoice number'}")
        st.caption(f"Source · {entry.method}")
        total = f"{inv.currency or ''} {inv.gross_total:,.2f}" if inv.gross_total is not None else "Missing"
        st.metric("Gross total including GST", total, border=True)
        if reading_error_panel(entry, repo, upload_id):
            return
        if entry.requires_verification and not entry.reading_mismatch and entry.status not in {"DUPLICATE", "REJECTED"}:
            verification_panel(entry, verified, entry.recorded)
        review_result(entry, repo)
        correction_panel(entry, upload_id)


def workspace(repo, ledger):
    verified = st.session_state.setdefault("verified_uploads", set())
    model = (setting("GEMINI_MODEL") or "gemini-3.1-flash-lite").strip()
    key = (setting("GEMINI_API_KEY") or "").strip()
    with st.container(border=True):
        title, service = st.columns([3, 2], vertical_alignment="center")
        title.subheader("Upload invoices", anchor=False)
        service.badge("Image extraction configured" if key else "PDF text extraction only",
                      color="green" if key else "gray")
        st.caption("Digital, scanned or handwritten · One invoice per PDF · Up to 10 MB and 10 pages per file")
        files = st.file_uploader("Invoice PDFs", type="pdf", accept_multiple_files=True,
                                 max_upload_size=10, label_visibility="collapsed")
        st.caption("Use synthetic data only. Approvals and review notes are temporary and belong to this session.")
    if not files:
        verified.clear()
        st.session_state.pop("active_invoices", None)
        st.session_state.pop("vision_request", None)
        st.subheader("How to review a batch", anchor=False)
        for col, title, body in zip(st.columns(3),
                ("01   Read the PDF", "02   Check the order", "03   Record approvals"),
                ("Supported layouts are read locally. Scans and unfamiliar layouts are sent for image extraction only when you choose.",
                 "Compare supplier details, items and quantities. All PO budgets and price checks include GST.",
                 "Review flagged invoices and record approvals for this session.")):
            with col.container(border=True):
                st.markdown(f"**{title}**")
                st.write(body)
        return []
    entries = extract_batch(files, model, key, verified)
    review_batch(entries, repo, ledger, verified)
    st.divider()
    if st.session_state.get("inspect_index", 0) >= len(entries):
        st.session_state["inspect_index"] = 0
    st.subheader("Invoice review", anchor=False)
    selected = st.selectbox("Inspect invoice", range(len(entries)), key="inspect_index",
                            format_func=lambda i: f"{i+1} · {entries[i].name} · {entries[i].status.replace('_', ' ').title()}")
    inspect_entry(entries[selected], repo, verified, files[selected].file_id)
    return entries


def main():
    st.set_page_config(page_title="InvoiceIQ | Accounts payable", page_icon=":material/receipt_long:", layout="wide")
    st.title("InvoiceIQ", anchor=False)
    st.caption("Accounts payable   /   Invoice and purchase order matching   /   INR including GST")
    try:
        repo = load_repository()
    except (OSError, ValueError, KeyError, ArithmeticError):
        st.error("Check the procurement CSVs and rules. Each PO gross amount must equal its lines including GST.")
        return
    ledger = st.session_state.setdefault("ledger", [])
    inbox, overview, records, log = st.tabs([
        ":material/upload_file: Process invoices", ":material/space_dashboard: Dashboard",
        ":material/inventory_2: Procurement records", ":material/history: Invoice history"])
    with inbox:
        entries = workspace(repo, ledger)
    with overview:
        dashboard(repo, ledger, entries)
    with records:
        procurement(repo, ledger)
    with log:
        history(repo, ledger)


main()

