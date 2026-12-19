"""Credits that pay for part of a subscription (a card's Walmart+ credit, its digital-entertainment credit, a refund),
so the Subscriptions page can say what you really pay after them, and whether a subscription is worth keeping.

Credits are positive rows in the transactions. Only rows that look like a subscription credit are picked up (a known
program below, or a service we name with credit / refund / rebate in the text); a hotel or dining credit is not one.
A credit applies to one service ("Walmart+ credit" pays for Walmart+) or to a whole category (the digital entertainment
credit pays for any streaming, news or audio subscription), so the page compares it with the cost of what it can pay for.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from tx_recurring import known_name

# (pattern, label, services it pays for, categories it pays for). First match wins; services win over categories.
PROGRAMS = (
    (r"walmart\+?\W*credit|walmart plus.*credit", "Walmart+ credit", ("Walmart+",), ()),
    (r"digital entertainment", "Digital entertainment credit", (), ("Streaming", "News & reading", "Music & audio")),
    (r"uber\W*(one|cash)\W*credit|uber one.*(credit|refund)", "Uber One credit", ("Uber One",), ()),
)
GENERIC = re.compile(r"credit|refund|rebate|reimburs")
MONTH_DAYS = 30.44
LOOKBACK_DAYS = 400


@dataclass
class Program:
    label: str
    services: tuple
    groups: tuple
    currency: str
    accounts: set = field(default_factory=set)       # the cards the credit landed on
    rows: list = field(default_factory=list)        # [(date, Decimal amount)] oldest first

    @property
    def last(self):
        return self.rows[-1]

    def per_month(self, today):
        """What it pays a month: the latest amount when it came in at least 3 of the last 6 months, else a twelfth of
        the last year's total (an occasional refund is spread out, not assumed monthly)."""
        recent = {d.strftime("%Y-%m") for d, _a in self.rows if d >= today - timedelta(days=183)}
        if len(recent) >= 3:
            return self.last[1]
        total = sum(a for d, a in self.rows if d >= today - timedelta(days=365))
        return (total / 12).quantize(Decimal("0.01"))

    def applies_to(self, item):
        """A card credit pays for charges on that same card."""
        if item.series.key[0] not in self.accounts:
            return False
        if self.services:
            return item.service in self.services
        return item.group in self.groups


def _program_of(text):
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    for pattern, label, services, groups in PROGRAMS:
        if re.search(pattern, folded):
            return label, services, groups
    name = known_name(folded)
    if name and GENERIC.search(folded):
        return f"{name} refund or credit", (name,), ()
    return None


def load(db, view, today):
    """Subscription credits visible in `view` over the last ~13 months: [Program] with their rows."""
    cursor = db.execute("""SELECT t.posted_date, t.amount, t.currency, t.description, t.merchant, a.owner, t.account_id
        FROM account_transactions t JOIN accounts a ON a.id=t.account_id
        WHERE a.excluded=0 AND t.pending=0 AND substr(t.amount,1,1) NOT IN ('-','0') AND t.posted_date>=?
        ORDER BY t.posted_date""", ((today - timedelta(days=LOOKBACK_DAYS)).isoformat(),))
    found = {}
    for posted, amount, currency, description, merchant, owner, account in cursor:
        if view != "Household" and owner not in (view, "Joint"):
            continue
        match = _program_of(f"{description} {merchant}")
        if not match:
            continue
        try:
            value = Decimal(amount)
        except InvalidOperation:
            continue
        label, services, groups = match
        program = found.setdefault((label, currency), Program(label, services, groups, currency))
        program.accounts.add(account)
        program.rows.append((date.fromisoformat(posted[:10]), value))
    return sorted(found.values(), key=lambda p: (-p.per_month(today), p.label))
