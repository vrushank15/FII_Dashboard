"""
nsdl_file.py - reads the monthly files you place in the nsdl_files folder:
  - exports from the NSDL archive page (the ".xls" is really a web page table), or
  - CDSL archive pages saved from the browser as .html.

One file holds one month: every reporting date, then "Total for <month>",
then "Total for <year>", then footnotes.

A file is deleted once its figures are saved. Files with errors are kept.
"""
import datetime as dt
import hashlib
import re

from bs4 import BeautifulSoup

from checks import BadData, MONEY, check_day, compare_month, to_number_text
from storage import now

# Words that must appear in the first 8 column headings, in this order.
HEADINGS = ["date", "debt", "route", "purchases", "sales", "net investment", "us($)", "conversion"]

# CDSL and older reports use other names for the same series.
# "Debt" is the line that NSDL later called "Debt-General Limit". The original
# name is always kept in the original_label column.
SAME_SERIES = {"Debt": "Debt-General Limit", "Debt FAR": "Debt-FAR",
               "MF": "Mutual Funds", "AIF": "AIFs"}


def clean(cell):
    return re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()


def table_to_grid(table):
    """Turn the table into plain rows of text. A cell that spans several rows
    (like the date) is repeated on each of those rows."""
    grid, waiting = [], {}          # waiting: column -> [rows still to fill, text]
    for tr in table.find_all("tr"):
        row, col = {}, 0

        def fill_spanned(col):
            while waiting.get(col, [0])[0] > 0:
                row[col] = waiting[col][1]
                waiting[col][0] -= 1
                col += 1
            return col

        for cell in tr.find_all(["td", "th"]):
            col = fill_spanned(col)
            text = clean(cell)
            rows_down = int(cell.get("rowspan") or 1)
            for _ in range(int(cell.get("colspan") or 1)):
                row[col] = text
                if rows_down > 1:
                    waiting[col] = [rows_down - 1, text]
                col += 1
        fill_spanned(col)
        grid.append([row.get(i, "") for i in range(8)])
    return grid


def read_table(content):
    """Read the FII table. CDSL uses the same layout, so cdsl.py calls this too.
    Returns (table, days, month_totals, notes), or raises BadData."""
    soup = BeautifulSoup(content, "html.parser")
    table = next((t for t in soup.find_all("table")
                  if "Investment Route" in t.get_text(" ") and not t.find("table")), None)
    if table is None:
        raise BadData("no daily FPI table was found on this page")
    grid = table_to_grid(table)

    heading = next((r for r in grid if "Investment Route" in r[2]), None)
    if heading is None or any(w not in h.lower() for w, h in zip(HEADINGS, heading)):
        raise BadData(f"the column headings have changed: {heading}")

    days, month_totals, notes = {}, [], []
    for r in grid[grid.index(heading) + 1:]:
        label = r[0]
        if label.startswith("Cumulative total"):    # CDSL's "since 1992" rows, not needed
            continue
        # NSDL writes 02-Dec-2024, the CDSL archive writes 02-12-2024 (day first)
        is_day = re.fullmatch(r"\d{1,2}-([A-Za-z]{3}|\d{2})-\d{4}", label)
        if not is_day and not label.startswith("Total for"):
            if label and label == r[7]:             # one wide cell = a footnote
                note = re.sub(r"\s*Notes?$", "", " " + label).strip()
                if note:                            # skip the bare "Note" link
                    notes.append(note)
            elif any(r):
                raise BadData(f"unexpected row: {r}")
            continue
        category, route = r[1], r[2]
        if "Total" in (category, route):            # the overall Total sits inside the last category
            category = route = "Total"
        row = {"category": SAME_SERIES.get(category, category),
               "original_label": category, "route": route}
        row.update({m: to_number_text(v) for m, v in zip(MONEY, r[3:7])})
        if is_day:
            pattern = "%d-%b-%Y" if is_day.group(1).isalpha() else "%d-%m-%Y"
            row["date"] = dt.datetime.strptime(label, pattern).date().isoformat()
            row["rate"] = to_number_text(re.sub(r"^\s*Rs\.?\s*", "", r[7]))
            days.setdefault(row["date"], []).append(row)
        elif not re.fullmatch(r"Total for \d{4}", label):
            row["label"] = label
            month_totals.append(row)

    if not days:
        raise BadData("no daily rows found")
    for date, rows in days.items():
        if date > dt.date.today().isoformat():
            raise BadData(f"{date} is in the future")
        check_day(date, rows)
    # Sometimes a date is printed with 0.00 for every single figure. That is a
    # placeholder, not a real zero, so it is left out and mentioned in the notes.
    for date in [d for d, rows in days.items()
                 if all(float(r[m]) == 0 for r in rows for m in MONEY)]:
        del days[date]
        notes.append(f"{date}: every figure was printed as zero, treated as no data")
    if not days:
        raise BadData("every figure on this page is zero")
    return table, days, month_totals, notes


