"""Fictional BofA checking text: parsing, continuation lines, and the balance self-check."""
from datetime import date
from decimal import Decimal
import unittest

from pdf_bofa import parse

TEXT = """\
Your Adv Plus Banking
for February 26, 2026 to March 27, 2026
Beginning balance on February 26, 2026                                      $1,000.00
Deposits and other additions                                                  500.00
Ending balance on March 27, 2026                                            $1,370.50

Deposits and other additions
Date           Description                                                                                  Amount

03/01/26       ACME CORP DES:PAYROLL ID:123 INDN:Pat Doe CO ID:999                                       1,500.00
Total deposits and other additions                                                                          $1,500.00

Other subtractions
03/10/26       CARD ISSUER DES:ACH PMT            ID:A1 INDN:Pat Doe            CO ID:55                      -128.57
               WEB
                                                                                    continued on the next page
03/16/26       CORNER STORE 03/14 PURCHASE                                                                 -1.00
"""


class Parse(unittest.TestCase):
    def test_rows_dates_signs_and_continuations(self):
        s = parse(TEXT)
        self.assertEqual([r.amount for r in s.rows], [Decimal("1500.00"), Decimal("-128.57"), Decimal("-1.00")])
        self.assertEqual(s.rows[0].posted, date(2026, 3, 1))
        self.assertTrue(s.rows[1].description.endswith("CO ID:55 WEB"))
        self.assertEqual((s.begin_date, s.end_date), (date(2026, 2, 26), date(2026, 3, 27)))

    def test_reconciles_only_when_the_balances_add_up(self):
        self.assertFalse(parse(TEXT).reconciles)                       # 1000 + 1370.43 != 1370.50
        self.assertTrue(parse(TEXT.replace("1,370.50", "2,370.43")).reconciles)

    def test_missing_summary_is_an_error(self):
        with self.assertRaises(ValueError):
            parse("03/01/26   X   -1.00\n")


if __name__ == "__main__":
    unittest.main()
