from collections import defaultdict
from decimal import Decimal

from src.amounts import ZERO, gross_balance, invoice_breakdown, money, with_gst
from src.matching import normalize


def reconcile(inv, order, repo, records, audit, assigned=False, verified_components=None):
    rules = repo.rules
    prior = [r for r in records if r.po_id == order.po_id]
    spent, remaining = gross_balance(order, prior)
    billed = inv.gross_total
    after = remaining - billed
    audit.reconciliation.update(basis="GST_INCLUSIVE", order_gross=str(order.gross_amount),
                                prior_gross=str(spent), available_gross=str(remaining),
                                invoice_gross=str(billed), projected_remaining_gross=str(after),
                                prior_invoices=[r.invoice_number for r in prior])
    within_budget = ZERO < billed <= remaining
    outcome = f"{after:,.2f} left" if after >= 0 else f"{-after:,.2f} over budget"
    audit.check("Budget", "BUDGET_OK" if within_budget else "PO_BALANCE_EXCEEDED", within_budget,
                f"Including GST, INR {remaining:,.2f} available, {billed:,.2f} billed, {outcome}.")
    if inv.tax_inclusive:
        net, tax = invoice_breakdown(inv)
        if net is not None and tax is not None:
            audit.reconciliation.update(taxable_amount=str(net), included_tax=str(tax))
            audit.log("Tax", "INCLUDED_GST", f"INR {billed:,.2f} includes {tax:,.2f} GST "
                      f"on {net:,.2f} taxable value. No additional GST applied.")
    if any(not r.quantities for r in prior):
        audit.log("Quantity", "UNKNOWN_ALLOCATION",
                  "An earlier invoice has no item quantities on record. Confirm how many units are still available.", "FAIL")

    def price_check(label, actual, expected):
        limit = min(rules.price_variance_cap_inr, money(expected * rules.price_variance_percent / 100))
        variance = abs(actual - expected)
        audit.check("Price", "PRICE_VARIANCE", variance <= limit,
                    f"{label} including GST · expected {expected:,.2f}, billed {actual:,.2f}, "
                    f"difference {variance:,.2f}, allowed {limit:,.2f} INR.",
                    label=label, actual=str(actual), expected=str(expected), limit=str(limit))
        return limit

    quantities = defaultdict(Decimal)
    expected_total = ZERO
    items = repo.lines[order.po_id]
    for i, line in enumerate(inv.line_items, 1):
        description = normalize(line.description)
        matches = [x for x in items if normalize(x.description) == description]
        if not matches and len(items) > 1 and len(inv.line_items) == 1:
            # A mapped package covers the entire listed component set exactly once.
            components = [x.model_dump(mode="json") for x in items]
            eligible = bool(description and line.quantity == 1 and line.amount and line.amount > 0
                            and line.amount_basis and all(x.tax_rate == inv.tax_rate for x in items))
            mapped = eligible and (all(normalize(x.bundle_id) == description for x in items)
                                   or components == verified_components)
            if mapped:
                for component in items:
                    quantities[component.line_id] = component.ordered_qty
                expected_total = order.gross_amount
                audit.log("Items", "BUNDLE_MATCH", f"{line.description} covers all {len(items)} mapped components.")
                actual = line.amount if line.amount_basis == "GROSS" else with_gst(line.amount, inv.tax_rate)
                price_check(line.description, actual, expected_total)
                continue
            if (line.amount_basis == "GROSS" or any(word in description for word in ("bundle", "package", "kit"))
                    or billed == order.gross_amount):
                audit.reconciliation.update(bundle_components=components, can_verify_bundle=eligible)
                audit.log("Items", "BUNDLE_MAPPING_UNCERTAIN",
                          f"{line.description} cannot be verified against "
                          f"{', '.join(x.description for x in items)}. "
                          f"Gross invoice {billed:,.2f} vs PO {order.gross_amount:,.2f} INR.", "FAIL")
                audit.log("Price", "UNMAPPED_COMPONENTS", "Component prices and quantities cannot be allocated.", "SKIPPED")
                return {}
        if (not matches and assigned and len(items) == len(inv.line_items) == 1
                and description and set(description.split()) <= set(normalize(items[0].description).split())):
            matches = items
            audit.log("Items", "REVIEWED_SERVICE", f"Reviewer linked {line.description} to {items[0].description}.")
        if len(matches) != 1:
            audit.log("Items", "ITEM_MISMATCH",
                      f"Check line {i} ({line.description}) against the items on {order.po_id}.", "FAIL")
            continue
        item = matches[0]
        if (not line.quantity or line.quantity <= 0 or not line.unit_price or line.unit_price <= 0
                or not line.amount or line.amount <= 0 or not line.amount_basis):
            audit.log("Items", "INVALID_LINE", f"Line {i} needs quantity, unit price, amount and tax basis.", "FAIL")
            continue
        rate = line.tax_rate if line.tax_rate is not None else inv.tax_rate
        audit.check("Items", "TAX_RATE", rate == item.tax_rate,
                    f"{item.description} · invoice {rate}%, order {item.tax_rate}%.")
        if rate is None:
            continue
        expected = with_gst(item.unit_price * line.quantity, item.tax_rate)
        actual = line.amount if line.amount_basis == "GROSS" else with_gst(line.amount, rate)
        expected_total += expected
        quantities[item.line_id] += line.quantity
        price_check(item.description, actual, expected)

    balances = {}
    for item in items:
        used = sum((r.quantities.get(item.line_id, 0) for r in prior), Decimal(0))
        available = item.ordered_qty - used
        qty = quantities.get(item.line_id, Decimal(0))
        balances[item.line_id] = str(available - qty)
        valid = qty <= available if rules.allow_partial else qty == available
        audit.check("Quantity", "QUANTITY_OK" if valid else "QUANTITY_LIMIT", valid,
                    f"{item.description} · {item.ordered_qty} ordered, {used} consumed, "
                    f"{qty} billed, {available} available.",
                    item=item.description, ordered=str(item.ordered_qty), used=str(used),
                    billed=str(qty), available=str(available))
    audit.reconciliation.update(projected_quantities=balances, expected_gross=str(expected_total))
    if expected_total:
        limit = price_check("Invoice total", billed, expected_total)
        audit.reconciliation.update(variance_gross=str(abs(billed - expected_total)),
                                    tolerance_gross=str(limit))
    else:
        audit.log("Price", "NO_MATCHED_LINES", "We need a matching item and quantity to check the price.", "FAIL")
    return dict(quantities)

