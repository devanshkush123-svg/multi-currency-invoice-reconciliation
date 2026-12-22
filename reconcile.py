from __future__ import annotations

import argparse
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd


PO_COLUMNS = {"PO #", "SKU", "Agreed_Qty", "Agreed_Price"}
INVOICE_COLUMNS = {
    "Invoice #",
    "PO #",
    "SKU",
    "Billed_Qty",
    "Billed_Price",
    "Currency",
    "Invoice_Date",
    "Spot_FX_Rate",
}
SETTLEMENT_COLUMNS = {
    "Payment_Ref",
    "Invoice #",
    "Amount_Received_Home",
    "FX_Rate_Applied",
    "Bank_Charges",
}
PACKING_COLUMNS = {"PO #", "SKU", "Packed_Qty"}
SHIPMENT_COST_COLUMNS = {"Invoice #", "Freight_Home", "Insurance_Home"}


def _read_csv(path: Path, required: set[str], *, optional: bool = False) -> pd.DataFrame:
    if not path.exists():
        if optional:
            return pd.DataFrame(columns=sorted(required))
        raise FileNotFoundError(f"Required input file not found: {path}")
    frame = pd.read_csv(path)
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"{path.name} is missing required columns: {', '.join(sorted(missing))}")
    return frame


def _require_unique(frame: pd.DataFrame, keys: list[str], label: str) -> None:
    duplicates = frame.duplicated(keys, keep=False)
    if duplicates.any():
        values = frame.loc[duplicates, keys].drop_duplicates().to_dict("records")
        raise ValueError(f"{label} contains duplicate keys {keys}: {values}")


