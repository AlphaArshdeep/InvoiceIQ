from dataclasses import asdict, dataclass, field


@dataclass
class Decision:
    rule_version: str
    vendor_id: str | None = None
    po_id: str | None = None
    events: list[dict] = field(default_factory=list)
    reconciliation: dict = field(default_factory=dict)
    candidates: list[dict] = field(default_factory=list)

    def log(self, stage, code, message, status="PASS", **evidence):
        event = dict(stage=stage, status=status, code=code, detail=message)
        if evidence:
            event["evidence"] = evidence
        self.events.append(event)

    def check(self, stage, code, passed, message, **evidence):
        self.log(stage, code, message, "PASS" if passed else "FAIL", **evidence)

    @property
    def reasons(self):
        return list(dict.fromkeys(e["code"] for e in self.events if e["status"] == "FAIL"))

    @property
    def status(self):
        if "DUPLICATE_REJECTED" in self.reasons:
            return "REJECTED"
        if "DUPLICATE" in self.reasons:
            return "DUPLICATE"
        if "BLOCKED_VENDOR" in self.reasons:
            return "REJECTED"
        if self.reasons or any(e["status"] == "SKIPPED" for e in self.events) or not self.events:
            return "MANUAL_REVIEW"
        return "APPROVED"

    def export(self):
        if "READING_MISMATCH" in self.reasons:
            review_action = "Enter the values shown on the PDF and save your corrections."
        elif "SUSPECTED_DUPLICATE" in self.reasons:
            review_action = "Check the earlier record with accounts payable. Keep this invoice on hold until you confirm it covers a separate transaction."
        elif "BUNDLE_MAPPING_UNCERTAIN" in self.reasons:
            review_action = "Ask the supplier for an itemized invoice or ask procurement to confirm which items the bundle covers."
        elif "AMBIGUOUS_PO" in self.reasons or "CONFIRM_PO" in self.reasons:
            review_action = "Confirm the service and PO with procurement, then select a candidate and document the match."
        elif "PO_BALANCE_EXCEEDED" in self.reasons or "QUANTITY_LIMIT" in self.reasons:
            review_action = "Request a corrected invoice or an authorized PO amendment for the excess."
        elif "PRICE_VARIANCE" in self.reasons:
            review_action = "Check the agreed price with procurement and request a corrected invoice if needed."
        elif self.reasons == ["VISUAL_VERIFICATION"]:
            review_action = "Confirm the extracted details against the PDF."
        elif "EXTRACTION_REQUIRED" in self.reasons:
            review_action = "Invoice details are unavailable. Check the file and extraction status."
        else:
            review_action = "Compare the fields with the PDF. Report a reading error below the invoice total or refer genuine differences to procurement."
        action = {
            "APPROVED": "Eligible for downstream payment review. No payment was made.",
            "MANUAL_REVIEW": review_action,
            "DUPLICATE": "Compare the two records. If they cover the same transaction, reject this upload below.",
            "REJECTED": ("This upload is closed. The original record and order balance are unchanged."
                         if "DUPLICATE_REJECTED" in self.reasons else
                         "Hold payment and contact procurement about the blocked supplier."),
        }
        return dict(**asdict(self), status=self.status, reasons=self.reasons, action=action[self.status])