def parse(content):
    """Read one monthly file. Returns a dictionary, or raises BadData."""
    table, days, month_totals, notes = read_table(content)
    months = {d[:7] for d in days}
    if len(months) != 1:
        raise BadData(f"expected one month but found {sorted(months)}")
    month = months.pop()
    month_name = dt.date.fromisoformat(month + "-01").strftime("%B")
    if not month_totals or any(month_name not in t["label"] for t in month_totals):
        raise BadData(f"the 'Total for {month_name}' rows were not found")

    all_rows = [r for rows in days.values() for r in rows]
    problems = compare_month(all_rows, month_totals)
    if problems:
        raise BadData("daily rows do not add up to the published month total: " + "; ".join(problems[:5]))

    title = re.search(r"up to\s+(\d{1,2}-[A-Za-z]{3}-\d{4})", table.get_text(" "))
    up_to = (dt.datetime.strptime(title.group(1), "%d-%b-%Y").date().isoformat()
             if title else max(days))
    source = "CDSL" if b"cdslindia.com" in content else "NSDL"
    return {"month": month, "source": source, "up_to_date": up_to, "rows": all_rows,
            "totals": month_totals, "notes": notes}


# How far apart NSDL and CDSL may be just because they round differently.
ROUNDING_GAP = {"gross_purchase": 0.011, "gross_sales": 0.011, "net_rs_crore": 0.011,
                "net_usd_million": 0.031, "rate": 0.0011}


def compare_with_nsdl(store, rows):
    """List CDSL figures that differ from NSDL rows we already hold."""
    nsdl = {(r["date"], r["category"], r["route"]): r
            for r in store.read("nsdl_actual") if r["source"] == "NSDL"}
    differences = []
    for r in rows:
        old = nsdl.get((r["date"], r["category"], r["route"]))
        for field in MONEY if old else []:
            if abs(float(old[field]) - float(r[field])) > ROUNDING_GAP[field]:
                differences.append(f"{r['date']} {r['category']} / {r['route']} {field}: "
                                   f"NSDL {old[field]}, CDSL {r[field]}")
    return differences


def merge(store, new_rows, source, replace_sources):
    """Add new rows and correct changed ones. Every changed figure is written
    to Revisions. Returns (added, changed)."""
    saved = {(r["date"], r["category"], r["route"]): r for r in store.read("nsdl_actual")}
    revisions, added, changed, stamp = [], 0, 0, now()
    for r in new_rows:
        key = (r["date"], r["category"], r["route"])
        fresh = {**{k: r[k] for k in ["date", "category", "original_label", "route",
                                           *MONEY, "rate"]},
                 "source": source, "saved_at": stamp}
        old = saved.get(key)
        if old is None:
            saved[key] = fresh
            added += 1
            continue
        if old["source"] not in replace_sources:
            continue
        differences = [f for f in [*MONEY, "rate"] if float(old[f]) != float(fresh[f])]
        if not differences and old["source"] == source:
            continue
        for f in differences:
            # CDSL and NSDL round differently; that alone is not a revision.
            if old["source"] != source and abs(float(old[f]) - float(fresh[f])) <= ROUNDING_GAP[f]:
                continue
            revisions.append({"logged_at": stamp, "dataset": "NSDL_Actual", "date": key[0],
                              "category": key[1], "route": key[2], "field": f,
                              "old_value": old[f], "new_value": fresh[f],
                              "old_source": old["source"], "new_source": source})
        saved[key] = fresh
        changed += 1
    if added or changed:
        if revisions:
            store.write("revisions", store.read("revisions") + revisions)
        # Sort by date only, so each day keeps the source's own row order.
        store.write("nsdl_actual", sorted(saved.values(), key=lambda r: r["date"]))
    return added, changed


