"""Exact identity and explicit order matching for the normal invoice flow."""
import re
from difflib import SequenceMatcher

from src.amounts import gross_balance, with_gst


def normalize(value):
    return " ".join((value or "").casefold().split())


def identifier(value):
    return re.sub(r"[^a-z0-9]", "", normalize(value))


def match_vendor(inv, repo, audit):
    tax = normalize(inv.vendor_tax_id)
    name = normalize(inv.vendor_name)
    candidates = [v for v in repo.vendors.values()
                  if tax and normalize(v.synthetic_tax_id) == tax]
    if len(candidates) != 1:
        audit.log("Supplier", "UNVERIFIED_VENDOR", "Check the supplier GSTIN on the PDF. It did not identify a single supplier in procurement records.", "FAIL")
        return None
    vendor = candidates[0]
    names = [vendor.legal_name, *vendor.aliases.split("|")]
    if not name or name not in {normalize(n) for n in names}:
        audit.log("Supplier", "VENDOR_CONFLICT", f"GSTIN belongs to {vendor.legal_name}. Check supplier name.", "FAIL")
        return None
    audit.vendor_id = vendor.vendor_id
    audit.check("Supplier", "BLOCKED_VENDOR" if vendor.status == "BLOCKED" else "VENDOR_MATCH",
                vendor.status == "APPROVED", f"{vendor.legal_name} · {vendor.vendor_id} · {vendor.status}")
    return vendor


def rank_candidates(inv, vendor, repo, records):
    """Score open orders using the invoiced quantity, never a scenario or file name."""
    ranked = []
    line = inv.line_items[0] if len(inv.line_items) == 1 else None
    for order in repo.orders.values():
        if order.status != "OPEN" or vendor.vendor_id != order.vendor_id or inv.currency != order.currency:
            continue
        items = repo.lines[order.po_id]
        item = items[0] if len(items) == 1 else None
        prior = [r for r in records if r.po_id == order.po_id]
        _, balance = gross_balance(order, prior)
        expected = None
        amount = description = quantity = proximity = 0
        if line and item:
            if normalize(line.description):
                description = 35 * SequenceMatcher(None, normalize(line.description),
                                                    normalize(item.description)).ratio()
            if line.quantity and line.quantity > 0:
                expected = with_gst(line.quantity * item.unit_price, item.tax_rate)
                if inv.gross_total and inv.gross_total > 0:
                    amount = float(35 * max(0, 1 - abs(expected - inv.gross_total) / inv.gross_total))
                used = sum(r.quantities.get(item.line_id, 0) for r in prior)
                if all(r.quantities for r in prior) and line.quantity <= item.ordered_qty - used:
                    quantity = 20
        if inv.invoice_date and inv.invoice_date >= order.order_date:
            proximity = max(0, 10 - (inv.invoice_date - order.order_date).days / 3)
        parts = dict(amount=round(amount, 2), description=round(description, 2),
                     quantity=quantity, date=round(proximity, 2))
        ranked.append(dict(po_id=order.po_id, items=", ".join(i.description for i in items),
                           score=round(sum(parts.values()), 2), components=parts,
                           expected_gross=str(expected) if expected is not None else None,
                           available_gross=str(balance)))
    return sorted(ranked, key=lambda row: (-row["score"], row["po_id"]))


def match_order(inv, vendor, repo, audit, records, assignment):
    reference = (inv.po_reference or "").strip()
    if not reference and vendor and vendor.status == "APPROVED":
        ranked = audit.candidates = rank_candidates(inv, vendor, repo, records)
        if ranked:
            if not assignment:
                lead = ranked[0]["score"] - ranked[1]["score"] if len(ranked) > 1 else 100
                strong = (ranked[0]["score"] >= repo.rules.candidate_threshold
                          and lead >= repo.rules.candidate_min_lead)
                audit.log("Order", "CONFIRM_PO" if strong or len(ranked) == 1 else "AMBIGUOUS_PO",
                          f"No PO printed. {len(ranked)} eligible order(s). "
                          + (f"Suggested {ranked[0]['po_id']}. Confirm before use." if strong
                             else "No clear recommendation."), "FAIL")
                return None
            reference = assignment["po_id"]
            if reference not in {r["po_id"] for r in ranked} or not assignment["note"].strip():
                audit.log("Order", "INVALID_SELECTION", "Review the selected PO and justification.", "FAIL")
                return None
            audit.log("Review", "PO_SELECTED", f"Reviewer selected {reference}. {assignment['note']}")
    order = repo.orders.get(reference)
    if not order:
        detail = (f"The invoice lists an unknown PO ({reference}). Check the number against the PDF and procurement records."
                  if reference else "No PO number was found and no eligible order could be suggested.")
        audit.log("Order", "PO_NOT_FOUND", detail, "FAIL")
        return None
    if not vendor or order.vendor_id != vendor.vendor_id:
        supplier = repo.vendors[order.vendor_id].legal_name
        audit.log("Order", "PO_VENDOR_MISMATCH", f"{order.po_id} belongs to {supplier}. Check the invoice name and GSTIN.", "FAIL")
        return None
    audit.po_id = order.po_id
    audit.check("Order", "PO_STATUS", order.status == "OPEN", f"{order.po_id} · {order.status}")
    audit.check("Order", "CURRENCY", inv.currency == order.currency == "INR",
                f"Invoice {inv.currency}, order {order.currency}. Only INR supported.")
    audit.check("Order", "PO_DATE", inv.invoice_date is not None and inv.invoice_date >= order.order_date,
                f"Invoice {inv.invoice_date}, order {order.order_date}")
    return order


def check_duplicates(inv, digest, records, audit):
    number = normalize(inv.invoice_number)
    hits = 0
    for old in records:
        same_file = bool(digest and old.file_sha256 == digest)
        same_id = (audit.vendor_id == old.vendor_id and identifier(number)
                   and identifier(number) == identifier(old.invoice_number))
        same_facts = (inv.invoice_date, inv.gross_total, inv.currency) == (
            old.invoice_date, old.gross_amount, old.currency)
        if same_file or (same_id and number == normalize(old.invoice_number) and same_facts):
            code = "DUPLICATE"
        elif same_id or (same_facts and audit.vendor_id == old.vendor_id and inv.po_reference == old.po_id):
            code = "SUSPECTED_DUPLICATE"
        else:
            continue
        hits += 1
        audit.log("History", code, f"Invoice {inv.invoice_number} vs {old.invoice_number} "
                  f"({old.status}) on {old.po_id}, "
                  f"{old.invoice_date}, {old.currency} {old.gross_amount:,.2f}.", "FAIL",
                  record_id=old.record_id, invoice_number=old.invoice_number, vendor_id=old.vendor_id,
                  invoice_date=old.invoice_date.isoformat(), po_id=old.po_id, currency=old.currency,
                  gross_amount=str(old.gross_amount), record_status=old.status, same_file=same_file,
                  same_identifier=bool(same_id))
        if same_id and number != normalize(old.invoice_number):
            audit.log("History", "NORMALIZED_ID", f"Both IDs normalize to {identifier(number).upper()}. "
                      "Punctuation differs. Confirm whether this is the same transaction.")
    if not hits:
        audit.log("History", "NO_DUPLICATE", "No matching file or invoice in approved and paid records.")

