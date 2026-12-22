# Multi-Currency Invoice Reconciliation & Export Cost-Sheet

Python CLI for checking purchase orders, commercial invoices, packing lists, and bank settlements. It produces an Excel workbook, a double-entry journal CSV, and a standalone exceptions CSV.

## Setup and run

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python reconcile.py --input-dir data --output-dir output --home-currency USD
```

The workbook contains `Three_Way_Match`, `FX_Reconciliation`, `Cost_Sheet`, `Journal`, and `Exceptions_Report` tabs. `journal.csv` and `exceptions_report.csv` are also written separately.

## Web UI

**Public sample-data demo:** [multi-currency-invoice-reconciliation.streamlit.app](https://multi-currency-invoice-reconciliation.streamlit.app/)

Run the sample-data demo locally:

```powershell
streamlit run app.py
```

The app defaults to sample-only mode, which is appropriate for a public demo. To use the local upload UI for private files, run it on your own machine:

```powershell
$env:DEMO_MODE = "false"
streamlit run app.py
```

Upload mode processes files in the local app process and uses a temporary directory for intermediate outputs. Do not enable upload mode on a public hosted deployment or upload confidential invoices to a third-party host.

To deploy the sample-only app on Streamlit Community Cloud, connect the public GitHub repository, choose `app.py` as the entry point, and deploy. Community Cloud installs the Python dependencies from the root `requirements.txt`. Keep the hosted app in its default sample-only mode.

## Input columns and conventions

- `purchase_orders.csv`: one agreed PO line per `PO #` + `SKU`; `Agreed_Price` is the supplier cost per unit.
- `commercial_invoices.csv`: invoice lines with `Invoice #`, `PO #`, `SKU`, billed quantity and unit price, transaction currency, invoice date, and `Spot_FX_Rate` (home-currency units per one unit of invoice currency).
- `packing_lists.csv` (optional): shipped quantity per PO line. If omitted, the tool still checks PO/invoice quantities and uses billed quantity as the COGS quantity.
- `bank_settlements.csv`: one row per payment; `Amount_Received_Home` is the net amount credited to the bank, and `Bank_Charges` is the separately identified fee. For FX reconciliation, the gross settlement is credited amount plus charges.
- `shipment_costs.csv` (optional): freight and insurance per invoice, both in home currency. Missing costs default to zero.

`FX_Gain_Loss` is gross settlement less invoice revenue translated at the invoice-date spot rate. `FX_Rate_Applied` is retained as a settlement cross-check; the journal FX posting uses actual credited cash plus separately stated charges so the settlement entry balances. Variances within the CLI tolerance (default 0.01) are not flagged as exceptions.

The journal recognizes revenue and receivables at spot, then records cash, bank charges, receivable clearing, and realized FX gain/loss at settlement. All generated files are placed in the output directory.

## License

Released under the Apache License 2.0. See [LICENSE](LICENSE).
