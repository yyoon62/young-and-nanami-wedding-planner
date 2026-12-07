"""Real Chrome: drag across the Cash flows columns to average just those months (fictional data, loopback only)."""
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

from browser_tx import launch, running
from transactions import period_snapshot
from tx_cashflow_chart import compact, flows
from tx_demo import seed_fictional
from tx_fixture import block_network

D = Decimal


class BrowserCashflow(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.tmp).resolve() / "fictional.sqlite3"
        seed_fictional(self.path)
        self.errors = []

    def expected(self, first, last):
        """The dashboard's own rows for Aug..Oct (fictional), averaged the way the script must: whole months only."""
        with closing(sqlite3.connect(self.path)) as db:
            rows = [r for r in period_snapshot(db, date(2026, 8, 1), date(2026, 12, 1), "Household").rows if r["currency"] == "USD"]
        keys = [f"2026-{m:02d}" for m in range(first, last + 1)]
        by = flows(rows, keys)
        k = len(keys)
        avg = {name: sum(by[key][name] for key in keys) / k for name in ("money_in", "money_out", "net")}
        return {"in": compact(avg["money_in"], "USD"), "out": compact(avg["money_out"], "USD"), "net": compact(avg["net"], "USD")}

    def drag(self, page, first, last):
        a = page.locator(f".tx-saved .sv-c{first} .sv-hit").bounding_box()
        b = page.locator(f".tx-saved .sv-c{last} .sv-hit").bounding_box()
        page.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2)
        page.mouse.down()
        page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=8)
        page.mouse.up()

    def tiles(self, page):
        return {k: page.locator(f'.tx-saved [data-avg="{k}"]').inner_text() for k in ("in", "out", "net")}

    def test_dragging_months_recalculates_the_average_and_reset_restores_it(self):
        with block_network(allow_loopback=True), running(self.path) as origin, sync_playwright() as pw:
            chrome = launch(pw)
            page = chrome.new_page(viewport={"width": 1100, "height": 900})
            page.on("pageerror", lambda e: self.errors.append(str(e)))
            page.goto(origin + "/transactions?month=2026-11")
            expect(page.locator(".tx-saved .sv-col")).to_have_count(4)                     # Aug, Sep, Oct and Nov (so far)
            before, caption = self.tiles(page), page.locator("[data-avg-caption]").inner_text()
            self.assertEqual(caption, "Nov 2026")
            self.assertTrue(page.locator("[data-avg-reset]").is_hidden())

            self.drag(page, 0, 2)                                                            # Aug .. Oct
            self.assertEqual(self.tiles(page), self.expected(8, 10))
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "Selected: Aug 2026 to Oct 2026 · 3 months")
            expect(page.locator(".tx-saved .sv-col.is-picked")).to_have_count(3)
            self.assertIn("/transactions?", page.url)
            self.assertIn("month=2026-11", page.url)                                         # the drag did not navigate
            href = page.locator("[data-avg-open]").get_attribute("href")
            self.assertRegex(href, r"from=2026-08.*to=2026-10|to=2026-10.*from=2026-08")
            self.assertNotEqual(self.tiles(page), before)

            page.locator("[data-avg-reset]").click()                                         # Reset puts the open period back
            self.assertEqual(self.tiles(page), before)
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "Nov 2026")
            expect(page.locator(".tx-saved .sv-col.is-picked")).to_have_count(0)

            self.drag(page, 1, 3)                                                            # Sep .. Nov: the month so far is never averaged
            self.assertEqual(self.tiles(page), self.expected(9, 10))
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "Selected: Sep 2026 to Oct 2026 · 2 months")
            page.keyboard.press("Escape")                                                    # Escape also resets
            self.assertEqual(self.tiles(page), before)
            chrome.close()
        self.assertEqual(self.errors, [])

    def test_a_plain_click_on_a_column_still_opens_that_month(self):
        with block_network(allow_loopback=True), running(self.path) as origin, sync_playwright() as pw:
            chrome = launch(pw)
            page = chrome.new_page(viewport={"width": 1100, "height": 900})
            page.goto(origin + "/transactions?month=2026-11")
            page.locator(".tx-saved .sv-c1 .sv-hit").click()
            page.wait_for_url(re.compile(r"month=2026-09"))
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "Sep 2026")
            chrome.close()

    def test_the_average_follows_the_period_filters_without_script_help(self):
        with block_network(allow_loopback=True), running(self.path) as origin, sync_playwright() as pw:
            chrome = launch(pw)
            page = chrome.new_page(viewport={"width": 1100, "height": 900})
            page.goto(origin + "/transactions?from=2026-08&to=2026-10")
            self.assertEqual(self.tiles(page), self.expected(8, 10))                         # the server already averaged Aug..Oct
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "Aug 2026 to Oct 2026 · 3 months")
            page.goto(origin + "/transactions?period=90d")
            self.assertEqual(page.locator("[data-avg-caption]").inner_text(), "The last 90 days")
            chrome.close()


if __name__ == "__main__":
    unittest.main()
