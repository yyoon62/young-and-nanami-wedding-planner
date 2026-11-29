"""Buckets (L34): savings goals laid over the REAL accounts. No money moves and no new bank accounts.

Monthly plans (L34 B2): a bucket can have "$X/month". For a part-of-an-account bucket the dashboard credits it on the
1st of every month (dated the 1st, catching up missed months when it next runs, never twice: `bucket_moves.plan_month`
is unique per bucket). The plan starts the month after it is set; a paused, archived or whole-account bucket is not
credited (a whole account's plan only feeds the projected date). Nothing moves at the bank: `plan_shortfalls` compares
each account's real growth (balance history) with the plans drawn from it.

Credit from the real transfer (L34 B3): a plan can instead be credited "when the transfer lands". Each month, the
deposits posted into the bucket's account (bank feed, posted only) form a pool; the account's transfer-credited buckets
take their monthly amount from it in bucket order (whole amounts only, dated the day the pool covered them). A month
with too little closes GRACE_DAYS into the next month and is recorded as a zero "⚠️ no transfer seen" entry, which
the card shows. An account without a bank feed waits (nothing credited, nothing missed).

Two ways to fill a bucket:
  * mode 'account': a whole account IS the bucket (a 529, a "House" savings account); its balance is the account's
    live balance, so the daily sync keeps it current;
  * mode 'share': part of an account is set aside ("$4,000 of the joint savings is the TV"); the balance is the sum of
    a small ledger (`bucket_moves`: add / spend / move / adjust), so the bucket has a history.

An account used whole cannot also carry shares, and only one bucket can use it whole. Archived buckets ("Done") keep
their rows but no longer claim any money. Both tables are plan data, allow-listed in hosted_guard.EXPORT_TABLES
(exported, backed up and restored like `scenarios`). There are no foreign keys: a removed account leaves its buckets
in place, flagged on the tab, and the export can copy tables in any order.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import re
import sqlite3

NAME_MAX = 40
NOTE_MAX = 80
LIMIT = 48                     # active + archived buckets per currency: cards, not a ledger app
MAX_AMOUNT = Decimal("1e12")
CATCH_UP = 24                  # months credited at most in one run (a dashboard switched off for years stays sane)
PLAN_NOTE = "💸 Monthly plan"
MISS_NOTE = "⚠️ No transfer seen"
GRACE_DAYS = 5                 # a month's transfer may post a few days late
CREDIT_BY = ("calendar", "transfer")
MODES = ("share", "account")
KINDS = ("add", "spend", "move", "adjust")
EMOJIS = ("🪣", "🏠", "💍", "🎓", "📺", "🚗", "✈️", "🛟", "👶", "🎁", "💻", "🐶", "🏥", "🛋️")
# key -> (emoji, name): the "New bucket" chips. The name is only a starting point.
PRESETS = {"house": ("🏠", "House"), "wedding": ("💍", "Wedding"), "college": ("🎓", "College fund"),
           "tv": ("📺", "New TV"), "car": ("🚗", "Car"), "trip": ("✈️", "Trip"), "emergency": ("🛟", "Emergency fund"),
           "baby": ("👶", "Baby"), "gifts": ("🎁", "Gifts")}


class Refused(ValueError):
    """A change the user can fix. `code` is what travels in the redirect (never free text: nothing is reflected)."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def install(db):
    """Additive and idempotent; runs inside the accounts schema migration. Creates no rows."""
    db.execute("""CREATE TABLE IF NOT EXISTS buckets (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, emoji TEXT NOT NULL, owner TEXT NOT NULL, currency TEXT NOT NULL,
        target TEXT NOT NULL, target_month TEXT NOT NULL DEFAULT '',
        mode TEXT NOT NULL CHECK(mode IN ('share','account')), account_id INTEGER,
        archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS bucket_moves (
        id INTEGER PRIMARY KEY, bucket_id INTEGER NOT NULL, at TEXT NOT NULL, amount TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('add','spend','move','adjust')), note TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS bucket_moves_bucket ON bucket_moves(bucket_id)")
    have = {r[1] for r in db.execute("PRAGMA table_info(buckets)")}
    for column in ("monthly TEXT NOT NULL DEFAULT ''", "paused INTEGER NOT NULL DEFAULT 0",
                   "credited_through TEXT NOT NULL DEFAULT ''", "credit_by TEXT NOT NULL DEFAULT 'calendar'"):
        if column.split()[0] not in have:
            db.execute(f"ALTER TABLE buckets ADD COLUMN {column}")
    if "plan_month" not in {r[1] for r in db.execute("PRAGMA table_info(bucket_moves)")}:
        db.execute("ALTER TABLE bucket_moves ADD COLUMN plan_month TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS bucket_moves_plan ON bucket_moves(bucket_id, plan_month)
                  WHERE plan_month != ''""")


