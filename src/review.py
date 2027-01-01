"""Streamlit correction form. Only a submitted form can change an upload."""
from decimal import Decimal

import streamlit as st
from pydantic import ValidationError

from src.corrections import assign_order, correct
from src.resolutions import (BUNDLE, DUPLICATE, SEPARATE, duplicate_matches, options,
                             reject_duplicate, resolve)
from src.views import rupees

IDENTITY = {
    "po_reference": "Purchase order", "invoice_number": "Invoice number",
    "invoice_date": "Invoice date", "due_date": "Due date",
    "vendor_name": "Supplier", "vendor_tax_id": "Supplier GSTIN",
    "buyer_name": "Buyer", "buyer_tax_id": "Buyer GSTIN",
    "currency": "Currency", "payment_terms": "Payment terms",
}
AMOUNTS = {
    "subtotal": "Subtotal before discount", "discount_amount": "Discount",
    "tax_rate": "GST rate (%)", "tax_amount": "Total GST",
    "cgst": "CGST", "sgst": "SGST", "igst": "IGST", "gross_total": "Gross total",
}
LINE = {"description": "Description", "quantity": "Quantity", "unit_price": "Unit price",
        "amount": "Line amount", "tax_rate": "Line GST (%)"}
BASIS = {"Unknown": None, "Excludes GST": "NET", "Includes GST": "GROSS"}


def _fields(labels, prefix, values):
    columns = st.columns(2)
    for i, (field, label) in enumerate(labels.items()):
        value = values.get(field)
        columns[i % 2].text_input(label, value="" if value is None else str(value), key=prefix + field)


def _save(entry, prefix):
    state = st.session_state

    def read(labels, key):
        return {field: state[key + field].strip() or None for field in labels}

    fields = read({**IDENTITY, **AMOUNTS}, prefix)
    basis = BASIS[state[prefix + "basis"]]
    fields["tax_inclusive"] = None if basis is None else basis == "GROSS"
    lines = []
    for i in range(len(entry.invoice.line_items) + 1):
        key = f"{prefix}line{i}_"
        line = read(LINE, key)
        if i == len(entry.invoice.line_items) and not any(line.values()):
            continue
        if state.get(key + "remove"):
            continue
        line["amount_basis"] = BASIS[state[key + "basis"]]
        lines.append(line)
    resolved = {i for i in range(len(entry.invoice.warnings)) if state[prefix + f"warning{i}"]}
    try:
        correct(entry, fields, lines, resolved, state[prefix + "note"])
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        field = " → ".join(map(str, issue["loc"])).replace("_", " ")
        state[prefix + "error"] = f"Check {field}. {issue['msg']}"
        return
    except ValueError as exc:
        state[prefix + "error"] = str(exc)
        return
    if entry.requires_verification:
        state["verified_uploads"].add(entry.doc.digest)
    state.pop(prefix + "error", None)


def _select_order(entry, prefix):
    state = st.session_state
    try:
        assign_order(entry, state[prefix + "order"], state[prefix + "justification"])
    except ValueError as exc:
        state[prefix + "selection_error"] = str(exc)
        return
    state.pop(prefix + "selection_error", None)


def candidate_panel(entry, prefix):
    ranked = entry.decision["candidates"]
    if not ranked:
        return
    with st.container(border=True):
        st.markdown("**Possible purchase orders**")
        st.caption("Expected totals include GST for the billed quantity. The difference shows how the invoice compares with each order.")
        rows = []
        for candidate in ranked:
            expected = candidate["expected_gross"]
            difference = "—"
            if expected is not None and entry.invoice.gross_total is not None:
                delta = entry.invoice.gross_total - Decimal(expected)
                difference = "Matches" if not delta else f"{rupees(abs(delta))} {'above' if delta > 0 else 'below'}"
            rows.append({"PO": candidate["po_id"], "Order items": candidate["items"],
                         "Expected": rupees(expected), "Invoice difference": difference,
                         "Score / 100": candidate["score"]})
        st.dataframe(rows, hide_index=True, width="stretch")
        with st.expander("How the scores were calculated"):
            st.dataframe([{"PO": c["po_id"], "Available": rupees(c["available_gross"]),
                           **c["components"]} for c in ranked], hide_index=True)
            st.caption("Amount up to 35 points · description 35 · remaining quantity 20 · order date 10. "
                       "The budget and price limits apply independently.")
        if entry.po_assignment:
            st.text(f"Reviewer selection · {entry.po_assignment['po_id']} · {entry.po_assignment['note']}")
        if entry.recorded or entry.status in {"DUPLICATE", "REJECTED"}:
            return
        with st.form(prefix + "assign", enter_to_submit=False):
            st.selectbox("Confirmed purchase order", [c["po_id"] for c in ranked], index=None,
                         placeholder="Select an order", key=prefix + "order")
            st.text_area("How did you confirm the order and service?", key=prefix + "justification")
            if prefix + "selection_error" in st.session_state:
                st.error(st.session_state[prefix + "selection_error"])
            st.form_submit_button("Apply PO and check limits", type="primary", width="stretch",
                                  on_click=_select_order, args=(entry, prefix))


