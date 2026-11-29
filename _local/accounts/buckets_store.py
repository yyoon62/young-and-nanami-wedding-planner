"""Buckets (L34): savings goals laid over the REAL accounts. No money moves and no new bank accounts.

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

NAME_MAX = 40
NOTE_MAX = 80
LIMIT = 48                     # active + archived buckets per currency: cards, not a ledger app
MAX_AMOUNT = Decimal("1e12")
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


def months_between(start, end_month):
    """Whole months from `start` (a date) to the month 'YYYY-MM' (same month = 0, last month = -1)."""
    y, m = map(int, end_month.split("-"))
    return (y - start.year) * 12 + (m - start.month)


# ---------------------------------------------------------------- reading
def all_buckets(db, currency=None):
    sql = """SELECT id, name, emoji, owner, currency, target, target_month, mode, account_id, archived, created_at
             FROM buckets""" + (" WHERE currency=?" if currency else "") + " ORDER BY archived, target_month = '', target_month, lower(name), id"
    keys = ("id", "name", "emoji", "owner", "currency", "target", "target_month", "mode", "account_id", "archived",
            "created_at")
    return [dict(zip(keys, row)) for row in db.execute(sql, (currency,) if currency else ())]


def ledger_totals(db):
    totals = {}
    for bucket_id, amount in db.execute("SELECT bucket_id, amount FROM bucket_moves"):
        totals[bucket_id] = totals.get(bucket_id, Decimal(0)) + Decimal(amount)
    return totals


def recent_moves(db, bucket_id, limit=6):
    return db.execute("SELECT at, amount, kind, note FROM bucket_moves WHERE bucket_id=? ORDER BY at DESC, id DESC LIMIT ?",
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
    return dict(name=name, emoji=emoji, owner=owner, target=str(target), target_month=month, mode=mode,
                account_id=account_id)


def create(db, data, people, places, currency, today):
    if db.execute("SELECT COUNT(*) FROM buckets WHERE currency=?", (currency,)).fetchone()[0] >= LIMIT:
        raise Refused(f"At most {LIMIT} buckets here; delete a finished one first.", "limit")
    f = _fields(db, data, people, places, currency)
    start = (data.get("start") or "").strip()
    start = clean_amount(start, places, "start", allow_zero=True) if start and f["mode"] == "share" else Decimal(0)
    now = _now()
    bucket_id = db.execute("""INSERT INTO buckets (name, emoji, owner, currency, target, target_month, mode, account_id,
        archived, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,0,?,?)""",
                           (f["name"], f["emoji"], f["owner"], currency, f["target"], f["target_month"], f["mode"],
                            f["account_id"], now, now)).lastrowid
    if start:
        _move(db, bucket_id, start, "add", "Already set aside", today)
    return bucket_id


def edit(db, bucket_id, data, people, places, currency):
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        raise Refused("That bucket no longer exists.", "gone")
    f = _fields(db, data, people, places, currency, bucket_id=bucket_id)
    db.execute("""UPDATE buckets SET name=?, emoji=?, owner=?, target=?, target_month=?, mode=?, account_id=?, updated_at=?
                  WHERE id=?""", (f["name"], f["emoji"], f["owner"], f["target"], f["target_month"], f["mode"],
                                   f["account_id"], _now(), bucket_id))


def _move(db, bucket_id, amount, kind, note, today):
    db.execute("INSERT INTO bucket_moves (bucket_id, at, amount, kind, note, created_at) VALUES (?,?,?,?,?,?)",
               (bucket_id, today.isoformat(), str(amount), kind, note, _now()))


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


def set_archived(db, bucket_id, currency, archived):
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        raise Refused("That bucket no longer exists.", "gone")
    if not archived and bucket["account_id"]:
        # Restoring must not break the whole/share rules that held while it was archived.
        _check_account(db, bucket["account_id"], bucket["mode"], currency, bucket_id=bucket_id)
    db.execute("UPDATE buckets SET archived=?, updated_at=? WHERE id=?", (1 if archived else 0, _now(), bucket_id))


def delete(db, bucket_id, currency):
    """Only a finished (archived) bucket can be deleted, so a stray tap never removes a live goal."""
    bucket = get(db, bucket_id)
    if bucket is None or bucket["currency"] != currency:
        return
    if not bucket["archived"]:
        raise Refused("Move it to Done first.", "active")
    db.execute("DELETE FROM bucket_moves WHERE bucket_id=?", (bucket_id,))
    db.execute("DELETE FROM buckets WHERE id=?", (bucket_id,))


def today_month(today: date):
    return f"{today.year:04d}-{today.month:02d}"