def save_totals_and_notes(store, report):
    """Keep the published month totals and footnotes, replacing older ones."""
    month = report["month"]
    totals = [t for t in store.read("nsdl_month_totals") if t["month"] != month]
    totals += [{"month": month, "up_to_date": report["up_to_date"], "category": t["category"],
                "route": t["route"], **{m: t[m] for m in MONEY}} for t in report["totals"]]
    store.write("nsdl_month_totals", sorted(totals, key=lambda t: t["month"]))
    notes = [n for n in store.read("nsdl_notes") if n["month"] != month]
    notes += [{"month": month, "note": n} for n in report["notes"]]
    store.write("nsdl_notes", sorted(notes, key=lambda n: n["month"]))


def delete_file(store, path):
    try:
        path.unlink()
    except OSError:     # Windows refuses while the file is open, e.g. in Excel
        store.log("NSDL file", "WARNING", f"{path.name} is saved but could not be deleted; "
                                          "close it and the next run will delete it")


def import_folder(store):
    """Read every new file in nsdl_files, oldest first. Returns True if all were fine."""
    done = store.read("nsdl_files")
    seen = {d["sha256"] for d in done}
    files = [p for p in store.nsdl_folder.iterdir()
             if p.suffix.lower() in (".xls", ".html", ".htm")]
    files.sort(key=lambda p: p.stat().st_mtime)
    all_ok, new_files = True, 0
    for path in files:
        content = path.read_bytes()
        fingerprint = hashlib.sha256(content).hexdigest()
        if fingerprint in seen:
            delete_file(store, path)
            continue
        new_files += 1
        try:
            report = parse(content)
            file_time = dt.datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            source = report["source"]
            same_month = [d for d in done if d["month"] == report["month"]]
            newer = [d for d in same_month if d["source"] == source and d["file_time"] > file_time]
            if newer:       # an old download must not undo a newer one
                store.log("NSDL file", "SKIPPED",
                          f"{path.name}: a newer file for {report['month']} is already loaded")
                continue
            saved_dates = {r["date"] for r in store.read("nsdl_actual")
                           if r["date"][:7] == report["month"] and r["source"] == source}
            lost = sorted(saved_dates - {r["date"] for r in report["rows"]})
            if any(d <= report["up_to_date"] for d in lost):
                raise BadData(f"dates we already hold are missing from this file: {lost}")
            differences = compare_with_nsdl(store, report["rows"]) if source == "CDSL" else []
            # NSDL may correct both sources, CDSL may only correct itself.
            added, changed = merge(store, report["rows"], source,
                                   {"NSDL", "CDSL"} if source == "NSDL" else {"CDSL"})
        except BadData as error:
            all_ok = False
            store.log("NSDL file", "ERROR", f"{path.name} was NOT saved: {error}")
            continue

        month = report["month"]
        if source == "NSDL" or not any(d["source"] == "NSDL" for d in same_month):
            save_totals_and_notes(store, report)
        done.append({"sha256": fingerprint, "file_name": path.name, "file_time": file_time,
                     "source": source, "month": month, "up_to_date": report["up_to_date"], "imported_at": now()})
        seen.add(fingerprint)
        store.write("nsdl_files", done)
        dates = len({r["date"] for r in report["rows"]})
        if differences:
            all_ok = False
            store.log("NSDL file", "WARNING", f"{path.name}: {len(differences)} CDSL figures differ from "
                                              f"NSDL (NSDL kept), for example {differences[0]}")
        store.log("NSDL file", "OK", f"{path.name}: {month} from {source}, {dates} dates, "
                                     f"{added} rows added, {changed} rows changed, all checks passed")
        delete_file(store, path)
    if not new_files:
        store.log("NSDL file", "OK", "no new files")
    return all_ok
