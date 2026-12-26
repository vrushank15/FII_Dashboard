"""
Tests for reading and saving. Run with:
    .venv\\Scripts\\python.exe -m unittest discover tests
They work in a temporary folder and never touch your real data.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

import make_dashboard
from checks import BadData, to_number_text
from sources import cdsl, msei, nsdl_file
from storage import Store

NOVEMBER = (PROJECT / "tests" / "samples" / "nsdl_november_2026.xls").read_bytes()

MSEI_PAGE = """<p>The following is combined FII trading data across MSE, NSE and BSE (In Crores)</p>
<table><tr><th>Category</th><th>Date</th><th>Buy Value</th><th>Sell Value</th><th>Net Value</th></tr>
<tr><td>FII/FPI</td><td>17-Dec-2026</td><td>1,100.50</td><td>1,200.75</td><td>{net}</td></tr></table>
<table><tr><th>Category</th><th>Date</th><th>Buy Value</th><th>Sell Value</th><th>Net Value</th></tr>
<tr><td>DII</td><td>17-Dec-2026</td><td>500.00</td><td>400.00</td><td>100.00</td></tr></table>"""


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        quiet = mock.patch("builtins.print")
        quiet.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(quiet.stop)

    def put(self, name, content, age):
        """Place a file in nsdl_files; a bigger age number means newer."""
        path = self.store.nsdl_folder / name
        path.write_bytes(content)
        os.utime(path, (1_700_000_000 + age, 1_700_000_000 + age))

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.store.data.glob("*.csv") if p.name != "update_log.csv"}


class Nsdl(Base):
    def test_numbers(self):
        self.assertEqual(to_number_text("(1,234.50)"), "-1234.50")
        self.assertRaises(BadData, to_number_text, "N.A.")
        self.assertRaises(BadData, to_number_text, "NaN")

    def test_import_and_total_row(self):
        self.put("a.xls", NOVEMBER, 1)
        self.assertTrue(nsdl_file.import_folder(self.store))
        self.assertFalse((self.store.nsdl_folder / "a.xls").exists())
        rows = self.store.read("nsdl_actual")
        self.assertEqual(len(rows), 19 * 25)
        total = [r for r in rows if r["date"] == "2026-11-02" and r["category"] == "Total"]
        self.assertEqual([r["net_rs_crore"] for r in total], ["3388.98"])
        self.assertIn("November 08, 2026", self.store.read("nsdl_notes")[-1]["note"])

    def test_second_run_changes_nothing(self):
        self.put("a.xls", NOVEMBER, 1)
        nsdl_file.import_folder(self.store)
        before = self.snapshot()
        self.put("a.xls", NOVEMBER, 1)      # the same download again
        nsdl_file.import_folder(self.store)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.store.nsdl_folder / "a.xls").exists())

    def test_damaged_files_rejected(self):
        self.put("a.xls", NOVEMBER, 1)
        nsdl_file.import_folder(self.store)
        before = self.snapshot()
        damaged = {
            "wrong number": NOVEMBER.replace(b"21334.02", b"21934.02", 1),
            "wrong rate": NOVEMBER.replace(b"Rs.95.2492", b"Rs.59.2492", 1),
            "text not number": NOVEMBER.replace(b"21334.02", b"N.A.", 1),
            "heading changed": NOVEMBER.replace(b"Gross Sales", b"Gross Other", 1),
            "cut short": NOVEMBER[:60000],
            "not a report": b"<html>Access Denied</html>",
        }
        for number, (name, content) in enumerate(damaged.items()):
            with self.subTest(name):
                self.assertNotEqual(content, NOVEMBER)
                self.put(f"bad{number}.xls", content, 10 + number)
                self.assertFalse(nsdl_file.import_folder(self.store))
                self.assertEqual(before, self.snapshot())
                self.assertTrue((self.store.nsdl_folder / f"bad{number}.xls").exists())

    def revised(self):
        """A consistent revision: move 1.00 crore of 02-Nov equity sales out of
        purchases AND sales, in the day, sub-total, total and month total."""
        text = NOVEMBER.decode()
        for old, new in [("21334.02", "21333.02"), ("17015.12", "17014.12"), ("21472.92", "21471.92"),
                         ("22839.14", "22838.14"), ("19450.16", "19449.16"),
                         ("429192.08", "429191.08"), ("283129.61", "283128.61"),
                         ("439787.39", "439786.39"), ("283298.39", "283297.39"),
                         ("482247.44", "482246.44"), ("316692.75", "316691.75")]:
            self.assertIn(old, text)
            text = text.replace(old, new)
        return text.encode()

    def test_revision_logged_and_old_file_ignored(self):
        self.put("a.xls", NOVEMBER, 1)
        nsdl_file.import_folder(self.store)
        self.put("b.xls", self.revised(), 2)
        self.assertTrue(nsdl_file.import_folder(self.store))
        changes = self.store.read("revisions")
        first = changes[0]
        self.assertEqual((first["old_value"], first["new_value"]), ("21334.02", "21333.02"))
        self.assertEqual(len(changes), 6)
        # An older download that turns up later must not undo the revision.
        self.put("c.xls", NOVEMBER + b" ", 0)
        before = self.snapshot()
        nsdl_file.import_folder(self.store)
        self.assertEqual(before, self.snapshot())


class Provisional(Base):
    def page(self, net="-100.25", **changes):
        html = MSEI_PAGE.replace("{net}", net)
        for old, new in changes.get("swap", []):
            html = html.replace(old, new)
        return html

    def test_first_value_kept(self):
        with mock.patch("sources.msei.dt.date", wraps=msei.dt.date) as d:
            d.today.return_value = msei.dt.date.fromisoformat("2026-12-20")
            rows = msei.parse(self.page())
            self.assertEqual(msei.save(self.store, rows, "MSEI"), (2, 0))
            self.assertEqual(msei.save(self.store, rows, "MSEI"), (0, 0))
            later = msei.parse(self.page("-99.25", swap=[("1,100.50", "1,101.50")]))
        self.assertEqual(msei.save(self.store, later, "MSEI"), (0, 2))      # buy and net differ
        self.assertEqual(msei.save(self.store, later, "MSEI"), (0, 0))      # logged only once
        fii = self.store.read("provisional")[0]
        self.assertEqual(fii["net_rs_crore"], "-100.25")

    def test_bad_pages_rejected(self):
        for name, html in {
            "net wrong": self.page("100.25"),
            "not combined": self.page(swap=[("combined", "single")]),
            "dates differ": self.page(swap=[("DII</td><td>17", "DII</td><td>16")]),
            "no DII": self.page(swap=[("<td>DII</td>", "<td>Other</td>")]),
        }.items():
            with self.subTest(name):
                self.assertRaises(BadData, msei.parse, html)

    def test_nothing_before_start_date(self):
        rows = [{"date": "2026-12-16", "investor": "FII", "buy": "2", "sell": "1", "net_rs_crore": "1"}]
        self.assertEqual(msei.save(self.store, rows, "MSEI"), (0, 0))

    def test_manual_file(self):
        self.store.manual_file.write_text(
            "date,investor,buy,sell,net\n17-12-2026,fii,\"1,000.00\",900,100\n"
            "17-12-2026,DII,10,5,99\n16-12-2026,DII,10,5,5\n,,,,\n")
        self.assertFalse(msei.read_manual(self.store))      # two bad lines are reported...
        rows = self.store.read("provisional")               # ...and the good one is saved
        self.assertEqual([(r["date"], r["investor"], r["source"]) for r in rows],
                         [("2026-12-17", "FII", "manual")])


def cdsl_page(buy="300.5"):
    """A made-up page in CDSL's layout: every net is buy - sell, rate 100."""
    head = ["Reporting Date", "Debt/Equity", "Investment Route", "Gross Purchases", "Gross Sales",
            "Net Investment", "Net Investment US($) million", "Conversion"]
    html = "<table><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr>"
    net = f"{float(buy) - 100:g}"
    usd = f"{float(net) / 10:g}"
    figures = f"<td>{buy}</td><td>100</td><td>{net}</td><td>{usd}</td>"
    zeros = "<td>0</td>" * 4
    html += (f'<tr><td rowspan="7">02-NOV-2026</td><td rowspan="3">Equity</td><td>Stock Exchange</td>{figures}'
             f'<td rowspan="7">100</td></tr><tr><td>Primary market &amp; others</td>{zeros}</tr>'
             f"<tr><td>Sub-total</td>{figures}</tr>"
             f'<tr><td rowspan="4">AIFs</td><td>Stock Exchange</td>{zeros}</tr>'
             f"<tr><td>Primary market &amp; others</td>{zeros}</tr><tr><td>Sub-total</td>{zeros}</tr>"
             f"<tr><td>Total</td>{figures}</tr></table>")
    return html.encode()


