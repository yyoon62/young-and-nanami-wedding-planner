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
import re
import sqlite3
import unicodedata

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
PRICE_STEP = Decimal("0.30")        # ... except one price change of up to 30%, once 2 charges set the price (then 2 must follow)
PENDING_DRIFT = Decimal("0.30")     # a pending charge near the due date, within 30% of the latest amount
PER_YEAR = {"weekly": Decimal("365.25") / 7, "every 2 weeks": Decimal("365.25") / 14, "monthly": Decimal(12),
            "quarterly": Decimal(4), "yearly": Decimal(1)}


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
        return self.rows[-2][1] if len(self.rows) > 1 else self.rows[-1][1]       # a subscription added by hand has one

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
    def yearly_cost(self):
        return (self.amount * PER_YEAR[self.cadence]).quantize(Decimal("0.01"))

    @property
    def monthly_cost(self):
        return (self.amount * PER_YEAR[self.cadence] / 12).quantize(Decimal("0.01"))


def merchant_key(row):
    """The merchant a charge belongs to: its cleaned name. For a known service whose statement text drifts (a different
    town, reference or word each month: 'walmart+ member walmart.com ar' / '... bentonville ar') only the first word
    counts, so its charges still group into one series (as Apple's already do: its key is just 'apple'). Names of one
    word are never changed, and services whose price differs still split into separate series by amount."""
    key = clean_merchant(row["merchant"]) or clean_merchant(row["description"])
    words = key.split()
    known = known_name(key) or known_name(row["description"] or "")       # cleaning drops the + of Walmart+
    return words[0] if len(words) > 1 and known else key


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
        elif not stepped and len(chain) >= 2 and _close(charge[1], last[1], PRICE_STEP):
            chain.append(charge)
            stepped = True
    return chain


def _step_ok(chain):
    """A price change is fine after 3 or more charges at the old price; after only 2 it needs 2 at the new price too (a
    plan that went up once: 12.99, 12.99, 14.99, 14.99), so one odd charge is not taken for a price rise."""
    for k in range(1, len(chain)):
        if not _same(chain[k][1], chain[k - 1][1]):
            return k >= 3 or len(chain) - k >= 2
    return True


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
            if len(chain) < fewest or not _step_ok(chain) or (len(chain) == 2 and chain[0][1] != chain[1][1]):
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
        key = merchant_key(r)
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


def spending_rows(db):
    """Every posted charge in the visible, non-excluded accounts (transfers left out): what series are found in."""
    cursor = db.execute("""SELECT t.row_id, t.account_id, t.source, t.currency, t.merchant, t.description,
            t.posted_date, t.amount, t.category, t.category_manual
        FROM account_transactions t JOIN accounts a ON a.id=t.account_id
        JOIN source_links l ON l.local=a.id AND l.source=t.source
        WHERE a.excluded=0 AND t.currency=a.currency AND t.pending=0 AND t.is_transfer=0
            AND substr(t.amount,1,1)='-'""")
    columns = [c[0] for c in cursor.description]
    rows = [dict(zip(columns, r)) for r in cursor]
    # A row you marked as a transfer category by hand is not a charge.
    return [r for r in rows if not (r["category_manual"] and is_transfer_category(r["category"]))]


def load_series(db):
    """Every series in the visible, non-excluded accounts (all owners: a series is a property of the merchant)."""
    return find_series(spending_rows(db))


