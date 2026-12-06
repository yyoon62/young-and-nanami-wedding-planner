"""Import parsed statement rows into a COPY of the accounts database (dry run unless --apply).

Rules (see the review notes in the project handoff):
  * Only statements that reconcile are used. Anything else aborts the whole run.
  * Rows reuse the account's existing SimpleFIN `source` (the views only show rows joined to source_links),
    with a distinct deterministic tx_id ("pdf:..."), so re-running is a no-op.
  * A statement row is skipped when an already-stored row has the same amount within MATCH_DAYS; only the
    missing rows are added. Unmatched stored rows are reported, never changed.
  * Coverage is only widened back to --since when the statements overlap or touch the existing window.
  * The target must be a copy: the live database paths are refused.
Prints counts and totals only; never descriptions.
"""
import argparse
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys

import pdf_ally, pdf_amex, pdf_bofa, pdf_bofa_card
from transactions import _merchant, _midnight, install_transactions

MATCH_DAYS = 4
LIVE = [Path.home() / ".local/share/planner-accounts/accounts.sqlite3"]
# (statement folder, parser kind) -> dashboard account suffix. Ally PDFs hold two accounts.
SOURCES = [("bofa/adv-plus-9006", "bofa", {"": "9006"}),
           ("bofa/cash-rewards-2091", "card", {"": "2091"}),
           ("amex/platinum-1007", "amex", {"": "1007"}),
           ("ally/grouped-1595-1584", "ally", {"Spending": "1595", "Savings": "1584"})]


def _text(path):
    return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout


def load(root, since):
    """-> ({last4: [Tx]}, [problem strings]). Rows before `since` are dropped."""
    rows, problems = {}, []
    for folder, kind, accounts in SOURCES:
        for pdf in sorted((root / folder).glob("*.pdf")):
            try:
                text = _text(pdf)
                if kind == "ally":
                    parsed = [(accounts[a.product.split()[0]], a.rows, a.reconciles) for a in pdf_ally.parse(text)]
                else:
                    s = {"bofa": pdf_bofa, "card": pdf_bofa_card, "amex": pdf_amex}[kind].parse(text)
                    parsed = [(accounts[""], s.rows, s.reconciles)]
            except (ValueError, KeyError) as e:
                problems.append(f"{folder}/{pdf.name}: {e}")
                continue
            for last4, tx_rows, ok in parsed:
                if not ok:
                    problems.append(f"{folder}/{pdf.name} ({last4}): does not reconcile")
                rows.setdefault(last4, []).extend(r for r in tx_rows if r.posted >= since)
    return rows, problems


def _tx_id(account, tx, seq):
    key = f"{account}|{tx.posted}|{tx.amount}|{tx.description}|{seq}"
    return "pdf:" + hashlib.sha256(key.encode()).hexdigest()[:40]


def plan(db, rows):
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
        seen, new, matched = Counter(), [], 0
        for tx in sorted(txs, key=lambda t: (t.posted, str(t.amount), t.description)):
            seq = seen[(tx.posted, tx.amount, tx.description)]
            seen[(tx.posted, tx.amount, tx.description)] += 1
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
                          stored_unmatched=len(leftovers), first=lo, last=hi)
    return out


def apply(db, plans, since):
    with db:
        for p in plans.values():
            db.executemany("""INSERT INTO account_transactions (account_id, tx_id, source, posted_date, pending_date,
                amount, currency, description, payee, merchant, pending, pending_active, category)
                VALUES (?,?,?,?,NULL,?,?,?,'',?,0,0,'') ON CONFLICT(account_id,tx_id) DO NOTHING""",
                [(p["account"], _tx_id(p["account"], tx, seq), p["source"], str(tx.posted), str(tx.amount), p["currency"],
                  tx.description[:512], _merchant(tx.description)) for tx, seq in p["new"]])
            cov = db.execute("SELECT start_at, end_at, revision FROM transaction_coverage WHERE source=?", (p["source"],)).fetchone()
            if cov and p["last"] >= date.fromtimestamp(cov[0]) - timedelta(days=1) and _midnight(since) < cov[0]:
                db.execute("UPDATE transaction_coverage SET start_at=?, revision=revision+1 WHERE source=?",
                           (_midnight(since), p["source"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, type=Path, help="a COPY of the accounts database")
    ap.add_argument("--statements", type=Path, default=Path.home() / "private-statements")
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 1, 1))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if a.db.resolve() in [p.resolve() for p in LIVE]:
        raise SystemExit("refusing to touch the live database; pass a copy")
    rows, problems = load(a.statements, a.since)
    if problems:
        print("\n".join(problems))
        raise SystemExit("aborting: fix the statements above first")
    db = sqlite3.connect(a.db)
    install_transactions(db)
    plans = plan(db, rows)
    for last4, p in sorted(plans.items()):
        inc = sum(t.amount for t, _ in p["new"] if t.amount > 0)
        out = sum(t.amount for t, _ in p["new"] if t.amount < 0)
        print(f"({last4}) {p['first']}..{p['last']}: statement rows {len(p['new']) + p['matched']}, already stored {p['matched']}, "
              f"to add {len(p['new'])} (in {inc}, out {out}); stored rows with no statement match: {p['stored_unmatched']}")
    if a.apply:
        apply(db, plans, a.since)
        print("applied to", a.db)
    else:
        print("dry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()
