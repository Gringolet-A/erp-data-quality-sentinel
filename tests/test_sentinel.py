from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from sentinel.audit import RULES, audit, evaluate
from sentinel.data import ERP, generate, normalize, read_erp
from sentinel.site import build_dashboard


class SentinelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate(250, 42, 4)

    def test_clean_baseline_has_no_findings(self):
        self.assertTrue(audit(self.scenario.clean).issues.empty)

    def test_injected_findings_match_rule_and_entity_across_seeds(self):
        for seed in (2, 17, 91):
            with self.subTest(seed=seed):
                s = generate(250, seed, 3)
                result = audit(s.corrupted)
                scores = evaluate(result.issues, s.truth)
                self.assertEqual(len(result.rule_counts), len(RULES))
                self.assertEqual(scores["tp"], 14 * 3)
                self.assertEqual((scores["fp"], scores["fn"]), (0, 0))

    def test_duplicate_keys_do_not_multiply_downstream_findings(self):
        result = audit(self.scenario.corrupted)
        self.assertEqual(result.suppressed_groups["ambiguous_sales_lines"], 4)
        self.assertEqual(result.suppressed_groups["ambiguous_invoice_groups"], 4)
        self.assertEqual(result.issues.groupby("rule_id").size().to_dict(), {rule: 4 for rule in RULES})

    def test_split_shipments_and_zero_quantity_tolerance(self):
        t = self.scenario.clean
        shipped = t.shipments.groupby("line_id").shipped_qty.sum()
        self.assertTrue(t.shipments.line_id.duplicated().any())
        self.assertTrue((shipped <= t.lines.set_index("line_id").ordered_qty.reindex(shipped.index)).all())
        self.assertTrue(audit(t).issues.empty)

    def test_currency_mismatch_suppresses_amount_comparison(self):
        t = self.scenario.clean
        inv = t.invoices.copy()
        invoice_id = inv.at[0, "invoice_id"]
        inv.at[0, "currency"] = "USD" if inv.at[0, "currency"] != "USD" else "EUR"
        inv.at[0, "net_amount"] += 500
        result = audit(ERP(t.items,t.orders,t.lines,t.shipments,inv)).issues
        self.assertEqual(result.loc[result.entity_id.eq(invoice_id), "rule_id"].tolist(), ["DQ12"])

    def test_unmatched_and_blank_keys_are_distinct(self):
        t = self.scenario.clean
        lines = t.lines.copy()
        lines.at[0, "item_id"] = "UNKNOWN"
        self.assertIn("DQ03", audit(ERP(t.items,t.orders,lines,t.shipments,t.invoices)).issues.rule_id.tolist())
        lines.at[0, "item_id"] = " "
        with self.assertRaisesRegex(ValueError, "blank value"):
            normalize(ERP(t.items,t.orders,lines,t.shipments,t.invoices))

    def test_missing_schema_and_duplicate_physical_keys_fail_fast(self):
        t = self.scenario.clean
        with self.assertRaisesRegex(ValueError, "missing columns"):
            audit(ERP(t.items,t.orders,t.lines.drop(columns=["unit_price"]),t.shipments,t.invoices))
        lines = pd.concat([t.lines,t.lines.iloc[[0]]], ignore_index=True)
        with self.assertRaisesRegex(ValueError,"duplicate physical key"):
            audit(ERP(t.items,t.orders,lines,t.shipments,t.invoices))

    def test_rounding_tolerance(self):
        t = self.scenario.clean
        invoices = t.invoices.copy()
        invoices.at[0, "net_amount"] += .02
        self.assertTrue(audit(ERP(t.items,t.orders,t.lines,t.shipments,invoices)).issues.empty)
        invoices.at[0, "net_amount"] += .01
        self.assertEqual(audit(ERP(t.items,t.orders,t.lines,t.shipments,invoices)).issues.rule_id.tolist(), ["DQ11"])

    def test_csv_roundtrip_and_dashboard_payload(self):
        t = self.scenario.corrupted
        with TemporaryDirectory() as temp:
            path = Path(temp)
            t.write(path)
            loaded = read_erp(path)
            result = audit(loaded)
            score = evaluate(result.issues, self.scenario.truth)
            self.assertEqual(score["fp"],0)
            self.assertEqual(score["fn"],0)
            build_dashboard(result,score,path/"index.html",42)
            html = (path/"index.html").read_text(encoding="utf-8")
            self.assertIn('"rule_id": "DQ01"',html)
            self.assertNotIn("__SENTINEL_DATA__",html)


if __name__ == "__main__":
    unittest.main()
