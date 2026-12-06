"""Parse an American Express card statement (pdftotext -layout output).

Each detail section (Payments and Credits, New Charges, Fees, Interest) prints a total; the
statement reconciles when the parsed rows of every section add up to its printed total.
Amounts are returned in cash-flow sign (charges negative, payments/credits positive).
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
import re

from pdf_bofa import Tx

ROW = re.compile(r"^\s*(\d{2})/(\d{2})/(\d{2})\*?\s+(.*?)\s+(-?)\$([\d,]+\.\d\d)\s*⧫?\s*$")
SECTIONS = {"Payments and Credits": "credits", "New Charges": "charges", "Fees": "fees", "Interest Charged": "interest"}
TOTALS = {"Total Payments and Credits": "credits", "Total New Charges": "charges",
          "Total Fees for this Period": "fees", "Total Interest Charged for this Period": "interest"}
# A section header may share its line with the "⧫ - Pay Over Time ..." legend.
HEADER = re.compile(r"^(Payments and Credits|New Charges|Fees|Interest Charged)(?:\s+\u29eb.*)?$")
MONEY = re.compile(r"(-?)\$([\d,]+\.\d\d)")
CLOSING = re.compile(r"Closing Date (\d{2})/(\d{2})/(\d{2})")


@dataclass
class AmexStatement:
    closing: date
    rows: list = field(default_factory=list)
    printed: dict = field(default_factory=dict)  # section -> printed total (statement sign: charges +)
    parsed: dict = field(default_factory=dict)   # section -> sum of parsed rows (statement sign)

    @property
    def reconciles(self):
        return bool(self.printed) and all(self.parsed.get(k, Decimal(0)) == v for k, v in self.printed.items())


def parse(text):
    closing, section = None, None
    rows, parsed, printed = [], {}, {}
    for line in text.splitlines():
        if closing is None and (m := CLOSING.search(line)):
            closing = date(2000 + int(m[3]), int(m[1]), int(m[2]))
        stripped = line.strip()
        label = next((k for k in TOTALS if stripped.startswith(k)), None)
        if label:
            amounts = MONEY.findall(stripped)
            if amounts and label not in printed:
                sign, digits = amounts[-1]
                printed[TOTALS[label]] = Decimal(digits.replace(",", "")) * (-1 if sign else 1)
            continue
        if (m := HEADER.match(stripped)):
            section = SECTIONS[m[1]]
            continue
        if section and (m := ROW.match(line)):
            statement_amount = Decimal(m[6].replace(",", "")) * (-1 if m[5] else 1)
            rows.append(Tx(date(2000 + int(m[3]), int(m[1]), int(m[2])), " ".join(m[4].split()), -statement_amount))
            parsed[section] = parsed.get(section, Decimal(0)) + statement_amount
    if closing is None or not printed:
        raise ValueError("closing date or section totals not found")
    return AmexStatement(closing, rows, printed, parsed)
