"""Run the synthetic audit or reconcile five CSV exports using the same rules."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .audit import audit, evaluate
from .data import generate, read_erp
from .site import build_dashboard


def safe_csv(frame: pd.DataFrame, path: Path) -> None:
    """Prevent spreadsheet formula interpretation of imported text identifiers."""
    result = frame.copy()
    for col in result.columns:
        if pd.api.types.is_string_dtype(result[col]) or pd.api.types.is_object_dtype(result[col]):
            result[col] = result[col].map(lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v)
    result.to_csv(path, index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sentinel · ERP order-to-cash data quality audit")
    parser.add_argument("--orders", type=int, default=4000, help="Synthetic sales-order count")
    parser.add_argument("--seed", type=int, default=42, help="Synthetic scenario seed")
    parser.add_argument("--defects-per-rule", type=int, default=15, help="Injected isolated cases per control; 0 makes clean data")
    parser.add_argument("--input-dir", type=Path, help="Use five CSV files instead of synthetic generation")
    parser.add_argument("--output", type=Path, default=Path("outputs"), help="Local audit output directory")
    parser.add_argument("--export-data", action="store_true", help="Write generated source tables and labels")
    parser.add_argument("--amount-tolerance", type=float, default=.02, help="Amount tolerance in native currency")
    parser.add_argument("--benchmark-seeds", type=int, default=0, help="Additional default-size synthetic validation runs")
    args = parser.parse_args()
    if args.benchmark_seeds < 0:
        parser.error("--benchmark-seeds cannot be negative")
    if args.input_dir and (args.export_data or args.benchmark_seeds):
        parser.error("--export-data and --benchmark-seeds apply to generated scenarios only")
    args.output.mkdir(parents=True, exist_ok=True)
    if args.input_dir:
        erp = read_erp(args.input_dir)
        evaluation = None
        seed = None
    else:
        case = generate(args.orders, args.seed, args.defects_per_rule)
        erp = case.corrupted
        seed = args.seed
        if args.export_data:
            erp.write(args.output / "source_data")
            case.truth.to_csv(args.output / "injected_truth.csv", index=False)
    result = audit(erp, args.amount_tolerance)
    if not args.input_dir:
        evaluation = evaluate(result.issues, case.truth)
        if args.benchmark_seeds:
            rows = []
            for other_seed in range(args.seed + 1, args.seed + 1 + args.benchmark_seeds):
                scenario = generate(args.orders, other_seed, args.defects_per_rule)
                ev = evaluate(audit(scenario.corrupted, args.amount_tolerance).issues, scenario.truth)
                rows.append({"seed": other_seed, **{k: ev[k] for k in ("tp", "fp", "fn", "precision", "recall", "f1")},
                             "clean_findings": len(audit(scenario.clean, args.amount_tolerance).issues)})
            pd.DataFrame(rows).to_csv(args.output / "benchmark.csv", index=False)
    safe_csv(result.issues, args.output / "findings.csv")
    result.rule_counts.to_csv(args.output / "rule_summary.csv", index=False)
    metadata = {"source_rows": result.row_counts, "findings": len(result.issues), "suppression": result.suppressed_groups,
                "ground_truth_evaluation": evaluation, "amount_tolerance": args.amount_tolerance, "seed": seed}
    (args.output / "audit_summary.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    build_dashboard(result, evaluation, args.output / "index.html", seed)
    print(f"Audited {sum(result.row_counts.values()):,} source records across {len(result.row_counts)} tables.")
    print(f"Found {len(result.issues):,} exceptions using {len(result.rule_counts)} controls.")
    if evaluation:
        print(f"Synthetic evaluation: TP={evaluation['tp']} FP={evaluation['fp']} FN={evaluation['fn']}")
    print(f"Dashboard: {(args.output / 'index.html').resolve()}")


if __name__ == "__main__":
    main()
