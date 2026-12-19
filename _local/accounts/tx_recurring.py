"""Recurring charges, found from the transaction history at read time (nothing is stored).

A series is charges from one account/source/currency and one cleaned merchant, at the same amount (one price change
allowed), at a regular gap (weekly, every 2 weeks, monthly, quarterly or yearly). Several series may share a merchant (two Apple
subscriptions at different prices). A merchant-level "Subscriptions" category (from a rule, a saved stamp or the
classifier) only sticks to charges in a series; a one-off charge at that merchant is shown as Shopping instead
(`one_off_category`). A category chosen by hand on a row is never changed.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from tx_categories import clean_merchant, is_transfer_category

SUBSCRIPTIONS, ONE_OFF = "Subscriptions", "Shopping"
# (label, period in days, date tolerance in days, fewest charges, a gap of two periods allowed (one missed charge))
CADENCES = (
    ("weekly", 7, 1, 4, False),
    ("every 2 weeks", 14, 2, 3, False),
    ("monthly", 30.44, 5, 3, True),
    ("quarterly", 91.3, 10, 3, False),
    ("yearly", 365.25, 15, 2, False),
)
SAME_PRICE = Decimal("0.005")       # a subscription charges the same amount each time (0.5% or 5¢ for tax/FX rounding)
SAME_CENTS = Decimal("0.05")
PRICE_STEP = Decimal("0.30")        # ... except one price change of up to 30%, once 3 charges set the price
PENDING_DRIFT = Decimal("0.30")     # a pending charge near the due date, within 30% of the latest amount
MONTH = Decimal("30.44")


@dataclass
class Series:
    key: tuple                  # (account_id, source, currency, cleaned merchant)
    name: str                   # the latest charge's description
    cadence: str
    period: float
    tolerance: int
    rows: list = field(default_factory=list)       # [(date, Decimal amount (positive), row_id)] oldest first

    @property
    def last_date(self):
        return self.rows[-1][0]

    @property
    def amount(self):
        return self.rows[-1][1]

    @property
    def previous_amount(self):
        return self.rows[-2][1]

    @property
    def price_change(self):
        """The latest amount minus the one before (0 when unchanged)."""
        return self.amount - self.previous_amount

    @property
    def next_date(self):
        return self.last_date + timedelta(days=round(self.period))

    def active(self, today):
        """False once a charge is clearly overdue (one period and its tolerance, plus a grace for a missed month)."""
        late = self.tolerance + (round(self.period) if self.cadence == "monthly" else 0)
        return today <= self.next_date + timedelta(days=late)

    @property
    def monthly_cost(self):
        return (self.amount * MONTH / Decimal(str(self.period))).quantize(Decimal("0.01"))

    @property
    def yearly_cost(self):
        return (self.amount * Decimal("365.25") / Decimal(str(self.period))).quantize(Decimal("0.01"))


def _close(a, b, drift):
    return abs(a - b) <= drift * max(a, b)


def _same(a, b):
    return abs(a - b) <= max(SAME_PRICE * max(a, b), SAME_CENTS)


def _fits(gap, period, tolerance, skip):
    if abs(gap - period) <= tolerance:
        return True
    return skip and abs(gap - 2 * period) <= tolerance


def _chain(charges, start, period, tolerance, skip):
    """The longest-reaching chain from `start`: each next charge a period after the last kept one, at a similar
    amount. A charge in between that does not fit (a one-off at the same merchant) is passed over."""
    chain, stepped = [charges[start]], False
    for charge in charges[start + 1:]:
        last = chain[-1]
        gap = (charge[0] - last[0]).days
        if gap > 2 * period + tolerance:
            break
        if not _fits(gap, period, tolerance, skip):
            continue
        if _same(charge[1], last[1]):
            chain.append(charge)
        elif not stepped and len(chain) >= 3 and _close(charge[1], last[1], PRICE_STEP):
            chain.append(charge)
            stepped = True
    return chain


def _crowded(charges, chain):
    """True when the merchant has as many other same-priced charges inside the chain's span as the chain has: a
    daily coffee at one price is not a weekly subscription."""
    taken = {c[2] for c in chain}
    first, last = chain[0][0], chain[-1][0]
    others = sum(1 for c in charges if c[2] not in taken and first <= c[0] <= last
                 and any(_same(c[1], k[1]) for k in chain))
    return others >= len(chain) - 1


def _best(charges):
    """The longest valid chain over all cadences and start points, or None."""
    best = None
    for label, period, tolerance, fewest, skip in CADENCES:
        for start in range(len(charges)):
            chain = _chain(charges, start, period, tolerance, skip)
            if len(chain) < fewest or (len(chain) == 2 and chain[0][1] != chain[1][1]):
                continue                    # two charges only (yearly) must be to the cent
            # Longest wins; on a tie the earlier cadence (the shorter period) is kept.
            if (best is None or len(chain) > len(best[0])) and not _crowded(charges, chain):
                best = (chain, label, period, tolerance)
    return best


def find_series(rows):
    """Series from posted spending rows (dicts with row_id, account_id, source, currency, merchant, description,
    posted_date, amount). Transfers and credits must already be left out by the caller."""
    groups = {}
    for r in rows:
        key = clean_merchant(r["merchant"]) or clean_merchant(r["description"])
        if not key or not r["posted_date"]:
            continue
        try:
            amount = -Decimal(r["amount"])
        except (InvalidOperation, TypeError):
            continue
        if amount <= 0:
            continue
        groups.setdefault((r["account_id"], r["source"], r["currency"], key), []).append(
            (date.fromisoformat(r["posted_date"][:10]), amount, r["row_id"], r["description"] or r["merchant"]))
    found = []
    for key, charges in groups.items():
        charges.sort(key=lambda c: (c[0], c[2]))
        while len(charges) >= 2:
            best = _best(charges)
            if best is None:
                break
            chain, label, period, tolerance = best
            found.append(Series(key, chain[-1][3], label, period, tolerance, [c[:3] for c in chain]))
            taken = {c[2] for c in chain}
            charges = [c for c in charges if c[2] not in taken]
    return found


def load_series(db):
    """Every series in the visible, non-excluded accounts (all owners: a series is a property of the merchant)."""
    cursor = db.execute("""SELECT t.row_id, t.account_id, t.source, t.currency, t.merchant, t.description,
            t.posted_date, t.amount, t.category, t.category_manual
        FROM account_transactions t JOIN accounts a ON a.id=t.account_id
        JOIN source_links l ON l.local=a.id AND l.source=t.source
        WHERE a.excluded=0 AND t.currency=a.currency AND t.pending=0 AND t.is_transfer=0
            AND substr(t.amount,1,1)='-'""")
    columns = [c[0] for c in cursor.description]
    rows = [dict(zip(columns, r)) for r in cursor]
    # A row you marked as a transfer category by hand is not a charge.
    return find_series([r for r in rows if not (r["category_manual"] and is_transfer_category(r["category"]))])


class Recurring:
    """Lookup of series by row and by merchant key."""

    def __init__(self, series):
        self.series = series
        self.by_row = {row_id: s for s in series for _d, _a, row_id in s.rows}
        self.by_key = {}
        for s in series:
            self.by_key.setdefault(s.key, []).append(s)

    def of(self, row):
        """The series a row belongs to, or None. A pending charge belongs to one when it is at the same merchant,
        within 30% of its latest amount and near its next expected date."""
        hit = self.by_row.get(row["row_id"])
        if hit or not row.get("pending"):
            return hit
        key = (row["account_id"], row["source"], row["currency"],
               clean_merchant(row["merchant"]) or clean_merchant(row["description"]))
        try:
            amount = -Decimal(row["amount"])
            day = date.fromisoformat((row["pending_date"] or "")[:10])
        except (InvalidOperation, TypeError, ValueError):
            return None
        for s in self.by_key.get(key, ()):
            if amount > 0 and _close(amount, s.amount, PENDING_DRIFT) and \
                    abs((day - s.next_date).days) <= s.tolerance + 3:
                return s
        return None


def one_off_category(row, category, source, canon):
    """The category to show for a row: Subscriptions from a merchant-level source (rule, saved stamp, classifier) stays
    only on charges in a recurring series; a one-off charge shows as Shopping. A manual choice, a credit, or any other
    category is returned unchanged. Returns (category, True when it was moved)."""
    if source not in ("rule", "stamp", "suggested") or not category or category.casefold() != SUBSCRIPTIONS.casefold():
        return category, False
    if row.get("recurring") is not None:
        return category, False
    try:
        if Decimal(row["amount"]) >= 0:
            return category, False
    except (InvalidOperation, TypeError):
        return category, False
    return canon.get(ONE_OFF.casefold(), ONE_OFF), True
