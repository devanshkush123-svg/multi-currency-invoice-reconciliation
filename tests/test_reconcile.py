import tempfile
import unittest
from pathlib import Path

import pandas as pd

from reconcile import build_journal, build_reconciliation


class ReconciliationTests(unittest.TestCase):
    def test_sample_data_flags_invoice_variances_and_balances_journal(self):
        root = Path(__file__).resolve().parents[1]
        reports = build_reconciliation(root / "data")

        exceptions = reports["Exceptions_Report"]
        self.assertIn("Billed quantity mismatch", exceptions["Exception_Type"].tolist())
        self.assertIn("Billed price mismatch", exceptions["Exception_Type"].tolist())
        self.assertTrue(
            (reports["Journal"].groupby("Reference")[["Debit", "Credit"]].sum().round(2).eval("Debit == Credit")).all()
        )

    def test_missing_optional_files_still_builds_two_way_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            input_dir = Path(temporary)
            source = Path(__file__).resolve().parents[1] / "data"
            for name in ["purchase_orders.csv", "commercial_invoices.csv", "bank_settlements.csv"]:
                (input_dir / name).write_bytes((source / name).read_bytes())

            reports = build_reconciliation(input_dir)

            self.assertEqual(reports["Cost_Sheet"]["Freight_Home"].sum(), 0)
            self.assertTrue(pd.isna(reports["Three_Way_Match"]["Packed_Qty"]).all())

    def test_missing_packing_line_is_reported_when_manifest_is_supplied(self):
        source = Path(__file__).resolve().parents[1] / "data"
        with tempfile.TemporaryDirectory() as temporary:
            input_dir = Path(temporary)
            for name in [
                "purchase_orders.csv",
                "commercial_invoices.csv",
                "bank_settlements.csv",
                "shipment_costs.csv",
            ]:
                (input_dir / name).write_bytes((source / name).read_bytes())
            packing = pd.read_csv(source / "packing_lists.csv").iloc[:-1]
            packing.to_csv(input_dir / "packing_lists.csv", index=False)

            reports = build_reconciliation(input_dir)

            self.assertIn(
                "Packing line missing",
                reports["Exceptions_Report"]["Exception_Type"].tolist(),
            )

    def test_unsettled_invoice_keeps_receivable_open(self):
        fx = pd.DataFrame(
            [
                {
                    "Invoice #": "INV-1",
                    "Invoice_Date": "2026-12-01",
                    "Gross_Revenue_Home": 100.0,
                    "Amount_Received_Home": 0.0,
                    "Bank_Charges": 0.0,
                }
            ]
        )
        journal = build_journal(fx)
        ar = journal[journal["Account"] == "Accounts Receivable"]
        self.assertEqual(ar["Debit"].sum(), 100.0)
        self.assertEqual(ar["Credit"].sum(), 0.0)


if __name__ == "__main__":
    unittest.main()
