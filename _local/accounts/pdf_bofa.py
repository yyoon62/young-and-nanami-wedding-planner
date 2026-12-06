"""Parse a Bank of America *checking* statement (pdftotext -layout output) into transactions.

Pure text in, plain data out: no file, database or network access. Every statement
is self-checking: beginning balance + transactions must equal the ending balance,
otherwise `reconciles` is False and the caller must not import it.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import re

MONTHS = {m: i for i, m in enumerate(
    "January February March April May June July August September October November December".split(), 1)}
TX = re.compile(r"^(\d{2})/(\d{2})/(\d{2})\s+(.*?)\s+(-?[\d,]*\d\.\d\d)\s*$")
BEGIN = re.compile(r"^Beginning balance on (\w+) (\d{1,2}), (\d{4})\s+(-?)\$?([\d,]+\.\d\d)\s*$")
END = re.compile(r"^Ending balance on (\w+) (\d{1,2}), (\d{4})\s+(-?)\$?([\d,]+\.\d\d)\s*$")
NOISE = re.compile(r"continued on the next page|^\s*Page \d+ of \d+|^Date\s+Description|"
                   r"^Total |^Subtotal|^Withdrawals and other|^Deposits and other|^Other subtractions|"
                   r"^ATM and debit|^Checks|^Service fees|^Daily ledger|^Your checking|^YOUNG YOON|"
                   r"^(IMPORTANT|Please see)", re.I)


@dataclass
class Tx:
    posted: date
    description: str
    amount: Decimal  # signed: deposits positive


@dataclass
class Statement:
    begin_date: date
    end_date: date
    begin: Decimal
    end: Decimal
    rows: list = field(default_factory=list)

    @property
    def total(self):
        return sum((r.amount for r in self.rows), Decimal(0))

    @property
    def reconciles(self):
        return self.begin + self.total == self.end


def _money(sign, digits):
    value = Decimal(digits.replace(",", ""))
    return -value if sign == "-" else value


def _day(month, day, year):
    return date(int(year), MONTHS[month], int(day))


def parse(text):
    """Return a Statement; raises ValueError if the summary box is missing."""
    begin = end = None
    rows = []
    last = None  # the transaction a following indented line may continue
    for line in text.splitlines():
        if (m := BEGIN.match(line)):
            begin = (_day(m[1], m[2], m[3]), _money(m[4], m[5]))
        elif (m := END.match(line)):
            end = (_day(m[1], m[2], m[3]), _money(m[4], m[5]))
        elif (m := TX.match(line)):
            mm, dd, yy, desc, amount = m.groups()
            last = Tx(date(2000 + int(yy), int(mm), int(dd)), " ".join(desc.split()),
                      Decimal(amount.replace(",", "")))
            rows.append(last)
        elif last and line.startswith("  ") and line.strip() and not NOISE.search(line):
            last.description += " " + " ".join(line.split())
        else:
            last = None
    if not begin or not end:
        raise ValueError("statement summary (beginning/ending balance) not found")
    return Statement(begin[0], end[0], begin[1], end[1], rows)
