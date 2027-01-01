"""Read-only Streamlit views for the invoice workspace."""
from decimal import Decimal
from pathlib import Path

import streamlit as st

from src.amounts import ZERO, gross_balance, with_gst
from src.extraction import preview
from src.presentation import field_list, page_intro, status_table, summary_cards, utilization


def rupees(amount):
    return f"₹{Decimal(amount):,.2f}" if amount is not None else "—"


def table(rows):
    st.dataframe(rows, hide_index=True, width="stretch")


def amount(value, currency):
    if value is None:
        return "—"
    if currency == "INR":
        return rupees(value)
    return f"{currency or 'Currency unknown'} {Decimal(value):,.2f}"


def original_lines(entry):
    original = entry.original or entry.invoice.model_dump(mode="json")
    if not original["line_items"]:
        return
    st.markdown("**Original invoice items**")
    st.caption("These are the values first read from the PDF. The GST column shows whether each line amount includes tax.")
    basis = {"GROSS": "Included", "NET": "Excluded"}
    table([{"Item": line["description"], "Qty": line["quantity"] or "—",
            "Unit price": amount(line["unit_price"], original["currency"]),
            "Line amount": amount(line["amount"], original["currency"]),
            "GST": basis.get(line["amount_basis"], "Unknown")}
           for line in original["line_items"]])
    st.text("Original total including GST · " + amount(original["gross_total"], original["currency"]))
    if entry.original and entry.original != entry.invoice.model_dump(mode="json"):
        st.caption("The review uses corrected values. See Fields for the current invoice.")


def dashboard(repo, ledger, entries):
    page_intro("Purchase commitments", "Open orders in INR including GST. Only recorded approvals reduce these balances.")
    orders = [order for order in repo.orders.values() if order.status == "OPEN"]
    records = [*repo.history, *ledger]
    balances = {po.po_id: gross_balance(po, records) for po in orders}
    total = sum((po.gross_amount for po in orders), ZERO)
    used = sum((spent for spent, _ in balances.values()), ZERO)
    session_total = sum((r.gross_amount for r in ledger), ZERO)
    with st.container(key="budget"):
        metrics = st.columns(3)
        for col, label, amount in zip(metrics, ("Authorized", "Consumed", "Available"), (total, used, total-used)):
            col.metric(label, rupees(amount))
    st.subheader("Current batch", anchor=False)
    if entries:
        summary_cards(entries)
    else:
        st.caption("Add PDFs in Process invoices to see the batch summary.")
    st.caption(f"{len(ledger)} approvals recorded this session · {rupees(session_total)} including GST")
    with st.container(key="utilization"):
        st.subheader("Budget used per order", anchor=False)
        if orders:
            utilization(repo, orders, balances, rupees)
        else:
            st.caption("No open purchase orders.")


def order_lines(lines):
    st.dataframe([{"PO": item.po_id, "Description": item.description,
                   "Ordered": str(item.ordered_qty), "Unit excl. GST": rupees(item.unit_price),
                   "GST": f"{item.tax_rate}%", "Unit incl. GST": rupees(with_gst(item.unit_price, item.tax_rate)),
                   "Line incl. GST": rupees(item.gross_amount)}
                  for item in lines], hide_index=True, width="stretch")


def procurement(repo, ledger):
    page_intro("Procurement records", "Read-only purchase orders, item prices and supplier identities. Order limits include GST.")
    orders = []
    records = [*repo.history, *ledger]
    for po in repo.orders.values():
        consumed, balance = gross_balance(po, records)
        orders.append({"PO": po.po_id, "Supplier": repo.vendors[po.vendor_id].legal_name,
                       "Date": po.order_date, "Status": po.status, "Limit": rupees(po.gross_amount),
                       "Consumed": rupees(consumed), "Available": rupees(balance)})
    with st.container(key="orders"):
        st.subheader("Purchase orders", anchor=False)
        status_table(orders)
    with st.container(key="lines"):
        st.subheader("Order lines", anchor=False)
        order_lines([line for items in repo.lines.values() for line in items])
    with st.container(key="vendors"):
        st.subheader("Suppliers", anchor=False)
        status_table([{"ID": v.vendor_id, "Legal name": v.legal_name, "Aliases": v.aliases,
                       "GSTIN": v.synthetic_tax_id, "Status": v.status} for v in repo.vendors.values()])


