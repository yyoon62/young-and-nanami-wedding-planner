"""Parse an Ally combined statement (Spending + Savings in one PDF; pdftotext -layout output).

Each activity row carries a running balance, so every row is checked, not just the month:
previous balance + credit - debit must equal the printed balance, and the last balance must equal
the summary's ending balance. Amounts are cash-flow signed (deposits positive).
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import re

from pdf_bofa import Tx

PRODUCT = re.compile(r"^\s*Product:\s+(.+?)\s{2,}")
BEGIN = re.compile(r"Beginning Balance, as of (\d{2})/(\d{2})/(\d{4})\s+(-?)\$([\d,]+\.\d\d)")
END = re.compile(r"Ending Balance, as of (\d{2})/(\d{2})/(\d{4})\s+(-?)\$([\d,]+\.\d\d)")
ROW = re.compile(r"^\s*(\d{2})/(\d{2})/(\d{4})\s+(.+?)\s+(-?)\$([\d,]+\.\d\d)\s+(-?)\$([\d,]+\.\d\d)\s+(-?)\$([\d,]+\.\d\d)\s*$")


def _d(sign, digits):
    value = Decimal(digits.replace(",", ""))
    return -value if sign == "-" else value


@dataclass
class Account:
    product: str
    begin: Decimal = None
    end: Decimal = None
    end_date: date = None
    rows: list = field(default_factory=list)
    balances: list = field(default_factory=list)
    reconciles: bool = True


def parse(text):
    accounts, current, last = [], None, None
    for line in text.splitlines():
        if (m := PRODUCT.match(line)):
            current = Account(m[1])
            accounts.append(current)
            last = None
        elif current is None:
            continue
        elif (m := BEGIN.search(line)) and current.begin is None:
            current.begin = _d(m[4], m[5])
        elif (m := END.search(line)):
            current.end, current.end_date = _d(m[4], m[5]), date(int(m[3]), int(m[1]), int(m[2]))
        elif (m := ROW.match(line)):
            amount = _d(m[5], m[6]) + _d(m[7], m[8])  # credit column positive, debit column negative
            last = Tx(date(int(m[3]), int(m[1]), int(m[2])), m[4].strip(), amount)
            current.rows.append(last)
            current.balances.append(_d(m[9], m[10]))
        elif last and line.strip():
            last.description += " " + " ".join(line.split())
        else:
            last = None
    for a in accounts:
        if a.begin is None or a.end is None:
            raise ValueError(f"{a.product}: summary balances not found")
        running = a.begin
        a.reconciles = all((running := running + r.amount) == b for r, b in zip(a.rows, a.balances)) \
            and running == a.end
    if not accounts:
        raise ValueError("no account sections found")
    return accounts
