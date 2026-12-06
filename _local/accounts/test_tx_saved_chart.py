"""Saved each month on the Transactions page: geometry, honesty (labels, partial months) and the CSP rule."""
from datetime import date
from decimal import Decimal
import re
import unittest

from saved_monthly import analyse, totals_check
from transactions_ui import render_transactions
from transactions import period_snapshot
from tx_fixture import Fixture, TOKEN, VIEWS, cover, put_row, source_of
from tx_saved_chart import chart, compact, section

D = Decimal


def month(key, saved, covered=True, pay=None, spending=None):
    pay = D(pay if pay is not None else max(saved, 0) + 1000)
    spending = D(spending if spending is not None else pay - D(saved))
    return dict(month=key, saved=D(saved), pay=pay, spending=spending, one_offs=D(0), to_investing=D(0), covered=covered, cash_covered=covered)


class Pure(unittest.TestCase):
    def test_compact_labels(self):
        self.assertEqual([compact(D(v), "USD") for v in ("23227.4", "-8664", "850.4", "-999.6", "12000", "0")],
                         ["$23.2k", "-$8.7k", "$850", "-$1k", "$12k", "$0"])
        self.assertEqual(compact(D("-2286"), "EUR"), "-€2.3k")

    def test_up_and_down_columns_around_one_baseline(self):
        svg = chart([month("2026-09", 2000), month("2026-10", -1000), month("2026-11", 500)], "USD")
        self.assertEqual((svg.count('class="sv-up'), svg.count('class="sv-down')), (2, 1))
        self.assertEqual(svg.count('class="sv-zero"'), 1)
        base = float(re.search(r'class="sv-zero" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg).group(1))
        up = float(re.search(r'class="sv-up" d="M[\d.]+,([\d.]+)V', svg).group(1))
        self.assertEqual(up, base)                                  # columns grow from the baseline
        self.assertNotIn("-", re.findall(r'width="([^"]*)"', svg)[0])

    def test_only_the_extremes_and_the_latest_month_get_a_figure(self):
        months = [month(f"2026-{m:02d}", s) for m, s in zip(range(1, 9), (100, 900, -300, 200, 150, 120, 80, 60))]
        svg = chart(months, "USD")
        self.assertEqual(len(re.findall(r'class="sv-val"', svg)), 3)    # best (Feb), worst (Mar), latest (Aug)
        self.assertEqual(len(re.findall(r'class="sv-axis"', svg)), 8)   # every month is named on the axis

    def test_partial_months_are_lighter_and_the_tooltip_says_why(self):
        svg = chart([month("2026-10", 100), month("2026-11", 100, covered=False)], "USD")
        self.assertEqual(svg.count("sv-part"), 1)
        self.assertIn("no synced data for the whole month", svg)
        self.assertEqual(chart([dict(month("2026-10", 100), covered=False, cash_covered=True), month("2026-11", 100)], "USD").count("sv-part"), 0)   # investment gaps do not fade a cash-complete month

    def test_all_zero_months_do_not_divide_by_zero(self):
        self.assertIn("<svg", chart([month("2026-10", 0), month("2026-11", 0)], "USD"))

    def test_the_note_names_the_account_that_makes_months_partial(self):
        analysis = dict(months=[month("2026-10", 100, covered=False), month("2026-11", 100)], empty=False,
                        cash_gaps=[dict(name="Gold Card (1234)", since=date(2026, 11, 1))])
        html = section(analysis, "USD")
        self.assertIn("Gold Card (1234) only has data from Nov 2026", html)

    def test_too_little_history_shows_nothing(self):
        self.assertEqual(section(dict(months=[month("2026-11", 5)], empty=False), "USD"), "")
        self.assertEqual(section(dict(months=[], empty=True), "USD"), "")

    def test_no_inline_styles_and_text_is_escaped(self):
        html = section(dict(months=[month("2026-10", 100), month("2026-11", -50)], empty=False, typical=D(25)), "USD")
        self.assertNotIn("style=", html)
        self.assertNotIn("<script", html)
        self.assertIn("Overspent", html)                              # the down column has its own legend entry
        self.assertIn("<details", html)                               # a table view exists (not colour alone)


class OnThePage(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.acct = self.account("Checking")
        self.src = source_of(self.db, self.acct)

    def put(self, day, amount, description, category=None):
        put_row(self.db, self.acct, self.src, "USD", day, amount, description)
        if category:
            with self.db:
                self.db.execute("UPDATE account_transactions SET category=?, category_manual=1 WHERE description=? AND posted_date=?",
                                (category, description, day))

    def html(self):
        return render_transactions(self.db, "month=2026-11", token=TOKEN, allowed_views=VIEWS, today=date(2026, 12, 15))

    def test_the_section_follows_the_summary_and_matches_the_report(self):
        for m, pay, spend in (("2026-09", "3000.00", "-2000.00"), ("2026-10", "3000.00", "-3500.00"), ("2026-11", "3000.00", "-1000.00")):
            self.put(f"{m}-01", pay, f"EMPLOYER {m}", "Income")
            self.put(f"{m}-10", spend, f"SHOP {m}", "Shopping")
        cover(self.db, "2026-09-01", "2026-12-01")
        html = self.html()
        self.assertIn("Saved each month", html)
        self.assertEqual(len(re.findall(r'class="sv-(?:up|down)', html.split("sv-plot")[1].split("</svg>")[0])), 3)
        report = analyse(self.db, "Household", "USD", date(2026, 12, 15), months_back=12)
        self.assertEqual([m["saved"] for m in report["months"]], [D(1000), D(-500), D(2000)])
        self.assertIn("$2.5k", html.split("<h2>Saved each month</h2>")[1])        # 1000 - 500 + 2000 = 2500 saved in total
        self.assertIn("$2,500.00", html.split("<h2>Saved each month</h2>")[1])    # and the exact figure for screen readers
        self.assertNotIn("style=", html.split("<h2>Saved each month</h2>")[1].split("</section>")[0])

    def test_each_month_reconciles_with_the_summary_card_exactly(self):
        """The two figures a reader sees side by side: card Net == chart Saved + other credits, and the spending is the same."""
        for m, pay, spend in (("2026-08", "3000.00", "-2000.00"), ("2026-09", "3000.00", "-3500.00"), ("2026-10", "3000.00", "-1000.00")):
            self.put(f"{m}-01", pay, f"EMPLOYER {m}", "Income")
            self.put(f"{m}-10", spend, f"SHOP {m}", "Shopping")
        self.put("2026-09-12", "400.00", "SHOP REFUND", "Shopping")          # a refund in a category: lowers spending
        self.put("2026-09-20", "900.00", "TAX REFUND")                       # an uncategorized one-off: not counted in Saved
        self.put("2026-10-05", "-250.00", "FLIGHT", "Travel")
        self.put("2026-10-09", "100.00", "FLIGHT REFUND", "Travel")
        cover(self.db, "2026-08-01", "2026-11-01")
        report = analyse(self.db, "Household", "USD", date(2026, 11, 15), months_back=12)
        for m in report["months"]:
            card = period_snapshot(self.db, date.fromisoformat(m["month"] + "-01"),
                                   date(2026, int(m["month"][5:]) + 1, 1), "Household").totals["USD"]
            self.assertEqual((card.net, card.spending), (m["saved"] + m["one_offs"], m["spending"]), m["month"])
        sep = next(m for m in report["months"] if m["month"] == "2026-09")
        self.assertEqual((sep["spending"], sep["one_offs"], sep["saved"]), (D(3100), D(900), D(-100)))
        credits, snap_credits, spending, snap_spending = totals_check(report)
        self.assertEqual((credits, spending), (snap_credits, snap_spending))   # the report's own whole-period self-check

    def test_a_single_month_of_history_adds_nothing(self):
        self.put("2026-11-01", "3000.00", "EMPLOYER", "Income")
        self.put("2026-11-10", "-100.00", "SHOP", "Shopping")
        cover(self.db, "2026-11-01", "2026-12-01")
        self.assertNotIn("Saved each month", self.html())


if __name__ == "__main__":
    unittest.main()