# ---------------------------------------------------------------- cleaning
def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(raw, limit, code, *, required):
    text = re.sub(r"\s+", " ", raw or "").strip()
    if required and not text:
        raise Refused("Give the bucket a name.", code)
    if len(text) > limit or any(not ch.isprintable() for ch in text):
        raise Refused(f"Up to {limit} characters, no control characters.", code)
    return text


def clean_amount(raw, places, code, *, allow_zero=False):
    """A positive amount as a Decimal string with the currency's places. `$1,234.50` and `1234.5` both work."""
    text = (raw or "").strip().replace(",", "").replace("$", "").replace(" ", "")
    if not re.fullmatch(r"[0-9]{1,13}(?:\.[0-9]{1,4})?", text):
        raise Refused("Type an amount like 1,250 or 1250.50.", code)
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise Refused("Type an amount like 1,250 or 1250.50.", code) from None
    if value != value.quantize(Decimal(1).scaleb(-places)):
        raise Refused(f"Use at most {places} decimal places.", code)
    if value > MAX_AMOUNT or (value <= 0 and not allow_zero):
        raise Refused("Type an amount above zero.", code)
    return value.quantize(Decimal(1).scaleb(-places))


def clean_month(raw, code="month"):
    """'' (no date) or YYYY-MM between 2000 and 2199."""
    text = (raw or "").strip()
    if not text:
        return ""
    if not re.fullmatch(r"(20|21)[0-9]{2}-(0[1-9]|1[0-2])", text):
        raise Refused("Pick a month, or leave it empty.", code)
    return text


def add_months(month, n):
    y, m = map(int, month.split("-"))
    y, m = divmod(y * 12 + m - 1 + n, 12)
    return f"{y:04d}-{m + 1:02d}"


def months_between(start, end_month):
    """Whole months from `start` (a date) to the month 'YYYY-MM' (same month = 0, last month = -1)."""
    y, m = map(int, end_month.split("-"))
    return (y - start.year) * 12 + (m - start.month)


# ---------------------------------------------------------------- reading
def all_buckets(db, currency=None):
    sql = """SELECT id, name, emoji, owner, currency, target, target_month, mode, account_id, archived, created_at,
             monthly, paused, credited_through, credit_by FROM buckets""" + (" WHERE currency=?" if currency else "") + " ORDER BY archived, target_month = '', target_month, lower(name), id"
    keys = ("id", "name", "emoji", "owner", "currency", "target", "target_month", "mode", "account_id", "archived",
            "created_at", "monthly", "paused", "credited_through", "credit_by")
    return [dict(zip(keys, row)) for row in db.execute(sql, (currency,) if currency else ())]


def ledger_totals(db):
    totals = {}
    for bucket_id, amount in db.execute("SELECT bucket_id, amount FROM bucket_moves"):
        totals[bucket_id] = totals.get(bucket_id, Decimal(0)) + Decimal(amount)
    return totals


