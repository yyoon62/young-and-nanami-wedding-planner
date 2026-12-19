"""Recurring charges: series detection, and Subscriptions only on charges that recur (one-offs show as Shopping)."""
from datetime import date
from decimal import Decimal
import unittest

from tx_fixture import Fixture, put_row, source_of
from transactions import monthly_snapshot
from tx_recurring import find_series

D = Decimal


def rows(*charges, account=1, merchant="NETFLIX"):
    return [dict(row_id=i, account_id=account, source="s", currency="USD", merchant=merchant, description=merchant,
                 posted_date=day, amount=amount) for i, (day, amount) in enumerate(charges, 1)]


class Detect(unittest.TestCase):
    def test_monthly_series_with_a_price_rise(self):
        found = find_series(rows(("2026-06-03", "-15.49"), ("2026-07-03", "-15.49"), ("2026-08-03", "-15.49"),
                                 ("2026-09-02", "-17.99")))
        self.assertEqual(len(found), 1)
        s = found[0]
        self.assertEqual((s.cadence, len(s.rows), s.amount), ("monthly", 4, D("17.99")))
        self.assertEqual(s.price_change, D("2.50"))
        self.assertEqual(s.next_date, date(2026, 10, 2))

    def test_a_daily_same_price_purchase_is_not_weekly(self):
        self.assertEqual(find_series(rows(*((f"2026-09-{d:02d}", "-4.50") for d in range(1, 29)), merchant="CAFE")), [])

    def test_similar_but_different_amounts_are_not_a_series(self):
        self.assertEqual(find_series(rows(("2026-07-03", "-64.35"), ("2026-08-03", "-64.84"), ("2026-09-03", "-63.10"))), [])

    def test_two_charges_are_not_a_monthly_series(self):
        self.assertEqual(find_series(rows(("2026-08-03", "-9.99"), ("2026-09-03", "-9.99"))), [])

    def test_a_one_off_between_monthly_charges_is_left_out(self):
        found = find_series(rows(("2026-07-05", "-2.99"), ("2026-07-19", "-3.49"), ("2026-08-05", "-2.99"),
                                 ("2026-09-05", "-2.99")))
        self.assertEqual([r[2] for r in found[0].rows], [1, 3, 4])

    def test_two_subscriptions_at_one_merchant(self):
        found = find_series(rows(("2026-07-01", "-2.99"), ("2026-07-10", "-10.99"), ("2026-08-01", "-2.99"),
                                 ("2026-08-10", "-10.99"), ("2026-09-01", "-2.99"), ("2026-09-10", "-10.99"),
                                 merchant="APPLE.COM BILL"))
        self.assertEqual(sorted(s.amount for s in found), [D("2.99"), D("10.99")])

    def test_yearly_needs_a_near_equal_amount(self):
        self.assertEqual(find_series(rows(("2025-03-10", "-99.00"), ("2026-03-11", "-99.00")))[0].cadence, "yearly")
        self.assertEqual(find_series(rows(("2025-03-10", "-99.00"), ("2026-03-11", "-99.50"))), [])

    def test_irregular_shopping_is_not_a_series(self):
        self.assertEqual(find_series(rows(("2026-07-02", "-40.00"), ("2026-07-20", "-38.00"),
                                          ("2026-08-30", "-41.00"), ("2026-09-04", "-39.00"))), [])

    def test_a_missed_month_does_not_break_a_monthly_series(self):
        found = find_series(rows(("2026-06-05", "-5.00"), ("2026-07-05", "-5.00"), ("2026-09-05", "-5.00")))
        self.assertEqual(found[0].cadence, "monthly")

    def test_active_until_clearly_overdue(self):
        s = find_series(rows(("2026-07-03", "-9.99"), ("2026-08-03", "-9.99"), ("2026-09-03", "-9.99")))[0]
        self.assertTrue(s.active(date(2026, 10, 20)))
        self.assertFalse(s.active(date(2026, 12, 19)))
        self.assertEqual(s.monthly_cost, D("9.99"))


class Rows(Fixture):
    def setUp(self):
        super().setUp()
        self.acct = self.account("Card")
        self.src = source_of(self.db, self.acct)

    def put(self, day, amount, description):
        put_row(self.db, self.acct, self.src, "USD", day, amount, description)

    def rule(self, description, category):
        from transactions import _merchant
        from tx_categories import clean_merchant
        merchant = _merchant(description)
        with self.db:
            self.db.execute("""INSERT INTO transaction_merchant_rules (account_id, source, currency, merchant, category,
                clean_key) VALUES (?,?,?,?,?,?)""", (self.acct, self.src, "USD", merchant, category, clean_merchant(merchant)))

    def snap(self, month="2026-10"):
        return {r["description"] + r["posted_date"]: r for r in monthly_snapshot(self.db, month, "Household").rows}


