"""Pi side of import_statements.py: add missing statement rows to the live database. Run as the dashboard's user.

    python3 - [--db PATH] [--yes]      (the Mac driver sends this script and its payload on stdin)

The payload is {"since": "YYYY-MM-DD", "rows": {"<last4>": [{"date","amount","description"}...]},
"transfers": [{"account","date","amount"}...]}. Rows are matched against what the Pi already stored (same amount
within 4 days) and only the missing ones are inserted, under the account's existing SimpleFIN link so the views show
them; coverage is widened back to `since` only when the statements touch the stored window. Nothing is ever updated
or deleted except the `is_transfer` flag on rows this tool imported.

Safe by default: without --yes it only counts (nothing is written). With --yes it first writes a private backup next
to the database (accounts.pre-statements-<time>.sqlite3, mode 0600), then inserts everything in ONE transaction.
Re-running is a no-op. Prints counts and totals only, never descriptions.
"""
import argparse
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stmt_apply import Tx, apply, plan, report

DEFAULT_DB = Path.home() / ".local/share/planner-accounts/accounts.sqlite3"
MAX_ROWS = 20000


def parse(payload):
    try:
        since = date.fromisoformat(payload["since"])
        rows = {str(k): [Tx(date.fromisoformat(r["date"]), str(r["description"]), Decimal(r["amount"])) for r in v]
                for k, v in payload["rows"].items()}
        transfers = frozenset((str(t["account"]), t["date"], t["amount"]) for t in payload.get("transfers", []))
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError) as e:
        raise SystemExit(f"bad payload: {type(e).__name__}") from None
    if not rows or sum(map(len, rows.values())) > MAX_ROWS or not all(k.isdigit() and len(k) == 4 for k in rows):
        raise SystemExit("payload must hold 1 to %d rows under 4-digit account keys" % MAX_ROWS)
    return since, rows, transfers


def main(argv=None):
    ap = argparse.ArgumentParser(description="Add missing statement rows to the live database.")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    since, rows, transfers = parse(globals()["PAYLOAD"] if "PAYLOAD" in globals() else json.load(sys.stdin))
    if not a.db.exists():
        raise SystemExit("database not found")
    db = sqlite3.connect(a.db, timeout=30)
    print("\n".join(report(plans := plan(db, rows, transfers))))
    if not a.yes:
        print("dry run: nothing written (use --yes)")
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = a.db.with_name(f"accounts.pre-statements-{stamp}.sqlite3")
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with sqlite3.connect(backup) as dst:
        db.backup(dst)
    apply(db, plans, since)
    print(f"saved; backup {backup.name}")


if __name__ == "__main__":
    main()