def recent_moves(db, bucket_id, limit=6):
    return db.execute("SELECT at, amount, kind, note, plan_month FROM bucket_moves WHERE bucket_id=? ORDER BY at DESC, id DESC LIMIT ?",
                      (bucket_id, limit)).fetchall()


def get(db, bucket_id):
    found = [b for b in all_buckets(db) if b["id"] == bucket_id]
    return found[0] if found else None


def _account(db, account_id):
    return db.execute("SELECT id, currency, side FROM accounts WHERE id=?", (account_id,)).fetchone()


# ---------------------------------------------------------------- writing
def _check_account(db, account_id, mode, currency, *, bucket_id=None):
    """The account exists, is an asset in this currency, and the whole/share rules hold."""
    row = _account(db, account_id) if account_id else None
    if row is None or row[2] != "asset":
        raise Refused("Pick the account this money sits in.", "account")
    if row[1] != currency:
        raise Refused("Pick an account in this currency.", "account")
    others = db.execute("SELECT mode FROM buckets WHERE account_id=? AND archived=0 AND id IS NOT ?",
                        (account_id, bucket_id)).fetchall()
    if mode == "account" and others:
        raise Refused("Other buckets already use part of that account; use “Part of an account” instead.", "whole")
    if mode == "share" and any(m == "account" for (m,) in others):
        raise Refused("That account is already a whole bucket; pick another account.", "whole")


def _fields(db, data, people, places, currency, *, bucket_id=None):
    name = clean_text(data.get("name"), NAME_MAX, "name", required=True)
    emoji = data.get("emoji") or "🪣"
    if emoji not in EMOJIS:
        raise Refused("Pick one of the icons.", "emoji")
    owner = data.get("owner") or "Joint"
    if owner not in ("Joint", *people):
        raise Refused("Pick whose bucket this is.", "owner")
    target = clean_amount(data.get("target"), places, "target")
    month = clean_month(data.get("month"))
    mode = data.get("mode") or "share"
    if mode not in MODES:
        raise Refused("Pick how the bucket is filled.", "mode")
    try:
        account_id = int(data.get("account") or 0)
    except ValueError:
        account_id = 0
    _check_account(db, account_id, mode, currency, bucket_id=bucket_id)
    raw = (data.get("monthly") or "").strip()
    monthly = str(clean_amount(raw, places, "monthly")) if raw and raw not in ("0", "0.00") else ""
    credit_by = data.get("credit_by") or "calendar"
    if credit_by not in CREDIT_BY:
        raise Refused("Pick how the plan is credited.", "credit_by")
    if mode != "share" or not monthly:
        credit_by = "calendar"            # a whole account follows its balance; no plan, nothing to credit
    elif credit_by == "transfer" and not has_feed(db, account_id):
        raise Refused("That account has no bank feed, so a transfer cannot be seen; credit on the 1st instead.", "feed")
    return dict(name=name, emoji=emoji, owner=owner, target=str(target), target_month=month, mode=mode,
                account_id=account_id, monthly=monthly, credit_by=credit_by)


def create(db, data, people, places, currency, today):
    if db.execute("SELECT COUNT(*) FROM buckets WHERE currency=?", (currency,)).fetchone()[0] >= LIMIT:
        raise Refused(f"At most {LIMIT} buckets here; delete a finished one first.", "limit")
    f = _fields(db, data, people, places, currency)
    start = (data.get("start") or "").strip()
    start = clean_amount(start, places, "start", allow_zero=True) if start and f["mode"] == "share" else Decimal(0)
    now = _now()
    bucket_id = db.execute("""INSERT INTO buckets (name, emoji, owner, currency, target, target_month, mode, account_id,
        archived, created_at, updated_at, monthly, credited_through, credit_by) VALUES (?,?,?,?,?,?,?,?,0,?,?,?,?,?)""",
                           (f["name"], f["emoji"], f["owner"], currency, f["target"], f["target_month"], f["mode"],
                            f["account_id"], now, now, f["monthly"], today_month(today), f["credit_by"])).lastrowid
    if start:
        _move(db, bucket_id, start, "add", "Already set aside", today)
    return bucket_id