def history(repo, ledger):
    page_intro("Invoice history", "Approved and paid invoices, plus duplicate rejections from this session.")
    with st.container(key="history"):
        _history_records(repo, ledger)


def _history_records(repo, ledger):
    query = st.text_input("Search by invoice, PO or supplier", placeholder="Enter a number or supplier name").strip().casefold()
    rows = []
    for source, items in (("This session", reversed(ledger)), ("Procurement", repo.history)):
        for item in items:
            vendor = repo.vendors[item.vendor_id].legal_name
            if query and query not in f"{item.invoice_number} {item.po_id} {vendor}".casefold():
                continue
            rows.append({"Invoice": item.invoice_number, "PO": item.po_id, "Supplier": vendor,
                         "Invoice date": item.invoice_date, "Gross incl. GST": rupees(item.gross_amount),
                         "Status": item.status, "Source": source})
    if rows:
        status_table(rows)
    else:
        st.info("No matching approved or paid invoices.")
    rejected = st.session_state.get("duplicate_rejections", [])
    if rejected:
        st.subheader("Rejected duplicates", anchor=False)
        st.caption("Session only. These uploads do not consume purchase order balances.")
        matches = []
        for review in reversed(rejected):
            old = review["match"]
            values = [review["invoice_number"], review["supplier"], review["po"], old["invoice_number"], old["po_id"]]
            if query and query not in " ".join(v or "" for v in values).casefold():
                continue
            matches.append({"Invoice": review["invoice_number"], "Supplier": review["supplier"],
                            "Original invoice": old["invoice_number"], "Original PO": old["po_id"],
                            "Reason": review["note"], "Rejected at (UTC)": review["time"], "File": review["file"]})
        if matches:
            table(matches)
        else:
            st.caption("No matching rejections.")
    if ledger:
        st.caption("Reset clears only this session’s approvals and confirmations. The CSV files stay unchanged.")
        if st.button("Reset session approvals"):
            ledger.clear()
            st.session_state["verified_uploads"].clear()
            st.rerun()


def balance_view(decision):
    amounts = decision["reconciliation"]
    if amounts:
        columns = (("Order limit", "order_gross"), ("Consumed", "prior_gross"),
                   ("Available", "available_gross"), ("Billed", "invoice_gross"),
                   ("Projected", "projected_remaining_gross"))
        field_list("PO balance including GST", [(title, rupees(amounts[key])) for title, key in columns])
        st.caption("The projected balance assumes this invoice is approved.")
        if "included_tax" in amounts:
            st.caption(f"Taxable value {rupees(amounts['taxable_amount'])}  ·  "
                       f"GST already included {rupees(amounts['included_tax'])}")
        if "variance_gross" in amounts:
            st.caption(f"Expected for billed quantities {rupees(amounts['expected_gross'])}  ·  "
                       f"Difference {rupees(amounts['variance_gross'])}  ·  "
                       f"Allowed {rupees(amounts['tolerance_gross'])}")


def document_view(entry):
    doc = entry.doc
    pages = len(doc.pages)
    st.caption(f"{doc.kind} · {pages} {'page' if pages == 1 else 'pages'} · {len(entry.pdf)/1024:.0f} KB")
    page = st.selectbox("Page", range(1, len(doc.pages)+1), key="page_"+doc.digest) if len(doc.pages) > 1 else 1
    try:
        st.image(preview(entry.pdf, page - 1), width="stretch")
    except (ValueError, RuntimeError):
        st.warning("Unable to render this page.")
    with st.expander("Embedded text and fingerprint"):
        st.code(doc.pages[page-1] or "No text layer on this page.", language=None)
        st.caption("SHA-256")
        st.code(doc.digest, language=None)
    st.download_button("Download PDF", entry.pdf, Path(entry.name).name, "application/pdf")


