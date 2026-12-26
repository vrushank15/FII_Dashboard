"""
make_dashboard.py - builds two pages from the CSV files in "data":
    Dashboard.html      for the website, without the CSV download button
    My_Dashboard.html   for your own PC, with the button (never uploaded to GitHub)

update.py runs this at the end of every update. To rebuild only the page:
    .venv\\Scripts\\python.exe make_dashboard.py

Each page is ONE file: the figures, the chart library (ECharts) and the page
design are all pasted into it, so it opens with a double-click, offline.
"""
import calendar
import datetime as dt
import json
import os

from storage import PROJECT, Store, now

HISTORY_START = "2021-04-01"
PROVISIONAL_START = "2026-12-17"
ROUTES = ["Stock Exchange", "Primary market & others", "Sub-total"]   # secondary, primary, total


def weekdays_between(first, last):
    """All Monday-Friday dates strictly between two dates (text like 2026-12-17)."""
    day = dt.date.fromisoformat(first) + dt.timedelta(days=1)
    found = []
    while day.isoformat() < last:
        if day.weekday() < 5:
            found.append(day.isoformat())
        day += dt.timedelta(days=1)
    return found


def complete_months(files):
    """Months for which we hold a whole-month file, saved after the month ended.
    In these months a weekday without figures is a holiday, not a missed download."""
    done = set()
    for f in files:
        year, month = map(int, f["month"].split("-"))
        end = dt.date(year, month, calendar.monthrange(year, month)[1])
        shown_until = dt.date.fromisoformat(f["up_to_date"])
        if f["file_time"][:10] > end.isoformat() and (end - shown_until).days <= 5:
            done.add(f["month"])
    return done


def actual_days(rows):
    """One record per date: net figures for Equity and Debt, each route, Rs crore and US$."""
    days = {}
    for r in rows:
        if r["category"] not in ("Equity", "Debt-General Limit") or r["route"] not in ROUTES:
            continue
        day = days.setdefault(r["date"], {"d": r["date"], "src": r["source"]})
        kind = "eq" if r["category"] == "Equity" else "debt"
        route = ["sec", "pri", "tot"][ROUTES.index(r["route"])]
        day[f"{kind}_{route}"] = [float(r["net_rs_crore"]), float(r["net_usd_million"])]
    return [days[d] for d in sorted(days)]


def label_change(rows):
    """When did "Debt" become "Debt-General Limit"? Only say what the files show."""
    debt = [r for r in rows if r["category"] == "Debt-General Limit"]
    new = [r["date"] for r in debt if r["original_label"] == "Debt-General Limit"]
    if not new or len(new) == len(debt):
        return None
    first_new = min(new)
    # CDSL kept the old label for longer, so only NSDL rows can prove the exact date.
    old = [r["date"] for r in debt if r["original_label"] != "Debt-General Limit"
           and r["source"] == "NSDL" and r["date"] < first_new]
    return {"date": first_new, "last_old": max(old) if old else None}


def compare(days, provisional, complete):
    """Match each provisional FII date with the NEXT reporting date after it."""
    dates = [d["d"] for d in days]
    by_date = {d["d"]: d for d in days}
    groups = {}
    for p in sorted(provisional, key=lambda r: r["date"]):
        if p["investor"] != "FII":
            continue
        later = [d for d in dates if d > p["date"]]
        if later:
            groups.setdefault(later[0], []).append(p)
    pairs = []
    for reported, items in groups.items():
        prov_dates = [p["date"] for p in items]
        # A weekday in between that we cannot explain means the match may be wrong.
        unexplained = [d for d in weekdays_between(prov_dates[-1], reported) if d[:7] not in complete]
        pairs.append({"d": prov_dates[-1], "prov_dates": prov_dates, "nsdl_date": reported,
                      "prov": round(sum(float(p["net_rs_crore"]) for p in items), 2),
                      "act": by_date[reported]["eq_sec"][0], "check": unexplained})
    return pairs


def problems(log, run_started):
    """Warnings and errors of the last run (or the latest line of each step)."""
    log = [r for r in log if r["step"] != "Dashboard"]
    if run_started:
        last = [r for r in log if r["time"] >= run_started]
    else:
        last = list({r["step"]: r for r in log}.values())
    return [r for r in last if r["status"] != "OK"]


def build(store, run_started=None):
    rows = store.read("nsdl_actual")
    provisional = store.read("provisional")
    log = [r for r in store.read("update_log") if r["step"] != "Dashboard"]
    complete = complete_months(store.read("nsdl_files"))
    days = actual_days(rows)
    by_date = {}
    for p in provisional:
        day = by_date.setdefault(p["date"], {"d": p["date"], "src": p["source"]})
        day[p["investor"].lower()] = [float(p["net_rs_crore"])]
    data = {
        "start": HISTORY_START, "prov_start": PROVISIONAL_START,
        "built": now(), "last_update": log[-1]["time"] if log else None,
        "problems": problems(log, run_started),
        "actual": days, "provisional": [by_date[d] for d in sorted(by_date)],
        "pairs": compare(days, provisional, complete),
        "complete_months": sorted(complete), "label_change": label_change(rows),
    }
    page = (PROJECT / "dashboard_template.html").read_text(encoding="utf-8")
    library = (PROJECT / "lib" / "echarts.min.js").read_text(encoding="utf-8")
    # "<" is written as \u003c so no text in the data can end the script early.
    page = page.replace("/*DATA*/", json.dumps(data).replace("<", "\\u003c"))
    page = page.replace("/*ECHARTS*/", library)
    for name, download in [("Dashboard.html", "false"), ("My_Dashboard.html", "true")]:
        target = store.root / name
        temp = target.with_suffix(".tmp")
        temp.write_text(page.replace("/*DOWNLOAD*/", download), encoding="utf-8")
        os.replace(temp, target)
    store.log("Dashboard", "OK", f"Dashboard.html and My_Dashboard.html rebuilt with {len(days)} reporting dates")
    return True


if __name__ == "__main__":
    build(Store())
