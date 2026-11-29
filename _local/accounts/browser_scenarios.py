"""L33 real-Chrome checks: the Scenarios tab (sliders, no reload, no-JS, hover, saving, phone). Fictional DB only."""
from pathlib import Path
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

import browser_projection as bp


class BrowserScenarios(unittest.TestCase):
    setUp, page, fold, tab = bp.BrowserProjection.setUp, bp.BrowserProjection.page, bp.BrowserProjection.fold, bp.BrowserProjection.tab

    def goto(self, page, query="chart=scenarios"):
        page.goto(self.origin + "/?" + query)

    def slide(self, page, name, value):
        page.evaluate("""([name, value]) => { const el = document.querySelector('#scn-form [name=' + name + ']');
            el.value = value; el.dispatchEvent(new Event('input', {bubbles: true})); }""", [name, str(value)])

    def test_tab_first_screen_and_details_collapsed(self):
        with self.page() as page:
            page.goto(self.origin + "/")
            self.tab(page, "Scenarios").click()
            expect(self.tab(page, "Scenarios")).to_have_attribute("aria-current", "page")
            self.assertRegex(page.url, r"chart=scenarios")
            for name in ("wed", "wedm", "price", "buym", "down", "kids", "childm", "gap"):
                expect(page.locator(f"#scn-form [name={name}]")).to_be_visible()
            expect(page.locator(".scn-verdict")).to_be_visible()
            expect(page.locator(".stack-tiles .stack-tile")).to_have_count(3)
            expect(page.locator("#scn-form [name=rate]")).not_to_be_visible()          # Details is folded
            self.fold(page, "Details")
            expect(page.locator("#scn-form [name=rate]")).to_be_visible()
            plot = page.locator("svg.stack-plot").bounding_box()
            self.assertLess(plot["y"] + plot["height"], 900)                           # the whole chart is on the first screen
            expect(page.locator(".scn-legendrow .scn-hz").first).to_be_visible()      # horizon pills beside the legend
            expect(page.locator(".scn-evline")).to_have_count(4)
            page.locator(".scn-events-fold > summary").click()                         # the sliders fold away
            expect(page.locator("#scn-form [name=wed]")).not_to_be_visible()

    def test_slider_updates_tiles_verdict_and_chart_without_reload(self):
        with self.page() as page:
            self.goto(page)
            page.evaluate("window.__marker = 1")
            before = page.locator(".stack-tiles").inner_text()
            self.slide(page, "price", 400000)
            expect(page.locator("#scn-form [data-id=price] output")).to_have_text("$400,000")
            expect(page.locator(".stack-tiles")).not_to_have_text(before)
            self.assertEqual(page.evaluate("window.__marker"), 1)                    # same document: no reload
            self.assertEqual(page.locator("#scn-save [data-copy=price]").input_value(), "400000")
            # the swapped-in chart is live: hover shows a readout
            page.locator("svg.stack-plot").hover()
            expect(page.locator(".stack-tip")).to_be_visible()

    def test_hover_and_keys_list_every_series_and_events(self):
        with self.page() as page:
            self.goto(page, "chart=scenarios&f=1&kids=0&buym=120&wed=50000&wedm=12&years=10")
            plot = page.locator("svg.stack-plot")
            plot.focus()
            page.keyboard.press("Home")
            tip = page.locator(".stack-tip")
            expect(tip).to_contain_text("Net worth")
            expect(tip).to_contain_text("Existing debt")
            expect(tip).to_contain_text("Cash & savings")
            page.keyboard.press("ArrowRight")
            expect(tip).to_contain_text("Month 1" if False else "month 1")
            for _ in range(11):
                page.keyboard.press("ArrowRight")
            expect(tip).to_contain_text("💍 Wedding")
            self.assertIn("net worth", page.locator(".stack-live").inner_text())

    def test_legend_items_filter_the_chart_and_survive_slider_updates(self):
        with self.page() as page:
            self.goto(page)
            debt = page.locator(".stack-lkey[data-series=debt]")
            band = page.locator("svg.stack-plot polygon[data-series=debt]")
            expect(band).to_be_visible()
            debt.click()
            expect(debt).to_have_attribute("aria-pressed", "false")
            expect(band).to_be_hidden()
            page.locator("svg.stack-plot").hover()
            self.assertNotIn("Existing debt", page.locator(".stack-tip").inner_text())
            self.slide(page, "wed", 100000)                              # the chart is swapped; the filter stays
            expect(page.locator(".stack-lkey[data-series=debt]")).to_have_attribute("aria-pressed", "false")
            expect(page.locator("svg.stack-plot polygon[data-series=debt]")).to_be_hidden()
            page.locator(".stack-lkey[data-series=debt]").click()
            expect(page.locator("svg.stack-plot polygon[data-series=debt]")).to_be_visible()

    def test_net_worth_legend_item_toggles_the_line(self):
        with self.page() as page:
            self.goto(page)
            line = page.locator("svg.stack-plot polyline[data-series=net]")
            expect(line).to_be_visible()
            page.locator(".stack-lkey[data-series=net]").click()
            expect(line).to_be_hidden()
            page.locator("svg.stack-plot").hover()
            self.assertNotIn("Net worth", page.locator(".stack-tip").inner_text())
            page.locator(".stack-lkey[data-series=net]").click()
            expect(line).to_be_visible()

    def test_without_javascript_the_update_button_does_the_same(self):
        with self.page(javascript=False) as page:
            self.goto(page)
            expect(page.locator(".scn-update")).to_be_visible()
            page.evaluate("document.querySelector('#scn-form [name=wed]').value = 150000")
            page.locator(".scn-update").click()
            self.assertIn("wed=150000", page.url)
            self.assertIn("f=1", page.url)
            expect(page.locator("#scn-form [data-id=wed] output")).to_have_text("$150,000")
            self.assertNotIn("token", page.url)

    def test_save_select_rename_delete_through_the_page(self):
        with self.page() as page:
            self.goto(page)
            self.slide(page, "wed", 125000)
            page.locator(".scn-savebar input[name=name]").fill("Plan A")
            page.get_by_role("button", name="Save as new").click()
            expect(page.locator(".scn-pills a[aria-current=page]")).to_have_text("Plan A")
            self.assertRegex(page.url, r"scenario=\d+")
            expect(page.locator("#scn-form [data-id=wed] output")).to_have_text("$125,000")
            self.slide(page, "wed", 100000)
            self.fold(page, "Details")
            page.locator("input[name=new_name]").fill("Plan B")
            page.get_by_role("button", name="Rename").click()
            expect(page.locator(".scn-pills a[aria-current=page]")).to_have_text("Plan B")
            expect(page.locator("#scn-form [data-id=wed] output")).to_have_text("$100,000")   # the slider edit survived the rename
            page.locator(".scn-pills a", has_text="Defaults").click()
            expect(page.locator("#scn-form [data-id=wed] output")).to_have_text("$80,000")
            page.locator(".scn-pills a", has_text="Plan B").click()
            expect(page.locator("#scn-form [data-id=wed] output")).to_have_text("$125,000")  # saved inputs, exactly
            page.get_by_role("button", name="Delete Plan B").click()                 # the ✕ on its pill
            expect(page.locator(".scn-pills a", has_text="Plan B")).to_have_count(0)
            # Enter in the name box saves, it never deletes a scenario
            page.locator(".scn-savebar input[name=name]").fill("Plan Z")
            page.locator(".scn-savebar input[name=name]").press("Enter")
            expect(page.locator(".scn-pills a[aria-current=page]")).to_have_text("Plan Z")

    def test_phone_no_horizontal_scroll_and_sliders_usable(self):
        with self.page(width=390, height=844) as page:
            self.goto(page)
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
            box = page.locator("#scn-form [name=wed]").bounding_box()
            self.assertGreaterEqual(box["height"], 28)
            self.assertGreater(box["width"], 200)
            self.fold(page, "Details")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
            # event emoji must not collide: neighbours are at least 14px apart
            xs = page.eval_on_selector_all(".scn-event", "els => els.map(e => e.getBoundingClientRect().x)")
            self.assertTrue(all(b - a >= 14 for a, b in zip(xs, xs[1:])), xs)


if __name__ == "__main__":
    unittest.main()
