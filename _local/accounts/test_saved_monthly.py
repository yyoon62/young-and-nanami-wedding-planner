"""Saved per month (actuals): fictional data only. Reproduces the edge cases the report must survive: a card payment whose
two legs straddle a month edge (pitfall 1), a fixed monthly Zelle misfiled as a transfer in one month (2) and a partial
current month plus months an account has not been synced for (5)."""
from datetime import date
from decimal import Decimal
import unittest

from saved_monthly import analyse, recurring_people_payments, totals_check
from tx_fixture import Fixture, cover, put_row, source_of

TODAY = date(2026, 12, 10)
D = Decimal


def month_days(m):
    return {"1": f"2026-{m:02d}-01", "5": f"2026-{m:02d}-05", "19": f"2026-{m:02d}-19", "last": None}


class Saved(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bank = self.account("Bank", "Checking")
        self.card = self.account("Card", "Credit Card")
        self.src = {"Bank": source_of(self.db, self.bank), "Card": source_of(self.db, self.card)}
        for m in range(7, 12):
            self.put("Bank", f"2026-{m:02d}-05", "2000.00", "ACME PAYROLL 100")
            self.put("Bank", f"2026-{m:02d}-19", "2000.00", "ACME PAYROLL 101")
            self.put("Bank", f"2026-{m:02d}-01", "-1200.00", "Zelle payment to Pat Rent", payee="Pat Rent")
            self.put("Card", f"2026-{m:02d}-12", "-300.00", "FICTIONAL GROCER")
            self.put("Bank", f"2026-{m:02d}-30", "-300.00", "Online card payment 1234")      # the bank leg ...
            nxt = f"2026-{m + 1:02d}-01"
            self.put("Card", nxt, "300.00", "Payment thank you")                              # ... its card leg, next month
            self.put("Bank", f"2026-{m:02d}-20", "2.00", "INTEREST PAID", stamp="Savings & investing")
            self.put("Bank", f"2026-{m:02d}-21", "-500.00", "ACME BROKERAGE TRANSFER", stamp="Savings & investing")
        self.put("Bank", "2026-10-15", "900.00", "TAX REFUND")                                # a one-off credit
        self.misfile("2026-09-01")                                                             # pitfall 2
        self.put("Bank", "2026-12-05", "2000.00", "ACME PAYROLL 102")                          # partial month: no bar
        cover(self.db, "2026-07-01", "2026-12-11")

    def put(self, account, day, amount, description, *, payee="", stamp=None):
        acct = self.bank if account == "Bank" else self.card
        put_row(self.db, acct, self.src[account], "USD", day, amount, description, payee=payee)
        if stamp:
            with self.db:
                self.db.execute("UPDATE account_transactions SET category=? WHERE description=? AND posted_date=?",
                                (stamp, description, day))

    def misfile(self, day):
        with self.db:
            self.db.execute("UPDATE account_transactions SET category='Transfer' WHERE posted_date=? AND description LIKE 'Zelle%'", (day,))

    def result(self, view="Household"):
        self.db.row_factory = None
        return analyse(self.db, view, "USD", TODAY)

    def test_the_partial_current_month_is_never_a_bar(self):
        months = [m["month"] for m in self.result()["months"]]
        self.assertEqual(months, ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"])

    def test_saved_is_regular_pay_minus_real_spending_with_the_parts_apart(self):
        r = self.result()
        aug = next(m for m in r["months"] if m["month"] == "2026-08")
        self.assertEqual((aug["pay"], aug["spending"], aug["saved"]), (D(4000), D(1500), D(2500)))
        self.assertEqual(aug["interest"], D(2))                 # shown, never in the headline
        self.assertEqual(aug["to_investing"], D(500))           # saving, not spending: nothing is subtracted for it
        self.assertEqual(aug["one_offs"], D(0))
        octo = next(m for m in r["months"] if m["month"] == "2026-10")
        self.assertEqual((octo["one_offs"], octo["saved"]), (D(900), D(2500)))   # the refund is outside the headline

    def test_a_categorized_credit_is_a_refund_that_lowers_spending_not_a_one_off(self):
        self.put("Card", "2026-08-20", "-120.00", "FICTIONAL AIRLINE", stamp="Travel")
        self.put("Card", "2026-08-25", "50.00", "FICTIONAL AIRLINE REFUND", stamp="Travel")
        with self.db:
            self.db.execute("UPDATE account_transactions SET category_manual=1 WHERE category='Travel'")
        aug = next(m for m in self.result()["months"] if m["month"] == "2026-08")
        self.assertEqual((aug["spending"], aug["refunds"], aug["one_offs"]), (D(1500 + 120 - 50), D(50), D(0)))
        self.assertEqual(aug["saved"], D(4000) - D(1570))

    def test_card_payment_legs_across_a_month_edge_net_out(self):
        r = self.result()
        # Nov 30's bank leg pairs with the card credit on Dec 1, outside the bars' range: still not spending
        for m in r["months"]:
            self.assertEqual(m["spending"], D(1500) if m["month"] != "2026-09" else D(300))   # rent 1200 + grocer 300

    def test_monthly_bars_sum_to_the_whole_period_total(self):
        credits, snap_credits, spending, snap_spending = totals_check(self.result())
        self.assertEqual((credits, spending), (snap_credits, snap_spending))
        self.assertEqual(credits, D(20000) + D(900))
        self.assertEqual(spending, D(5 * 1500) - D(1200))                           # September's rent is the misfiled one

    def test_a_recurring_zelle_misfiled_as_a_transfer_is_flagged(self):
        found = self.result()["recurring_people"]
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["misfiled"] and found[0]["mixed"])
        self.assertEqual((found[0]["months"], found[0]["typical"]), (5, D(1200)))
        sep = next(m for m in self.result()["months"] if m["month"] == "2026-09")
        self.assertEqual(sep["spending"], D(300))            # the misfiled rent silently vanished from spending

    def test_months_an_account_was_not_synced_for_are_not_covered(self):
        with self.db:
            from transactions import _midnight
            self.db.execute("UPDATE transaction_coverage SET start_at=? WHERE account_id=?",
                            (_midnight(date(2026, 9, 1)), self.card))
        r = self.result()
        self.assertEqual(r["uncovered"], ["2026-07", "2026-08"])
        self.assertIsNone(next(m for m in r["months"] if m["month"] == "2026-08")["median3"])

    def test_medians_use_only_covered_months(self):
        r = self.result()
        last = r["months"][-1]
        self.assertEqual(last["median3"], D(2500))
        self.assertIsNone(last["median12"])                       # 5 months < the 6 needed: the 3-month one is "typical"
        self.assertEqual(r["typical"], D(2500))

    def test_one_view_is_a_subset_and_a_person_without_rows_is_empty(self):
        self.assertTrue(self.result("Nanami")["empty"] or all(m["pay"] == 0 for m in self.result("Nanami")["months"]))

    def test_the_page_states_the_definition_lists_gaps_and_has_a_text_twin(self):
        from saved_monthly_html import render
        html = render(self.result(), "through 2026-12-10 (0 days old)")
        for text in ("Saved per month (actuals)", "regular pay − real spending", "Not related to the house-plan page",
                     "Recurring payments to people", "lands in a transfer-like category", "<table>", "2026-11",
                     "Saved w/o AI-guessed rows", "Not fully covered"):
            self.assertIn(text, html)
        self.assertNotIn("2026-12</td>", html)                        # the partial month has no row either
        self.assertNotIn("Monthly saving", html)                      # never the planner's metric name

    def test_the_analysis_never_writes(self):
        before = self.db.total_changes
        self.result()
        self.assertEqual(self.db.total_changes, before)


if __name__ == "__main__":
    unittest.main()
