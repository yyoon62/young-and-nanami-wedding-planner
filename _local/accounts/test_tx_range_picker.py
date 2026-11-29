"""Month picker (one month or a range), pending shown by default, and the > $500 / > $1,000 list filter."""
from datetime import date
import re
import unittest

from transactions_ui import RouteProblem, render_transactions
from tx_fixture import Fixture, TOKEN, VIEWS, tx


class Picker(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.account("Bank")
        self.add("Bank", tx("a", "2026-10-05", "-40.00", "Oct Shop"), tx("b", "2026-11-05", "-600.00", "Nov Big"),
                 tx("c", "2026-12-05", "-1500.00", "Dec Huge"), tx("d", "2026-12-06", "-20.00", "Dec Small"),
                 tx("p", "2026-12-10", "-12.00", "Coffee Pending", pending=True))
        self.sync(include_pending=True)

    def html(self, q=""):
        return render_transactions(self.db, q, token=TOKEN, allowed_views=VIEWS, today=date(2026, 12, 15))

    def test_a_range_of_months_lists_exactly_those_months(self):
        html = self.html("view=Household&from=2026-10&to=2026-11")
        self.assertIn("Oct Shop", html)
        self.assertIn("Nov Big", html)
        self.assertNotIn("Dec Huge", html)
        self.assertIn("📅 Oct 2026 – Nov 2026", html)
        self.assertIn('class="tx-months on"', html)
        self.assertNotIn('aria-current="page">30d', html)              # no rolling period is lit
        reversed_ = self.html("view=Household&from=2026-11&to=2026-10")   # either order
        self.assertIn("Oct Shop", reversed_)
        self.assertIn("Nov Big", reversed_)

    def test_one_end_alone_is_that_one_month_and_a_month_link_is_a_range_of_one(self):
        html = self.html("view=Household&from=2026-11")
        self.assertIn("Nov Big", html)
        self.assertNotIn("Oct Shop", html)
        self.assertIn("from=2026-11&amp;to=2026-11", self.html("view=Household"))   # the picker's one-click months

    def test_bad_or_huge_ranges_are_refused(self):
        for q in ("from=2026-13", "from=junk&to=2026-01", "from=2000-01&to=2026-11"):
            with self.assertRaises(RouteProblem, msg=q):
                self.html("view=Household&" + q)

    def test_picker_without_a_range_is_closed_and_clean(self):
        html = self.html("view=Household")
        self.assertIn("<summary>📅 Months</summary>", html)
        self.assertNotIn("<details class=\"tx-months\" open", html)
        self.assertNotIn("Clear the month range", html)

    def test_pending_is_shown_by_default_and_the_toggle_hides_it(self):
        self.assertIn("Coffee Pending", self.html("view=Household&month=2026-12"))
        self.assertNotIn("Coffee Pending", self.html("view=Household&month=2026-12&pending=0"))

    def test_larger_than_filters_the_list_only(self):
        every = self.html("view=Household&from=2026-10&to=2026-12")
        over500 = self.html("view=Household&from=2026-10&to=2026-12&min=500")
        over1000 = self.html("view=Household&from=2026-10&to=2026-12&min=1000")
        self.assertIn("Nov Big", over500)
        self.assertIn("Dec Huge", over500)
        self.assertNotIn("Oct Shop", over500)
        self.assertNotIn("Nov Big", over1000)
        self.assertIn("Dec Huge", over1000)
        spend = lambda h: re.search(r"Spending <strong>([^<]*)", h).group(1)
        self.assertEqual(spend(every), spend(over1000))                  # totals never change
        self.assertRegex(over500, r'aria-current="page"[^>]*>&gt; \$500</a>')
        over5000 = self.html("view=Household&from=2026-10&to=2026-12&min=5000")
        self.assertNotIn("Dec Huge", over5000)                           # $1,500 is under both new thresholds
        self.assertRegex(over5000, r'aria-current="page"[^>]*>&gt; \$5,000</a>')
        self.assertIn("&gt; $10,000", self.html("view=Household&from=2026-10&to=2026-12&min=10000"))
        with self.assertRaises(RouteProblem):
            self.html("view=Household&min=750")


if __name__ == "__main__":
    unittest.main()