def _resolve(entry, key, matches):
    state = st.session_state
    action = state[key + "action"]
    match = matches.get(state.get(key + "match"))
    try:
        resolve(entry, action, state[key + "note"], match)
    except ValueError as exc:
        state[key + "error"] = str(exc)
        return
    state.pop(key + "error", None)


def _reject(entry, key, matches):
    state = st.session_state
    index = state.get(key + "index") if len(matches) > 1 else 0
    match = matches[index] if index is not None else None
    try:
        review = reject_duplicate(entry, match, state[key + "reason"])
    except ValueError as exc:
        state[key + "error"] = str(exc)
        return
    # Rejections are review history only. Never add them to the approvals ledger.
    state.setdefault("duplicate_rejections", []).append(review)
    state.pop(key + "error", None)


def rejection_panel(entry, prefix, matches):
    key = prefix + "reject_"
    with st.form(key + "form", enter_to_submit=False):
        st.markdown("**Reject this duplicate invoice**")
        st.caption("Only this upload will be closed. The earlier invoice and PO balance will stay unchanged.")
        if len(matches) > 1:
            st.selectbox("Matching invoice", range(len(matches)), index=None, key=key + "index",
                         format_func=lambda i: f"{matches[i]['invoice_number']} · {matches[i]['po_id']} · "
                                               f"{matches[i]['invoice_date']} · {matches[i]['record_status']}")
        st.text_area("Reason for rejection", key=key + "reason",
                     placeholder="Explain how you verified that this is the same transaction.")
        if key + "error" in st.session_state:
            st.error(st.session_state[key + "error"])
        st.form_submit_button("Reject duplicate", type="primary", icon=":material/block:", width="stretch",
                              on_click=_reject, args=(entry, key, matches))


def resolution_panel(entry, prefix):
    confirmed = duplicate_matches(entry)
    if confirmed:
        rejection_panel(entry, prefix, confirmed)
    if entry.resolutions:
        st.markdown("**Review actions**")
        for index, review in reversed(list(enumerate(entry.resolutions))):
            with st.container(border=True):
                st.markdown("**" + review["action"] + "**")
                st.caption(review["time"] + (" · Earlier revision" if review["revision"] != len(entry.corrections) else ""))
                if "match" in review:
                    st.text("Compared with " + review["match"]["invoice_number"])
                st.text(review["note"])
                if "draft" in review:
                    st.caption("Draft saved locally. Nothing has been sent. The draft excludes your internal note.")
                    st.download_button("Download request draft", review["draft"], "invoice-request.txt",
                                       "text/plain", key=prefix + f"draft_{index}")
        st.caption("Review actions are kept while this upload remains in the current session.")
        if entry.status == "MANUAL_REVIEW" and any("draft" in r for r in entry.resolutions):
            # A normal widget rerun reloads procurement records and rechecks the batch.
            if st.button("Recheck against procurement records", key=prefix + "recheck"):
                st.info("Checked the latest records. The remaining issues are shown above.")

    actions = options(entry)
    if not actions:
        return
    key = prefix + f"resolve_{len(entry.resolutions)}_"
    matches = {e["evidence"]["record_id"]: e["evidence"] for e in entry.decision["events"]
               if e["code"] == "SUSPECTED_DUPLICATE"}
    with st.container(border=True):
        st.markdown("**Resolve flagged invoice**")
        action = st.selectbox("Review action", actions, index=None, key=key + "action",
                              placeholder="Choose how to handle this invoice")
        if not action:
            return
        if action in (DUPLICATE, SEPARATE):
            st.selectbox("Earlier invoice", list(matches), key=key + "match", index=0 if len(matches) == 1 else None,
                         format_func=lambda k: f"{matches[k]['invoice_number']} · {matches[k]['po_id']} · {matches[k]['invoice_date']}")
            if action == DUPLICATE:
                st.warning("Confirming locks this upload. You can then reject it with a reason.")
            else:
                st.caption("Identify the separate delivery or service and cite the supporting record. All other checks still apply.")
        elif action == BUNDLE:
            st.caption("Confirm that one bundle covers every listed order item in full. Cite procurement’s confirmation below.")
        else:
            st.caption("Save a draft to share yourself. The invoice stays on hold until the discrepancy is resolved. "
                       "Upload a revised PDF or recheck after procurement updates the order.")
        with st.form(key + "form", enter_to_submit=False):
            st.text_area("Review note or supporting reference", key=key + "note")
            if key + "error" in st.session_state:
                st.error(st.session_state[key + "error"])
            label = "Save request draft" if action.startswith("Request") else action
            st.form_submit_button(label, type="primary", width="stretch",
                                  on_click=_resolve, args=(entry, key, matches))


