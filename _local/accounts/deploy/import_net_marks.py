#!/usr/bin/env python3
"""Import rough net worth marks for one owner from a reviewed CSV (L19c). Stdlib only.

CSV columns: owner,asof,balance[,currency][,note]   (owner is Young or Nanami; balance may be negative; currency defaults to USD)

  import_net_marks.py --db DB --csv FILE            dry run (writes nothing)
  import_net_marks.py --db DB --csv FILE --apply    insert in one transaction (existing dates are skipped unless --overwrite)
  import_net_marks.py --db DB --undo --owner Young [--apply]   remove all of one owner's marks
"""
import argparse
import csv
from datetime import date
from decimal import Decimal
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import net_marks

OWNERS = ("Young", "Nanami")


def plan(db, rows, today=None, overwrite=False):
    today = today or date.today().isoformat()
    actions, problems, seen = [], [], set()
    for n, row in enumerate(rows, 2):
        owner = (row.get("owner") or "").strip()
        asof = (row.get("asof") or "").strip()
        raw = (row.get("balance") or "").strip().replace(",", "")
        cur = (row.get("currency") or "USD").strip().upper()
        note = (row.get("note") or "").strip()[:200] or None
        try:
            if date.fromisoformat(asof).isoformat() != asof:
                raise ValueError
        except ValueError:
            problems.append(f"line {n}: bad date {asof!r}")
            continue
        if owner not in OWNERS:
            problems.append(f"line {n}: owner must be one of {', '.join(OWNERS)}")
        elif not re.fullmatch(r"-?\d{1,15}(?:\.\d{1,4})?", raw, flags=re.ASCII):
            problems.append(f"line {n}: bad amount (digits only, optional leading minus, no $ or k)")
        elif not re.fullmatch("[A-Z]{3}", cur):
            problems.append(f"line {n}: bad currency {cur!r}")
        elif asof > today:
            problems.append(f"line {n}: {asof} is in the future")
        elif (owner, asof, cur) in seen:
            problems.append(f"line {n}: duplicate owner/date in the CSV")
        else:
            seen.add((owner, asof, cur))
            have = db.execute("SELECT balance FROM net_worth_marks WHERE owner=? AND asof=? AND currency=?",
                              (owner, asof, cur)).fetchone()
            kind = "add" if not have else ("replace" if overwrite and Decimal(have[0]) != Decimal(raw) else "skip")
            actions.append((owner, asof, f"{Decimal(raw):.2f}", cur, note, kind))
    return actions, problems


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", required=True, type=Path)
    p.add_argument("--csv", type=Path)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--undo", action="store_true")
    p.add_argument("--owner", choices=OWNERS)
    a = p.parse_args(argv)
    if not a.db.is_file():
        sys.exit(f"No database at {a.db}")
    if a.undo == bool(a.csv) or (a.undo and not a.owner):
        sys.exit("Give --csv FILE, or --undo --owner NAME (not both).")
    db = sqlite3.connect(a.db)
    try:
        with db:
            net_marks.install(db)
        if a.undo:
            n = db.execute("SELECT count(*) FROM net_worth_marks WHERE owner=?", (a.owner,)).fetchone()[0]
            print(f"{n} mark(s) for {a.owner} to remove" + ("" if a.apply else " (dry run; add --apply)"))
            if a.apply:
                with db:
                    db.execute("DELETE FROM net_worth_marks WHERE owner=?", (a.owner,))
            return 0
        with open(a.csv, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        actions, problems = plan(db, rows, overwrite=a.overwrite)
        for owner, asof, bal, cur, note, kind in sorted(actions, key=lambda x: (x[0], x[1])):
            print(f"{kind:7} {owner}  {asof}  {bal} {cur}")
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
        with db:
            for owner, asof, bal, cur, note, kind in actions:
                if kind != "skip":
                    db.execute("""INSERT INTO net_worth_marks (owner, asof, balance, currency, note) VALUES (?,?,?,?,?)
                        ON CONFLICT(owner, asof, currency) DO UPDATE SET balance=excluded.balance, note=excluded.note""",
                               (owner, asof, bal, cur, note))
        print("Applied.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
