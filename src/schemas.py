from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Line(Record):
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    tax_rate: Decimal | None
    amount_basis: Literal["NET", "GROSS"] | None


class Evidence(Record):
    field_path: str
    page: int = Field(ge=1)
    snippet: str


class Invoice(Record):
    buyer_name: str | None = None
    buyer_tax_id: str | None = None
    due_date: date | None = None
    payment_terms: str | None = None
    cgst: Decimal | None = None
    sgst: Decimal | None = None
    igst: Decimal | None = None
    invoice_number: str | None
    invoice_date: date | None
    vendor_name: str | None
    vendor_tax_id: str | None
    po_reference: str | None
    currency: str | None
    subtotal: Decimal | None  # Net before discount
    tax_amount: Decimal | None
    discount_amount: Decimal | None
    gross_total: Decimal | None
    tax_inclusive: bool | None
    tax_rate: Decimal | None
    line_items: list[Line]
    evidence: list[Evidence]
    warnings: list[str]