def _empty_frame(columns: Iterable[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=list(columns))


def build_reconciliation(
    input_dir: Path, home_currency: str = "USD", tolerance: float = 0.01
) -> dict[str, pd.DataFrame]:
    purchase_orders = _read_csv(input_dir / "purchase_orders.csv", PO_COLUMNS)
    invoices = _read_csv(input_dir / "commercial_invoices.csv", INVOICE_COLUMNS)
    settlements = _read_csv(input_dir / "bank_settlements.csv", SETTLEMENT_COLUMNS)
    packing_path = input_dir / "packing_lists.csv"
    has_packing_file = packing_path.exists()
    packing = _read_csv(packing_path, PACKING_COLUMNS, optional=True)
    shipment_costs = _read_csv(
        input_dir / "shipment_costs.csv", SHIPMENT_COST_COLUMNS, optional=True
    )

    _require_unique(purchase_orders, ["PO #", "SKU"], "purchase_orders.csv")
    for frame, columns, label in [
        (purchase_orders, ["Agreed_Qty", "Agreed_Price"], "purchase_orders.csv"),
        (invoices, ["Billed_Qty", "Billed_Price", "Spot_FX_Rate"], "commercial_invoices.csv"),
        (
            settlements,
            ["Amount_Received_Home", "FX_Rate_Applied", "Bank_Charges"],
            "bank_settlements.csv",
        ),
    ]:
        for column in columns:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
            if not np.isfinite(frame[column]).all():
                raise ValueError(f"{label} contains a non-finite value in {column}")

    if not packing.empty:
        packing["Packed_Qty"] = pd.to_numeric(packing["Packed_Qty"], errors="raise")
        _require_unique(packing, ["PO #", "SKU"], "packing_lists.csv")
    if not shipment_costs.empty:
        for column in ["Freight_Home", "Insurance_Home"]:
            shipment_costs[column] = pd.to_numeric(shipment_costs[column], errors="raise")
        _require_unique(shipment_costs, ["Invoice #"], "shipment_costs.csv")

    invoice_keys = ["Invoice #", "PO #", "SKU"]
    # Keep duplicate invoice rows as separate billed lines if their invoice-level
    # attributes agree; aggregate quantity and amounts at the invoice line level.
    # Calculate billed amount from source lines rather than multiplying a grouped
    # quantity by a price when duplicate rows have different unit prices.
    invoices = invoices.copy()
    invoices["Billed_Amount"] = invoices["Billed_Qty"] * invoices["Billed_Price"]
    invoice_lines = (
        invoices.groupby(invoice_keys + ["Currency", "Invoice_Date", "Spot_FX_Rate", "Billed_Price"], as_index=False)
        .agg(Billed_Qty=("Billed_Qty", "sum"), Billed_Amount=("Billed_Amount", "sum"))
    )
    invoice_lines["Invoice_Amount"] = invoice_lines["Billed_Amount"]
    invoice_lines["Expected_Home_At_Spot"] = (
        invoice_lines["Invoice_Amount"] * invoice_lines["Spot_FX_Rate"]
    )

    matching = invoice_lines.merge(
        purchase_orders, on=["PO #", "SKU"], how="left", indicator="PO_Match"
    )
    if not packing.empty:
        matching = matching.merge(packing, on=["PO #", "SKU"], how="left")
    else:
        matching["Packed_Qty"] = np.nan

    matching["Qty_Variance"] = matching["Billed_Qty"] - matching["Agreed_Qty"]
    matching["Price_Variance"] = matching["Billed_Price"] - matching["Agreed_Price"]
    matching["Packing_Variance"] = matching["Packed_Qty"] - matching["Agreed_Qty"]
    matching["Billed_Qty_Mismatch"] = matching["Qty_Variance"].abs() > tolerance
    matching["Billed_Price_Mismatch"] = matching["Price_Variance"].abs() > tolerance
    matching["Packing_Qty_Mismatch"] = matching["Packing_Variance"].abs() > tolerance
    matching["PO_Missing"] = matching["PO_Match"].eq("left_only")
    matching["COGS_Qty"] = matching["Packed_Qty"].where(
        matching["Packed_Qty"].notna(), matching["Billed_Qty"]
    )
    matching["COGS_Home"] = (
        matching["COGS_Qty"] * matching["Agreed_Price"] * matching["Spot_FX_Rate"]
    )

    invoice_totals = (
        matching.groupby("Invoice #", as_index=False)
        .agg(
            PO_Number=("PO #", "first"),
            Currency=("Currency", "first"),
            Invoice_Date=("Invoice_Date", "first"),
            Invoice_Amount=("Invoice_Amount", "sum"),
            Spot_FX_Rate=("Spot_FX_Rate", "first"),
            Gross_Revenue_Home=("Expected_Home_At_Spot", "sum"),
            COGS_Home=("COGS_Home", "sum"),
        )
    )
    inconsistent_invoice_attrs = (
        invoices.groupby("Invoice #")
        .agg(currency_count=("Currency", "nunique"), spot_count=("Spot_FX_Rate", "nunique"))
    )
    inconsistent_invoice_attrs = inconsistent_invoice_attrs[
        (inconsistent_invoice_attrs["currency_count"] > 1)
        | (inconsistent_invoice_attrs["spot_count"] > 1)
    ]
    if not inconsistent_invoice_attrs.empty:
        raise ValueError(
            "Each invoice must use one currency and one spot FX rate: "
            + ", ".join(map(str, inconsistent_invoice_attrs.index.tolist()))
        )

    if not settlements.empty:
        settlement_totals = (
            settlements.groupby("Invoice #", as_index=False)
            .agg(
                Amount_Received_Home=("Amount_Received_Home", "sum"),
                Bank_Charges=("Bank_Charges", "sum"),
                Payment_Refs=("Payment_Ref", lambda values: ", ".join(map(str, values))),
                FX_Rate_Applied=("FX_Rate_Applied", "mean"),
            )
        )
    else:
        settlement_totals = _empty_frame(
            ["Invoice #", "Amount_Received_Home", "Bank_Charges", "Payment_Refs", "FX_Rate_Applied"]
        )
    fx = invoice_totals.merge(settlement_totals, on="Invoice #", how="left")
    for column in ["Amount_Received_Home", "Bank_Charges"]:
        fx[column] = fx[column].fillna(0.0)
    fx["Payment_Refs"] = fx["Payment_Refs"].fillna("")
    fx["Settlement_Missing"] = fx["Payment_Refs"].eq("")
    fx["Gross_Settlement_Home"] = fx["Amount_Received_Home"] + fx["Bank_Charges"]
    fx["FX_Gain_Loss"] = (
        fx["Gross_Settlement_Home"] - fx["Gross_Revenue_Home"]
    ).where(~fx["Settlement_Missing"], np.nan)
    fx["Applied_Rate_Variance"] = fx["FX_Rate_Applied"] - fx["Spot_FX_Rate"]

    if not shipment_costs.empty:
        fx = fx.merge(shipment_costs, on="Invoice #", how="left")
    else:
        fx["Freight_Home"] = 0.0
        fx["Insurance_Home"] = 0.0
    for column in ["Freight_Home", "Insurance_Home"]:
        fx[column] = fx[column].fillna(0.0)
    fx["Net_Contribution_Home"] = (
        fx["Gross_Revenue_Home"]
        + fx["FX_Gain_Loss"].fillna(0.0)
        - fx["COGS_Home"]
        - fx["Freight_Home"]
        - fx["Insurance_Home"]
        - fx["Bank_Charges"]
    )
    fx["Home_Currency"] = home_currency

    exceptions: list[dict[str, object]] = []

    def add_exception(
        exception_type: str,
        invoice_number: object,
        po_number: object = "",
        sku: object = "",
        expected: object = "",
        actual: object = "",
        variance: object = "",
    ) -> None:
        exceptions.append(
            {
                "Exception_Type": exception_type,
                "Invoice #": invoice_number,
                "PO #": po_number,
                "SKU": sku,
                "Expected": expected,
                "Actual": actual,
                "Variance": variance,
            }
        )

    for _, row in matching.iterrows():
        if row["PO_Missing"]:
            add_exception("PO/SKU not found", row["Invoice #"], row["PO #"], row["SKU"])
            continue
        if row["Billed_Qty_Mismatch"]:
            add_exception("Billed quantity mismatch", row["Invoice #"], row["PO #"], row["SKU"], row["Agreed_Qty"], row["Billed_Qty"], row["Qty_Variance"])
        if row["Billed_Price_Mismatch"]:
            add_exception("Billed price mismatch", row["Invoice #"], row["PO #"], row["SKU"], row["Agreed_Price"], row["Billed_Price"], row["Price_Variance"])
        if pd.notna(row["Packed_Qty"]) and row["Packing_Qty_Mismatch"]:
            add_exception("Packing quantity mismatch", row["Invoice #"], row["PO #"], row["SKU"], row["Agreed_Qty"], row["Packed_Qty"], row["Packing_Variance"])
        elif has_packing_file and pd.isna(row["Packed_Qty"]):
            add_exception("Packing line missing", row["Invoice #"], row["PO #"], row["SKU"], row["Agreed_Qty"], "Not listed")
    for _, row in fx.iterrows():
        if row["Settlement_Missing"]:
            add_exception("No bank settlement", row["Invoice #"], row["PO_Number"])
        if pd.notna(row["FX_Gain_Loss"]) and abs(row["FX_Gain_Loss"]) > tolerance:
            add_exception(
                "FX gain/loss variance",
                row["Invoice #"],
                row["PO_Number"],
                expected=round(row["Gross_Revenue_Home"], 2),
                actual=round(row["Gross_Settlement_Home"], 2),
                variance=round(row["FX_Gain_Loss"], 2),
            )
    invoice_numbers = set(invoice_totals["Invoice #"])
    for _, settlement in settlements[~settlements["Invoice #"].isin(invoice_numbers)].iterrows():
        add_exception(
            "Settlement invoice not found",
            settlement["Invoice #"],
            expected="Known invoice",
            actual=settlement["Payment_Ref"],
        )

    exception_report = pd.DataFrame(
        exceptions,
        columns=["Exception_Type", "Invoice #", "PO #", "SKU", "Expected", "Actual", "Variance"],
    )
    journal = build_journal(fx)
    return {
        "Three_Way_Match": matching.drop(columns=["PO_Match"]),
        "FX_Reconciliation": fx,
        "Cost_Sheet": fx[
            [
                "Invoice #",
                "PO_Number",
                "Currency",
                "Invoice_Amount",
                "Gross_Revenue_Home",
                "COGS_Home",
                "Freight_Home",
                "Insurance_Home",
                "Bank_Charges",
                "FX_Gain_Loss",
                "Net_Contribution_Home",
                "Home_Currency",
            ]
        ],
        "Journal": journal,
        "Exceptions_Report": exception_report,
    }


def build_journal(fx: pd.DataFrame) -> pd.DataFrame:
    entries: list[dict[str, object]] = []

    def post(date: object, reference: object, account: str, debit: float, credit: float, memo: str) -> None:
        debit = round(debit, 2)
        credit = round(credit, 2)
        if debit == 0.0 and credit == 0.0:
            return
        entries.append(
            {
                "Date": date,
                "Reference": reference,
                "Account": account,
                "Debit": round(max(debit, 0.0), 2),
                "Credit": round(max(credit, 0.0), 2),
                "Memo": memo,
            }
        )

    for _, row in fx.iterrows():
        invoice = row["Invoice #"]
        amount = float(row["Gross_Revenue_Home"])
        date = row["Invoice_Date"]
        post(date, invoice, "Accounts Receivable", amount, 0.0, "Invoice recognized at spot rate")
        post(date, invoice, "Export Sales", 0.0, amount, "Invoice recognized at spot rate")

        received = float(row["Amount_Received_Home"])
        charges = float(row["Bank_Charges"])
        has_settlement = (
            not bool(row["Settlement_Missing"])
            if "Settlement_Missing" in row
            else received != 0.0 or charges != 0.0
        )
        if not has_settlement:
            continue
        expected = amount
        fx_difference = round(received + charges - expected, 2)
        post(date, invoice, "Bank", received, 0.0, "Settlement credited")
        post(date, invoice, "Bank Charges", charges, 0.0, "Bank fees on settlement")
        post(date, invoice, "Accounts Receivable", 0.0, expected, "Receivable cleared")
        if fx_difference > 0.0:
            post(date, invoice, "FX Gain/Loss", 0.0, fx_difference, "Realized FX gain")
        elif fx_difference < 0.0:
            post(date, invoice, "FX Gain/Loss", -fx_difference, 0.0, "Realized FX loss")

    return pd.DataFrame(entries, columns=["Date", "Reference", "Account", "Debit", "Credit", "Memo"])


def write_outputs(
    reports: dict[str, pd.DataFrame], output_dir: Path, home_currency: str
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    reports["Journal"].to_csv(output_dir / "journal.csv", index=False)
    reports["Exceptions_Report"].to_csv(output_dir / "exceptions_report.csv", index=False)
    workbook_path = output_dir / "reconciliation.xlsx"
    with pd.ExcelWriter(workbook_path, engine="xlsxwriter") as writer:
        for sheet_name, frame in reports.items():
            frame.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            worksheet = writer.sheets[sheet_name[:31]]
            worksheet.freeze_panes(1, 0)
            if len(frame.columns):
                worksheet.autofilter(0, 0, max(len(frame), 1), len(frame.columns) - 1)
                for column_index, column in enumerate(frame.columns):
                    width = min(max(len(str(column)) + 2, 12), 30)
                    worksheet.set_column(column_index, column_index, width)
        currency_format = writer.book.add_format({"num_format": f'"{home_currency}" #,##0.00;[Red]-"{home_currency}" #,##0.00'})
        for sheet_name, frame in reports.items():
            worksheet = writer.sheets[sheet_name[:31]]
            for column_index, column in enumerate(frame.columns):
                if column.endswith("_Home") or column in {
                    "Debit",
                    "Credit",
                    "Bank_Charges",
                    "FX_Gain_Loss",
                    "Gross_Revenue_Home",
                    "Net_Contribution_Home",
                }:
                    worksheet.set_column(column_index, column_index, 18, currency_format)


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile export invoices, settlements, and costs.")
    parser.add_argument("--input-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--home-currency", default="USD")
    parser.add_argument("--tolerance", type=float, default=0.01)
    args = parser.parse_args()

    reports = build_reconciliation(args.input_dir, args.home_currency, args.tolerance)
    write_outputs(reports, args.output_dir, args.home_currency)
    print(
        f"Reconciliation complete: {args.output_dir / 'reconciliation.xlsx'} "
        f"({len(reports['Exceptions_Report'])} exceptions)"
    )


if __name__ == "__main__":
    main()
