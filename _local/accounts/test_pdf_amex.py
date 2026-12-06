"""Fictional Amex text: section totals, sign flip, and the fee header that shares a line with the legend."""
from datetime import date
from decimal import Decimal
import unittest

from pdf_amex import parse

TEXT = """\
  Closing Date 04/17/26                                  Account Ending 5-00000
 Payments and Credits
03/20/26*  PAYMENT RECEIVED - THANK YOU                                           -$100.00
Total Payments and Credits                                   $0.00      -$100.00      -$100.00
 New Charges
03/25/26   CORNER STORE NEW YORK NY                                               $40.00
04/02/26   COFFEE SHOP NEW YORK NY                                                $10.50 ⧫
Total New Charges                                            $0.00       $50.50       $50.50
 Fees  ⧫ - Pay Over Time and/or Cash Advance activity
04/17/26   ANNUAL FEE                                                            $895.00 ⧫
Total Fees for this Period                                                       $895.00
"""


class Parse(unittest.TestCase):
    def test_signs_dates_and_sections(self):
        s = parse(TEXT)
        self.assertEqual([r.amount for r in s.rows],
                         [Decimal("100.00"), Decimal("-40.00"), Decimal("-10.50"), Decimal("-895.00")])
        self.assertEqual(s.rows[0].posted, date(2026, 3, 20))
        self.assertEqual(s.closing, date(2026, 4, 17))
        self.assertTrue(s.reconciles)

    def test_a_missing_row_fails_the_check(self):
        self.assertFalse(parse(TEXT.replace("$40.00\n", "\n")).reconciles)

    def test_no_totals_is_an_error(self):
        with self.assertRaises(ValueError):
            parse("Closing Date 04/17/26\n")


if __name__ == "__main__":
    unittest.main()
