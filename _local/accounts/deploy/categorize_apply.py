"""Pi side of categorize.py: save merchant category rules in the live database. Run as the dashboard's user.

    python3 deploy/categorize_apply.py [--db PATH] [--yes] [--overwrite] [--new-categories] < rules.json

stdin is JSON: {"rules": {"<cleaned merchant key>": "<category>", ...}}. Keys are what `categorize.py list` prints
(tx_categories.clean_merchant). For every distinct (account, source, currency, merchant) whose cleaned name matches a
key, this saves the SAME merchant rule the dashboard's "apply to this merchant" toggle saves, so reads, the chip menu
and the classifier precedence all behave as if you had clicked it. Nothing is stored on transaction rows.

Safe by default: without --yes it only counts (rolled back). Existing rules are kept unless --overwrite. Unknown
categories are refused unless --new-categories. With --yes it first writes a private backup next to the database
(accounts.pre-categorize-<time>.sqlite3, mode 0600), then saves everything in ONE transaction. Prints counts only,
never merchant names or amounts.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from transactions import _set_category_rule
from tx_categories import add_category, canonical, clean_merchant, install_categories

DEFAULT_DB = Path.home() / ".local/share/planner-accounts/accounts.sqlite3"
MAX_RULES = 5000


def parse(raw):
    data = json.loads(raw)
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, dict) or not rules or len(rules) > MAX_RULES:
        raise ValueError(f"stdin must be JSON with 1 to {MAX_RULES} entries under \"rules\".")
    out = {}
    for key, category in rules.items():
        if not isinstance(key, str) or not isinstance(category, str) or not key.strip() or not category.strip():
            raise ValueError("Every rule needs a merchant key and a category (both text).")
        out[key.strip()] = category.strip()
    return out


def backup(db, path):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S%f")
    target = path.with_name(f"accounts.pre-categorize-{stamp}.sqlite3")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(target)) as copy:
        db.backup(copy)
    return target


def apply(path, rules, *, commit, overwrite=False, new_categories=False, backup_first=True):
    """Returns a dict of counts. Raises ValueError (safe sentence) before changing anything on bad input."""
    summary = dict(keys=len(rules), keys_matched=0, merchants_ruled=0, merchants_kept=0, rows_affected=0,
                   categories_created=0, backup="")
    with closing(sqlite3.connect(path, timeout=15, isolation_level=None)) as db:
        db.execute("PRAGMA busy_timeout=15000")
        if commit and backup_first:
            summary["backup"] = backup(db, path).name
        db.execute("BEGIN IMMEDIATE")
        try:
            install_categories(db)
            chosen = {}
            for key, wanted in rules.items():
                found = canonical(db, wanted)
                if found is None:
                    if not new_categories:
                        raise ValueError(f"Unknown category in the file (use --new-categories to create it): {wanted[:48]!r}")
                    found = add_category(db, wanted)
                    summary["categories_created"] += 1
                chosen[key] = found
            matched, ruled_before = set(), {(a, s, c, m) for a, s, c, m in db.execute(
                "SELECT account_id, source, currency, merchant FROM transaction_merchant_rules WHERE category<>''")}
            ruled_keys = {(a, s, c, k) for a, s, c, k in db.execute(
                "SELECT account_id, source, currency, clean_key FROM transaction_merchant_rules WHERE category<>''")}
            groups = db.execute("""SELECT account_id, source, currency, merchant, COUNT(*) FROM account_transactions
                                   WHERE merchant<>'' AND pending=0 GROUP BY 1,2,3,4""").fetchall()
            for account, source, currency, merchant, count in groups:
                clean = clean_merchant(merchant)
                if clean not in chosen:
                    continue
                matched.add(clean)
                has = (account, source, currency, merchant) in ruled_before or (account, source, currency, clean) in ruled_keys
                if has and not overwrite:
                    summary["merchants_kept"] += 1
                    continue
                _set_category_rule(db, (account, source, currency, merchant), clean, chosen[clean])
                summary["merchants_ruled"] += 1
                summary["rows_affected"] += count
            summary["keys_matched"] = len(matched)
            db.execute("COMMIT" if commit else "ROLLBACK")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--yes", action="store_true", help="really save (default: count only)")
    parser.add_argument("--overwrite", action="store_true", help="replace existing rules for these merchants")
    parser.add_argument("--new-categories", action="store_true", help="create categories that do not exist yet")
    args = parser.parse_args(argv)
    try:
        rules = parse(sys.stdin.read(2_000_000))
        result = apply(args.db, rules, commit=args.yes, overwrite=args.overwrite, new_categories=args.new_categories)
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"categorize failed: {exc}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(f"categorize failed ({type(exc).__name__}); nothing was changed.", file=sys.stderr)
        return 1
    print(json.dumps(dict(result, saved=args.yes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
