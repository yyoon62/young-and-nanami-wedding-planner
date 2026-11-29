"""L33 model: parity with the public house-plan page's own JavaScript (golden fixture) and the model's edge cases."""
import json
import unittest
from pathlib import Path

import scenarios

GOLDEN = json.loads((Path(__file__).with_name("scenarios_golden.json")).read_text())
money = lambda n: f"${round(n):,}"


def run(case):
    return scenarios.compute(case["inputs"], case["hz"])


class Parity(unittest.TestCase):
    def test_every_case_matches_the_page_within_a_dollar(self):
        self.assertGreaterEqual(len(GOLDEN), 10)
        for case in GOLDEN:
            with self.subTest(case["name"]):
                model = run(case)
                s = case["scalars"]
                for js, py in (("cash", "cash"), ("housingAtBuy", "housing_at_buy"), ("priceAtBuy", "price_at_buy"),
                               ("loanAtBuy", "loan_at_buy"), ("lowAfter", "low_after"), ("reserve", "reserve")):
                    self.assertAlmostEqual(getattr(model, py), s[js], delta=1, msg=js)
                self.assertEqual(model.low_month, s["lowMonth"])
                for key in ("liquid", "equity", "retire", "total", "save"):
                    for m, expected in zip(case["months"], case[key]):
                        self.assertAlmostEqual(getattr(model, key)[m], expected, delta=1, msg=f"{key}[{m}]")

    def test_events_match_the_page(self):
        for case in GOLDEN:
            with self.subTest(case["name"]):
                model = run(case)
                mine = sorted((m, kind) for m, kind, _, _ in scenarios.events(case["inputs"], model))
                theirs = sorted((e["m"], {"Wedding": "wedding", "House": "house", "Job loss": "job"}.get(e["name"], "child"))
                                for e in case["events"])
                self.assertEqual(mine, theirs)

    def test_page_defaults_reproduce_the_handoff_numbers(self):
        model = scenarios.compute({**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "price": 750000, "wed": 80000}, 120)
        self.assertEqual(round(model.housing_at_buy), 6551)
        self.assertEqual(round(model.cash), 209027)
        self.assertEqual(round(model.low_after), 178043)


class Edges(unittest.TestCase):
    def base(self, **over):
        return {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, **over}

    def test_buy_beyond_horizon_draws_no_purchase(self):
        v = self.base(buym=120)
        model = scenarios.compute(v, 60)
        self.assertEqual(model.equity[60], 0)
        self.assertGreater(model.cash, 0)          # computed at buy time even if past the horizon, like the page

    def test_liquid_goes_negative_and_is_not_clamped(self):
        model = scenarios.compute(self.base(liquid=20000, take=9000, wed=150000), 120)
        self.assertLess(model.low_after, 0)
        self.assertLess(min(model.liquid[:121]), 0)

    def test_no_children_has_no_births(self):
        self.assertEqual(scenarios.compute(self.base(kids=0), 120).births, [])

    def test_two_children_use_the_gap(self):
        self.assertEqual(scenarios.compute(self.base(kids=2, childm=36, gap=30), 120).births, [36, 66])

    def test_pmi_below_twenty_down_then_drops_at_eighty_percent(self):
        with_pmi = scenarios.compute(self.base(down=10, kids=0), 360)
        without = scenarios.compute(self.base(down=20, kids=0), 360)
        self.assertGreater(with_pmi.housing_at_buy, without.housing_at_buy - 1e9)   # sanity
        buy = 24
        before, after = with_pmi.spend[buy], with_pmi.spend[360]
        self.assertGreater(before, 0)
        # once the loan has fallen to 80% of the price the monthly spend loses the PMI line
        month_80 = next(m for m in range(buy, 361) if with_pmi.loan[m] <= 0.8 * with_pmi.price_at_buy)
        pmi = with_pmi.loan_at_buy * 0.005 / 12
        drop = with_pmi.spend[month_80 - 1] - with_pmi.spend[month_80]
        self.assertGreater(drop, pmi * 0.9)

    def test_month_zero_events(self):
        model = scenarios.compute(self.base(wedm=0, buym=0, childm=0), 120)
        self.assertLess(model.liquid[0], 250000 - 80000)


