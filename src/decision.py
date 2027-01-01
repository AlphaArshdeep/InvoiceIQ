"""Two-way matching. Only successful reviews produce a ledger entry."""
from src.amounts import invoice_breakdown
from src.audit import Decision
from src.matching import check_duplicates, identifier, match_order, match_vendor
from src.reconciliation import reconcile
from src.repository import History
from src.resolutions import BUNDLE, REJECT, apply_duplicate_reviews, current_reviews
from src.validation import document_checks


def evaluate(entry, repo, records, verified=False, pending_row=None):
    audit = Decision(repo.rules.version)
    inv = entry.invoice
    # A rejected upload stays closed even if the matching batch row is removed.
    rejection = next((r for r in entry.resolutions if r["action"] == REJECT), None)
    if rejection:
        audit.vendor_id = rejection["vendor_id"]
        audit.po_id = rejection["po"]
        audit.log("Review", "DUPLICATE_REJECTED", rejection["note"], "FAIL", **rejection["match"])
        return audit, None
    if entry.error or not inv or not entry.doc:
        audit.log("Extraction", "EXTRACTION_REQUIRED", entry.error or "Complete extraction first.", "FAIL")
        audit.log("Order", "NO_INPUT", "No reliable document for matching.", "SKIPPED")
        return audit, None

    if entry.reading_mismatch:
        audit.log("Review", "READING_MISMATCH", "The reviewer found a difference between the PDF and the extracted fields.", "FAIL")
    if entry.corrections:
        audit.log("Review", "REVIEWER_CORRECTION",
                  f"Using reviewer corrections, revision {len(entry.corrections)}. See correction history.")
    issues = document_checks(inv, repo.rules.arithmetic_tolerance_inr)
    for issue in issues:
        audit.log("Document", "DOCUMENT_CHECK", issue, "FAIL")
    if not issues:
        audit.log("Document", "DOCUMENT_OK", "Required fields, dates, line arithmetic and GST reconcile.")

    if entry.requires_verification:
        audit.check("Evidence", "VISUAL_VERIFICATION", verified,
                    "Reviewer checked fields against PDF." if verified else
                    "Compare the supplier, PO, invoice ID, date, items and amounts with the PDF.")
    elif not inv.evidence:
        audit.log("Evidence", "MISSING_EVIDENCE", "No source evidence available.", "FAIL")

    vendor = match_vendor(inv, repo, audit)
    order = match_order(inv, vendor, repo, audit, records, entry.po_assignment)
    identity = inv.model_copy(update={"po_reference": order.po_id}) if order and entry.po_assignment else inv
    check_duplicates(identity, entry.doc.digest, records, audit)
    reviews = current_reviews(entry)
    apply_duplicate_reviews(audit, reviews)
    if pending_row:
        audit.log("Batch", "PENDING_MATCH",
                  f"Possible duplicate of unresolved invoice in row {pending_row}.", "FAIL")
    subtotal, _ = invoice_breakdown(inv)
    if order is None or subtotal is None or inv.gross_total is None or inv.currency != order.currency:
        audit.log("Financial", "NO_BASIS", "A matched PO, currency, taxable amount and gross total are required.", "SKIPPED")
        return audit, None

    components = next((r["components"] for r in reversed(reviews)
                       if r["action"] == BUNDLE and r["po"] == order.po_id), None)
    quantities = reconcile(inv, order, repo, records, audit, assigned=bool(entry.po_assignment),
                           verified_components=components)
    if audit.status != "APPROVED":
        return audit, None
    record = History(record_id=entry.doc.digest, file_sha256=entry.doc.digest,
                     vendor_id=vendor.vendor_id, po_id=order.po_id, invoice_number=inv.invoice_number,
                     invoice_date=inv.invoice_date, currency=inv.currency,
                     net_amount=subtotal - (inv.discount_amount or 0),
                     gross_amount=inv.gross_total, status="APPROVED", quantities=quantities)
    return audit, record


def decide_batch(entries, repo, ledger=(), verified=()):
    """Reserve in file order against a copy. Caller explicitly persists accepted records."""
    records = [*repo.history, *ledger]
    additions = []
    pending = {}
    for row, entry in enumerate(entries, 1):
        # Posted rows already consume the session ledger and keep their original audit.
        if entry.recorded and any(r.file_sha256 == entry.doc.digest for r in ledger):
            continue
        entry.recorded = False
        inv = entry.invoice
        identity = None
        if inv and inv.vendor_tax_id and identifier(inv.invoice_number):
            identity = (inv.vendor_tax_id.strip().upper(), identifier(inv.invoice_number))
        try:
            confirmed = entry.doc is not None and entry.doc.digest in verified
            decision, record = evaluate(entry, repo, records, confirmed, pending.get(identity))
        except (ArithmeticError, ValueError):
            decision = Decision(repo.rules.version)
            decision.log("Financial", "INVALID_DATA", "Cannot safely reconcile these values.", "FAIL")
            record = None
        entry.decision = decision.export()
        if record:
            records.append(record)
            additions.append(record)
        elif identity and decision.status == "MANUAL_REVIEW":
            pending.setdefault(identity, row)
    return additions

