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

    def test_not_enough_data_draws_nothing(self):
        self.assertEqual(hc.render(POINTS[:3], INFO, "USD", money, section_for=SECTION), ("", None))
        self.assertEqual(hc.render(POINTS, INFO, "EUR", money, section_for=SECTION), ("", None))

    def test_scope_range_and_group_round_trip(self):
        scope = nw.parse("range=6m&group=account", ["Young", "Nanami"])
        self.assertEqual((scope.span, scope.group), ("6m", "account"))
        self.assertEqual(scope.url(), "/?range=6m&group=account")
        self.assertEqual(scope.but(span="all", group="category").url(), "/")
        self.assertEqual(scope.but(chart="projection").url(), "/?chart=projection")     # only History carries them
        for bad in ("range=5y", "group=owner", "range=3m&range=6m"):
            with self.assertRaises(ValueError):
                nw.parse(bad, ["Young"])
        form = nw.from_form({"nw_range": "1y", "nw_group": "account"}, ["Young"])
        self.assertEqual((form.span, form.group), ("1y", "account"))
        self.assertIn('name="nw_range" value="1y"', nw.hidden(form))
        self.assertEqual(nw.from_form({"nw_range": "x"}, ["Young"]).span, "all")


if __name__ == "__main__":
    unittest.main()
