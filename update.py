"""
update.py - the file you run.

    .venv\\Scripts\\python.exe update.py             normal update
    .venv\\Scripts\\python.exe update.py --offline   only read local files
    .venv\\Scripts\\python.exe update.py --no-cdsl   skip CDSL only

Each step is separate: if one fails, the others still run.
"""
import sys

import make_dashboard
from sources import cdsl, msei, nsdl_file
from storage import Store, now


def run_step(store, name, step):
    """Run one step. An unexpected error is logged instead of stopping everything."""
    try:
        return step(store)
    except Exception as error:
        store.log(name, "ERROR", f"{type(error).__name__}: {error}")
        return False


def main():
    offline = "--offline" in sys.argv
    store = Store()
    started = now()
    store.backup()
    results = []
    if not offline:
        results.append(run_step(store, "MSEI provisional", msei.update))
    results.append(run_step(store, "Manual file", msei.read_manual))
    results.append(run_step(store, "NSDL file", nsdl_file.import_folder))
    if not offline and "--no-cdsl" not in sys.argv:
        results.append(run_step(store, "CDSL actual", cdsl.update))
    # Last step: rebuild Dashboard.html, and show this run's errors on it.
    results.append(run_step(store, "Dashboard", lambda s: make_dashboard.build(s, started)))
    print("Finished, everything OK." if all(results) else "Finished, but something needs attention (see above).")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