def charges_by_key(rows):
    """{series key: [(date, amount, row_id)] oldest first}: every charge at that merchant, in the pattern or not."""
    groups = {}
    for r in rows:
        key = merchant_key(r)
        try:
            amount = -Decimal(r["amount"])
            if key and r["posted_date"] and amount > 0:
                groups.setdefault((r["account_id"], r["source"], r["currency"], key), []).append(
                    (date.fromisoformat(r["posted_date"][:10]), amount, r["row_id"]))
        except (InvalidOperation, TypeError, ValueError):
            continue
    for charges in groups.values():
        charges.sort(key=lambda c: (c[0], c[2]))
    return groups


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
               merchant_key(row))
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
    """The category to show for a row: Subscriptions from a merchant-level source (rule, saved stamp, built-in default, classifier) stays
    only on charges in a recurring series; a one-off charge shows as Shopping. A manual choice, a credit, or any other
    category is returned unchanged. Returns (category, True when it was moved)."""
    if source not in ("rule", "stamp", "default", "suggested") or not category or category.casefold() != SUBSCRIPTIONS.casefold():
        return category, False
    if row.get("recurring") is not None:
        return category, False
    try:
        if Decimal(row["amount"]) >= 0:
            return category, False
    except (InvalidOperation, TypeError):
        return category, False
    return canon.get(ONE_OFF.casefold(), ONE_OFF), True


# ---------------------------------------------------------------- names and your labels (the Subscriptions tab)
# Well-known services, matched on the description text (casefolded). First match wins; order specific ones first.
KNOWN = (
    (r"netflix", "Netflix"), (r"spotify", "Spotify"), (r"hulu", "Hulu"), (r"disney ?plus|disney\+|disneyplus", "Disney+"),
    (r"\bhbo\b|hbo ?max|\bmax\.com", "Max"), (r"peacock", "Peacock"), (r"paramount", "Paramount+"),
    (r"youtube|google \*?yt", "YouTube Premium"), (r"apple ?tv", "Apple TV+"), (r"apple ?music", "Apple Music"),
    (r"icloud", "iCloud+"), (r"apple\.com|itunes", "Apple (App Store / iCloud)"),
    (r"google ?one|google \*?storage", "Google One"), (r"google \*?play", "Google Play"),
    (r"prime ?video", "Prime Video"), (r"amazon prime|amzn prime|prime membership", "Amazon Prime"),
    (r"kindle unl", "Kindle Unlimited"), (r"audible", "Audible"), (r"crunchyroll", "Crunchyroll"),
    (r"nytimes|ny ?times|new york times", "New York Times"), (r"\bwsj\b|wall street j", "Wall Street Journal"),
    (r"washington ?post|washpost", "Washington Post"), (r"economist", "The Economist"), (r"substack", "Substack"),
    (r"patreon", "Patreon"), (r"openai|chatgpt", "ChatGPT"), (r"anthropic|claude\.ai", "Claude"),
    (r"github", "GitHub"), (r"adobe", "Adobe"), (r"microsoft|msft|xbox", "Microsoft"), (r"dropbox", "Dropbox"),
    (r"nord ?vpn", "NordVPN"), (r"express ?vpn", "ExpressVPN"), (r"proton ?(?:vpn|mail|one)|protonvpn", "Proton"),
    (r"1password", "1Password"), (r"notion", "Notion"), (r"duolingo", "Duolingo"), (r"headspace", "Headspace"),
    (r"\bcalm\b", "Calm"), (r"peloton", "Peloton"), (r"strava", "Strava"), (r"classpass", "ClassPass"),
    (r"equinox", "Equinox"), (r"planet ?fitness", "Planet Fitness"), (r"playstation|sony ?ie|\bpsn\b", "PlayStation Plus"),
    (r"nintendo", "Nintendo"), (r"steam", "Steam"), (r"t-?mobile", "T-Mobile"), (r"verizon", "Verizon"),
    (r"\bat ?& ?t\b|\batt\b", "AT&T"), (r"mint ?mobile", "Mint Mobile"), (r"google ?fi\b", "Google Fi"),
    (r"spectrum", "Spectrum"), (r"xfinity|comcast", "Xfinity"), (r"zoom\.us|\bzoom\b", "Zoom"),
    (r"linkedin", "LinkedIn"), (r"uber\W*one", "Uber One"), (r"dashpass|doordash", "DoorDash"),
    (r"instacart", "Instacart+"), (r"costco", "Costco membership"), (r"walmart\+|walmart plus", "Walmart+"),
)
_KNOWN = tuple((re.compile(pattern), name) for pattern, name in KNOWN)
NAME_MAX, NOTE_MAX = 40, 120
KINDS = ("auto", "sub", "other")