def edit(db, bucket_id, data, people, places, currency, today):
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        raise Refused("That bucket no longer exists.", "gone")
    f = _fields(db, data, people, places, currency, bucket_id=bucket_id)
    # A plan that starts (or switches to part-of-an-account) counts from next month, never backwards.
    restart = (f["monthly"] and not bucket["monthly"]) or (f["mode"] == "share" and bucket["mode"] != "share")
    through = today_month(today) if restart else bucket["credited_through"] or today_month(today)
    db.execute("""UPDATE buckets SET name=?, emoji=?, owner=?, target=?, target_month=?, mode=?, account_id=?, monthly=?,
                  credited_through=?, credit_by=?, updated_at=? WHERE id=?""",
               (f["name"], f["emoji"], f["owner"], f["target"], f["target_month"], f["mode"], f["account_id"],
                f["monthly"], through, f["credit_by"], _now(), bucket_id))


def _move(db, bucket_id, amount, kind, note, today, plan_month=""):
    db.execute("INSERT INTO bucket_moves (bucket_id, at, amount, kind, note, created_at, plan_month) VALUES (?,?,?,?,?,?,?)",
               (bucket_id, today.isoformat(), str(amount), kind, note, _now(), plan_month))


def _active_share(db, bucket_id, currency):
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency or bucket["archived"]:
        raise Refused("That bucket no longer exists.", "gone")
    if bucket["mode"] != "share":
        raise Refused("This bucket follows its account; change the account’s balance instead.", "whole")
    return bucket


def add(db, bucket_id, raw_amount, raw_note, places, currency, today, *, spend=False):
    _active_share(db, bucket_id, currency)
    amount = clean_amount(raw_amount, places, "amount")
    note = clean_text(raw_note, NOTE_MAX, "note", required=False)
    if spend:
        have = ledger_totals(db).get(bucket_id, Decimal(0))
        if amount > have:
            raise Refused("That is more than this bucket holds.", "short")
        amount = -amount
    _move(db, bucket_id, amount, "spend" if spend else "add", note, today)


def move(db, bucket_id, raw_target, raw_amount, places, currency, today):
    source = _active_share(db, bucket_id, currency)
    try:
        target_id = int(raw_target or 0)
    except ValueError:
        target_id = 0
    if target_id == bucket_id:
        raise Refused("Pick another bucket.", "target")
    try:
        target = _active_share(db, target_id, currency)
    except Refused:
        raise Refused("Pick another bucket.", "target") from None
    amount = clean_amount(raw_amount, places, "amount")
    if amount > ledger_totals(db).get(bucket_id, Decimal(0)):
        raise Refused("That is more than this bucket holds.", "short")
    _move(db, bucket_id, -amount, "move", f"to {target['emoji']} {target['name']}"[:NOTE_MAX], today)
    _move(db, target_id, amount, "move", f"from {source['emoji']} {source['name']}"[:NOTE_MAX], today)


def set_archived(db, bucket_id, currency, archived, today):
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        raise Refused("That bucket no longer exists.", "gone")
    if not archived and bucket["account_id"]:
        # Restoring must not break the whole/share rules that held while it was archived.
        _check_account(db, bucket["account_id"], bucket["mode"], currency, bucket_id=bucket_id)
    # Months spent in Done are never credited afterwards.
    db.execute("UPDATE buckets SET archived=?, credited_through=?, updated_at=? WHERE id=?",
               (1 if archived else 0, today_month(today), _now(), bucket_id))


