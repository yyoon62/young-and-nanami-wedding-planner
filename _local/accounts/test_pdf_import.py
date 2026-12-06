"""Fictional statement rows through the importer: matching, idempotence, visibility and coverage."""
from datetime import date
from decimal import Decimal
import unittest

from pdf_bofa import Tx
from stmt_apply import Tx as _unused, apply, plan  # noqa
from transactions import utc_date
from tx_fixture import Fixture, tx


def row(day, amount, text):
    return Tx(date.fromisoformat(day), text, Decimal(amount))


class Import(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.account("Checking (1234)")
        self.add("Checking (1234)", tx("a", "2026-11-03", "-20.00", "CORNER STORE"))
        self.sync()

    def rows(self):
        return {"1234": [row("2026-11-04", "-20.00", "CORNER STORE 11/03"),      # already stored (1 day apart)
                         row("2026-11-05", "-7.50", "COFFEE SHOP"),               # missing
                         row("2026-10-30", "1000.00", "ACME PAYROLL")]}           # missing, older

    def test_matches_stored_rows_and_adds_only_the_missing_ones(self):
        p = plan(self.db, self.rows())["1234"]
        self.assertEqual((p["matched"], [t.description for t, _ in p["new"]]), (1, ["ACME PAYROLL", "COFFEE SHOP"]))

    def test_apply_is_idempotent_and_rows_are_visible_to_the_views(self):
        for _ in range(2):
            apply(self.db, plan(self.db, self.rows()), date(2026, 1, 1))
        count = self.db.execute("SELECT COUNT(*) FROM account_transactions").fetchone()[0]
        self.assertEqual(count, 3)                                              # 1 synced + 2 imported, no duplicates
        self.assertEqual(self.row("COFFEE SHOP")["amount"], "-7.50")           # joined through the account's own link

    def test_coverage_widens_to_since_when_statements_touch_the_window(self):
        before = self.db.execute("SELECT start_at FROM transaction_coverage").fetchone()[0]
        apply(self.db, plan(self.db, self.rows()), date(2026, 1, 1))
        after = self.db.execute("SELECT start_at FROM transaction_coverage").fetchone()[0]
        self.assertLess(after, before)
        self.assertEqual(utc_date(after), date(2026, 1, 1))

    def test_flagged_rows_become_manual_transfers_even_on_a_rerun(self):
        flag = frozenset({("1234", "2026-10-30", "1000.00")})
        for _ in range(2):                                   # the second run finds the row already imported
            apply(self.db, plan(self.db, self.rows(), flag), date(2026, 1, 1))
        flagged = self.db.execute("SELECT is_transfer, transfer_manual FROM account_transactions "
                                  "WHERE description='ACME PAYROLL'").fetchone()
        other = self.db.execute("SELECT is_transfer FROM account_transactions WHERE description='COFFEE SHOP'").fetchone()
        self.assertEqual((flagged, other), ((1, 1), (0,)))
        self.assertEqual(self.row("ACME PAYROLL", "2026-10")["effective_transfer"], True)

    def test_two_accounts_with_the_same_digits_are_refused(self):
        self.account("Savings (1234)")
        with self.assertRaises(SystemExit):
            plan(self.db, self.rows())


if __name__ == "__main__":
    unittest.main()
