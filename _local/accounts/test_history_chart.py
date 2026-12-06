"""History stacked chart (L19b): fictional data only."""
import html
import json
import re
import unittest

import history_chart as hc
import net_worth_ui as nw


def pt(account_id, asof, balance, side="asset", currency="USD", source=None):
    return {"account_id": account_id, "asof": asof, "balance": balance, "currency": currency, "side": side, "source": source}


INFO = {1: ("Fict checking", "Checking"), 2: ("Fict brokerage", "Brokerage"), 3: ("Fict card", "Credit card"),
        4: ("Fict 401k", "Retirement")}
SECTION = lambda k: {"Checking": "Checking", "Brokerage": "Investments", "Retirement": "Retirement", "Credit card": "Credit cards"}[k]
money = lambda v, c: f"{c} {v:,.2f}"
POINTS = [pt(1, "2026-01-31", "100"), pt(2, "2026-01-31", "1000"), pt(3, "2026-01-31", "40", "debt"),
          pt(1, "2026-02-28", "150"), pt(4, "2026-02-28", "500", source="estimate"),
          pt(1, "2026-03-31", "120"), pt(2, "2026-03-31", "1100")]


def data(markup):
    return json.loads(html.unescape(re.search(r'data-chart="([^"]+)"', markup).group(1)))


