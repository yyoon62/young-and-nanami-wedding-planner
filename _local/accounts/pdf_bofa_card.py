"""Parse a Bank of America *credit card* statement (pdftotext -layout output).

Amounts are returned in cash-flow sign (purchases negative, payments/refunds positive) so rows
line up with `pdf_bofa.Tx`. The statement self-check is: previous balance + charges - credits == new balance.
"""
from datetime import date
from decimal import Decimal
import re

from pdf_bofa import Tx, _money

ROW = re.compile(r"^\s*(\d{2})/(\d{2})\s+(\d{2})/(\d{2})\s+(.*?)\s+\d{4}\s+\d{4}\s+(-?[\d,]*\d\.\d\d)\s*$")
PREV = re.compile(r"^Previous Balance\s+(-?)\$?([\d,]+\.\d\d)\s*$")
NEW = re.compile(r"New Balance Total\s+(-?)\$?([\d,]+\.\d\d)\s*$")
CLOSE = re.compile(r"^Statement Closing Date\s+(\d{2})/(\d{2})/(\d{4})\s*$")


class CardStatement:
    def __init__(self, closing, previous, new, rows):
        self.closing, self.previous, self.new, self.rows = closing, previous, new, rows

    @property
    def total(self):
        return sum((r.amount for r in self.rows), Decimal(0))

    @property
    def reconciles(self):
        # rows are cash-flow signed, balances are amount owed: owed grows when cash flow is negative.
        return self.previous - self.total == self.new


def _when(month, day, closing):
    year = closing.year - (1 if month > closing.month else 0)
    return date(year, month, day)


def parse(text):
    previous = new = closing = None
    raw = []
    for line in text.splitlines():
        if (m := PREV.match(line)):
            previous = _money(m[1], m[2])
        elif (m := CLOSE.match(line)):
            closing = date(int(m[3]), int(m[1]), int(m[2]))
        elif (m := NEW.search(line)) and new is None:
            new = _money(m[1], m[2])
        elif (m := ROW.match(line)):
            raw.append(m)
    if previous is None or new is None or closing is None:
        raise ValueError("statement summary (previous/new balance, closing date) not found")
    rows = [Tx(_when(int(m[3]), int(m[4]), closing), " ".join(m[5].split()),
               -Decimal(m[6].replace(",", ""))) for m in raw]
    return CardStatement(closing, previous, new, rows)