class Cdsl(Base):
    def test_save_rerun_and_bad_page(self):
        self.assertTrue(cdsl.save_page(self.store, cdsl_page()))
        rows = self.store.read("nsdl_actual")
        self.assertEqual(len(rows), 7)
        self.assertEqual({r["source"] for r in rows}, {"CDSL"})
        before = self.snapshot()
        self.assertTrue(cdsl.save_page(self.store, cdsl_page()))
        self.assertFalse(cdsl.save_page(self.store, cdsl_page().replace(b"200.5", b"999.5", 1)))
        self.assertFalse(cdsl.save_page(self.store, b"<html>Just a moment...</html>"))
        self.assertEqual(before, self.snapshot())

    def test_cdsl_revision_logged(self):
        cdsl.save_page(self.store, cdsl_page())
        cdsl.save_page(self.store, cdsl_page("400.5"))
        self.assertEqual(self.store.read("nsdl_actual")[0]["gross_purchase"], "400.5")
        self.assertEqual(len(self.store.read("revisions")), 9)      # 3 rows x buy, net, US$

    def test_nsdl_wins(self):
        self.put("a.xls", NOVEMBER, 1)
        nsdl_file.import_folder(self.store)
        before = self.snapshot()
        self.assertFalse(cdsl.save_page(self.store, cdsl_page()))   # differs: warns
        self.assertEqual(before, self.snapshot())                   # and NSDL is kept

    def test_nsdl_replaces_cdsl(self):
        cdsl.save_page(self.store, cdsl_page())
        self.put("a.xls", NOVEMBER, 1)
        self.assertTrue(nsdl_file.import_folder(self.store))
        rows = self.store.read("nsdl_actual")
        self.assertEqual((len(rows), {r["source"] for r in rows}), (475, {"NSDL"}))
        self.assertTrue(self.store.read("revisions"))


