# FII and DII flows tracker

A small Python project that tracks foreign (FII/FPI) and domestic (DII) institutional investment in India, with an offline dashboard.

**[Open the dashboard](Dashboard.html)**: download the file and double-click it. It works without internet.

## What it holds

| Data | Source | From |
|---|---|---|
| FII actual, every category and route (equity, debt, VRR, FAR, hybrid, mutual funds, AIFs) | NSDL monthly archive files, checked against CDSL | April 2021 |
| FII and DII provisional, cash market | MSEI (combined MSE, NSE and BSE figures) | 17 December 2026 |

All figures are in [`data/`](data/): `nsdl_actual.csv` is the master file of daily FII figures, and `provisional.csv` holds the provisional figures.

## The dashboard

- **FII Equity** and **FII Debt**: secondary, primary and total, daily, weekly, monthly or yearly (financial or calendar year), in Rs crore or US$ million
- **Provisional FII and DII**
- **FII Actual vs Provisional**: each provisional day matched with the next NSDL reporting date
- Missing data shows as a gap, never as zero. Every chart has a table and a CSV download

## Checks

Every file is checked before anything is saved: primary plus secondary must equal the sub-total, purchases minus sales must equal net, rupees must convert to US$ at the stated rate, and daily figures must add up to NSDL's own monthly totals.

Debt note: NSDL reported "Debt" up to 30 Aug 2024, then "Debt-General Limit" and "Debt-FAR" separately from 2 Sep 2024. The dashboard joins "Debt" and "Debt-General Limit" into one line and marks the change.

## Run it yourself

Needs Python 3.12 on Windows.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install requests beautifulsoup4 openpyxl
.\.venv\Scripts\python.exe update.py
```

- Put monthly files downloaded from the [NSDL archive](https://www.fpi.nsdl.co.in/web/Reports/Archive.aspx) into `nsdl_files/`, then run `update.py`.
- Add missed provisional days to `manual_provisional.csv`.
- Run the tests with `.\.venv\Scripts\python.exe -m unittest discover tests`.

Figures are as published by NSDL, CDSL and MSEI. This is not investment advice.