def correction_panel(entry, upload_id):
    prefix = f"review_{upload_id}_{len(entry.corrections)}_"
    candidate_panel(entry, prefix)
    resolution_panel(entry, prefix)
    if entry.corrections:
        with st.expander(f"Correction history ({len(entry.corrections)})"):
            for change in reversed(entry.corrections):
                st.text(change["note"])
                st.caption(f"{change['time']} · Previous decision {change['previous_decision']['status']}")
                for field, values in change["changes"].items():
                    label = field.replace("_", " ").title()
                    if field in {"line_items", "warnings"}:
                        st.text(f"{label} updated")
                    else:
                        st.text(f"{label} · {values['before']} → {values['after']}")


def _report_mismatch(entry, prefix):
    entry.reading_mismatch = st.session_state[prefix + "misread"]
    st.session_state.pop(prefix + "error", None)


def reading_error_panel(entry, repo, upload_id):
    if entry.recorded or entry.status in {"DUPLICATE", "REJECTED"}:
        st.caption("Corrections are locked for recorded approvals, confirmed duplicates and rejected invoices.")
        return False
    if entry.error or entry.status not in {"APPROVED", "MANUAL_REVIEW"}:
        return False
    prefix = f"review_{upload_id}_{len(entry.corrections)}_"
    with st.container(border=True):
        st.toggle("A field was read incorrectly", value=entry.reading_mismatch,
                  key=prefix + "misread", on_change=_report_mismatch, args=(entry, prefix))
        if not entry.reading_mismatch:
            st.caption("Turn on to correct a value that differs from the PDF.")
            return False
        st.caption("Invoice on hold. Turn off to discard edits and clear the reading error.")
    _correction_form(entry, repo, prefix)
    return True


def _correction_form(entry, repo, prefix):
    inv = entry.invoice
    values = inv.model_dump(mode="json")
    with st.form(prefix + "form", enter_to_submit=False):
        st.subheader("Fix flagged details", anchor=False)
        st.caption("Use the PDF as your source. Use YYYY-MM-DD for dates and plain numbers without commas. "
                   "Leave unknown values blank. Genuine billing discrepancies must stay on hold.")
        if inv.warnings:
            st.markdown("**Extraction warnings**")
            st.caption("Tick only the warnings you have resolved by checking the source document.")
            for i, warning in enumerate(inv.warnings):
                st.text(warning)
                st.checkbox(f"Verified warning {i+1} against the PDF", key=prefix + f"warning{i}")
        st.markdown("**Invoice and supplier**")
        st.caption("PO references in procurement records · " + ", ".join(repo.orders))
        _fields(IDENTITY, prefix, values)
        st.markdown("**Amounts**")
        _fields(AMOUNTS, prefix, values)
        st.selectbox("Item prices", list(BASIS), index={None: 0, False: 1, True: 2}[inv.tax_inclusive],
                     key=prefix + "basis")
        for i, line in enumerate([*values["line_items"], {}]):
            key = f"{prefix}line{i}_"
            extra = i == len(inv.line_items)
            with st.expander("Add a missing line" if extra else f"Line {i+1} · {line['description']}",
                             expanded=not extra or not inv.line_items):
                _fields(LINE, key, line)
                st.selectbox("Line price basis", list(BASIS),
                             index=list(BASIS.values()).index(line.get("amount_basis")), key=key + "basis")
                if not extra:
                    st.checkbox("Remove incorrectly extracted line", key=key + "remove")
        st.text_area("Review note", placeholder="What did you verify or correct?", key=prefix + "note")
        st.caption("Saving confirms you checked the invoice against the PDF. All business rules still apply.")
        if prefix + "error" in st.session_state:
            st.error(st.session_state[prefix + "error"])
        st.form_submit_button("Save and confirm corrections", type="primary", width="stretch",
                              on_click=_save, args=(entry, prefix))