class Snapshot(Rows, unittest.TestCase):
    def test_a_subscriptions_rule_sticks_only_to_recurring_charges(self):
        for day in ("2026-08-04", "2026-09-04", "2026-10-04"):
            self.put(day, "-10.99", "APPLE.COM BILL")
        self.put("2026-10-20", "-249.00", "APPLE.COM BILL")              # a one-off purchase at the same merchant
        self.rule("APPLE.COM BILL", "Subscriptions")
        got = self.snap()
        monthly, once = got["APPLE.COM BILL2026-10-04"], got["APPLE.COM BILL2026-10-20"]
        self.assertEqual((monthly["category"], monthly["one_off"]), ("Subscriptions", False))
        self.assertEqual(monthly["recurring"].cadence, "monthly")
        self.assertEqual((once["category"], once["one_off"], once["recurring"]), ("Shopping", True, None))
        totals = monthly_snapshot(self.db, "2026-10", "Household").totals["USD"]
        self.assertEqual(totals.category_spending, {"Subscriptions": D("10.99"), "Shopping": D("249.00")})

    def test_a_manual_subscriptions_choice_is_never_moved(self):
        self.put("2026-10-20", "-49.00", "SOME APP")
        with self.db:
            self.db.execute("UPDATE account_transactions SET category='Subscriptions', category_manual=1")
        row = self.snap()["SOME APP2026-10-20"]
        self.assertEqual((row["category"], row["one_off"]), ("Subscriptions", False))

    def test_other_categories_keep_their_category_and_still_show_as_recurring(self):
        for day in ("2026-08-15", "2026-09-15", "2026-10-15"):
            self.put(day, "-60.00", "CITY GYM")
        self.rule("CITY GYM", "Health")
        row = self.snap()["CITY GYM2026-10-15"]
        self.assertEqual((row["category"], row["recurring"].cadence), ("Health", "monthly"))

    def test_a_refund_keeps_subscriptions(self):
        for day in ("2026-08-04", "2026-09-04", "2026-10-04"):
            self.put(day, "-10.99", "STREAMCO")
        self.put("2026-10-06", "10.99", "STREAMCO")
        self.rule("STREAMCO", "Subscriptions")
        self.assertEqual(self.snap()["STREAMCO2026-10-06"]["category"], "Subscriptions")


class Page(Rows, unittest.TestCase):
    def html(self, q="period=90d"):
        from transactions import VIEWS
        from transactions_ui import render_transactions
        return render_transactions(self.db, q, token="t" * 32, allowed_views=VIEWS, today=date(2026, 10, 28))

    def setUp(self):
        super().setUp()
        for day in ("2026-08-04", "2026-09-04", "2026-10-04"):
            self.put(day, "-10.99", "APPLE.COM BILL")
        for day in ("2026-05-02", "2026-06-02", "2026-07-02"):
            self.put(day, "-8.00", "OLDSTREAM")                          # stopped after July
        self.put("2026-10-20", "-249.00", "APPLE.COM BILL")
        self.put("2026-10-21", "-30.00", "BOOKSHOP")
        self.rule("APPLE.COM BILL", "Subscriptions")

    def test_rows_carry_a_recurring_mark_and_the_one_off_says_why(self):
        html = self.html()
        self.assertEqual(html.count("🔁 monthly</span>"), 3)
        self.assertIn("one-off charge: this merchant is Subscriptions", html)

    def test_the_recurring_filter_lists_only_repeat_charges(self):
        html = self.html("period=90d&rec=1")
        table = html.split("<h2>Transactions</h2>", 1)[1]
        self.assertNotIn("BOOKSHOP", table)
        self.assertNotIn("$249.00", table)
        self.assertIn("Showing 🔁 recurring charges only", html)

    def test_the_panel_lists_active_first_with_the_monthly_total(self):
        html = self.html()
        panel = html.split('<details class="tx-recurring">', 1)[1].split("</details>", 1)[0]
        self.assertIn("1 active · about $10.99/mo", panel)
        self.assertLess(panel.index("APPLE.COM BILL"), panel.index("OLDSTREAM"))
        self.assertIn("next ~2026-11-03", panel)
        self.assertIn("stopped? last 2026-07-02", panel)
        self.assertNotIn("BOOKSHOP", panel)


if __name__ == "__main__":
    unittest.main()
