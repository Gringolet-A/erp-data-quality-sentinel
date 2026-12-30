# Sentinel | ERP Data Quality

**An explainable order-to-cash reconciliation engine in Python, pandas and NumPy.**

> A successful database join and a correct business transaction are not the same thing.

If an ERP report shows €10,000 in billed sales and the warehouse says the order was never shipped, somebody has a question. Preferably before month-end. Sentinel compares five ERP-style tables, identifies rule-specific exceptions and produces a decision queue with the actual evidence, expected condition and recommended review action.

This is a fictional, reproducible manufacturing/distribution case. No proprietary schemas, live credentials or real customer data are used.

## The interactive dashboard

- [Standalone audit dashboard](docs/index.html) — download and open locally, or serve the `docs/` folder with GitHub Pages.
- [Rule-level findings](docs/rule_summary.csv) · [Audit summary](docs/audit_summary.json) · [Additional seed benchmark](docs/benchmark.csv)

The dashboard has search, severity/process filters, pagination, a finding-level evidence panel and CSV export for the current selection. It works offline with no server and no API keys. It is a read-only demonstration of generated audit results, not a live ERP connection; regenerate it after changing data.

## Results: default synthetic audit

| Source | Rows audited |
|---|---:|
| Items | 700 |
| Orders | 4,000 |
| Order lines | 9,857 |
| Shipments | 9,491 |
| Invoices | 6,931 |
| **Total** | **30,979** |

The generator inserted 15 labelled defects for each of 14 rules, using distinct eligible source lines to control downstream interactions.

| Measure | Result |
|---|---:|
| Rule × entity findings | 210 |
| Critical findings | 90 |
| True positives | 210 |
| False positives | 0 |
| False negatives | 0 |
| Precision / Recall / F1 | 100% / 100% / 100% |

The same default-size scenario was regenerated with seeds 43, 44 and 45: **840 true positives across four generated scenarios, 0 false positives, 0 false negatives**. This measures exact detection of injected defects; it does not demonstrate 100% production accuracy. The labels come from the injection step and evaluation does not feed them to the rule engine.

## How it works

```text
 Synthetic ERP (NumPy)          Optional five-table CSV input
        |                                  |
        +----------> Ingestion contract <--+
                           |
             pandas reconciliation layer
                           |
      Referential integrity / quantities / price / chronology
                           |
              Finding-level evidence + priority
                    |                  |
                CSV export     Static interactive dashboard
```

There is an important distinction between a defect and an incomplete transaction. A partially shipped order or a partially invoiced delivery is not automatically wrong. Reconcile quantities across all related shipments before calling something a discrepancy.

Likewise, duplicate business keys are detected before dependent joins. Sentinel excludes ambiguous sales lines and duplicate invoice groups from downstream comparisons rather than creating imaginary revenue through a many-to-many join. The report explicitly counts these exclusions.

## Control catalogue

| Rule | Control | Grain | Priority |
|---|---|---|---|
| DQ01 | Duplicate sales-line key | Line | Critical |
| DQ02 | Missing order header | Line | Critical |
| DQ03 | Missing item reference | Line | High |
| DQ04 | Non-positive ordered quantity | Line | High |
| DQ05 | Negative sales unit price | Line | High |
| DQ06 | Shipment references missing line | Shipment | Critical |
| DQ07 | Shipment predates order | Shipment | High |
| DQ08 | Total shipped quantity > ordered | Line | High |
| DQ09 | Invoice references missing line | Invoice | Critical |
| DQ10 | Total invoice quantity > shipped | Line | Critical |
| DQ11 | Net invoice amount differs from quantity × order price | Invoice | High |
| DQ12 | Invoice currency differs from order currency | Invoice | High |
| DQ13 | Duplicate invoice key | Invoice | Critical |
| DQ14 | Invoice predates first shipment | Invoice | Medium |

Example: DQ10 reports the aggregate billed units and aggregate shipped units at the affected sales-line grain, not one arbitrary join row. DQ11 reports its signed variance in transaction currency; the dashboard groups absolute differences by currency. Summing USD, CZK and EUR because they're all numbers is not financial analysis.

## Run locally

Python 3.11+ recommended; tested with **Python 3.14.5, pandas 3.1.2 and NumPy 2.6.0**. No database or external service required.

