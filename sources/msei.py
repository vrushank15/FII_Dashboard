"""
msei.py - provisional FII and DII cash market figures.

MSEI's page shows the combined MSE + NSE + BSE figures for the latest day.
The first value we save for a date is never overwritten. If the page shows
something different later, the difference goes to Revisions.
"""
import csv
import datetime as dt
import re

import requests
from bs4 import BeautifulSoup

from checks import BadData, check_provisional, to_number_text
from storage import now

URL = "https://www.msei.in/downloads/equity-reports/fii-dii-activities"
START_DATE = "2026-12-17"           # nothing earlier is ever saved


def parse(content):
    """Read the page. Returns one FII row and one DII row, or raises BadData."""
    soup = BeautifulSoup(content, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    if "combined FII trading data across MSE, NSE and BSE" not in text or "In Crores" not in text:
        raise BadData("the page no longer says these are combined figures in crores")
    rows = {}
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
        if len(cells) != 5 or cells[0] not in ("FII/FPI", "DII"):
            continue
        headings = [h.get_text(" ", strip=True).lower() for h in tr.find_parent("table").find_all("th")]
        if len(headings) != 5 or any(w not in h for w, h in
                                     zip(["category", "date", "buy", "sell", "net"], headings)):
            raise BadData(f"the column headings have changed: {headings}")
        investor = "FII" if cells[0] == "FII/FPI" else "DII"
        if investor in rows:
            raise BadData(f"{investor} appears twice")
        try:
            date = dt.datetime.strptime(cells[1], "%d-%b-%Y").date().isoformat()
        except ValueError:
            raise BadData(f"unreadable date {cells[1]!r}")
        row = {"date": date, "investor": investor, "buy": to_number_text(cells[2]),
               "sell": to_number_text(cells[3]), "net_rs_crore": to_number_text(cells[4])}
        check_provisional(row)
        rows[investor] = row
    if set(rows) != {"FII", "DII"}:
        raise BadData("the FII or DII row was not found")
    if rows["FII"]["date"] != rows["DII"]["date"]:
        raise BadData("FII and DII show different dates")
    if rows["FII"]["date"] > dt.date.today().isoformat():
        raise BadData("the date shown is in the future")
    return [rows["FII"], rows["DII"]]


def save(store, rows, source):
    """Save first values only. Returns (added, revisions logged)."""
    saved = store.read("provisional")
    by_key = {(r["date"], r["investor"]): r for r in saved}
    revisions = store.read("revisions")
    added = logged = 0
    for r in rows:
        if r["date"] < START_DATE:
            continue
        key = (r["date"], r["investor"])
        if key not in by_key:
            by_key[key] = {**r, "source": source, "saved_at": now()}
            added += 1
            continue
        first = by_key[key]
        for field in ["buy", "sell", "net_rs_crore"]:
            # What did this source say last time? Only log a change once.
            earlier = [v for v in revisions if v["dataset"] == "Provisional" and v["date"] == key[0]
                       and v["category"] == key[1] and v["field"] == field and v["new_source"] == source]
            last = earlier[-1]["new_value"] if earlier else first[field]
            if float(last) != float(r[field]):
                revisions.append({"logged_at": now(), "dataset": "Provisional", "date": key[0],
                                  "category": key[1], "route": "", "field": field,
                                  "old_value": last, "new_value": r[field],
                                  "old_source": source if earlier else first["source"],
                                  "new_source": source})
                logged += 1
    if added:
        order = {"FII": 0, "DII": 1}
        store.write("provisional", sorted(by_key.values(), key=lambda r: (r["date"], order[r["investor"]])))
    if logged:
        store.write("revisions", revisions)
    return added, logged


def update(store):
    """Fetch the page once and save. Returns True if it went well."""
    folder = store.raw_cache / "msei"
    folder.mkdir(exist_ok=True)
    try:
        reply = requests.get(URL, timeout=60)
        reply.raise_for_status()
    except requests.Timeout:
        store.log("MSEI provisional", "ERROR",
                  "the site did not answer within 60 seconds. Try again later; "
                  "if a day is missed, type it into manual_provisional.csv")
        return False
    except requests.RequestException as error:
        store.log("MSEI provisional", "ERROR", f"could not open the page: {type(error).__name__}")
        return False
    try:
        rows = parse(reply.content)
    except BadData as error:
        (folder / "last_failed_page.html").write_bytes(reply.content)
        store.log("MSEI provisional", "ERROR", f"nothing saved: {error}")
        return False
    date = rows[0]["date"]
    if date < START_DATE:
        store.log("MSEI provisional", "OK",
                  f"page still shows {date}; we only save from {START_DATE}")
        return True
    added, logged = save(store, rows, "MSEI")
    if added or logged:     # keep the raw page only when it told us something new
        stamp = dt.datetime.now().strftime("%H%M%S")
        (folder / f"{date}_saved_{stamp}.html").write_bytes(reply.content)
    store.log("MSEI provisional", "OK", f"page shows {date}: {added} rows added, {logged} differences logged")
    return True


def read_manual(store):
    """Add missed days that you typed into manual_provisional.csv."""
    if not store.manual_file.exists():
        store.manual_file.write_text("date,investor,buy,sell,net\n", encoding="utf-8")
        return True
    rows, ok = [], True
    with open(store.manual_file, newline="", encoding="utf-8-sig") as f:
        for number, line in enumerate(csv.DictReader(f), start=2):
            if not any(isinstance(v, str) and v.strip() for v in line.values()):
                continue
            try:
                row = {"date": read_date(line.get("date") or ""),
                       "investor": (line.get("investor") or "").strip().upper(),
                       "buy": to_number_text(line.get("buy") or ""),
                       "sell": to_number_text(line.get("sell") or ""),
                       "net_rs_crore": to_number_text(line.get("net") or "")}
                if row["investor"] not in ("FII", "DII"):
                    raise BadData("investor must be FII or DII")
                if not START_DATE <= row["date"] <= dt.date.today().isoformat():
                    raise BadData(f"date must be from {START_DATE} up to today")
                check_provisional(row)
                rows.append(row)
            except BadData as error:
                ok = False
                store.log("Manual file", "ERROR", f"line {number} was NOT saved: {error}")
    added, logged = save(store, rows, "manual")
    if added or logged:
        store.log("Manual file", "OK", f"{added} rows added, {logged} differences logged")
    return ok


def read_date(text):
    """Accept the usual ways of writing a date. Day always comes before month."""
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return dt.datetime.strptime(text.strip(), pattern).date().isoformat()
        except ValueError:
            pass
    raise BadData(f"unreadable date {text!r}, use for example 17-12-2026")
