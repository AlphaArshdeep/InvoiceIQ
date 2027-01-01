"""Explain decisions using the same records and amounts that triggered each check."""
from decimal import Decimal

import streamlit as st

from src.views import amount, rupees, table


TITLES = {
    "READING_MISMATCH": "Invoice reading needs correction",
    "VISUAL_VERIFICATION": "Check the scan",
    "EXTRACTION_REQUIRED": "Invoice details unavailable",
    "DOCUMENT_CHECK": "Check the invoice details",
    "MISSING_EVIDENCE": "Source details missing",
    "UNVERIFIED_VENDOR": "Supplier GSTIN unverified",
    "VENDOR_CONFLICT": "Supplier name and GSTIN disagree",
    "BLOCKED_VENDOR": "Supplier blocked",
    "AMBIGUOUS_PO": "Several orders could match",
    "CONFIRM_PO": "Confirm the purchase order",
    "INVALID_SELECTION": "Check the selected order",
    "PO_NOT_FOUND": "Purchase order missing or unknown",
    "PO_VENDOR_MISMATCH": "Supplier could not be verified for this order",
    "PO_STATUS": "Purchase order is not open",
    "PO_DATE": "Check the invoice and order dates",
    "CURRENCY": "Check the invoice currency",
    "DUPLICATE": "Duplicate invoice",
    "DUPLICATE_REJECTED": "Duplicate invoice",
    "SUSPECTED_DUPLICATE": "Possible duplicate",
    "PENDING_MATCH": "Possible duplicate in this batch",
    "PO_BALANCE_EXCEEDED": "Over budget",
    "QUANTITY_LIMIT": "Quantity mismatch",
    "PRICE_VARIANCE": "Price outside tolerance",
    "UNKNOWN_ALLOCATION": "Earlier quantities are missing",
    "BUNDLE_MAPPING_UNCERTAIN": "Bundle contents unclear",
    "ITEM_MISMATCH": "Item does not match a single order line",
    "INVALID_LINE": "Incomplete item details",
    "TAX_RATE": "GST rates differ",
    "NO_MATCHED_LINES": "No items available for price comparison",
    "INVALID_DATA": "Check the amounts",
}


def flag_summary(decision, *, include_verification=True):
    labels = []
    for code in decision["reasons"]:
        if not include_verification and code == "VISUAL_VERIFICATION":
            continue
        if code == "PO_BALANCE_EXCEEDED" and Decimal(decision["reconciliation"]["invoice_gross"]) <= 0:
            labels.append("Invoice total must be positive")
        else:
            labels.append(TITLES.get(code, "Review required"))
    return " · ".join(labels)


def history_comparison(entry, repo, old):
    inv = entry.invoice
    if old["same_file"]:
        st.write("This exact PDF is already on record.")
    elif old["same_identifier"]:
        st.write("The supplier matches. The invoice numbers match when we ignore punctuation, spaces and capitalization.")
    else:
        st.write("The supplier, order, date and total match an earlier invoice with a different number.")
    reference = old["record_status"].title() + " invoice"
    fields = [
        ("Invoice number", old["invoice_number"], inv.invoice_number),
        ("Supplier", repo.vendors[old["vendor_id"]].legal_name, inv.vendor_name),
        ("Invoice date", old["invoice_date"], inv.invoice_date),
        ("Purchase order", old["po_id"], entry.decision["po_id"] or inv.po_reference),
        ("Total incl. GST", amount(old["gross_amount"], old["currency"]), amount(inv.gross_total, inv.currency)),
    ]
    table([{"Field": label, reference: previous, "This invoice": str(current or "—")}
           for label, previous, current in fields])


def limits(decision, quantities):
    totals = decision["reconciliation"]
    remaining = Decimal(totals["projected_remaining_gross"])
    if remaining < 0:
        st.write(f"The invoice is **{rupees(-remaining)} over** the remaining budget for {decision['po_id']}.")
    elif Decimal(totals["invoice_gross"]) <= 0:
        st.write("The invoice must have a positive total.")
    rows = [{"Order": label, "Total incl. GST": rupees(totals[key])} for label, key in (
        ("Order limit", "order_gross"), ("Prior bills", "prior_gross"),
        ("Available", "available_gross"), ("This invoice", "invoice_gross"))]
    if "UNKNOWN_ALLOCATION" not in decision["reasons"]:
        for item in quantities:
            excess = Decimal(item["billed"]) - Decimal(item["available"])
            direction = "above" if excess > 0 else "below"
            st.text(f"{item['item']} · {item['billed']} billed, {item['available']} available "
                    f"({abs(excess)} {direction} the allowed quantity).")
            for row, key in zip(rows, ("ordered", "used", "available", "billed")):
                row[item["item"] + " · qty"] = item[key]
    headings = {"Order": st.column_config.TextColumn(width=98),
                "Total incl. GST": st.column_config.TextColumn(width=119)}
    if len(quantities) == 1:
        headings[quantities[0]["item"] + " · qty"] = st.column_config.TextColumn("Qty", width=60)
    st.dataframe(rows, width="stretch", hide_index=True, column_config=headings)
    if totals["prior_invoices"]:
        st.text("Earlier invoices · " + ", ".join(totals["prior_invoices"]))