def archive_page(zero_day=False):
    """A made-up CDSL archive page: old label "Debt", dates like 02-11-2026."""
    equity = cdsl_page().decode().split('<td rowspan="3">Equity')[1].split('<tr><td rowspan="4">')[0]
    zero_debt = equity.replace("300.5", "0").replace("200.5", "0").replace("20.05", "0").replace(">100<", ">0<")
    zero_debt = '<tr><td rowspan="3">Debt' + zero_debt.replace('<td rowspan="7">0</td>', "")
    page = cdsl_page().decode().replace("02-NOV-2026", "02-11-2026").replace('rowspan="7"', 'rowspan="10"')
    page = page.replace('<tr><td rowspan="4">', zero_debt + '<tr><td rowspan="4">')
    start, end = page.index('<tr><td rowspan="10">'), page.index("</table>")
    day = page[start:end]
    month = day.replace("02-11-2026", "Total for November").replace('<td rowspan="10">100</td>', '<td rowspan="10"></td>')
    empty = ""
    if zero_day:
        empty = day.replace("02-11-2026", "03-11-2026")
        for figure in ("300.5", "200.5", "20.05"):
            empty = empty.replace(f">{figure}<", ">0<")
        empty = empty.replace("<td>100</td>", "<td>0</td>")
    return ("<!-- www.cdslindia.com -->" + page[:start] + day + empty + month + "</table>").encode()


class CdslArchive(Base):
    def test_labels_dates_and_zero_day(self):
        self.put("a.html", archive_page(zero_day=True), 1)
        self.assertTrue(nsdl_file.import_folder(self.store))
        rows = self.store.read("nsdl_actual")
        self.assertEqual({r["date"] for r in rows}, {"2026-11-02"})
        debt = [r for r in rows if r["original_label"] == "Debt"]
        self.assertEqual({r["category"] for r in debt}, {"Debt-General Limit"})
        self.assertEqual({r["source"] for r in rows}, {"CDSL"})
        self.assertIn("2026-11-03", self.store.read("nsdl_notes")[0]["note"])


class Dashboard(Base):
    def test_only_private_page_has_download(self):
        make_dashboard.build(self.store)
        public = (self.store.root / "Dashboard.html").read_text(encoding="utf-8")
        private = (self.store.root / "My_Dashboard.html").read_text(encoding="utf-8")
        self.assertIn("const DOWNLOAD = false;", public)
        self.assertIn("const DOWNLOAD = true;", private)


class Backups(Base):
    def test_only_ten_kept(self):
        self.store.write("provisional", [])
        for _ in range(12):
            self.store.backup()
        self.assertEqual(len(list(self.store.backups.glob("*.zip"))), 10)


if __name__ == "__main__":
    unittest.main()