def invoice_fields(invoice):
    field_list("Invoice details", [
        ("Invoice number", invoice.invoice_number), ("Purchase order", invoice.po_reference),
        ("Invoice date", invoice.invoice_date), ("Due date", invoice.due_date),
        ("Supplier", invoice.vendor_name), ("Supplier GSTIN", invoice.vendor_tax_id),
        ("Buyer", invoice.buyer_name), ("Buyer GSTIN", invoice.buyer_tax_id),
        ("Payment terms", invoice.payment_terms), ("Currency", invoice.currency),
    ])
    taxes = [(label, amount(value, invoice.currency)) for label, value in (
        ("CGST", invoice.cgst), ("SGST", invoice.sgst), ("IGST", invoice.igst)) if value is not None]
    field_list("Amounts and tax", [
        ("Subtotal", amount(invoice.subtotal, invoice.currency)),
        ("Discount", amount(invoice.discount_amount, invoice.currency)),
        ("GST rate", f"{invoice.tax_rate}%" if invoice.tax_rate is not None else None),
        ("Prices include GST", {True: "Yes", False: "No"}.get(invoice.tax_inclusive)),
        *taxes, ("Total GST", amount(invoice.tax_amount, invoice.currency)),
        ("Gross total", amount(invoice.gross_total, invoice.currency)),
    ])
    st.markdown("**Line items**")
    if invoice.line_items:
        table([{"Item": line.description, "Qty": str(line.quantity) if line.quantity is not None else "—",
                "Unit price": amount(line.unit_price, invoice.currency),
                "Amount": amount(line.amount, invoice.currency),
                "GST rate": f"{line.tax_rate}%" if line.tax_rate is not None else "—",
                "GST": {"NET": "Excluded", "GROSS": "Included"}.get(line.amount_basis, "Unknown")}
               for line in invoice.line_items])
    else:
        st.caption("No items were extracted.")


def invoice_tabs(entry, repo):
    invoice, doc = entry.invoice, entry.doc
    pdf, fields, reference, evidence = st.tabs(["PDF", "Fields", "Purchase order", "Evidence"])
    with pdf:
        document_view(entry)
        if entry.decision["reasons"] or entry.original:
            original_lines(entry)
    with fields:
        if entry.corrections:
            st.caption("These values include reviewer corrections. See Correction history for changes.")
        invoice_fields(invoice)
    with evidence:
        if entry.corrections:
            st.caption("Evidence refers to the original extraction. See Correction history for reviewer changes.")
        rows = []
        for item in invoice.evidence:
            source_text = doc.pages[item.page-1] if item.page <= len(doc.pages) else ""
            snippet = " ".join(item.snippet.split())
            found = bool(snippet and snippet in " ".join(source_text.split()))
            rows.append({"Field": item.field_path, "Page": item.page, "Snippet": snippet,
                         "Text match": "Found" if found else "Unverified"})
        st.caption("Check each snippet against the PDF. Scanned pages may have no searchable text.")
        st.dataframe(rows, hide_index=True)
    with reference:
        balance_view(entry.decision)
        order = repo.orders.get(entry.decision["po_id"] or (invoice.po_reference or "").strip())
        if order:
            st.text(f"{order.po_id} · {order.status} · {rupees(order.gross_amount)} including GST")
            st.text(repo.vendors[order.vendor_id].legal_name)
            order_lines(repo.lines[order.po_id])
            st.caption("See Invoice history for prior approvals and payments.")
        else:
            st.info("No matching PO reference.")

