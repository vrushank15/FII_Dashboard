"""
cdsl.py - the newest day of FII actual figures, from CDSL's daily page.

CDSL is the other official depository and prints the same table as NSDL, but
its daily page only shows the latest reporting date. Rows are labelled "CDSL".
They never replace NSDL rows; where both exist, they are compared instead.

NOTE: CDSL's robots.txt allows ordinary scripts but not AI assistants, so this
step is for you (or Task Scheduler) to run, not for Claude.
"""
import datetime as dt

import requests

from checks import BadData
from sources.nsdl_file import compare_with_nsdl, merge, read_table

URL = "https://www.cdslindia.com/eservices/publications/FIIDaily"


def save_page(store, content):
    """Check one page and save its rows. Returns True if it went well."""
    folder = store.raw_cache / "cdsl"
    folder.mkdir(exist_ok=True)
    try:
        _, days, _, _ = read_table(content)
    except BadData as error:
        (folder / "last_failed_page.html").write_bytes(content)
        store.log("CDSL actual", "ERROR", f"nothing saved: {error}")
        return False
    rows = [r for day in days.values() for r in day]
    differences = compare_with_nsdl(store, rows)
    added, changed = merge(store, rows, "CDSL", {"CDSL"})
    if added or changed:        # keep the raw page only when it told us something new
        stamp = dt.datetime.now().strftime("%H%M%S")
        (folder / f"{max(days)}_saved_{stamp}.html").write_bytes(content)
    if differences:
        store.log("CDSL actual", "WARNING", f"{max(days)}: {len(differences)} figures differ from NSDL "
                                            f"(NSDL kept), for example {differences[0]}")
        return False
    store.log("CDSL actual", "OK", f"page shows {max(days)}: {added} rows added, {changed} rows changed")
    return True


def update(store):
    """Fetch the page once and save it."""
    try:
        reply = requests.get(URL, timeout=60)
        reply.raise_for_status()
    except requests.RequestException as error:
        store.log("CDSL actual", "ERROR", f"could not open the page: {type(error).__name__}")
        return False
    return save_page(store, reply.content)