def prices(checks, single_line, po):
    if single_line and len(checks) == 2 and all(checks[0][k] == checks[1][k] for k in ("actual", "expected", "limit")):
        checks = checks[:1]
    rows = []
    for check in checks:
        difference = Decimal(check["actual"]) - Decimal(check["expected"])
        direction = "above" if difference > 0 else "below"
        rows.append({"Checked": check["label"], "PO price": rupees(check["expected"]),
                     "Billed": rupees(check["actual"]), "Difference": f"{rupees(abs(difference))} {direction}",
                     "Allowed": rupees(check["limit"])})
    if len(rows) == 1:
        st.write(f"The billed amount is **{rows[0]['Difference']}** the price on {po}. "
                 f"The allowed difference is **{rows[0]['Allowed']}**.")
    st.caption("Expected amounts use the billed quantity at the order price, including GST.")
    table(rows)


def order_items(entry, repo):
    po = entry.decision["po_id"]
    inv = entry.invoice
    if "BUNDLE_MAPPING_UNCERTAIN" in entry.decision["reasons"]:
        if inv.gross_total == repo.orders[po].gross_amount:
            st.write("The totals match, but the invoice lists one bundle. We cannot verify which items it covers.")
        else:
            st.write("The invoice lists one bundle. We cannot verify its contents or individual prices.")
        table([{"Source": po, "Item": item.description, "Qty": str(item.ordered_qty),
                "Incl. GST": rupees(item.gross_amount)} for item in repo.lines[po]] +
              [{"Source": po, "Item": "Order total", "Qty": "—", "Incl. GST": rupees(repo.orders[po].gross_amount)},
               {"Source": "Invoice", "Item": inv.line_items[0].description,
                "Qty": str(inv.line_items[0].quantity) if inv.line_items[0].quantity is not None else "—",
                "Incl. GST": rupees(inv.gross_total)}])
    else:
        table([{"Ordered item": item.description, "Qty": str(item.ordered_qty),
                "GST": f"{item.tax_rate}%", "Incl. GST": rupees(item.gross_amount)}
               for item in repo.lines[po]])


def review_result(entry, repo):
    decision = entry.decision
    status = decision["status"]
    if status == "APPROVED":
        st.success("Approved · " + decision["action"])
        return
    if decision["reasons"] == ["VISUAL_VERIFICATION"]:
        return  # The confirmation panel already explains this step.
    reasons = [code for code in decision["reasons"] if code != "VISUAL_VERIFICATION"]
    render = st.warning if status == "MANUAL_REVIEW" else st.error
    heading = {"MANUAL_REVIEW": "On hold", "REJECTED": "Rejected", "DUPLICATE": "Do not repost"}
    render(f"**{heading[status]}** · " + flag_summary(decision, include_verification=False))
    failures = [e for e in decision["events"] if e["status"] == "FAIL"]
    for code in reasons:
        events = [e for e in failures if e["code"] == code]
        if code in ("DUPLICATE", "SUSPECTED_DUPLICATE", "DUPLICATE_REJECTED"):
            for event in events:
                history_comparison(entry, repo, event["evidence"])
        elif code in ("PO_BALANCE_EXCEEDED", "QUANTITY_LIMIT"):
            if code == "QUANTITY_LIMIT" and "PO_BALANCE_EXCEEDED" in reasons:
                continue
            limits(decision, [e["evidence"] for e in failures if e["code"] == "QUANTITY_LIMIT"])
        elif code == "PRICE_VARIANCE":
            prices([e["evidence"] for e in events], len(entry.invoice.line_items) == 1, decision["po_id"])
        elif code in ("AMBIGUOUS_PO", "CONFIRM_PO"):
            ranked = decision["candidates"]
            tied = len(ranked) > 1 and ranked[0]["score"] == ranked[1]["score"]
            st.write("No PO number was found on the invoice. " +
                     ("The top two orders have the same score." if tied else "A reviewer must confirm the order."))
        elif code == "BUNDLE_MAPPING_UNCERTAIN":
            order_items(entry, repo)
        else:
            for event in events:
                st.text(event["detail"])
    if "ITEM_MISMATCH" in reasons or "TAX_RATE" in reasons:
        order_items(entry, repo)
    if "DUPLICATE_REJECTED" not in reasons:
        st.markdown("**Next step**")
    st.write(decision["action"])

