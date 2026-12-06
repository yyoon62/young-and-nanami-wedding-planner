"""Fictional Ally combined statement: two accounts, wrapped descriptions, and the per-row running balance."""
from datetime import date
from decimal import Decimal
import unittest

from pdf_ally import parse

TEXT = """\
                 Product: Spending Account                             Account Ownership: Joint
                 Beginning Balance, as of 02/19/2026       $100.00   Days In Statement Period      28
                 Ending Balance, as of 03/18/2026          $180.00

                 Activity
                 Date           Description                                     Credits              Debits                          Balance
                 02/19/2026     Beginning Balance                                                                                  $100.00
                 02/20/2026     Check Card Purchase                                $0.00             -$20.00                        $80.00
                                CORNER STORE
                                NEW YORK, NY, US
                 02/25/2026     Direct Deposit                                   $100.00              -$0.00                        $180.00
                                ACME PAYROLL

                 Product: Savings Account                              Account Ownership: Joint
                 Beginning Balance, as of 02/19/2026       $1,000.00   Days In Statement Period      28
                 Ending Balance, as of 03/18/2026          $1,000.50
                 03/18/2026     Interest Paid                                      $0.50              -$0.00                       $1,000.50
"""


class Parse(unittest.TestCase):
    def test_two_accounts_signs_and_wrapped_text(self):
        spending, savings = parse(TEXT)
        self.assertEqual([r.amount for r in spending.rows], [Decimal("-20.00"), Decimal("100.00")])
        self.assertTrue(spending.rows[0].description.endswith("CORNER STORE NEW YORK, NY, US"))
        self.assertEqual(savings.rows[0].posted, date(2026, 3, 18))
        self.assertTrue(spending.reconciles and savings.reconciles)

    def test_a_wrong_running_balance_fails_the_check(self):
        spending, _ = parse(TEXT.replace("$80.00", "$81.00"))
        self.assertFalse(spending.reconciles)

    def test_no_accounts_is_an_error(self):
        with self.assertRaises(ValueError):
            parse("nothing here")


if __name__ == "__main__":
    unittest.main()