def set_paused(db, bucket_id, currency, paused, today):
    """Pause skips months; resuming starts again next month (the paused months are not caught up)."""
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency or bucket["archived"]:
        raise Refused("That bucket no longer exists.", "gone")
    db.execute("UPDATE buckets SET paused=?, credited_through=?, updated_at=? WHERE id=?",
               (1 if paused else 0, today_month(today), _now(), bucket_id))


def credit_due(db, today):
    """Credit every active, unpaused part-of-an-account plan for each month since it was last credited, up to and
    including this month, dated the 1st. Idempotent (credited_through + the unique plan_month). Returns rows added."""
    now, added = today_month(today), 0
    rows = db.execute("""SELECT id, monthly, credited_through FROM buckets
                         WHERE archived=0 AND paused=0 AND mode='share' AND monthly != '' AND credit_by='calendar'""").fetchall()
    for bucket_id, monthly, through in rows:
        start = add_months(through, 1) if through else now
        months = max(0, months_between(date.fromisoformat(start + "-01"), now) + 1)
        first = add_months(now, -min(months, CATCH_UP) + 1)
        for i in range(min(months, CATCH_UP)):
            month = add_months(first, i)
            label = date.fromisoformat(month + "-01").strftime("%b %Y")
            cur = db.execute("""INSERT OR IGNORE INTO bucket_moves (bucket_id, at, amount, kind, note, created_at, plan_month)
                                VALUES (?,?,?,'add',?,?,?)""",
                             (bucket_id, month + "-01", monthly, f"{PLAN_NOTE} · {label}", _now(), month))
            added += cur.rowcount
        if months:
            db.execute("UPDATE buckets SET credited_through=? WHERE id=?", (now, bucket_id))
    return added + _credit_transfers(db, today)


def has_feed(db, account_id):
    """The account has a bank transaction feed (it has been fetched at least once)."""
    try:
        return bool(db.execute("SELECT 1 FROM transaction_coverage WHERE account_id=? LIMIT 1", (account_id,)).fetchone())
    except sqlite3.OperationalError:
        return False


def _deposits(db, account_id, month):
    nxt = add_months(month, 1)
    return [(day, Decimal(amount)) for day, amount in db.execute(
        """SELECT posted_date, amount FROM account_transactions WHERE account_id=? AND pending=0
           AND posted_date >= ? AND posted_date < ? ORDER BY posted_date, row_id""",
        (account_id, month + "-01", nxt + "-01")) if Decimal(amount) > 0]


def _credit_transfers(db, today):
    """B3: credit transfer-credited plans from the deposits posted into their account, month by month."""
    rows = db.execute("""SELECT id, name, monthly, credited_through, account_id FROM buckets
                         WHERE archived=0 AND paused=0 AND mode='share' AND monthly != '' AND credit_by='transfer'
                         ORDER BY id""").fetchall()
    by_account = {}
    for bucket_id, name, monthly, through, account_id in rows:
        by_account.setdefault(account_id, []).append(dict(id=bucket_id, monthly=Decimal(monthly),
                                                          through=through or today_month(today)))
    now, added = today_month(today), 0
    for account_id, buckets in by_account.items():
        if not has_feed(db, account_id):
            continue                          # no feed: wait, never record a miss we could not have seen
        first = min(add_months(b["through"], 1) for b in buckets)
        span = max(0, months_between(date.fromisoformat(first + "-01"), now) + 1)
        blocked = set()
        for i in range(max(0, span - CATCH_UP), span):
            month = add_months(first, i)
            closes = date.fromisoformat(add_months(month, 1) + "-01").toordinal() + GRACE_DAYS
            closed = today.toordinal() >= closes
            deposits = _deposits(db, account_id, month)
            ids = [b["id"] for b in buckets]
            taken = sum((Decimal(a) for (a,) in db.execute(
                f"""SELECT amount FROM bucket_moves WHERE plan_month=? AND bucket_id IN ({",".join("?" * len(ids))})""",
                (month, *ids))), Decimal(0))
            label = date.fromisoformat(month + "-01").strftime("%b %Y")
            for b in buckets:
                if b["id"] in blocked or b["through"] >= month:
                    continue
                need = taken + b["monthly"]
                running, when = Decimal(0), None
                for day, amount in deposits:
                    running += amount
                    if running >= need:
                        when = day
                        break
                if when:
                    cur = db.execute("""INSERT OR IGNORE INTO bucket_moves (bucket_id, at, amount, kind, note, created_at,
                                        plan_month) VALUES (?,?,?,'add',?,?,?)""",
                                     (b["id"], when, str(b["monthly"]), f"{PLAN_NOTE} · {label} · transfer", _now(), month))
                    added += cur.rowcount
                    taken = need
                elif closed:
                    db.execute("""INSERT OR IGNORE INTO bucket_moves (bucket_id, at, amount, kind, note, created_at,
                                  plan_month) VALUES (?,?,'0','adjust',?,?,?)""",
                               (b["id"], add_months(month, 1) + "-01", f"{MISS_NOTE} · {label}", _now(), month))
                else:
                    blocked.add(b["id"])      # this month is still open: try again on the next run
                    continue
                b["through"] = month
                db.execute("UPDATE buckets SET credited_through=? WHERE id=?", (month, b["id"]))
    return added


