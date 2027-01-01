from datetime import date
from decimal import Decimal

from src.amounts import invoice_breakdown, money


def inspect_values(inv, tolerance=Decimal("0")):
    issues = list(inv.warnings)
    subtotal, tax = invoice_breakdown(inv)
    for key in ("invoice_number", "invoice_date", "vendor_name", "vendor_tax_id",
                "currency", "gross_total"):
        value = getattr(inv, key)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(f"Missing {key.replace('_', ' ')}.")
    if subtotal is None or tax is None:
        issues.append("Missing taxable subtotal or GST breakdown.")
    if inv.gross_total is not None and money(inv.gross_total) != inv.gross_total:
        issues.append("Gross total must be specified to the nearest paise.")
    basis = "GROSS" if inv.tax_inclusive else "NET"
    if inv.tax_inclusive is None or any(line.amount_basis != basis for line in inv.line_items):
        issues.append("Confirm whether item prices include GST.")
    if inv.discount_amount and inv.discount_amount < 0:
        issues.append("Negative discount requires review.")
    if inv.igst and (inv.sgst or inv.cgst):
        issues.append("Both integrated and state or central tax were reported.")
    if any(value is not None and value < 0 for value in (inv.cgst, inv.sgst, inv.igst, inv.tax_amount)):
        issues.append("Negative tax requires review.")
    if not inv.line_items:
        issues.append("No line items extracted.")
    for i, line in enumerate(inv.line_items, 1):
        if None in (line.quantity, line.unit_price, line.amount):
            issues.append(f"Line {i}: incomplete amounts or quantity.")
        elif abs(line.quantity * line.unit_price - line.amount) > tolerance:
            issues.append(f"Line {i}: quantity × unit price differs from line amount.")
    if inv.line_items and all(line.amount is not None for line in inv.line_items):
        target = inv.gross_total if inv.tax_inclusive else subtotal
        if target is not None and abs(sum(line.amount for line in inv.line_items) - target) > tolerance:
            issues.append(f"{basis} line amounts differ from the corresponding invoice total.")
    if None not in (subtotal, tax, inv.gross_total):
        if abs(subtotal + tax - (inv.discount_amount or 0) - inv.gross_total) > tolerance:
            issues.append("Subtotal and tax do not reconcile with the total. Check discounts.")
    taxes = [v for v in (inv.cgst, inv.sgst, inv.igst) if v is not None]
    if taxes and (tax is None or abs(sum(taxes) - tax) > tolerance):
        issues.append("Tax components differ from total GST.")
    return issues


def document_checks(inv, tolerance=Decimal("0")):
    issues = inspect_values(inv, tolerance)
    subtotal, tax = invoice_breakdown(inv)
    if inv.invoice_date and inv.invoice_date > date.today():
        issues.append("Invoice date is in the future.")
    if inv.due_date and inv.invoice_date and inv.due_date < inv.invoice_date:
        issues.append("Due date precedes invoice date.")
    if inv.gross_total is not None and inv.gross_total <= 0:
        issues.append("Non-positive total. Review document type.")
    if any(not line.description or line.amount_basis is None for line in inv.line_items):
        issues.append("Incomplete line description or price basis.")
    rates = {line.tax_rate for line in inv.line_items if line.tax_rate is not None}
    if inv.tax_rate is not None and rates - {inv.tax_rate}:
        issues.append("Line tax rates differ from the invoice rate. Check tax breakdown.")
    elif None not in (inv.tax_rate, tax, subtotal):
        base = subtotal - (inv.discount_amount or 0)
        expected = money(base * inv.tax_rate / 100)
        if abs(expected - tax) > tolerance:
            issues.append(f"Tax at {inv.tax_rate}% would be {expected}. Check stated tax {tax}.")
    else:
        issues.append("Insufficient data to verify the tax rate.")
    return issues
