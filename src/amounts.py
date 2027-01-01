"""INR amounts. A PO line is taxed once, after extending its unit price."""
from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal("0.00")


def money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def with_gst(net, rate):
    return money(net + net * rate / 100)


def invoice_breakdown(inv):
    """Return pre-discount net subtotal and tax without rewriting extracted fields."""
    subtotal, tax = inv.subtotal, inv.tax_amount
    if (inv.tax_inclusive is True and inv.gross_total is not None
            and inv.tax_rate is not None and inv.tax_rate >= 0
            and not inv.discount_amount and inv.line_items
            and all(x.amount_basis == "GROSS" and x.tax_rate in (None, inv.tax_rate)
                    for x in inv.line_items)):
        net = money(inv.gross_total * 100 / (100 + inv.tax_rate))
        if subtotal is None:
            subtotal = net
        if tax is None:
            tax = inv.gross_total - net
    return subtotal, tax


def gross_balance(order, records):
    consumed = sum((r.gross_amount for r in records if r.po_id == order.po_id), ZERO)
    return consumed, order.gross_amount - consumed