# The Subscriptions tab's own categories (not the transaction categories): what the money buys. Order = display order.
GROUPS = (
    ("Streaming", "🎬"), ("Music & audio", "🎧"), ("Cloud & storage", "☁️"), ("Software & AI", "💻"),
    ("News & reading", "📰"), ("Fitness & wellness", "🏋️"), ("Gaming", "🎮"), ("Phone & internet", "📱"),
    ("Shopping & delivery", "📦"), ("Housing & utilities", "🏠"), ("Insurance", "🛡️"), ("Security & VPN", "🔒"), ("Other", "🔁"),
)
GROUP_EMOJI = dict(GROUPS)
KNOWN_GROUP = {
    "Netflix": "Streaming", "Hulu": "Streaming", "Disney+": "Streaming", "Max": "Streaming", "Peacock": "Streaming",
    "Paramount+": "Streaming", "YouTube Premium": "Streaming", "Apple TV+": "Streaming", "Prime Video": "Streaming",
    "Crunchyroll": "Streaming", "Spotify": "Music & audio", "Apple Music": "Music & audio", "Audible": "Music & audio",
    "iCloud+": "Cloud & storage", "Apple (App Store / iCloud)": "Cloud & storage", "Google One": "Cloud & storage",
    "Dropbox": "Cloud & storage", "Google Play": "Software & AI", "ChatGPT": "Software & AI", "Claude": "Software & AI",
    "GitHub": "Software & AI", "Adobe": "Software & AI", "Microsoft": "Software & AI", "1Password": "Security & VPN",
    "Notion": "Software & AI", "NordVPN": "Security & VPN", "ExpressVPN": "Security & VPN",
    "Proton": "Security & VPN", "Zoom": "Software & AI", "Duolingo": "Software & AI", "LinkedIn": "Software & AI",
    "Kindle Unlimited": "News & reading", "New York Times": "News & reading", "Wall Street Journal": "News & reading",
    "Washington Post": "News & reading", "The Economist": "News & reading", "Substack": "News & reading",
    "Patreon": "News & reading", "Headspace": "Fitness & wellness", "Calm": "Fitness & wellness",
    "Peloton": "Fitness & wellness", "Strava": "Fitness & wellness", "ClassPass": "Fitness & wellness",
    "Equinox": "Fitness & wellness", "Planet Fitness": "Fitness & wellness", "PlayStation Plus": "Gaming",
    "Nintendo": "Gaming", "Steam": "Gaming", "T-Mobile": "Phone & internet", "Verizon": "Phone & internet",
    "AT&T": "Phone & internet", "Mint Mobile": "Phone & internet", "Google Fi": "Phone & internet",
    "Spectrum": "Phone & internet", "Xfinity": "Phone & internet", "Amazon Prime": "Shopping & delivery",
    "Uber One": "Shopping & delivery", "DoorDash": "Shopping & delivery", "Instacart+": "Shopping & delivery",
    "Costco membership": "Shopping & delivery", "Walmart+": "Shopping & delivery",
}
# A few services get their own emoji; everything else shows its category's.
SERVICE_EMOJI = {"Netflix": "🍿", "Spotify": "🎵", "Apple Music": "🎵", "YouTube Premium": "▶️", "iCloud+": "☁️",
                 "Amazon Prime": "📦", "Audible": "🎧", "ChatGPT": "🤖", "Claude": "🤖", "GitHub": "🐙",
                 "PlayStation Plus": "🎮", "Nintendo": "🕹️", "Peloton": "🚴", "Duolingo": "🦉", "Uber One": "🚗",
                 "DoorDash": "🥡", "Costco membership": "🛒", "New York Times": "🗞️", "Dropbox": "📦"}
# Transaction category -> group, for charges that are not a well-known service (rent, insurance, a phone bill…).
CATEGORY_GROUP = {"housing": "Housing & utilities", "utilities": "Housing & utilities", "insurance": "Insurance",
                  "health": "Fitness & wellness", "personal care": "Fitness & wellness", "entertainment": "Streaming",
                  "education": "Software & AI"}


