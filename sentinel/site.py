"""Build a standalone, GitHub Pages-ready audit dashboard with embedded findings."""

from __future__ import annotations

import json
from pathlib import Path

from .audit import AuditResult


def build_dashboard(result: AuditResult, evaluation: dict | None, destination: Path, seed: int | None = None) -> None:
    # The data is inert JSON, not executable markup. Even unexpected ERP text stays text.
    payload = {"issues": json.loads(result.issues.to_json(orient="records")),
               "rules": json.loads(result.rule_counts.to_json(orient="records")),
               "rows": result.row_counts, "suppressed": result.suppressed_groups,
               "evaluation": evaluation, "seed": seed}
    serialized = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    template = (Path(__file__).with_name("dashboard.html")).read_text(encoding="utf-8")
    destination.parent.mkdir(exist_ok=True, parents=True)
    destination.write_text(template.replace("__SENTINEL_DATA__", serialized), encoding="utf-8")
