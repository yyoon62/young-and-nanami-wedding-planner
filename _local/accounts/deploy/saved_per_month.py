"""Saved per month (actuals): a read-only report over your Mac analysis copy.

    python3 deploy/saved_per_month.py [--db ANALYSIS] [--view Household|Young|Nanami] [--currency USD]
                                       [--today YYYY-MM-DD] [--out FILE] [--months N]

Opens the snapshot with mode=ro and query_only, never syncs, never writes a database. Writes one self-contained HTML page
(0600, private data dir, NOT for Git: it holds real figures) and prints aggregates. See saved_monthly.py for the definition.
"""
import argparse
from contextlib import closing
from datetime import date, datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saved_monthly import analyse, totals_check          # noqa: E402
from saved_monthly_html import render                    # noqa: E402

DATA = Path.home() / ".local/share/planner-accounts"


def open_ro(path):
    db = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    return db


def data_age(db, today):
    row = db.execute("SELECT max(end_at) FROM transaction_coverage").fetchone()
    if not row or not row[0]:
        return "unknown"
    when = datetime.fromtimestamp(row[0], timezone.utc).date()
    return f"through {when} ({(today - when).days} days old)"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--db", default=str(DATA / "analysis.sqlite3"))
    p.add_argument("--view", default="Household", choices=("Household", "Young", "Nanami"))
    p.add_argument("--currency", default="USD")
    p.add_argument("--today", default=str(date.today()))
    p.add_argument("--out", default=str(DATA / "saved_per_month.html"))
    p.add_argument("--months", type=int, default=0, help="only the last N months")
    a = p.parse_args(argv)
    today = date.fromisoformat(a.today)
    with closing(open_ro(a.db)) as db:
        db.row_factory = sqlite3.Row
        result = analyse(db, a.view, a.currency, today, months_back=a.months or None)
        age = data_age(db, today)
        # period_snapshot reads rows with a plain cursor; a Row factory breaks nothing but keep dict rows explicit
    if result.get("empty"):
        print("No fully covered month with transactions yet."); return 1
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(render(result, age))
    os.chmod(out, 0o600)
    ms = result["months"]
    print(f"view={a.view} currency={a.currency} period={ms[0]['month']}..{ms[-1]['month']} data {age}")
    print("rows by category source:", result["rows_by_source"])
    print("uncovered months:", result["uncovered"] or "none", "| accounts with no transactions:", len(result["no_coverage_accounts"]))
    for m in ms:
        flag = "" if m["covered"] else "  (not fully covered)"
        print(f'{m["month"]} pay={m["pay"]:.0f} spend={m["spending"]:.0f} saved={m["saved"]:.0f} oneoff={m["one_offs"]:.0f} '
              f'interest={m["interest"]:.0f} to_invest={m["to_investing"]:.0f} brokerage_in={m["into_brokerage"]:.0f} saved_no_AI={m["saved_confirmed_only"]:.0f} '
              f'ai_rows={m["suggested_rows"]}/{m["rows"]} big={m["big_credit"]}{flag}')
    chk = totals_check(result)
    if chk:
        print("bars vs whole-period snapshot (credits, spending):", chk[0] == chk[1], chk[2] == chk[3])
    people = result["recurring_people"]
    print(f"recurring payments to people: {len(people)}; flagged as filed in a transfer-like category: {sum(p['misfiled'] for p in people)}")
    print("typical (median):", result["typical"] and f'{result["typical"]:.0f}')
    print("page:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
