"""Reviewer decisions belong to one upload and one version of its extracted facts."""
from datetime import datetime, timezone


DUPLICATE = "Confirm duplicate"
REJECT = "Reject duplicate"
SEPARATE = "Document a separate transaction"
BUNDLE = "Verify all listed components"
REQUESTS = {
    "Request a revised invoice": ({"PO_BALANCE_EXCEEDED", "PRICE_VARIANCE", "QUANTITY_LIMIT"},
                                  "Please provide a revised invoice consistent with the approved order and remaining quantities."),
    "Request a PO amendment": ({"PO_BALANCE_EXCEEDED", "QUANTITY_LIMIT"},
                               "Please review the remaining order balance and quantities and provide an authorized amendment if appropriate."),
    "Request quantity clarification": ({"QUANTITY_LIMIT", "UNKNOWN_ALLOCATION"},
                                       "Please confirm the delivered quantities and how many units have already been billed."),
    "Request price clarification": ({"PRICE_VARIANCE"},
                                    "Please explain the difference between the invoice and the agreed price including GST."),
    "Request an itemized invoice": ({"BUNDLE_MAPPING_UNCERTAIN", "ITEM_MISMATCH"},
                                    "Please list each component separately with its quantity, price and GST."),
}


def options(entry):
    if entry.recorded or entry.error or entry.status != "MANUAL_REVIEW" or entry.reading_mismatch:
        return []
    flags = set(entry.decision["reasons"])
    if flags & {"VISUAL_VERIFICATION", "EXTRACTION_REQUIRED"}:
        return []
    actions = []
    if "SUSPECTED_DUPLICATE" in flags:
        actions.extend([DUPLICATE, SEPARATE])
    if "BUNDLE_MAPPING_UNCERTAIN" in flags and entry.decision["reconciliation"].get("can_verify_bundle"):
        actions.append(BUNDLE)
    return actions + [name for name, (codes, _) in REQUESTS.items() if flags & codes]


def current_reviews(entry):
    return [r for r in entry.resolutions if r["revision"] == len(entry.corrections)]


def duplicate_matches(entry):
    """Only confirmed matches are eligible for a terminal rejection."""
    if (entry.recorded or entry.error or entry.status != "DUPLICATE"
            or any(r["action"] == REJECT for r in entry.resolutions)):
        return []
    return [e["evidence"] for e in entry.decision["events"]
            if e["code"] == "DUPLICATE" and e["status"] == "FAIL"]


def reject_duplicate(entry, match, note):
    if match not in duplicate_matches(entry):
        raise ValueError("Select a confirmed duplicate before rejecting this upload.")
    if not note.strip():
        raise ValueError("Enter a reason for rejecting the duplicate.")
    review = dict(action=REJECT, note=note.strip(), time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  revision=len(entry.corrections), po=entry.decision["po_id"], match=match.copy(),
                  vendor_id=entry.decision["vendor_id"], invoice_number=entry.invoice.invoice_number,
                  supplier=entry.invoice.vendor_name, file=entry.name)
    entry.resolutions.append(review)
    return review


def resolve(entry, action, note, match=None):
    if action not in options(entry):
        raise ValueError("Choose an available action for this invoice.")
    if not note.strip():
        raise ValueError("Add a note explaining what you checked or what needs clarification.")
    decision = entry.decision
    review = dict(action=action, note=note.strip(), time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  revision=len(entry.corrections), po=decision["po_id"])
    if action in (DUPLICATE, SEPARATE):
        if not any(e["code"] == "SUSPECTED_DUPLICATE" and e["evidence"] == match for e in decision["events"]):
            raise ValueError("Select the earlier invoice you compared.")
        review["match"] = match.copy()
    elif action == BUNDLE:
        review["components"] = decision["reconciliation"]["bundle_components"]
    else:
        inv = entry.invoice
        reference = decision["po_id"] or inv.po_reference or "unconfirmed"
        amounts = decision["reconciliation"]
        details = [f"Invoice {inv.invoice_number} · {inv.vendor_name} · PO {reference}",
                   f"Total including GST · {inv.currency} {inv.gross_total:,.2f}"]
        if "PO_BALANCE_EXCEEDED" in decision["reasons"]:
            details.append(f"Remaining order balance including GST · {inv.currency} {amounts['available_gross']}")
        for event in decision["events"]:
            if event["status"] == "FAIL" and event["code"] in {"QUANTITY_LIMIT", "PRICE_VARIANCE"}:
                details.append(event["detail"])
        review["draft"] = "\n".join(details) + "\n\n" + REQUESTS[action][1]
    entry.resolutions.append(review)


def apply_duplicate_reviews(audit, reviews):
    for review in reviews:
        if review["action"] == DUPLICATE:
            audit.log("History", "DUPLICATE", "Reviewer confirmed the earlier transaction.",
                      "FAIL", **review["match"])
        if review["action"] not in (DUPLICATE, SEPARATE):
            continue
        for event in audit.events:
            if event["code"] == "SUSPECTED_DUPLICATE" and event["evidence"] == review["match"]:
                event.update(status="PASS", code="REVIEWED_MATCH", detail=review["note"])