```powershell
python -m pip install -r requirements.txt
python -m sentinel --orders 4000 --seed 42 --defects-per-rule 15 --export-data
Start-Process .\outputs\index.html
```

Try a smaller scenario, or generate clean data:

```powershell
python -m sentinel --orders 250 --defects-per-rule 3 --seed 7
python -m sentinel --orders 250 --defects-per-rule 0
```

Audit five CSV tables conforming to the schema below. This mode does not produce ground-truth precision/recall unless a labelled synthetic scenario is run separately.

```powershell
python -m sentinel --input-dir outputs/source_data --output outputs/recheck
```

To reproduce the additional seed benchmark:

```powershell
python -m sentinel --orders 4000 --seed 42 --defects-per-rule 15 --benchmark-seeds 3
```

### Data contract

Required columns, matching the generated CSV names. Dates use `YYYY-MM-DD`; text keys are non-empty, numeric fields must be finite and physical row keys unique. Sales shipments and invoice quantities must be positive. Empty mandatory fields and schema/physical-key errors stop ingestion; detected business inconsistencies are exported as findings. The generator provides two different row keys for duplicate business-key testing.

| Table | Required fields |
|---|---|
| `items.csv` | `item_id`, `description` |
| `orders.csv` | `order_id`, `customer_id`, `order_date`, `currency` |
| `lines.csv` | `row_id`, `line_id`, `order_id`, `item_id`, `ordered_qty`, `unit_price` |
| `shipments.csv` | `shipment_id`, `line_id`, `ship_date`, `shipped_qty` |
| `invoices.csv` | `row_id`, `invoice_id`, `line_id`, `invoice_date`, `billed_qty`, `net_amount`, `currency` |

### Outputs

| File | Purpose |
|---|---|
| `outputs/index.html` | Standalone interactive dashboard |
| `outputs/findings.csv` | Unique rule × entity findings with observed/expected evidence and remediation |
| `outputs/rule_summary.csv` | Control catalogue with finding counts |
| `outputs/audit_summary.json` | Input counts, suppressed groups and labelled evaluation metrics |
| `outputs/benchmark.csv` | Optional extra-seed validation |
| `outputs/source_data/` | Optional generated source CSVs |
| `outputs/injected_truth.csv` | Optional injection labels, never an input to detection |

## Validation

```powershell
python -m unittest discover -s tests -v
node tests/test_dashboard.cjs
```

Nine Python tests cover clean baseline, multi-seed injection, duplicate-key exclusions, legitimate split shipments, currency mismatches, missing references, input contract, rounding and CSV roundtrip. The optional Node smoke test (no npm packages) executes the shipped dashboard JS against a minimal DOM harness and verifies filtering, search, pagination, selection and CSV export. It is not a browser visual test.

## Business assumptions

- Sales-only, post-shipment invoicing; returns, prepayments, credit notes and legitimate overdelivery tolerances are outside this model.
- DQ11 assumes the order price and invoice amount use the same currency, with no discount, tax or FX conversion; default tolerance is 0.02 in transaction currency.
- Some issue types are deliberately suppressed when keys or dependent values are ambiguous. This avoids false downstream evidence but means the report is not exhaustive until source problems are repaired.
- Severity reflects a suggested operational review priority, not a legal/accounting determination. Findings are not necessarily losses, and amounts across currencies or rules must not be added into one fictitious impact total.
- The injected labels represent controlled scenarios. Production use would require field mapping, real exception policies, independent labelled examples and business-owner sign-off.

## Repository structure

```text
erp-data-quality-sentinel/
├── sentinel/
│   ├── __main__.py        # CLI, outputs and benchmark
│   ├── data.py            # synthetic generator, faults, CSV contract
│   ├── audit.py           # rule catalogue, reconciliation, evaluation
│   ├── site.py            # embeds data into dashboard
│   └── dashboard.html     # standalone interface and controls
├── docs/                 # reproducible demonstration / GitHub Pages source
├── tests/                # Python regression tests and JS smoke test
├── requirements.txt
└── README.md
```

**Status:** functional reproducible portfolio case study. The obvious next step is scheduled validation against actual ERP exports and a remediation workflow, not another pointless metric with a traffic-light icon.
