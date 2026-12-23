"""
storage.py - everything that reads or writes our own files.

The CSV files in the "data" folder are the master copy of all figures.
Excel and the dashboard are only ever built FROM them.
Figures are kept as text exactly as the source printed them (only commas and
brackets are tidied), so no digits are lost.
"""
import csv
import datetime as dt
import os
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
KEEP_BACKUPS = 10

# The columns of each CSV file.
COLUMNS = {
    # FII actual figures, one row per date + category + route
    # (category = one common name per series; original_label = what the source printed)
    "nsdl_actual": ["date", "category", "original_label", "route", "gross_purchase", "gross_sales",
                    "net_rs_crore", "net_usd_million", "rate", "source", "saved_at"],
    # NSDL's own "Total for <month>" rows, used only for checking
    "nsdl_month_totals": ["month", "up_to_date", "category", "route", "gross_purchase",
                          "gross_sales", "net_rs_crore", "net_usd_million"],
    # Footnotes printed under the NSDL table
    "nsdl_notes": ["month", "note"],
    # Which downloaded files were already read (sha256 = fingerprint of the file)
    "nsdl_files": ["sha256", "file_name", "file_time", "source", "month", "up_to_date", "imported_at"],
    "provisional": ["date", "investor", "buy", "sell", "net_rs_crore", "source", "saved_at"],
    "revisions": ["logged_at", "dataset", "date", "category", "route", "field",
                  "old_value", "new_value", "old_source", "new_source"],
    "update_log": ["time", "step", "status", "message"],
}


class Store:
    """Points at one set of folders. Tests use a temporary folder instead."""

    def __init__(self, root=PROJECT):
        self.root = Path(root)
        self.data = self.root / "data"
        self.backups = self.root / "backups"
        self.raw_cache = self.root / "raw_cache"
        self.nsdl_folder = self.root / "nsdl_files"
        self.manual_file = self.root / "manual_provisional.csv"
        for folder in (self.data, self.backups, self.raw_cache, self.nsdl_folder):
            folder.mkdir(parents=True, exist_ok=True)

    def read(self, name):
        """Return a CSV as a list of dictionaries (empty list if no file yet)."""
        path = self.data / f"{name}.csv"
        if not path.exists():
            return []
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def write(self, name, rows):
        """Write a CSV safely: write a temporary file first, then swap it in.
        If the PC loses power half way, the old file is still complete."""
        path = self.data / f"{name}.csv"
        temp = path.with_suffix(".tmp")
        with open(temp, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS[name])
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp, path)

    def log(self, step, status, message):
        """Add one line to the update log and show it on screen."""
        print(f"[{status}] {step}: {message}")
        rows = self.read("update_log")
        rows.append({"time": now(), "step": step, "status": status, "message": message})
        self.write("update_log", rows)

    def backup(self):
        """Zip the data folder, then delete all but the newest 10 zips."""
        files = sorted(self.data.glob("*.csv"))
        if not files:
            return None
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
        target = self.backups / f"data_{stamp}.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.write(f, f.name)
        for old in sorted(self.backups.glob("data_*.zip"))[:-KEEP_BACKUPS]:
            old.unlink()
        return target


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
