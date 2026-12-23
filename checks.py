"""
checks.py - the number checks. If any check fails, a BadData error is raised
and the caller saves nothing from that file or page.

Decimal is used instead of normal Python numbers because it adds up money
exactly (with normal numbers 0.1 + 0.2 is not quite 0.3).
"""
from decimal import Decimal, InvalidOperation


class BadData(Exception):
    """The page layout changed or a number failed a check."""


# The source rounds every figure to 2 decimals, so sums can differ slightly.
ROUNDING = Decimal("0.02")          # for one sum of two figures, or one conversion
ROUNDING_TOTAL = Decimal("0.05")    # for sums of many rounded figures

MONEY = ["gross_purchase", "gross_sales", "net_rs_crore", "net_usd_million"]


def to_number_text(text):
    """'(1,234.50)' -> '-1234.50'. Brackets mean negative. Rejects non-numbers."""
    t = text.replace(",", "").replace("\xa0", "").strip()
    if t.startswith("(") and t.endswith(")"):
        t = "-" + t[1:-1].strip()
    try:
        value = Decimal(t)
    except InvalidOperation:
        raise BadData(f"expected a number but found {text!r}")
    if not value.is_finite():
        raise BadData(f"expected a number but found {text!r}")
    return t


def _close(a, b, allowed, what):
    if abs(a - b) > allowed:
        raise BadData(f"{what}: {a} does not match {b}")


def check_day(date, rows):
    """Check all rows of one date. rows = list of dictionaries."""
    by_key = {}
    for r in rows:
        key = (r["category"], r["route"])
        if key in by_key:
            raise BadData(f"{date}: {key} appears twice")
        by_key[key] = {m: Decimal(r[m]) for m in MONEY}
        by_key[key]["rate"] = Decimal(r["rate"])

    for needed in [("Equity", "Stock Exchange"), ("Equity", "Primary market & others"),
                   ("Equity", "Sub-total"), ("Total", "Total")]:
        if needed not in by_key:
            raise BadData(f"{date}: row {needed} is missing")

    for (category, route), v in by_key.items():
        name = f"{date} {category} / {route}"
        _close(v["gross_purchase"] - v["gross_sales"], v["net_rs_crore"], ROUNDING,
               f"{name} purchase - sales vs net")
        if v["rate"] <= 0:
            raise BadData(f"{name}: conversion rate is {v['rate']}")
        # A total's US$ is a sum of rounded figures, so allow a little more there.
        allowed = ROUNDING_TOTAL if route in ("Sub-total", "Total") else ROUNDING
        _close(v["net_rs_crore"] * 10 / v["rate"], v["net_usd_million"], allowed,
               f"{name} rupees converted vs US$")

    # Routes must add up to the Sub-total, and Sub-totals to the overall Total.
    categories = {c for c, _ in by_key if c != "Total"}
    for c in categories:
        if (c, "Sub-total") not in by_key:
            raise BadData(f"{date}: {c} has no Sub-total")
        parts = [v for (cat, route), v in by_key.items() if cat == c and route != "Sub-total"]
        for m in MONEY:
            _close(sum(p[m] for p in parts), by_key[(c, "Sub-total")][m], ROUNDING_TOTAL,
                   f"{date} {c} routes vs Sub-total ({m})")
    for m in MONEY:
        _close(sum(by_key[(c, "Sub-total")][m] for c in categories), by_key[("Total", "Total")][m],
               ROUNDING_TOTAL, f"{date} Sub-totals vs Total ({m})")


def compare_month(rows, totals):
    """Add up the daily rows and compare with the source's own month total.
    Returns a list of differences (empty = everything matches)."""
    sums = {}
    for r in rows:
        s = sums.setdefault((r["category"], r["route"]), {m: Decimal(0) for m in MONEY})
        for m in MONEY:
            s[m] += Decimal(r[m])
    problems = []
    published = {(t["category"], t["route"]): t for t in totals}
    for key in sorted(set(sums) | set(published)):
        if key not in sums or key not in published:
            problems.append(f"{key} is only in the {'month total' if key not in sums else 'daily rows'}")
            continue
        for m in MONEY:
            if abs(sums[key][m] - Decimal(published[key][m])) > ROUNDING_TOTAL:
                problems.append(f"{key} {m}: days add to {sums[key][m]}, published {published[key][m]}")
    return problems


def check_provisional(row):
    _close(Decimal(row["buy"]) - Decimal(row["sell"]), Decimal(row["net_rs_crore"]), ROUNDING,
           f"{row['date']} {row['investor']} buy - sell vs net")
    if Decimal(row["buy"]) < 0 or Decimal(row["sell"]) < 0:
        raise BadData(f"{row['date']} {row['investor']}: buy or sell is negative")
