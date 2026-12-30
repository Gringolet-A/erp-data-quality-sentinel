"""Deterministic, explainable ERP reconciliation rules with auditable evidence."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .data import ERP, normalize


@dataclass(frozen=True)
class Rule:
    name: str
    domain: str
    severity: str
    grain: str
    action: str


RULES = {
    "DQ01": Rule("Duplicate order-line key", "Order master", "Critical", "line_id", "Freeze ambiguous line; identify original record and reconcile its children."),
    "DQ02": Rule("Missing sales order", "Order master", "Critical", "line_id", "Resolve the missing order header or correct the order reference."),
    "DQ03": Rule("Missing item master", "Order master", "High", "line_id", "Restore or correct the item master reference."),
    "DQ04": Rule("Non-positive ordered quantity", "Order master", "High", "line_id", "Check source quantity and sign; returns are outside scope."),
    "DQ05": Rule("Negative sales unit price", "Order master", "High", "line_id", "Validate pricing, discounts and sign conventions."),
    "DQ06": Rule("Orphan shipment", "Fulfilment", "Critical", "shipment_id", "Trace the shipment back to a valid sales line."),
    "DQ07": Rule("Shipment before order", "Fulfilment", "High", "shipment_id", "Validate source timestamps and posting sequence."),
    "DQ08": Rule("Shipped quantity exceeds order", "Fulfilment", "High", "line_id", "Reconcile split shipments and authorized overdelivery tolerances."),
    "DQ09": Rule("Orphan invoice", "Billing", "Critical", "invoice_id", "Hold reconciliation until the source sales line is identified."),
    "DQ10": Rule("Billed quantity exceeds shipments", "Billing", "Critical", "line_id", "Reconcile quantities against shipments; investigate billing exceptions."),
    "DQ11": Rule("Invoice amount mismatch", "Billing", "High", "invoice_id", "Compare line price, quantity and rounding; investigate allowed adjustments."),
    "DQ12": Rule("Invoice currency mismatch", "Billing", "High", "invoice_id", "Validate transaction currency; do not aggregate currencies blindly."),
    "DQ13": Rule("Duplicate invoice key", "Billing", "Critical", "invoice_id", "Reconcile invoice records and exclude ambiguous duplicates from dependent totals."),
    "DQ14": Rule("Invoice before first shipment", "Billing", "Medium", "invoice_id", "Confirm posting dates; prepayments are excluded from this case study."),
}
SEVERITY = {"Critical": 0, "High": 1, "Medium": 2}
ISSUE_COLUMNS = ["rule_id", "entity_id", "line_id", "name", "domain", "severity", "grain", "observed", "expected", "action", "variance_units", "amount_variance", "currency"]


@dataclass(frozen=True)
class AuditResult:
    issues: pd.DataFrame
    rule_counts: pd.DataFrame
    suppressed_groups: dict[str, int]
    row_counts: dict[str, int]


def audit(erp: ERP, amount_tolerance: float = .02) -> AuditResult:
    if not np.isfinite(amount_tolerance) or amount_tolerance < 0:
        raise ValueError("Amount tolerance must be finite and non-negative.")
    t = normalize(erp)
    lines, orders, items, shipments, invoices = t.lines, t.orders, t.items, t.shipments, t.invoices
    records: list[dict] = []

    def add(rule_id: str, entity_id: str, line_id: str, observed: str, expected: str,
            variance_units: float | None = None, amount_variance: float | None = None, currency: str | None = None) -> None:
        r = RULES[rule_id]
        records.append(dict(rule_id=rule_id, entity_id=str(entity_id), line_id=str(line_id), name=r.name,
                            domain=r.domain, severity=r.severity, grain=r.grain, observed=observed,
                            expected=expected, action=r.action, variance_units=variance_units,
                            amount_variance=amount_variance, currency=currency))

    # A join with duplicate business keys is not 'more data'; it is a silent multiplication bug.
    duplicates = lines.loc[lines.line_id.duplicated(keep=False)]
    ambiguous_lines = set(duplicates.line_id)
    for key, group in duplicates.groupby("line_id"):
        add("DQ01", key, key, f"{len(group)} rows: {', '.join(group.row_id)}", "Exactly one physical record per line key")
    line_ids = set(lines.line_id)
    unique_lines = lines.loc[~lines.line_id.isin(ambiguous_lines)].copy()
    for r in unique_lines.loc[~unique_lines.order_id.isin(orders.order_id)].itertuples():
        add("DQ02", r.line_id, r.line_id, f"Order {r.order_id} not found", "Matching sales-order header")
    for r in unique_lines.loc[~unique_lines.item_id.isin(items.item_id)].itertuples():
        add("DQ03", r.line_id, r.line_id, f"Item {r.item_id} not found", "Matching item-master record")
    for r in unique_lines.loc[unique_lines.ordered_qty.le(0)].itertuples():
        add("DQ04", r.line_id, r.line_id, f"Ordered quantity {r.ordered_qty:g}", "Ordered quantity > 0")
    for r in unique_lines.loc[unique_lines.unit_price.lt(0)].itertuples():
        add("DQ05", r.line_id, r.line_id, f"Unit price {r.unit_price:.2f}", "Unit price ≥ 0")

    line_context = unique_lines.merge(orders, how="left", on="order_id", validate="many_to_one")
    for r in shipments.loc[~shipments.line_id.isin(line_ids)].itertuples():
        add("DQ06", r.shipment_id, r.line_id, f"Shipment references {r.line_id}", "Existing sales line")
    sh = shipments.merge(line_context, on="line_id", how="inner", validate="many_to_one")
    for r in sh.loc[sh.order_date.notna() & sh.ship_date.lt(sh.order_date)].itertuples():
        add("DQ07", r.shipment_id, r.line_id, f"Shipped {r.ship_date:%Y-%m-%d}", f"On or after order date {r.order_date:%Y-%m-%d}")
    shipped = sh.groupby("line_id").shipped_qty.sum()
    quantities = unique_lines.set_index("line_id")["ordered_qty"]
    recon = quantities.to_frame().join(shipped.rename("shipped"), how="left").fillna({"shipped": 0})
    for r in recon.loc[recon.ordered_qty.gt(0) & recon.shipped.gt(recon.ordered_qty)].itertuples():
        add("DQ08", r.Index, r.Index, f"{r.shipped:g} units shipped across all records", f"At most {r.ordered_qty:g} ordered units", float(r.shipped - r.ordered_qty))

    duplicate_invoices = invoices.loc[invoices.invoice_id.duplicated(keep=False)]
    ambiguous_invoice_ids = set(duplicate_invoices.invoice_id)
    ambiguous_billing_lines = set(duplicate_invoices.line_id)
    for key, group in duplicate_invoices.groupby("invoice_id"):
        add("DQ13", key, ", ".join(sorted(set(group.line_id))), f"{len(group)} rows: {', '.join(group.row_id)}", "Exactly one physical record per invoice key")
    valid_invoice_keys = invoices.loc[~invoices.invoice_id.isin(ambiguous_invoice_ids)]
    for r in valid_invoice_keys.loc[~valid_invoice_keys.line_id.isin(line_ids)].itertuples():
        add("DQ09", r.invoice_id, r.line_id, f"Invoice references {r.line_id}", "Existing sales line")
    inv = valid_invoice_keys.merge(line_context, how="inner", on="line_id", validate="many_to_one", suffixes=("_invoice", "_order"))
    # Don't double count duplicated invoices or infer that an excluded duplicate isn't billed.
    clean_group = inv.loc[~inv.line_id.isin(ambiguous_billing_lines)]
    billed = clean_group.groupby("line_id").billed_qty.sum()
    billing = billed.to_frame().join(shipped.rename("shipped"), how="left").fillna({"shipped": 0})
    for r in billing.loc[billing.billed_qty.gt(billing.shipped)].itertuples():
        add("DQ10", r.Index, r.Index, f"{r.billed_qty:g} units invoiced", f"At most {r.shipped:g} shipped units", float(r.billed_qty - r.shipped))
    expected_amount = (inv.billed_qty * inv.unit_price).round(2)
    delta = (inv.net_amount - expected_amount).round(2)
    # Monetary variance is meaningful only if we can establish the same currency.
    same_currency = inv.currency_order.notna() & inv.currency_invoice.eq(inv.currency_order)
    amount_mask = inv.unit_price.ge(0) & same_currency & delta.abs().gt(amount_tolerance + 1e-9)
    for index, r in inv.loc[amount_mask].iterrows():
        amount = float(delta.loc[index]); currency = str(r.currency_invoice)
        add("DQ11", r.invoice_id, r.line_id, f"{r.net_amount:,.2f} {currency}", f"{expected_amount.loc[index]:,.2f} {currency} ({r.billed_qty:g} × {r.unit_price:,.2f})", amount_variance=amount, currency=currency)
    for r in inv.loc[inv.currency_order.notna() & inv.currency_invoice.ne(inv.currency_order)].itertuples():
        add("DQ12", r.invoice_id, r.line_id, f"Invoice currency {r.currency_invoice}", f"Order currency {r.currency_order}")
    first_ship = sh.groupby("line_id").ship_date.min().rename("first_ship_date")
    inv = inv.join(first_ship, on="line_id")
    for r in inv.loc[inv.first_ship_date.notna() & inv.invoice_date.lt(inv.first_ship_date)].itertuples():
        add("DQ14", r.invoice_id, r.line_id, f"Invoiced {r.invoice_date:%Y-%m-%d}", f"On or after first shipment {r.first_ship_date:%Y-%m-%d}")

    issues = pd.DataFrame(records, columns=ISSUE_COLUMNS)
    if not issues.empty:
        issues = issues.assign(_priority=issues.severity.map(SEVERITY)).sort_values(["_priority", "rule_id", "entity_id"]).drop(columns="_priority").reset_index(drop=True)
        if issues.duplicated(["rule_id", "entity_id"]).any():
            raise RuntimeError("Audit produced duplicate finding identifiers.")
    counts = issues.groupby("rule_id").size()
    rule_counts = pd.DataFrame([{"rule_id": key, "name": value.name, "domain": value.domain, "severity": value.severity,
                                 "findings": int(counts.get(key, 0)), "grain": value.grain, "action": value.action} for key, value in RULES.items()])
    return AuditResult(issues, rule_counts, {"ambiguous_sales_lines": len(ambiguous_lines),
                          "ambiguous_invoice_groups": len(ambiguous_billing_lines)}, t.row_counts)


def evaluate(issues: pd.DataFrame, truth: pd.DataFrame) -> dict:
    """Set-based evaluation on (rule ID, entity ID), not row counts or accuracy on negatives."""
    detected = set(map(tuple, issues[["rule_id", "entity_id"]].itertuples(index=False, name=None)))
    expected = set(map(tuple, truth[["rule_id", "entity_id"]].itertuples(index=False, name=None)))
    tp, fp, fn = len(detected & expected), len(detected - expected), len(expected - detected)
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r,
            "f1": 2 * p * r / (p + r) if p is not None and r is not None and p + r else (0.0 if p is not None and r is not None else None),
            "unexpected_findings": sorted(detected - expected), "missed_findings": sorted(expected - detected)}
