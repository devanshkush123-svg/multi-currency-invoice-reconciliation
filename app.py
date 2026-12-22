from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from reconcile import build_reconciliation, write_outputs


ROOT = Path(__file__).resolve().parent
DEMO_MODE = os.getenv("DEMO_MODE", "true").strip().lower() not in {"0", "false", "no"}
REQUIRED_FILES = [
    "purchase_orders.csv",
    "commercial_invoices.csv",
    "bank_settlements.csv",
]
OPTIONAL_FILES = ["packing_lists.csv", "shipment_costs.csv"]

st.set_page_config(page_title="Export Reconciliation", page_icon="📊", layout="wide")
st.title("Multi-Currency Export Reconciliation")
st.caption("Match documents, explain settlement variances, and export an audit-friendly ledger.")

with st.sidebar:
    st.header("Reconciliation settings")
    home_currency = st.text_input("Home currency", value="USD").strip().upper()
    tolerance = st.number_input(
        "Variance tolerance",
        min_value=0.0,
        value=0.01,
        step=0.01,
        format="%.2f",
    )


def run_report(input_dir: Path, currency: str, variance_tolerance: float):
    reports = build_reconciliation(input_dir, currency, variance_tolerance)
    with tempfile.TemporaryDirectory() as output_temp:
        output_dir = Path(output_temp)
        write_outputs(reports, output_dir, currency)
        workbook = (output_dir / "reconciliation.xlsx").read_bytes()
    return {
        "reports": reports,
        "workbook": workbook,
        "journal_csv": reports["Journal"].to_csv(index=False).encode("utf-8-sig"),
        "exceptions_csv": reports["Exceptions_Report"].to_csv(index=False).encode("utf-8-sig"),
    }


if DEMO_MODE:
    st.info(
        "Public demo mode uses bundled sample data only. To reconcile confidential files, "
        "run the app locally with `DEMO_MODE=false`; uploaded files are processed by that "
        "local app instance."
    )
    run_clicked = st.button("Run sample reconciliation", type="primary")
    if run_clicked:
        try:
            st.session_state["reconciliation_result"] = run_report(
                ROOT / "data", home_currency, tolerance
            )
        except (FileNotFoundError, ValueError, pd.errors.ParserError, UnicodeDecodeError) as error:
            st.error(f"Could not reconcile the sample files: {error}")
else:
    st.warning(
        "Local upload mode is enabled. Do not expose this mode publicly or upload confidential "
        "files to a hosted instance."
    )
    uploads = {
        name: st.file_uploader(
            name,
            type=["csv"],
            key=f"upload_{name}",
            help="Required input" if name in REQUIRED_FILES else "Optional input",
        )
        for name in REQUIRED_FILES + OPTIONAL_FILES
    }
    if st.button("Reconcile uploaded files", type="primary"):
        missing = [name for name in REQUIRED_FILES if uploads[name] is None]
        if missing:
            st.error(f"Upload all required CSV files: {', '.join(missing)}")
        else:
            try:
                with tempfile.TemporaryDirectory() as input_temp:
                    input_dir = Path(input_temp)
                    for name, uploaded_file in uploads.items():
                        if uploaded_file is not None:
                            (input_dir / name).write_bytes(uploaded_file.getvalue())
                    st.session_state["reconciliation_result"] = run_report(
                        input_dir, home_currency, tolerance
                    )
            except (FileNotFoundError, ValueError, pd.errors.ParserError, UnicodeDecodeError) as error:
                st.error(f"Could not reconcile the uploaded files: {error}")


result = st.session_state.get("reconciliation_result")
if result:
    reports = result["reports"]
    costs = reports["Cost_Sheet"]
    exceptions = reports["Exceptions_Report"]

    metric_columns = st.columns(3)
    metric_columns[0].metric("Invoices", len(costs))
    metric_columns[1].metric("Exceptions", len(exceptions))
    contribution = costs["Net_Contribution_Home"].sum()
    metric_columns[2].metric("Net contribution", f"{home_currency} {contribution:,.2f}")

    st.download_button(
        "Download Excel workbook",
        data=result["workbook"],
        file_name="reconciliation.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )
    download_columns = st.columns(2)
    download_columns[0].download_button(
        "Download journal CSV",
        data=result["journal_csv"],
        file_name="journal.csv",
        mime="text/csv",
    )
    download_columns[1].download_button(
        "Download exceptions CSV",
        data=result["exceptions_csv"],
        file_name="exceptions_report.csv",
        mime="text/csv",
    )

    tab_names = list(reports)
    tabs = st.tabs(tab_names)
    for tab, name in zip(tabs, tab_names):
        with tab:
            st.dataframe(reports[name], use_container_width=True, hide_index=True)
else:
    st.write(
        "Run the sample reconciliation above to explore the report tabs and download files."
        if DEMO_MODE
        else "Upload the three required CSVs and optionally add packing and shipment-cost CSVs."
    )
