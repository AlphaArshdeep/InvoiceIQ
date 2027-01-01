"""Validated, read-only procurement snapshot. Session records are separate."""
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field

from src.amounts import with_gst
from src.schemas import Record

ROOT = Path(__file__).resolve().parents[1]


class Rules(Record):
    version: str
    candidate_threshold: int = Field(ge=0, le=100)
    candidate_min_lead: int = Field(ge=0, le=100)
    arithmetic_tolerance_inr: Decimal = Field(ge=0)
    price_variance_percent: Decimal = Field(ge=0)
    price_variance_cap_inr: Decimal = Field(ge=0)
    allow_partial: bool
    allow_budget_overrun: Literal[False]


class Vendor(Record):
    vendor_id: str
    legal_name: str
    aliases: str
    synthetic_tax_id: str
    status: Literal["APPROVED", "BLOCKED"]


class Order(Record):
    po_id: str
    vendor_id: str
    order_date: date
    currency: str
    gross_amount: Decimal = Field(gt=0, decimal_places=2)
    status: Literal["OPEN", "CLOSED", "CANCELLED"]


class OrderLine(Record):
    po_id: str
    line_id: str
    description: str
    ordered_qty: Decimal = Field(gt=0)
    unit_price: Decimal = Field(gt=0)
    net_amount: Decimal = Field(gt=0)
    tax_rate: Decimal = Field(ge=0)
    bundle_id: str

    @property
    def gross_amount(self):
        return with_gst(self.net_amount, self.tax_rate)


class History(Record):
    record_id: str
    vendor_id: str
    invoice_number: str
    invoice_date: date
    po_id: str
    currency: str
    net_amount: Decimal = Field(gt=0)
    gross_amount: Decimal = Field(gt=0, decimal_places=2)
    status: str
    file_sha256: str
    quantities: dict[str, Decimal] = Field(default_factory=dict)


@dataclass
class Repository:
    vendors: dict[str, Vendor]
    orders: dict[str, Order]
    lines: dict[str, list[OrderLine]]
    history: list[History]
    rules: Rules


def load_repository(root=ROOT):
    def rows(name):
        with (root / "data" / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def index(name, schema, key):
        records = {}
        for row in rows(name):
            identity = row[key]
            if not identity or identity in records:
                raise ValueError(f"Missing or duplicate {key} in {name}")
            records[identity] = schema.model_validate(row)
        return records

    vendors = index("vendors", Vendor, "vendor_id")
    orders = index("purchase_orders", Order, "po_id")
    lines = {po: [] for po in orders}
    for row in rows("po_line_items"):
        line = OrderLine.model_validate(row)
        if line.ordered_qty * line.unit_price != line.net_amount:
            raise ValueError(f"Invalid line amount on {line.po_id}")
        lines[line.po_id].append(line)
    for po, order in orders.items():
        if order.vendor_id not in vendors or sum(x.gross_amount for x in lines[po]) != order.gross_amount:
            raise ValueError(f"Invalid vendor or GST-inclusive line total on {po}")
        if len({x.line_id for x in lines[po]}) != len(lines[po]):
            raise ValueError(f"Duplicate line ID on {po}")

    history = index("invoice_history", History, "record_id")
    for row in rows("allocations"):
        record = history[row["record_id"]]
        line_id = row["line_id"]
        qty = Decimal(row["quantity"])
        if (not qty.is_finite() or qty <= 0 or line_id in record.quantities
                or line_id not in {x.line_id for x in lines[record.po_id]}):
            raise ValueError(f"Invalid allocation for {record.record_id}")
        record.quantities[line_id] = qty
    # An approved invoice may appear again after payment. Consume it once.
    consumed = {}
    for item in history.values():
        if item.status not in {"APPROVED", "PAID"}:
            continue
        order = orders[item.po_id]
        if (item.vendor_id, item.currency) != (order.vendor_id, order.currency):
            raise ValueError(f"History inconsistent with {item.po_id}")
        key = item.vendor_id, item.invoice_number.strip().casefold()
        previous = consumed.get(key)
        if previous:
            fields = ("po_id", "invoice_date", "gross_amount", "net_amount")
            if any(getattr(previous, k) != getattr(item, k) for k in fields):
                raise ValueError("Conflicting history for " + item.invoice_number)
            if previous.quantities and item.quantities and previous.quantities != item.quantities:
                raise ValueError("Conflicting allocations for " + item.invoice_number)
            item.quantities = item.quantities or previous.quantities
            item.file_sha256 = item.file_sha256 or previous.file_sha256
        consumed[key] = item
    rules = Rules.model_validate_json((root / "config/rules.json").read_bytes())
    return Repository(vendors, orders, lines, list(consumed.values()), rules)

