"""Apply a documented correction to one upload, never to the cached extraction."""
from datetime import datetime, timezone

from src.schemas import Invoice


def assign_order(entry, po_id, note):
    if (entry.recorded or entry.error or not entry.invoice or (entry.invoice.po_reference or "").strip()
            or entry.decision.get("status") in {"DUPLICATE", "REJECTED"}
            or po_id not in {c["po_id"] for c in entry.decision.get("candidates", [])}):
        raise ValueError("Choose an eligible open purchase order.")
    if not note.strip():
        raise ValueError("Document how you confirmed the order and service.")
    if entry.original is None:
        entry.original = entry.invoice.model_dump(mode="json")
    entry.corrections.append({
        "time": datetime.now(timezone.utc).isoformat(),
        "note": note.strip(),
        "changes": {"reviewer_po": {"before": (entry.po_assignment or {}).get("po_id"), "after": po_id}},
        "previous_decision": entry.decision,
    })
    entry.po_assignment = {"po_id": po_id, "note": note.strip()}


def correct(entry, fields, lines, resolved, note):
    if entry.recorded or entry.invoice is None or entry.error:
        raise ValueError("Only unrecorded invoices with extracted data can be corrected.")
    if entry.decision.get("status") in {"REJECTED", "DUPLICATE"}:
        raise ValueError("Check the original record with procurement before proceeding.")
    if not note.strip():
        raise ValueError("Add a short note explaining what you checked against the PDF.")
    before = entry.invoice.model_dump(mode="json")
    if set(fields) - (before.keys() - {"evidence", "warnings", "line_items"}):
        raise ValueError("Only invoice fields can be edited.")
    remaining = [w for i, w in enumerate(before["warnings"]) if i not in resolved]
    invoice = Invoice.model_validate({**before, **fields, "line_items": lines, "warnings": remaining})
    after = invoice.model_dump(mode="json")
    changes = {k: {"before": before[k], "after": value}
               for k, value in after.items() if before[k] != value}
    if not changes:
        raise ValueError("Change a misread field or verify a specific extraction warning first.")
    if entry.po_assignment:
        changes["reviewer_po"] = {"before": entry.po_assignment["po_id"], "after": None}
        entry.po_assignment = None
    if entry.original is None:
        entry.original = before
    entry.corrections.append({
        "time": datetime.now(timezone.utc).isoformat(),
        "note": note.strip(),
        "changes": changes,
        "previous_decision": entry.decision,
    })
    entry.invoice = invoice
    entry.reading_mismatch = False

