"""Build a reproducible synthetic ERP and inject known control failures."""

from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass

import numpy as np
import pandas as pd


TABLES = {
    "items": ["item_id", "description"],
    "orders": ["order_id", "customer_id", "order_date", "currency"],
    "lines": ["row_id", "line_id", "order_id", "item_id", "ordered_qty", "unit_price"],
    "shipments": ["shipment_id", "line_id", "ship_date", "shipped_qty"],
    "invoices": ["row_id", "invoice_id", "line_id", "invoice_date", "billed_qty", "net_amount", "currency"],
}
DATES = {"orders": ["order_date"], "shipments": ["ship_date"], "invoices": ["invoice_date"]}
NUMBERS = {"lines": ["ordered_qty", "unit_price"], "shipments": ["shipped_qty"], "invoices": ["billed_qty", "net_amount"]}
UNIQUE = {"items": "item_id", "orders": "order_id", "lines": "row_id", "shipments": "shipment_id", "invoices": "row_id"}


@dataclass(frozen=True)
class ERP:
    items: pd.DataFrame
    orders: pd.DataFrame
    lines: pd.DataFrame
    shipments: pd.DataFrame
    invoices: pd.DataFrame

    @property
    def row_counts(self) -> dict[str, int]:
        return {name: len(getattr(self, name)) for name in TABLES}

    def write(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name in TABLES:
            getattr(self, name).to_csv(directory / f"{name}.csv", index=False, date_format="%Y-%m-%d")


@dataclass(frozen=True)
class Scenario:
    clean: ERP
    corrupted: ERP
    truth: pd.DataFrame


def normalize(tables: ERP) -> ERP:
    """Assert the ingestion contract, without silently filling missing business values.

    Business-key duplicates in lines and invoices are intentionally allowed:
    those are audit findings, not ingestion errors. Physical row IDs must be unique.
    """
    normalized = {}
    for name, columns in TABLES.items():
        df = getattr(tables, name).copy()
        missing = set(columns) - set(df.columns)
        if missing:
            raise ValueError(f"{name}: missing columns {sorted(missing)}")
        df = df[columns]
        for col in columns:
            if col in DATES.get(name, []):
                df[col] = pd.to_datetime(df[col], format="%Y-%m-%d", errors="raise")
            elif col in NUMBERS.get(name, []):
                df[col] = pd.to_numeric(df[col], errors="raise")
                if not np.isfinite(df[col]).all():
                    raise ValueError(f"{name}.{col}: non-finite numeric value")
            else:
                df[col] = df[col].astype("string").str.strip()
                if df[col].eq("").any():
                    raise ValueError(f"{name}.{col}: blank value")
        if df.isna().any().any():
            raise ValueError(f"{name}: missing values violate the input contract")
        if not df[UNIQUE[name]].is_unique:
            raise ValueError(f"{name}: duplicate physical key {UNIQUE[name]}")
        normalized[name] = df
    if normalized["shipments"].shipped_qty.le(0).any() or normalized["invoices"].billed_qty.le(0).any():
        raise ValueError("Shipment and invoice quantities must be positive in this sales-only contract.")
    return ERP(**normalized)


def read_erp(directory: Path) -> ERP:
    return normalize(ERP(**{name: pd.read_csv(directory / f"{name}.csv") for name in TABLES}))


def generate(n_orders: int = 4_000, seed: int = 42, defects_per_rule: int = 15) -> Scenario:
    if n_orders < 20 or defects_per_rule < 0:
        raise ValueError("Use at least 20 orders and a non-negative number of injected defects.")
    rng = np.random.default_rng(seed)
    item_ids = np.array([f"ITM-{i:04d}" for i in range(1, 701)])
    descriptions = np.array(["Machined component", "Packaging assembly", "Industrial fastener", "Electrical unit", "Service part"])
    items = pd.DataFrame({"item_id": item_ids, "description": rng.choice(descriptions, len(item_ids))})
    order_ids = np.array([f"SO-{i:06d}" for i in range(1, n_orders + 1)])
    order_dates = pd.Timestamp("2026-01-01") + pd.to_timedelta(rng.integers(0, 330, n_orders), unit="D")
    orders = pd.DataFrame({"order_id": order_ids, "customer_id": [f"C-{i:04d}" for i in rng.integers(1, 551, n_orders)],
                           "order_date": order_dates, "currency": rng.choice(["EUR", "CZK", "USD"], n_orders, p=[.75, .20, .05])})
    n_lines = rng.integers(1, 5, n_orders)
    order_idx = np.repeat(np.arange(n_orders), n_lines)
    n = len(order_idx)
    line_ids = np.array([f"SOL-{i:07d}" for i in range(1, n + 1)])
    quantity = rng.integers(1, 151, n)
    price = np.round(np.clip(rng.lognormal(3.0, .9, n), .5, 800), 2)
    currencies = orders.currency.to_numpy()[order_idx]
    price *= np.where(currencies == "CZK", 25., 1.)  # nominal currency scale; no FX conversion in audit
    price = np.round(price, 2)
    lines = pd.DataFrame({"row_id": [f"LR-{i:07d}" for i in range(1, n + 1)], "line_id": line_ids,
                          "order_id": order_ids[order_idx], "item_id": rng.choice(item_ids, n),
                          "ordered_qty": quantity, "unit_price": price})
    fulfilled = rng.random(n) < .82
    shipped_qty = np.where(fulfilled, np.maximum(1, np.floor(quantity * rng.choice([.5, .8, 1.], n, p=[.15, .20, .65]))), 0).astype(int)
    ship_rows = []
    first_dates = {}
    last_dates = {}
    for i in np.flatnonzero(shipped_qty):
        # A partial receipt is not a data defect, and neither is a split shipment.
        start = order_dates[order_idx[i]] + pd.Timedelta(days=int(rng.integers(1, 18)))
        split = shipped_qty[i] >= 2 and rng.random() < .18
        parts = [int(shipped_qty[i] // 2), int(shipped_qty[i] - shipped_qty[i] // 2)] if split else [int(shipped_qty[i])]
        for j, units in enumerate(parts):
            date = start + pd.Timedelta(days=3 * j)
            ship_rows.append((f"SHP-{len(ship_rows)+1:07d}", line_ids[i], date, units))
        first_dates[line_ids[i]] = start
        last_dates[line_ids[i]] = date
    shipments = pd.DataFrame(ship_rows, columns=TABLES["shipments"])
    invoice_rows = []
    invoice_eligible = np.flatnonzero((shipped_qty > 0) & (rng.random(n) < .86))
    for i in invoice_eligible:
        billed = max(1, int(shipped_qty[i] * rng.choice([.75, 1.], p=[.10, .90])))
        seq = len(invoice_rows) + 1
        invoice_rows.append((f"IR-{seq:07d}", f"INV-{seq:07d}", line_ids[i], last_dates[line_ids[i]] + pd.Timedelta(days=int(rng.integers(0, 8))), billed, round(billed * price[i], 2), currencies[i]))
    invoices = pd.DataFrame(invoice_rows, columns=TABLES["invoices"])
    clean = normalize(ERP(items, orders, lines, shipments, invoices))
    lines, shipments, invoices = (df.copy() for df in (clean.lines, clean.shipments, clean.invoices))
    rule_count = 14
    needed = rule_count * defects_per_rule
    if needed > len(invoice_eligible):
        raise ValueError(f"Need {needed} distinct eligible lines for injection; only {len(invoice_eligible)} available. Increase order count or reduce defects.")
    selected = rng.choice(invoice_eligible, size=needed, replace=False).reshape(rule_count, defects_per_rule)
    ship_index = shipments.drop_duplicates("line_id").set_index("line_id").shipment_id
    ship_rows_by_id = shipments.reset_index().set_index("shipment_id")["index"]
    invoice_rows_by_line = invoices.reset_index().set_index("line_id")["index"]
    truth: list[tuple[str, str]] = []
    new_lines, new_shipments, new_invoices = [], [], []
    for rule_number, indices in enumerate(selected, 1):
        rule = f"DQ{rule_number:02d}"
        for counter, i in enumerate(indices, 1):
            line_id = str(line_ids[i])
            sidx = int(ship_rows_by_id.loc[ship_index.loc[line_id]])
            iidx = int(invoice_rows_by_line.loc[line_id])
            inv_id = str(invoices.at[iidx, "invoice_id"])
            entity = line_id
            if rule_number == 1:
                dup = lines.loc[i].copy(); dup["row_id"] = f"BAD-LR-{counter:04d}"; new_lines.append(dup)
            elif rule_number == 2:
                lines.at[i, "order_id"] = f"MISSING-SO-{counter:04d}"
            elif rule_number == 3:
                lines.at[i, "item_id"] = f"MISSING-ITM-{counter:04d}"
            elif rule_number == 4:
                lines.at[i, "ordered_qty"] = -1
            elif rule_number == 5:
                lines.at[i, "unit_price"] = -0.01
            elif rule_number == 6:
                dup = shipments.loc[sidx].copy(); entity = f"BAD-SHP-{counter:04d}"; dup["shipment_id"] = entity; dup["line_id"] = f"MISSING-SOL-{counter:04d}"; new_shipments.append(dup)
            elif rule_number == 7:
                shipments.at[sidx, "ship_date"] = order_dates[order_idx[i]] - pd.Timedelta(days=1)
                entity = str(shipments.at[sidx, "shipment_id"])
            elif rule_number == 8:
                shipments.at[sidx, "shipped_qty"] = int(quantity[i] + 4)
            elif rule_number == 9:
                dup = invoices.loc[iidx].copy(); entity = f"BAD-INV-{counter:04d}"; dup["invoice_id"] = entity; dup["row_id"] = f"BAD-IR-ORPHAN-{counter:04d}"; dup["line_id"] = f"MISSING-INV-SOL-{counter:04d}"; new_invoices.append(dup)
            elif rule_number == 10:
                billed = int(shipped_qty[i] + 3); invoices.at[iidx, "billed_qty"] = billed; invoices.at[iidx, "net_amount"] = round(billed * price[i], 2)
            elif rule_number == 11:
                invoices.at[iidx, "net_amount"] += float(rng.integers(5, 550)); entity = inv_id
            elif rule_number == 12:
                invoices.at[iidx, "currency"] = "USD" if currencies[i] != "USD" else "EUR"; entity = inv_id
            elif rule_number == 13:
                dup = invoices.loc[iidx].copy(); dup["row_id"] = f"BAD-IR-DUP-{counter:04d}"; new_invoices.append(dup); entity = inv_id
            elif rule_number == 14:
                # Post-shipment invoices cannot predate the first shipment in this model.
                invoices.at[iidx, "invoice_date"] = first_dates[line_id] - pd.Timedelta(days=1); entity = inv_id
            truth.append((rule, entity))
    for extra, frame_name in [(new_lines, "lines"), (new_shipments, "shipments"), (new_invoices, "invoices")]:
        if extra:
            if frame_name == "lines": lines = pd.concat([lines, pd.DataFrame(extra)], ignore_index=True)
            elif frame_name == "shipments": shipments = pd.concat([shipments, pd.DataFrame(extra)], ignore_index=True)
            else: invoices = pd.concat([invoices, pd.DataFrame(extra)], ignore_index=True)
    return Scenario(clean, normalize(ERP(clean.items, clean.orders, lines, shipments, invoices)),
                    pd.DataFrame(truth, columns=["rule_id", "entity_id"]))