def known_name(text):
    """A well-known service's name for a description, or ''."""
    folded = unicodedata.normalize("NFKC", text or "").casefold()
    return next((name for pattern, name in _KNOWN if pattern.search(folded)), "")


def guess_group(name, category=""):
    """Your category for a charge before you pick one: its known service's, else from its transaction category."""
    return KNOWN_GROUP.get(name) or CATEGORY_GROUP.get((category or "").casefold(), "Other")


def guessed_name(series):
    """The name to show before you give one: a well-known service, else the cleaned merchant in title case."""
    if series.key[3].startswith("manual-"):
        return series.name                                       # added by hand: the name you gave it
    return known_name(series.name) or known_name(series.key[3]) or series.key[3].title()


def install(db):
    """Your names, notes and 'is this a subscription' choices, per merchant series and price (additive, idempotent)."""
    db.execute("""CREATE TABLE IF NOT EXISTS subscription_labels (
        account_id INTEGER NOT NULL, source TEXT NOT NULL, currency TEXT NOT NULL, clean_key TEXT NOT NULL,
        amount TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'auto' CHECK(kind IN ('auto','sub','other')),
        PRIMARY KEY(account_id, source, currency, clean_key, amount))""")
    if "grp" not in {r[1] for r in db.execute("PRAGMA table_info(subscription_labels)")}:
        db.execute("ALTER TABLE subscription_labels ADD COLUMN grp TEXT NOT NULL DEFAULT ''")
    if "cancelled_on" not in {r[1] for r in db.execute("PRAGMA table_info(subscription_labels)")}:
        db.execute("ALTER TABLE subscription_labels ADD COLUMN cancelled_on TEXT NOT NULL DEFAULT ''")
    if "still_paying" not in {r[1] for r in db.execute("PRAGMA table_info(subscription_labels)")}:
        db.execute("ALTER TABLE subscription_labels ADD COLUMN still_paying INTEGER NOT NULL DEFAULT 0")
    db.execute("""CREATE TABLE IF NOT EXISTS manual_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL, currency TEXT NOT NULL,
        name TEXT NOT NULL, amount TEXT NOT NULL, cadence TEXT NOT NULL, last_date TEXT NOT NULL,
        grp TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '')""")


def load_labels(db):
    """{(account, source, currency, key): [(Decimal amount, name, note, kind, group, cancelled_on, still_paying)]}; empty before install."""
    found = {}
    try:
        cursor = db.execute("SELECT account_id, source, currency, clean_key, amount, name, note, kind, grp, cancelled_on, still_paying FROM subscription_labels")
    except sqlite3.OperationalError:
        return found
    for account, source, currency, key, amount, name, note, kind, group, cancelled, still in cursor:
        found.setdefault((account, source, currency, key), []).append(
            (Decimal(amount), name, note, kind, group, cancelled, bool(still)))
    return found


def label_of(series, labels):
    """Your label for a series: the one saved at any price the series has charged (so a price change keeps it)."""
    amounts = {a for _d, a, _r in series.rows}
    hits = [item for item in labels.get(series.key, ()) if item[0] in amounts]
    if not hits:
        return None
    return max(hits, key=lambda item: item[0] == series.amount)       # the current price's label first


def clean_text(value, limit):
    """Printable single-line text up to `limit` characters; ValueError otherwise."""
    if not isinstance(value, str):
        raise ValueError("text")
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if len(value) > limit or not value.isprintable():
        raise ValueError("text")
    return value


