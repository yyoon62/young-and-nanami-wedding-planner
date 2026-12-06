"""Match statement rows against stored transactions and add only the missing ones (database side).

No PDF parsing and no file access here, so it can run on the Pi from rows sent over ssh (see
deploy/import_statements_apply.py). Rules:
  * Rows reuse the account's existing SimpleFIN `source` (views only show rows joined to source_links),
    with a deterministic tx_id ("pdf:...") so re-running adds nothing.
  * A statement row is skipped when a stored SimpleFIN row has the same amount within MATCH_DAYS; stored rows
    that match nothing are reported, never changed.
  * `transfers` is a set of (last4, "YYYY-MM-DD", "amount") rows to store as manual transfers (not counted as
    income or spending), e.g. equity sale proceeds or a loan payoff.
  * Coverage is only widened back to `since` when the statements overlap or touch the existing window.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import hashlib

from transactions import _merchant, _midnight, utc_date

MATCH_DAYS = 4


@dataclass
class Tx:
    posted: date
    description: str
    amount: Decimal


def _tx_id(account, tx, seq):
    key = f"{account}|{tx.posted}|{tx.amount}|{tx.description}|{seq}"
    return "pdf:" + hashlib.sha256(key.encode()).hexdigest()[:40]


def plan(db, rows, transfers=frozenset()):
    """-> {last4: dict(account, source, currency, new=[(Tx, seq)], matched, stored_unmatched, covered)}"""
    out = {}
    for last4, txs in rows.items():
        found = db.execute("""SELECT a.id, l.source, a.currency FROM accounts a
                              JOIN source_links l ON l.local=a.id WHERE a.nickname LIKE ?""", (f"%({last4})%",)).fetchall()
        if len(found) != 1:
            raise SystemExit(f"account ({last4}): expected exactly one linked account, found {len(found)}")
        account, source, currency = found[0]
        stored = [(date.fromisoformat(d), Decimal(a), tid) for d, a, tid in db.execute(
            """SELECT posted_date, amount, tx_id FROM account_transactions
               WHERE account_id=? AND pending=0 AND posted_date IS NOT NULL""", (account,))]
        done = {tid for _, _, tid in stored}                       # already imported from statements
        unused = [s for s in stored if not s[2].startswith("pdf:")]  # only SimpleFIN rows can "match"
        seen, new, matched, flag_ids = Counter(), [], 0, []
        for tx in sorted(txs, key=lambda t: (t.posted, str(t.amount), t.description)):
            seq = seen[(tx.posted, tx.amount, tx.description)]
            seen[(tx.posted, tx.amount, tx.description)] += 1
            if (last4, str(tx.posted), str(tx.amount)) in transfers:
                flag_ids.append(_tx_id(account, tx, seq))      # only rows we imported ourselves are ever flagged
            if _tx_id(account, tx, seq) in done:
                matched += 1
                continue
            hit = next((s for s in unused if s[1] == tx.amount and abs((s[0] - tx.posted).days) <= MATCH_DAYS), None)
            if hit:
                unused.remove(hit)
                matched += 1
            else:
                new.append((tx, seq))
        lo, hi = (min(t.posted for t in txs), max(t.posted for t in txs)) if txs else (None, None)
        leftovers = [s for s in unused if lo and lo <= s[0] <= hi and not s[2].startswith("pdf:")]
        out[last4] = dict(account=account, source=source, currency=currency, new=new, matched=matched,
                          stored_unmatched=len(leftovers), first=lo, last=hi, flag_ids=flag_ids)
    return out


def apply(db, plans, since):
    with db:
        for p in plans.values():
            db.executemany("""INSERT INTO account_transactions (account_id, tx_id, source, posted_date, pending_date,
                amount, currency, description, payee, merchant, pending, pending_active, category)
                VALUES (?,?,?,?,NULL,?,?,?,'',?,0,0,'') ON CONFLICT(account_id,tx_id) DO NOTHING""",
                [(p["account"], _tx_id(p["account"], tx, seq), p["source"], str(tx.posted), str(tx.amount), p["currency"],
                  tx.description[:512], _merchant(tx.description)) for tx, seq in p["new"]])
            db.executemany("""UPDATE account_transactions SET is_transfer=1, transfer_manual=1
                              WHERE account_id=? AND tx_id=?""",
                           [(p["account"], tid) for tid in p["flag_ids"]])
            cov = db.execute("SELECT start_at, end_at, revision FROM transaction_coverage WHERE source=?", (p["source"],)).fetchone()
            if cov and p["last"] >= utc_date(cov[0]) - timedelta(days=1) and _midnight(since) < cov[0]:
                db.execute("UPDATE transaction_coverage SET start_at=?, revision=revision+1 WHERE source=?",
                           (_midnight(since), p["source"]))


def report(plans):
    """Counts and totals only; never descriptions."""
    lines = []
    for last4, p in sorted(plans.items()):
        inc = sum(t.amount for t, _ in p["new"] if t.amount > 0)
        out = sum(t.amount for t, _ in p["new"] if t.amount < 0)
        lines.append(f"({last4}) {p['first']}..{p['last']}: statement rows {len(p['new']) + p['matched']}, "
                     f"already stored {p['matched']}, to add {len(p['new'])} (in {inc}, out {out}); "
                     f"stored rows with no statement match: {p['stored_unmatched']}; marked transfer: {len(p['flag_ids'])}")
    return lines
