#!/usr/bin/env python3
"""Backfill past balances from a reviewed CSV into balance_history (L19). Stdlib only.

CSV columns: account,asof,balance[,currency]. `account` is an account id or exact nickname;
balances are as printed on the statement (debt = amount owed, positive).

  backfill_history.py --db DB --csv FILE            dry run (writes nothing)
  backfill_history.py --db DB --csv FILE --apply    insert in one transaction
  backfill_history.py --db DB --undo [--apply]      remove only rows tagged 'backfill'

Rows go straight into balance_history (never via `accounts`, whose triggers would move the live balance).
Refused: unknown/ambiguous account, bad date or amount, future date, date on/after the account's live
asof, currency mismatch. An existing row on the same date is skipped unless --overwrite.
"""
import argparse
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import history


def places(currency):
    return 0 if currency in {"JPY", "KRW"} else 2


def plan(db, rows, today=None, overwrite=False):
    """Return (actions, problems). Action: (account_id, asof, balance, currency, side, kind) kind=add|replace|skip."""
    today = today or date.today().isoformat()
    accounts = db.execute("SELECT id, nickname, currency, side, asof FROM accounts").fetchall()
    actions, problems, seen = [], [], set()
    for n, row in enumerate(rows, 2):
        ref = (row.get("account") or "").strip()
        found = [a for a in accounts if str(a[0]) == ref] or [a for a in accounts if a[1] == ref]
        if len(found) != 1:
            problems.append(f"line {n}: {'unknown' if not found else 'ambiguous'} account {ref!r}")
            continue
        acc_id, _, cur, side, live = found[0]
        asof, raw = (row.get("asof") or "").strip(), (row.get("balance") or "").strip().replace(",", "")
        try:
            if date.fromisoformat(asof).isoformat() != asof:
                raise ValueError
        except ValueError:
            problems.append(f"line {n}: bad date {asof!r}")
            continue
        if not re.fullmatch(r"\d{1,15}(?:\.\d{1,4})?", raw, flags=re.ASCII):
            problems.append(f"line {n}: bad amount (nonnegative, no currency symbols)")
            continue
        csv_cur = (row.get("currency") or "").strip().upper()
        if csv_cur and csv_cur != cur:
            problems.append(f"line {n}: currency {csv_cur} does not match account ({cur})")
            continue
        if asof > today:
            problems.append(f"line {n}: {asof} is in the future")
            continue
        if asof >= live:
            problems.append(f"line {n}: {asof} is on/after the account's live date {live}; live data is never overridden")
            continue
        try:
            bal = f"{Decimal(raw):.{places(cur)}f}"
        except InvalidOperation:
            problems.append(f"line {n}: bad amount")
            continue
        if (acc_id, asof) in seen:
            problems.append(f"line {n}: duplicate account/date in the CSV")
            continue
        seen.add((acc_id, asof))
        exists = db.execute("SELECT balance FROM balance_history WHERE account_id=? AND asof=?", (acc_id, asof)).fetchone()
        kind = "add" if not exists else ("replace" if overwrite else "skip")
        if exists and exists[0] == bal and kind == "replace":
            kind = "skip"
        actions.append((acc_id, asof, bal, cur, side, kind))
    return actions, problems


def apply(db, actions, source="backfill"):
    with db:
        for acc_id, asof, bal, cur, side, kind in actions:
            if kind == "skip":
                continue
            db.execute("""INSERT INTO balance_history (account_id, asof, balance, currency, side, source)
                VALUES (?,?,?,?,?,?) ON CONFLICT(account_id, asof) DO UPDATE SET
                balance=excluded.balance, currency=excluded.currency, side=excluded.side, source=excluded.source""",
                       (acc_id, asof, bal, cur, side, source))


SOURCES = ("backfill", "estimate")  # 'estimate' = made-up points between real anchors


def undo_targets(db, source=None):
    src = (source,) if source else SOURCES
    # Never touches a row at or after the account's live date, whatever its tag.
    return db.execute("""SELECT h.account_id, h.asof, h.balance FROM balance_history h
        JOIN accounts a ON a.id=h.account_id WHERE h.source IN (%s) AND h.asof < a.asof
        ORDER BY h.account_id, h.asof""" % ",".join("?" * len(src)), src).fetchall()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--csv", type=Path)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--undo", action="store_true")
    p.add_argument("--source", choices=SOURCES, default=None,
                   help="tag for imported rows (default backfill; use estimate for made-up points); with --undo, limit to this tag")
    a = p.parse_args(argv)
    if not a.db.is_file():
        sys.exit(f"No database at {a.db}")
    if a.undo == bool(a.csv):
        sys.exit("Give --csv FILE, or --undo (not both).")
    db = sqlite3.connect(a.db)
    try:
        with db:
            history.install(db)  # idempotent; adds the source column on an older DB
        if a.undo:
            rows = undo_targets(db, a.source)
            print(f"{len(rows)} backfilled row(s) to remove" + ("" if a.apply else " (dry run; add --apply)"))
            if a.apply:
                with db:
                    db.executemany("DELETE FROM balance_history WHERE account_id=? AND asof=? AND source IN ('backfill','estimate')",
                                   [(r[0], r[1]) for r in rows])
            return 0
        with open(a.csv, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        actions, problems = plan(db, rows, overwrite=a.overwrite)
        for acc_id, asof, bal, cur, side, kind in sorted(actions):
            print(f"{kind:7} account {acc_id}  {asof}  {bal} {cur} ({side})")
        for msg in problems:
            print("REFUSED", msg)
        counts = {k: sum(1 for x in actions if x[5] == k) for k in ("add", "replace", "skip")}
        print(f"{counts['add']} to add, {counts['replace']} to replace, {counts['skip']} skipped, {len(problems)} refused")
        if not a.apply:
            print("Dry run: nothing written. Add --apply to write.")
            return 1 if problems else 0
        if problems:
            print("Not applying: fix the refused rows first.")
            return 1
        apply(db, actions, a.source or "backfill")
        print("Applied.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