def save_label(db, series, *, name, note, kind, group="", cancelled_on="", still_paying=False):
    """Store your label at the series' current price (older labels of the same series are replaced)."""
    if kind not in KINDS or (group and group not in GROUP_EMOJI):
        raise ValueError("kind")
    name, note = clean_text(name, NAME_MAX), clean_text(note, NOTE_MAX)
    if cancelled_on:
        try:
            date.fromisoformat(cancelled_on)
        except ValueError:
            raise ValueError("cancelled") from None
    account, source, currency, key = series.key
    amounts = sorted({str(a) for _d, a, _r in series.rows})
    db.execute(f"""DELETE FROM subscription_labels WHERE account_id=? AND source=? AND currency=? AND clean_key=?
                   AND amount IN ({",".join("?" * len(amounts))})""", (account, source, currency, key, *amounts))
    still = 1 if still_paying and not cancelled_on else 0          # cancelling wins over keeping
    if name or note or group or cancelled_on or still or kind != "auto":
        db.execute("""INSERT INTO subscription_labels (account_id, source, currency, clean_key, amount, name, note, kind, grp, cancelled_on, still_paying)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                   (account, source, currency, key, str(series.amount), name, note, kind, group, cancelled_on, still))


# ---------------------------------------------------------------- subscriptions you add by hand (an annual one, say)
MANUAL_BASE = 10 ** 12            # a hand-added subscription's "row id" on the page: MANUAL_BASE + its id
CADENCE_OF = {label: (period, tolerance) for label, period, tolerance, _few, _skip in CADENCES}
MAX_AMOUNT = Decimal("1000000")


def manual_series(row):
    """The Series of one manual_subscriptions row (a dict-like): its one known charge, at its cadence."""
    period, tolerance = CADENCE_OF[row["cadence"]]
    anchor = MANUAL_BASE + row["id"]
    return Series((row["account_id"], "", row["currency"], f"manual-{row['id']}"), row["name"], row["cadence"], period,
                  tolerance, [(date.fromisoformat(row["last_date"]), Decimal(row["amount"]), anchor)])


def load_manual(db):
    """[(Series, account dict)] for every subscription added by hand, on accounts that are still visible."""
    try:
        cursor = db.execute("""SELECT m.id, m.account_id, m.currency, m.name, m.amount, m.cadence, m.last_date, m.grp, m.note,
                a.nickname, a.owner FROM manual_subscriptions m JOIN accounts a ON a.id=m.account_id WHERE a.excluded=0
                ORDER BY m.id""")
    except sqlite3.OperationalError:
        return []
    columns = [c[0] for c in cursor.description]
    out = []
    for values in cursor:
        row = dict(zip(columns, values))
        out.append((manual_series(row), row))
    return out


def add_manual(db, *, account_id, name, amount, cadence, last_date, group="", note="", today=None):
    """Validate and store one. Returns its id; ValueError(code) with code in name/amount/cadence/date/card/group/note."""
    today = today or date.today()
    try:
        name = clean_text(name, NAME_MAX)
        note = clean_text(note, NOTE_MAX)
    except ValueError:
        raise ValueError("name") from None
    if not name:
        raise ValueError("name")
    try:
        value = Decimal(str(amount).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        raise ValueError("amount") from None
    if not value.is_finite() or value <= 0 or value >= MAX_AMOUNT:
        raise ValueError("amount")
    value = value.quantize(Decimal("0.01"))
    if cadence not in CADENCE_OF:
        raise ValueError("cadence")
    try:
        day = date.fromisoformat(last_date)
    except (TypeError, ValueError):
        raise ValueError("date") from None
    if not (date(2015, 1, 1) <= day <= today):
        raise ValueError("date")
    if group and group not in GROUP_EMOJI:
        raise ValueError("group")
    account = db.execute("SELECT id, currency FROM accounts WHERE id=? AND excluded=0", (account_id,)).fetchone()
    if account is None:
        raise ValueError("card")
    cursor = db.execute("""INSERT INTO manual_subscriptions (account_id, currency, name, amount, cadence, last_date, grp, note)
                           VALUES (?,?,?,?,?,?,?,?)""", (account[0], account[1], name, str(value), cadence, day.isoformat(), group, note))
    return cursor.lastrowid


def delete_manual(db, manual_id):
    db.execute("DELETE FROM manual_subscriptions WHERE id=?", (manual_id,))
    db.execute("DELETE FROM subscription_labels WHERE clean_key=?", (f"manual-{manual_id}",))
