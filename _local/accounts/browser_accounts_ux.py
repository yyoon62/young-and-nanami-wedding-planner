"""Accounts UX polish, real Chrome: scroll kept across tab clicks, the + Add account drawer, and the chart legend filter
(axis refits to what is shown; Option-click shows only one series). Fictional DB only."""
from contextlib import closing
import re
import sqlite3
import unittest

from playwright.sync_api import expect

import browser_projection as bp


class BrowserAccountsUx(unittest.TestCase):
    setUp, page, tab = bp.BrowserProjection.setUp, bp.BrowserProjection.page, bp.BrowserProjection.tab

    def ticks(self, page):
        return page.locator(".stack-yaxis text").all_text_contents()

    def top(self, page):
        return page.evaluate("document.querySelector('.stack-yaxis text').getBoundingClientRect().top")

    # ---- 1. scroll ------------------------------------------------------------------------------------------------
    def test_tab_click_keeps_the_scroll_position_and_has_no_fragment(self):
        with self.page(height=500) as page:
            page.goto(self.origin + "/")
            page.evaluate("window.scrollTo(0, 120)")
            y = page.evaluate("window.scrollY")
            self.assertGreater(y, 50)
            self.tab(page, "Projection").click()
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")
            self.assertNotIn("#", page.url)
            self.assertLess(abs(page.evaluate("window.scrollY") - y), 2)

    # ---- 2, 3. add account ---------------------------------------------------------------------------------------
    def test_add_account_button_opens_the_drawer_and_saves_in_place(self):
        with self.page() as page:
            page.goto(self.origin + "/")
            self.assertEqual(page.locator("nav.sitenav a", has_text="Add account").count(), 0)
            add = page.get_by_role("link", name="+ Add account")
            sync = page.get_by_role("button", name=re.compile("Sync balances"))
            if sync.count():                                       # same button look as Sync balances
                self.assertEqual(add.evaluate("e => getComputedStyle(e).backgroundColor"),
                                 sync.evaluate("e => getComputedStyle(e).backgroundColor"))
            expect(page.locator("#add-drawer")).to_be_hidden()
            add.click()
            expect(page.locator("#add-drawer")).to_be_visible()
            self.assertEqual(page.url.rstrip("/"), self.origin)
            drawer = page.locator("#add-drawer")
            for name, value in (("nickname", "Fictional drawer test"), ("institution", "Fictional Bank"), ("kind", "Savings"),
                                ("balance", "123.45")):
                drawer.locator(f"[name={name}]").fill(value)
            drawer.get_by_role("button", name="Save account").click()
            expect(page.get_by_text("Fictional drawer test").first).to_be_visible()
            expect(page.locator("#add-drawer")).to_be_hidden()
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT balance FROM accounts WHERE nickname='Fictional drawer test'").fetchone(),
                                 ("123.45",))

    def test_add_drawer_cancel_and_error_keep_the_drawer_open(self):
        with self.page(refused=True) as page:
            page.goto(self.origin + "/")
            page.get_by_role("link", name="+ Add account").click()
            page.locator("#add-drawer button.drawer-cancel").click()
            expect(page.locator("#add-drawer")).to_be_hidden()
            page.get_by_role("link", name="+ Add account").click()
            drawer = page.locator("#add-drawer")
            for name, value in (("nickname", "Fictional bad"), ("institution", "Fictional Bank"), ("kind", "Savings"),
                                ("balance", "not a number")):
                drawer.locator(f"[name={name}]").fill(value)
            drawer.get_by_role("button", name="Save account").click()
            expect(page.locator("#add-drawer")).to_be_visible()
            expect(page.locator("#add-drawer [role=alert]")).to_be_visible()
            self.assertEqual(page.locator("#add-drawer [name=nickname]").input_value(), "Fictional bad")

    # ---- 4. legend filter -------------------------------------------------------------------------------------------
    def check_filter(self, page, hide_first, keep):
        keys = page.locator(".stack-lkey")
        names = [k.get_attribute("data-series") for k in keys.all()]
        before = self.ticks(page)
        for name in names:                                          # toggling is reversible (the axis is refitted each time)
            page.locator(f".stack-lkey[data-series={name}]").click()
            page.locator(f".stack-lkey[data-series={name}]").click()
            self.assertEqual(self.ticks(page), before)              # showing it again restores the axis
        # Option-click: only that series (and nothing else) stays on
        page.locator(f".stack-lkey[data-series={keep}]").click(modifiers=["Alt"])
        for name in names:
            expect(page.locator(f".stack-lkey[data-series={name}]")).to_have_attribute(
                "aria-pressed", "true" if name == keep else "false")
        self.assertNotEqual(self.ticks(page), before)
        # Option-click the same one again: everything is back
        page.locator(f".stack-lkey[data-series={keep}]").click(modifiers=["Alt"])
        for name in names:
            expect(page.locator(f".stack-lkey[data-series={name}]")).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.ticks(page), before)

    def test_projection_legend_refits_axis_and_option_click_solos(self):
        with self.page() as page:
            page.goto(self.origin + "/?chart=projection")
            expect(page.locator(".stack-lkey").first).to_be_visible()
            first = page.locator(".stack-lkey").first.get_attribute("data-series")
            last = page.locator(".stack-lkey").nth(page.locator(".stack-lkey").count() - 2).get_attribute("data-series")
            self.check_filter(page, first, last)

    def test_scenarios_legend_refits_axis_and_option_click_solos(self):
        with self.page() as page:
            page.goto(self.origin + "/?chart=scenarios")
            expect(page.locator(".stack-lkey").first).to_be_visible()
            first = page.locator(".stack-lkey").first.get_attribute("data-series")
            last = page.locator(".stack-lkey").nth(page.locator(".stack-lkey").count() - 2).get_attribute("data-series")
            self.check_filter(page, first, last)

    def test_net_line_follows_the_visible_series(self):
        with self.page() as page:
            page.goto(self.origin + "/?chart=scenarios")
            line = page.locator("polyline.stack-net")
            nums = lambda points: [round(float(n)) for n in points.replace(",", " ").split()]
            full = line.get_attribute("points")
            keys = [k.get_attribute("data-series") for k in page.locator(".stack-lkey").all()]
            moved = 0
            for key in (k for k in keys if k != "net"):
                page.locator(f".stack-lkey[data-series={key}]").click()
                moved += line.get_attribute("points") != full
                page.locator(f".stack-lkey[data-series={key}]").click()
                self.assertEqual(nums(line.get_attribute("points")), nums(full))   # all shown again: the full net worth
            self.assertGreater(moved, 0)

    def test_filter_survives_a_slider_update(self):
        with self.page() as page:
            page.goto(self.origin + "/?chart=scenarios")
            first = page.locator(".stack-lkey").first.get_attribute("data-series")
            page.locator(f".stack-lkey[data-series={first}]").click()
            hidden_ticks = self.ticks(page)
            page.evaluate("""() => { const el = document.querySelector('#scn-form [name=price]');
                el.value = el.min; el.dispatchEvent(new Event('input', {bubbles: true})); }""")
            expect(page.locator(f".stack-lkey[data-series={first}]")).to_have_attribute("aria-pressed", "false")


if __name__ == "__main__":
    unittest.main()
