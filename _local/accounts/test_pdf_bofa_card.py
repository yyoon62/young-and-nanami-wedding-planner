"""Fictional BofA card text: year inference across Dec/Jan, sign flip, and the balance self-check."""
from datetime import date
from decimal import Decimal
import unittest

from pdf_bofa_card import parse

TEXT = """\
Account Summary/Payment Information                          New Balance Total                  $150.00
Previous Balance                                $100.00
Payments and Other Credits                     -$100.00
Purchases and Adjustments                       $150.00
Statement Closing Date                         01/13/2026
Transaction   Posting                                                              Reference   Account
12/20         12/21     PAYMENT - THANK YOU                                           1111        2222       -100.00
12/28         12/29     CORNER STORE NEW YORK NY                                      3333        2222        90.00
01/05         01/06     COFFEE SHOP NEW YORK NY                                       4444        2222        60.00
"""


class Parse(unittest.TestCase):
    def test_rows_years_and_signs(self):
        s = parse(TEXT)
        self.assertEqual([r.amount for r in s.rows], [Decimal("100.00"), Decimal("-90.00"), Decimal("-60.00")])
        self.assertEqual([r.posted for r in s.rows], [date(2025, 12, 21), date(2025, 12, 29), date(2026, 1, 6)])
        self.assertEqual(s.closing, date(2026, 1, 13))

    def test_reconciles_only_when_balances_add_up(self):
        self.assertTrue(parse(TEXT).reconciles)
        self.assertFalse(parse(TEXT.replace("$150.00\nPrevious", "$151.00\nPrevious")).reconciles)

    def test_missing_summary_is_an_error(self):
        with self.assertRaises(ValueError):
            parse("12/28  12/29  X  1111  2222  1.00\n")


if __name__ == "__main__":
    unittest.main()