class IncomeChange(unittest.TestCase):
    def base(self, **over):
        return {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "price": 750000, **over}

    def test_for_good_lasts_to_the_end_and_a_negative_loss_is_a_raise(self):
        v = self.base(jobon=1, joblost=5000, jobm=12, jobdur=0)
        model = scenarios.compute(v, 120)
        self.assertEqual(model.take[11], 20000)
        self.assertEqual(model.take[12], 15000)
        self.assertEqual(model.take[360], 15000)
        raise_ = scenarios.compute(self.base(jobon=1, joblost=-3000, jobm=6, jobdur=0), 120)
        self.assertEqual((raise_.take[5], raise_.take[6], raise_.take[300]), (20000, 23000, 23000))

    def test_a_window_still_ends_and_off_changes_nothing(self):
        model = scenarios.compute(self.base(jobon=1, joblost=8000, jobm=30, jobdur=24), 120)
        self.assertEqual((model.take[29], model.take[30], model.take[53], model.take[54]), (20000, 12000, 12000, 20000))
        self.assertEqual(scenarios.compute(self.base(jobon=0, joblost=8000), 120).take[40], 20000)

    def test_event_text_names_the_direction(self):
        v = self.base(jobon=1, joblost=-3000, jobm=12, jobdur=0)
        kinds = [(k, label) for _, k, label, _ in scenarios.events(v, scenarios.compute(v, 120))]
        self.assertIn(("job", "Income change"), kinds)


class SplitReturns(unittest.TestCase):
    def test_retirement_grows_at_its_own_rate_and_defaults_to_seven(self):
        self.assertEqual(scenarios.DEFAULTS["retr"], 7)
        v = {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "kids": 0}
        seven = scenarios.compute(v, 120).retire[120]
        four = scenarios.compute({**v, "retr": 4}, 120).retire[120]
        self.assertGreater(seven, four)
        self.assertAlmostEqual(four, 300000 * (1 + 0.04 / 12) ** 120, delta=1)

    def test_without_retr_the_page_rate_applies_to_both(self):
        v = {k: x for k, x in {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START}.items() if k != "retr"}
        self.assertAlmostEqual(scenarios.compute(v, 120).retire[120], 300000 * (1 + 0.04 / 12) ** 120, delta=1)


class SecondIncomeChange(unittest.TestCase):
    def test_stay_home_then_a_new_job_at_another_pay(self):
        v = {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "price": 750000,
             "jobon": 1, "joblost": 10000, "jobm": 12, "jobdur": 24,        # at home for two years
             "job2on": 1, "job2lost": -3000, "job2m": 36, "job2dur": 0}     # then a better-paid job for good
        take = scenarios.compute(v, 120).take
        self.assertEqual((take[11], take[12], take[35], take[36], take[200]), (20000, 10000, 10000, 23000, 23000))

    def test_overlapping_changes_add_up_and_off_is_inert(self):
        v = {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "jobon": 1, "joblost": 5000, "jobm": 10, "jobdur": 0,
             "job2on": 1, "job2lost": 2000, "job2m": 20, "job2dur": 10}
        take = scenarios.compute(v, 120).take
        self.assertEqual((take[15], take[25], take[30]), (15000, 13000, 15000))
        self.assertEqual(scenarios.compute({**v, "jobon": 0, "job2on": 0}, 120).take[25], 20000)


class Verdict(unittest.TestCase):
    def test_levels_follow_the_page(self):
        v = {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "price": 750000}
        model = scenarios.compute(v, 120)
        self.assertEqual(scenarios.verdict(v, model, money)["level"], 0)
        short = {**v, "liquid": 20000, "take": 9000, "wed": 150000}
        got = scenarios.verdict(short, scenarios.compute(short, 120), money)
        self.assertEqual((got["level"], got["word"]), (2, "Short"))
        self.assertIn("cash runs out", got["sentence"])
        tight = {**v, "price": 2400000, "take": 20000}
        got = scenarios.verdict(tight, scenarios.compute(tight, 120), money)
        self.assertGreaterEqual(got["level"], 1)

    def test_inconsistent_inputs_are_tight(self):
        v = {**scenarios.DEFAULTS, **scenarios.PLACEHOLDER_START, "live": 18000, "price": 750000}
        got = scenarios.verdict(v, scenarios.compute(v, 120), money)
        self.assertGreaterEqual(got["level"], 1)
        self.assertIn("more than your take-home", got["sentence"])


class Normalize(unittest.TestCase):
    def test_unknown_and_garbage_values_are_ignored_and_ranges_clamped(self):
        got = scenarios.normalize({"wed": "abc", "buym": "9999", "kids": "7", "evil": "1", "price": "nan", "down": "-4"})
        self.assertEqual(got["wed"], scenarios.DEFAULTS["wed"])
        self.assertEqual(got["buym"], scenarios.INMAX)
        self.assertEqual(got["kids"], 2)
        self.assertEqual(got["price"], scenarios.DEFAULTS["price"])
        self.assertEqual(got["down"], 0)
        self.assertNotIn("evil", got)

    def test_user_decision_defaults(self):
        d = scenarios.DEFAULTS
        self.assertEqual((d["wed"], d["price"], d["kids"]), (80000, 1200000, 2))
        self.assertEqual((d["wedm"], d["buym"], d["childm"], d["gap"]), (12, 24, 36, 30))


if __name__ == "__main__":
    unittest.main()