class Chart(unittest.TestCase):
    def render(self, **kw):
        return hc.render(POINTS, INFO, "USD", money, section_for=SECTION, **kw)

    def test_by_type_series_values_and_carry_forward(self):
        markup, twin = self.render()
        d = data(markup)
        series = {s["k"]: s for s in d["plot"]["series"]}
        self.assertEqual(set(series), {"cash", "investments", "retirement", "debt"})
        self.assertEqual(series["cash"]["v"], [100, 150, 120])
        self.assertEqual(series["investments"]["v"], [1000, 1000, 1100])          # 1000 carried to Feb 28
        self.assertEqual(series["retirement"]["v"], [0, 500, 500])               # starts at its first saved date
        self.assertEqual(series["debt"]["v"], [40, 40, 40])
        self.assertEqual(d["plot"]["net"], [1060, 1610, 1680])
        self.assertEqual(series["debt"]["d"], "down")
        self.assertEqual(d["rows"][0]["net"], "$1,060")

    def test_x_positions_follow_dates_and_estimates_are_flagged(self):
        markup, twin = self.render()
        d = data(markup)
        self.assertEqual(d["plot"]["x"][0], 0.0)
        self.assertEqual(d["plot"]["x"][-1], 1000.0)
        self.assertAlmostEqual(d["plot"]["x"][1], 1000 * 28 / 59, places=1)       # Jan 31 -> Feb 28 of Jan 31 -> Mar 31
        self.assertTrue(d["snap"])
        self.assertNotIn("includes estimates", d["rows"][0]["when"])
        self.assertIn("includes estimates", d["rows"][1]["when"])
        self.assertIn("hist-estimate", markup)
        self.assertEqual([e for *_, e in twin[1]], [False, True, True])

    def test_range_ytd_and_short_ranges_start_with_carried_values(self):
        pts = POINTS + [pt(1, "2027-01-15", "200"), pt(2, "2027-01-15", "900")]
        markup, _ = hc.render(pts, INFO, "USD", money, section_for=SECTION, range_key="ytd")
        d = data(markup)
        self.assertEqual(len(d["rows"]), 2)                                       # Jan 1 (carried) and Jan 15
        self.assertTrue(d["rows"][0]["when"].startswith("Jan 1, 2027"))
        self.assertEqual(d["plot"]["net"][0], 120 + 1100 + 500 - 40)
        self.assertEqual(self.render(range_key="all")[0].count("<polygon"), 4)

    def test_by_account_keeps_seven_colours_and_folds_the_rest(self):
        info = {i: (f"Acct <{i}>", "Checking") for i in range(1, 10)}
        pts = [pt(i, "2026-01-31", str(100 * i)) for i in range(1, 10)] + [pt(i, "2026-02-28", str(100 * i)) for i in range(1, 10)]
        markup, _ = hc.render(pts, info, "USD", money, group="account", section_for=SECTION)
        d = data(markup)
        keys = [s["k"] for s in d["plot"]["series"]]
        self.assertEqual(keys, ["acct1", "acct2", "acct3", "acct4", "acct5", "acct6", "acct7", "acctx"])
        self.assertEqual(d["plot"]["series"][0]["l"], "Acct <9>")                   # biggest first
        self.assertEqual(d["plot"]["series"][-1]["v"], [300, 300])                  # accounts 1 and 2 folded together
        self.assertNotIn("Acct <9>", markup.replace("&lt;9&gt;", ""))               # names are escaped in markup

    def test_rough_marks_precede_account_history(self):
        from datetime import date
        from decimal import Decimal
        marks = [(date(2025, 6, 30), Decimal("-500")), (date(2025, 12, 31), Decimal("900")), (date(2026, 3, 31), Decimal("9"))]
        markup, twin = hc.render(POINTS, INFO, "USD", money, section_for=SECTION, marks=marks)
        d = data(markup)
        self.assertEqual(d["plot"]["start"], 2)                                    # two marks, then account-level vertices
        self.assertEqual(d["plot"]["net"], [-500, 900, 1610, 1680])               # a mark after the account start (Feb 28) is dropped
        self.assertEqual(d["plot"]["series"][0]["v"][:2], [0, 0])                  # no account detail under a mark
        self.assertIn("hist-rough-note", markup)
        self.assertIn("rough estimate", d["rows"][0]["when"])
        self.assertIn("hist-rough", markup)
        self.assertEqual(markup.count("<polygon"), 4)                              # bands only cover the account-level part
        self.assertTrue(all(r["parts"] == [] for r in d["rows"][:2]))
        # a short range starts from the mark held on that day, then the account-level part
        d3 = data(hc.render(POINTS, INFO, "USD", money, section_for=SECTION, marks=marks, range_key="3m")[0])
        self.assertEqual((d3["plot"]["start"], d3["plot"]["net"][:3]), (2, [-500, 900, 1610]))
        # in the household view the label says whose line it is
        household = hc.render(POINTS, INFO, "USD", money, section_for=SECTION, marks=marks, marks_who="Young")[0]
        self.assertIn("rough estimate (Young only)", data(household)["rows"][0]["when"])
        self.assertIn("not the household total", household)
        self.assertNotIn("Young only", markup)
        # without marks nothing changes
        self.assertNotIn("hist-rough", self.render()[0])

    def test_base_accounts_that_start_late_do_not_cut_the_marks_over(self):
        from datetime import date
        from decimal import Decimal
        pts = [pt(1, "2026-01-02", "10"), pt(2, "2026-01-20", "10"), pt(1, "2026-02-01", "11"), pt(2, "2026-02-01", "11"),
               pt(3, "2026-12-01", "5")]
        marks = [(date(2025, 12, 1), Decimal("100")), (date(2026, 1, 10), Decimal("120"))]
        markup, _ = hc.render(pts, INFO, "USD", money, section_for=SECTION, marks=marks)
        d = data(markup)
        # Jan 2 (only account 1) is not the start: both base accounts are present from Jan 20; the mark of Jan 10 is kept
        self.assertEqual(d["plot"]["net"][:3], [100, 120, 20])

    def test_default_range_is_30_days(self):
        self.assertEqual(hc.DEFAULT_RANGE, "30d")
        self.assertEqual(hc.RANGES[0], ("30d", "30D"))
        self.assertEqual(nw.parse("", ["Young"]).span, "30d")
        self.assertEqual(hc._start_for("30d", hc._day("2026-03-31"), hc._day("2026-01-01")), hc._day("2026-03-01"))

    def test_not_enough_data_draws_nothing(self):
        self.assertEqual(hc.render(POINTS[:3], INFO, "USD", money, section_for=SECTION), ("", None))
        self.assertEqual(hc.render(POINTS, INFO, "EUR", money, section_for=SECTION), ("", None))

    def test_scope_range_and_group_round_trip(self):
        scope = nw.parse("range=6m&group=account", ["Young", "Nanami"])
        self.assertEqual((scope.span, scope.group), ("6m", "account"))
        self.assertEqual(scope.url(), "/?range=6m&group=account")
        self.assertEqual(scope.but(span="30d", group="category").url(), "/")
        self.assertEqual(scope.but(chart="projection").url(), "/?chart=projection")     # only History carries them
        for bad in ("range=9y", "group=owner", "range=3m&range=6m"):
            with self.assertRaises(ValueError):
                nw.parse(bad, ["Young"])
        form = nw.from_form({"nw_range": "1y", "nw_group": "account"}, ["Young"])
        self.assertEqual((form.span, form.group), ("1y", "account"))
        self.assertIn('name="nw_range" value="1y"', nw.hidden(form))
        self.assertEqual(nw.from_form({"nw_range": "x"}, ["Young"]).span, "30d")


if __name__ == "__main__":
    unittest.main()
