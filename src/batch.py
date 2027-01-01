"""Upload processing. No access to saved sample transcriptions or expected outcomes."""
from dataclasses import dataclass, field

from pydantic import ValidationError

from src.extraction import Document, EmptyVisionResult, inspect_pdf, parse_digital
from src.validation import inspect_values
from src.schemas import Invoice

IMAGE_EXTRACTION = "Image extraction"


def vision_key(entry, model):
    return (entry.doc.digest, model, "invoice-v4")


@dataclass
class Entry:
    name: str
    pdf: bytes
    doc: Document | None = None
    invoice: Invoice | None = None
    method: str = "Pending"
    error: str = ""
    decision: dict = field(default_factory=dict)
    original: dict | None = None
    corrections: list[dict] = field(default_factory=list)
    recorded: bool = False
    po_assignment: dict | None = None
    reading_mismatch: bool = False
    resolutions: list[dict] = field(default_factory=list)

    @property
    def requires_verification(self):
        return self.method == IMAGE_EXTRACTION

    @property
    def needs_vision(self):
        return self.doc is not None and not self.corrections and not self.requires_verification and (
            self.invoice is None or bool(inspect_values(self.invoice)))

    @property
    def status(self):
        if self.doc is None:
            return "Unreadable"
        if self.error:
            return "Extraction failed"
        if self.invoice is None:
            return "Needs image extraction"
        return self.decision.get("status", "Extracted")

    def export(self):
        return dict(file=self.name, source_sha256=self.doc.digest if self.doc else None,
                    kind=self.doc.kind if self.doc else None, method=self.method,
                    status=self.status, error=self.error, decision=self.decision, recorded=self.recorded,
                    original_extraction=self.original, corrections=self.corrections, po_assignment=self.po_assignment,
                    resolutions=self.resolutions,
                    invoice=self.invoice.model_dump(mode="json") if self.invoice else None)


def prepare(name, pdf):
    entry = Entry(name, pdf)
    try:
        entry.doc = inspect_pdf(pdf)
    except Exception:
        entry.error = "Cannot read this PDF. Check format, password, 10 MB and 10-page limits."
        return entry
    try:
        entry.invoice = parse_digital(entry.doc)
    except (ValueError, ArithmeticError):
        # An unsupported text layout may still be readable by vision.
        return entry
    if entry.invoice:
        entry.method = "Embedded text"
    return entry


def vision_error(exc):
    """Keep provider text, document contents and credentials out of the UI."""
    code = getattr(exc, "code", None)
    if code in (401, 403):
        return f"Image extraction access denied ({code}). Check the API key and project permissions."
    if code == 400:
        return "Image extraction request rejected (400). Check the API key, model and PDF format."
    if code == 404:
        return "Image extraction unavailable (404). Check the configured model."
    if code == 429:
        return "Image extraction limit reached (429). Check your quota before retrying."
    if code in (408, 504) or isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
        return "Image extraction timed out. Check your connection and retry when ready."
    if code in (500, 502, 503):
        return f"Image extraction temporarily unavailable ({code}). Try again later."
    if isinstance(exc, EmptyVisionResult):
        return "No text was extracted. Check that the scan is readable and try a clearer PDF."
    if isinstance(exc, ValidationError):
        return "The extracted invoice data is incomplete or invalid. Check the scan before retrying."
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        return "Image extraction software unavailable. Install the project requirements and restart Streamlit."
    return "Image extraction failed. Check your connection and model settings before retrying."


def process(entries, model, key, cache, errors, send, extract, on_start=None):
    attempted = set()
    for entry in entries:
        if not entry.needs_vision:
            continue
        token = vision_key(entry, model)
        if send and token not in cache and token not in attempted and key:
            attempted.add(token)
            if on_start:
                on_start(entry, len(attempted))
            try:
                cache[token] = extract(entry.pdf, model, key)
            except Exception as exc:
                errors[token] = vision_error(exc)
        if token in cache:
            entry.invoice = cache[token]
            entry.method = IMAGE_EXTRACTION
            errors.pop(token, None)
        entry.error = errors.get(token, "")