def plan_shortfalls(db, today, *, slack=Decimal("0.9")):
    """[(account_id, planned a month, grew a month)] for accounts whose real growth over about the last month is below
    what the running plans drawn from them expect. Only plans that have credited at least once count, and only accounts
    with a balance about a month old to compare with. Growth is scaled to 30.4 days."""
    plans = {}
    for account_id, monthly, bucket_id, mode in db.execute(
            """SELECT account_id, monthly, id, mode FROM buckets
               WHERE archived=0 AND paused=0 AND monthly != '' AND account_id IS NOT NULL"""):
        started = mode == "account" or db.execute(
            "SELECT 1 FROM bucket_moves WHERE bucket_id=? AND plan_month != '' LIMIT 1", (bucket_id,)).fetchone()
        if started:
            plans[account_id] = plans.get(account_id, Decimal(0)) + Decimal(monthly)
    out = []
    for account_id, planned in sorted(plans.items()):
        row = db.execute("SELECT balance, asof FROM accounts WHERE id=? AND side='asset'", (account_id,)).fetchone()
        if row is None:
            continue
        latest_bal, latest = Decimal(row[0]), date.fromisoformat(row[1])
        newest = db.execute("SELECT asof, balance FROM balance_history WHERE account_id=? ORDER BY asof DESC LIMIT 1",
                            (account_id,)).fetchone()
        if newest and date.fromisoformat(newest[0]) > latest:
            latest, latest_bal = date.fromisoformat(newest[0]), Decimal(newest[1])
        cutoff = date.fromordinal(latest.toordinal() - 28).isoformat()
        base = db.execute("""SELECT asof, balance FROM balance_history WHERE account_id=? AND asof <= ?
                             ORDER BY asof DESC LIMIT 1""", (account_id, cutoff)).fetchone()
        if base is None:
            continue
        days = (latest - date.fromisoformat(base[0])).days
        if days <= 0 or days > 75:
            continue
        grew = (latest_bal - Decimal(base[1])) * Decimal("30.4") / days
        if grew < planned * slack:
            out.append((account_id, planned, grew))
    return out


def delete(db, bucket_id, currency, *, confirmed=False):
    """A live bucket needs the explicit confirm (the drawer's "Yes, delete"); a Done one is deleted from the Done list."""
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        return
    if not bucket["archived"] and not confirmed:
        raise Refused("Confirm the delete first.", "active")
    db.execute("DELETE FROM bucket_moves WHERE bucket_id=?", (bucket_id,))
    db.execute("DELETE FROM buckets WHERE id=?", (bucket_id,))


def today_month(today: date):
    return f"{today.year:04d}-{today.month:02d}"
