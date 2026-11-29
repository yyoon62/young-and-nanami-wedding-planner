"""L29 real-Chrome checks: History | Projection tabs on Accounts, one context, one chart, phone and no-JS. Fictional DB only."""
from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

from browser_tx import launch
from l29_fixture import running, seed
from tx_fixture import block_network


class BrowserProjection(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="fictional-l29-", dir=Path(tempfile.gettempdir()).resolve()))
        self.path = Path(tmp) / "accounts.sqlite3"
        seed(self.path)
        self.enterContext(block_network(allow_loopback=True))
        self.origin = f"http://127.0.0.1:{self.enterContext(running(self.path)).server_port}"
        self.chrome = launch(self.enterContext(sync_playwright()))
        self.addCleanup(self.chrome.close)

    @contextmanager
    def page(self, width=1366, height=900, javascript=True, refused=False):
        context = self.chrome.new_context(viewport={"width": width, "height": height}, java_script_enabled=javascript,
                                          service_workers="block", is_mobile=width < 500, has_touch=width < 500)
        outside, errors = [], []
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.origin + "/")
                      else (outside.append(route.request.url), route.abort()))
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text)
                if message.type == "error" and not (refused and "status of 422" in message.text) else None)
        try:
            yield page
            self.assertEqual((outside, errors), ([], []))
        finally:
            context.close()

    def saved(self):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(((v, c), a) for v, c, a in db.execute("SELECT view, currency, assumptions FROM projection_assumptions"))

    def fold(self, page, words):
        """Open one of the collapsed sections by clicking its summary (a plain <details>: works without JavaScript too)."""
        details = page.locator("details.stack-fold", has_text=words).first
        if details.get_attribute("open") is None:
            details.locator("> summary").click()
        return details

    def tab(self, page, label):
        return page.locator("nav[aria-label='Net worth chart']").get_by_role("link", name=label, exact=True)

    # ---- examples 4, 5: switch and one context -------------------------------------------------------------------
    def test_example_4_switch_marks_the_tab_keeps_the_view_and_is_a_plain_shareable_link(self):
        with self.page() as page:
            page.goto(self.origin + "/")
            expect(self.tab(page, "History")).to_have_attribute("aria-current", "page")
            self.assertEqual(page.locator("#projection-heading").count(), 0)
            self.tab(page, "Projection").click()
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")
            self.assertRegex(page.url, r"/\?chart=projection#net-worth$")
            expect(page.locator(".stack-tiles")).to_be_visible()
            expect(page.locator("svg.stack-plot")).to_be_visible()
            expect(page.locator("#projection-assumptions")).not_to_be_visible()          # folded away until asked for
            self.fold(page, "Edit income")
            expect(page.locator("#projection-assumptions")).to_be_visible()
            self.tab(page, "History").click()
            expect(self.tab(page, "History")).to_have_attribute("aria-current", "page")
            expect(page.locator("#history-heading")).to_be_visible()

    def test_example_4_and_11_without_javascript_both_tabs_work_as_plain_links(self):
        with self.page(javascript=False) as page:
            page.goto(self.origin + "/?chart=projection")
            self.fold(page, "Edit income")
            expect(page.locator("#projection-assumptions")).to_be_visible()
            self.tab(page, "History").click()
            expect(page.locator("#history-heading")).to_be_visible()
            self.tab(page, "Projection").click()
            self.fold(page, "Edit income")
            expect(page.locator("#projection-assumptions")).to_be_visible()
            page.get_by_label("Monthly spending").fill("2500")
            page.get_by_role("button", name="Save assumptions").click()
            expect(page.locator("input[name=spending]")).to_have_value("2500")
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")

    def test_example_5_one_context_owner_view_and_currency_carry_across_tabs_and_actions(self):
        with self.page() as page:
            page.goto(self.origin + "/")
            page.locator("nav[aria-label='Inventory views']").get_by_role("link", name="Nanami").click()
            page.locator("nav[aria-label='Currency']").get_by_role("link", name="EUR").click()
            self.assertIn("view=Nanami", page.url)
            self.assertIn("currency=EUR", page.url)
            history = page.locator("section[aria-labelledby=history-heading]")
            expect(history.get_by_role("heading", name="EUR net worth")).to_be_visible()
            self.assertEqual(history.get_by_role("heading", name="USD net worth").count(), 0)
            self.tab(page, "Projection").click()
            self.assertEqual(page.locator("select[name=currency]").count(), 0)          # no second picker
            self.assertEqual(page.locator("nav[aria-label='Currency']").count(), 1)
            expect(page.locator("form.projection-form input[name=currency]")).to_have_value("EUR")
            expect(page.locator("form.projection-form input[name=view]")).to_have_value("Nanami")
            expect(page.locator(".stack-tile", has_text="Net worth today")).to_contain_text("€9,000")
            # an Accounts-table action keeps the tab, the owner view and the currency
            row = page.locator("tr.acct-row", has_text="Nanami EUR Checking")
            row.get_by_role("button", name="Young").click()
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")
            self.assertIn("view=Nanami", page.url)
            self.assertIn("currency=EUR", page.url)
            self.tab(page, "History").click()
            expect(page.locator("nav[aria-label='Currency']").get_by_role("link", name="EUR")).to_have_attribute("aria-current", "page")

    # ---- example 6: the first screen: three numbers and one chart --------------------------------------------------
    def test_example_6_first_screen_has_the_tab_bar_three_numbers_and_the_whole_chart_with_everything_else_folded(self):
        with self.page(1366, 900) as page:
            page.goto(self.origin + "/?chart=projection")
            bar = page.locator(".nw-bar").bounding_box()
            chart = page.locator(".net-chart").bounding_box()
            self.assertLessEqual(bar["y"] + bar["height"], 900)
            self.assertLessEqual(chart["y"] + chart["height"], 900, "the whole chart (axis labels included)")
            self.assertEqual(page.locator(".stack-tile").count(), 3)
            self.assertEqual(page.locator("details.stack-fold[open]").count(), 0)      # nothing unfolded by default
            expect(page.locator("details.nw-top-info")).not_to_have_attribute("open", "")
            expect(page.locator("svg.stack-plot")).to_be_visible()
            expect(page.locator(".stack-legend")).to_contain_text("Net worth")
            self.assertGreater(page.locator("svg.stack-plot").bounding_box()["width"], 500)
            # the folded sections come after the chart, suggestion first
            ys = page.evaluate("""() => ['.net-chart', ...[...document.querySelectorAll('details.stack-fold > summary')]
                .map(el => el.textContent.trim().slice(0, 12))].length""")
            self.assertGreaterEqual(ys, 4)
            order = page.evaluate("""() => [document.querySelector('.net-chart'), ...document.querySelectorAll('details.stack-fold')]
                .map(el => el.getBoundingClientRect().top)""")
            self.assertEqual(order, sorted(order))
            self.assertIn("Suggestion", page.locator("details.stack-fold").first.inner_text())
            page.locator("details.nw-top-info > summary").click()
            expect(page.get_by_text("not financial advice or a forecast")).to_be_visible()   # nothing dropped: one click away

    def test_example_6_hover_touch_and_arrow_keys_read_a_year_off_the_chart(self):
        with self.page(1366, 900) as page:
            page.goto(self.origin + "/?chart=projection")
            plot = page.locator("svg.stack-plot")
            box = plot.bounding_box()
            tip = page.locator(".stack-tip")
            expect(tip).to_be_hidden()
            page.mouse.move(box["x"] + 2, box["y"] + box["height"] / 2)
            expect(tip).to_be_visible()
            expect(tip.locator(".stack-tip-head")).to_have_text("Today")
            expect(tip).to_contain_text("Net worth")
            page.mouse.move(box["x"] + box["width"] - 2, box["y"] + box["height"] / 2)
            expect(tip.locator(".stack-tip-head")).to_have_text("Year 10")
            self.assertGreater(len(tip.locator(".stack-tip-row").all()), 1)             # net worth plus each source
            page.mouse.move(5, 5)
            expect(tip).to_be_hidden()
            plot.focus()                                                              # keyboard: arrows move by year
            expect(tip.locator(".stack-tip-head")).to_have_text("Year 10")
            page.keyboard.press("ArrowLeft")
            expect(tip.locator(".stack-tip-head")).to_have_text("Year 9")
            page.keyboard.press("Home")
            expect(tip.locator(".stack-tip-head")).to_have_text("Today")
            self.assertIn("Today: net worth", page.locator(".stack-live").inner_text())  # announced to screen readers

    def test_example_6_each_source_keeps_its_own_colour_with_a_surface_gap_and_the_net_line_is_two_pixels(self):
        with self.page() as page:
            page.goto(self.origin + "/?chart=projection")
            style = lambda selector, props: page.evaluate(
                "([s, props]) => { const c = getComputedStyle(document.querySelector(s)); return props.map(p => c[p]); }",
                [selector, props])
            self.assertEqual(style("svg .stack-c-cash", ["fill"])[0], "rgb(42, 120, 214)")          # #2a78d6, never repainted
            fill, stroke, width = style("svg .stack-band", ["fillOpacity", "stroke", "strokeWidth"])
            self.assertLess(float(fill), 1)                                                         # a wash, not an opaque block
            self.assertEqual(stroke, "rgb(255, 255, 255)")                                          # the surface-coloured gap
            self.assertEqual(width, "2px")
            self.assertEqual(style("svg .stack-net", ["strokeWidth"])[0], "2px")

    # ---- examples 7, 8: save and errors --------------------------------------------------------------------------
    def test_example_7_saving_returns_to_the_same_tab_view_and_currency_and_changes_nothing_else(self):
        with self.page() as page:
            page.goto(self.origin + "/?view=Young&currency=USD&chart=projection")
            self.fold(page, "Edit income")
            page.get_by_label("Monthly take-home income").fill("4321")
            page.get_by_role("button", name="Save assumptions").click()
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")
            self.assertIn("view=Young", page.url)
            expect(page.locator("input[name=income]")).to_have_value("4321")
            expect(page.locator("form.projection-form input[name=view]")).to_have_value("Young")
            page.goto(self.origin + "/?view=Nanami&currency=EUR&chart=projection")
            expect(page.locator("input[name=income]")).to_have_value("0")
        self.assertEqual(sorted(self.saved()), [("Household", "USD"), ("Young", "USD")])

    def test_example_8_an_invalid_value_shows_inside_the_projection_tab_keeps_my_values_and_saves_nothing(self):
        before = self.saved()
        with self.page(refused=True) as page:     # the refused save is a deliberate 422 response
            page.goto(self.origin + "/?chart=projection")
            self.fold(page, "Edit income")
            page.locator("input[name=years]").fill("-1")
            page.locator("input[name=income]").fill("12,5")
            page.get_by_role("button", name="Save assumptions").click()
            expect(self.tab(page, "Projection")).to_have_attribute("aria-current", "page")
            expect(page.locator("#error-years")).to_be_visible()
            expect(page.locator("input[name=years]")).to_have_value("-1")
            expect(page.locator("input[name=income]")).to_have_value("12,5")
            expect(page.locator(".nw-failed")).to_be_visible()
            self.assertTrue(page.evaluate("""() => { const r = document.querySelector('#error-years').getBoundingClientRect();
                return r.top >= 0 && r.bottom <= innerHeight; }"""))                  # the form anchor scrolled it into view
            self.assertEqual(page.locator("table.acct-table").count() > 0, True)      # still the Accounts page
        self.assertEqual(self.saved(), before)

    # ---- example 11: phone ---------------------------------------------------------------------------------------
    def test_example_11_phone_no_horizontal_page_scroll_tabs_tall_enough_and_a_readable_chart(self):
        with self.page(390, 844) as page:
            for target in ("/", "/?chart=projection", "/?view=Nanami&currency=EUR&chart=projection"):
                page.goto(self.origin + target)
                self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 390, target)
                for link in page.locator(".nw-bar a").all():
                    self.assertGreaterEqual(link.bounding_box()["height"], 28, target)
            page.goto(self.origin + "/?chart=projection")
            plot = page.locator("svg.stack-plot").bounding_box()
            self.assertLessEqual(plot["x"] + plot["width"], 390)
            self.assertGreater(plot["width"], 250)
            expect(page.locator(".stack-ends")).to_be_hidden()                          # the legend carries the names here
            legend = page.locator(".stack-legend").bounding_box()
            self.assertLessEqual(legend["x"] + legend["width"], 390)
            labels = [t.bounding_box() for t in page.locator(".stack-xaxis text").all()]
            for left, right in zip(labels, labels[1:]):
                self.assertLess(left["x"] + left["width"], right["x"])                  # axis labels do not overlap
            for tile in page.locator(".stack-tile").all():
                self.assertLessEqual(tile.bounding_box()["x"] + tile.bounding_box()["width"], 390)
            page.locator("svg.stack-plot").tap(position={"x": plot["width"] * 0.5, "y": 100})   # touch reads a year too
            expect(page.locator(".stack-tip")).to_be_visible()


if __name__ == "__main__":
    unittest.main()
