"""A credit with a spending category offsets that spending (card refund, reimbursement); everything else stays money in."""
from datetime import date
from decimal import Decimal
import unittest

from tx_fixture import Fixture, cover, put_row, source_of
from tx_periods import suggest_monthly
from transactions import monthly_snapshot

D = Decimal


class Refunds(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.acct = self.account("Checking")
        self.src = source_of(self.db, self.acct)

    def put(self, day, amount, description, category=None, manual=True):
        put_row(self.db, self.acct, self.src, "USD", day, amount, description)
        if category:
            with self.db:
                self.db.execute("UPDATE account_transactions SET category=?, category_manual=? WHERE description=? AND posted_date=?",
                                (category, manual, description, day))

    def totals(self, month="2026-10"):
        return monthly_snapshot(self.db, month, "Household").totals["USD"]

    def test_a_categorized_credit_lowers_spending_not_income(self):
        self.put("2026-10-05", "-100.00", "AIRLINE FARE", "Travel")
        self.put("2026-10-09", "40.00", "AIRLINE REFUND", "Travel")
        t = self.totals()
        self.assertEqual((t.credits, t.spending, t.net), (D(0), D(60), D(-60)))
        self.assertEqual(t.category_spending, {"Travel": D(60)})

    def test_an_uncategorized_credit_and_an_income_credit_stay_money_in(self):
        self.put("2026-10-05", "-100.00", "SHOP", "Shopping")
        self.put("2026-10-06", "500.00", "SOMEONE SENT MONEY")
        self.put("2026-10-07", "1000.00", "EMPLOYER", "Income")
        t = self.totals()
        self.assertEqual((t.credits, t.spending, t.net), (D(1500), D(100), D(1400)))

    def test_a_refund_bigger_than_the_categorys_spending_never_makes_a_negative_bar(self):
        self.put("2026-10-05", "-10.00", "CAFE", "Dining")
        self.put("2026-10-09", "30.00", "HOTEL REFUND", "Travel")
        t = self.totals()
        self.assertEqual(t.category_spending, {"Dining": D(10)})
        self.assertEqual((t.credits, t.net), (D(0), D(20)))
        self.assertTrue(all(v > 0 for v in t.category_spending.values()))

    def test_a_saved_stamp_counts_as_a_refund_but_no_category_does_not(self):
        self.put("2026-10-05", "-100.00", "SHOP", "Shopping")
        self.put("2026-10-09", "40.00", "MYSTERY CREDIT", "Travel", manual=False)    # a stamp, not a choice by you or a rule
        stamp = self.totals()
        self.assertEqual(stamp.credits, D(0))                                          # a saved stamp does count
        with self.db:
            self.db.execute("UPDATE account_transactions SET category='' WHERE description='MYSTERY CREDIT'")
        self.assertEqual(self.totals().credits, D(40))                                 # nothing chosen: money in

    def test_refund_rows_are_marked_and_the_click_through_counts_them_as_spending(self):
        self.put("2026-10-05", "-100.00", "AIRLINE FARE", "Travel")
        self.put("2026-10-09", "40.00", "AIRLINE REFUND", "Travel")
        rows = {r["description"]: r for r in monthly_snapshot(self.db, "2026-10", "Household").rows}
        self.assertEqual((rows["AIRLINE REFUND"]["refund"], rows["AIRLINE FARE"]["refund"]), (True, False))
        from transactions_ui import _counted
        self.assertEqual([_counted(rows["AIRLINE REFUND"], f) for f in ("in", "out", "net")], [False, True, True])

    def test_the_projection_suggestion_uses_the_same_rule(self):
        for month in ("2026-08", "2026-09", "2026-10"):
            self.put(f"{month}-05", "-300.00", f"AIRLINE FARE {month}", "Travel")
            self.put(f"{month}-09", "60.00", f"AIRLINE REFUND {month}", "Travel")
            self.put(f"{month}-01", "1000.00", f"PAY {month}", "Income")
        cover(self.db, "2026-08-01", "2026-11-01")
        s = suggest_monthly(self.db, "Household", "USD", date(2026, 11, 15))
        self.assertEqual((s.income, s.spending), (D(1000), D(240)))


if __name__ == "__main__":
    unittest.main()
