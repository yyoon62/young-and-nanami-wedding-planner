"""Which Amex Platinum statement credits did you collect, per period? Read-only on your Mac analysis copy.

    python3 deploy/amex_credits.py [--db ANALYSIS] [--config FILE] [--account Platinum] [--today YYYY-MM-DD]

Credits are positive transactions on the card whose description matches an entry in the config. The first run writes
the config (0600) with the credits seen in your data; edit it to add or remove entitlements (name, regex `match` on the
lower-cased description, amount per period, period = monthly | quarterly | semiannual | annual). The data decides
nothing about enrollment: a credit that never posted shows as MISSED only for a period that is completely inside the
data and already over; earlier periods say "partial data" and the current one says "open". Positive amounts that match
no entitlement are listed at the end (refunds show up there; so would a credit you have not configured).
Nothing is written to any database; the output has amounts and credit names only.
"""
import argparse
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

DATA = Path.home() / ".local/share/planner-accounts"
DEFAULT_DB = DATA / "analysis.sqlite3"
DEFAULT_CONFIG = DATA / "amex_credits.json"
PERIODS = ("monthly", "quarterly", "semiannual", "annual")
SEED = [
    dict(name="Digital entertainment", match=r"digital entertainment credit", amount="25", period="monthly"),
    dict(name="Walmart+", match=r"walmart\+ credit", amount="12.95", period="monthly"),
    dict(name="Hotel", match=r"hotel credit", amount="300", period="semiannual"),
    dict(name="Airline fees", match=r"airline fee", amount="200", period="annual"),
    dict(name="Resy", match=r"resy credit", amount="100", period="quarterly"),
]


def period_bounds(period, day):
    """[start, end) of the calendar period containing `day`."""
    if period == "monthly":
        start = day.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    elif period == "quarterly":
        start = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        end = date(start.year + (start.month == 10), (start.month + 3 - 1) % 12 + 1, 1)
    elif period == "semiannual":
        start = date(day.year, 1 if day.month <= 6 else 7, 1)
        end = date(day.year + (start.month == 7), 7 if start.month == 1 else 1, 1)
    else:
        start, end = date(day.year, 1, 1), date(day.year + 1, 1, 1)
    return start, end


def load_config(path):
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(dict(credits=SEED), f, indent=1)
    entries = json.loads(path.read_text())["credits"]
    for e in entries:
        if e["period"] not in PERIODS or not e.get("name") or float(e["amount"]) <= 0:
            raise ValueError(f"Bad entry in {path}: {e.get('name')!r}")
        re.compile(e["match"])
    return entries


def credits(db_path, account):
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute("""SELECT t.posted_date, t.amount, lower(t.description) FROM account_transactions t
            JOIN accounts a ON a.id=t.account_id WHERE t.pending=0 AND (a.nickname LIKE ? OR a.institution LIKE ?)
            ORDER BY t.posted_date""", (f"%{account}%", f"%{account}%")).fetchall()
    return rows


def report(rows, entries, today):
    """Lines of text. Pure function of the rows, the entitlements and today's date."""
    if not rows:
        return ["No transactions on that account."]
    first, last = date.fromisoformat(rows[0][0]), date.fromisoformat(rows[-1][0])
    positive = [(date.fromisoformat(d), float(a), text) for d, a, text in rows if float(a) > 0]
    matched, lines = set(), [f"Data covers {first} to {last}; today is {today}."]
    for e in entries:
        pattern, cap = re.compile(e["match"]), float(e["amount"])
        hits = [(i, d, a) for i, (d, a, text) in enumerate(positive) if pattern.search(text)]
        matched.update(i for i, _, _ in hits)
        lines.append(f"\n{e['name']}  (${cap:g} {e['period']})")
        day = period_bounds(e["period"], first)[0]
        while day <= today:
            start, end = period_bounds(e["period"], day)
            got = sum(a for _, d, a in hits if start <= d < end)
            label = f"{start}..{end - timedelta(days=1)}"
            if got + 0.005 >= cap:
                status = "collected"
            elif start < first:
                status = "partial data" if got else "before data"
            elif end > today + timedelta(days=1) and got < cap:
                status = "open" if got == 0 else "open, so far"
            elif got == 0:
                status = "MISSED"
            else:
                status = f"partial ({got / cap:.0%})"
            lines.append(f"  {label}  ${got:>8.2f}  {status}")
            day = end
    other = [(d, a, t) for i, (d, a, t) in enumerate(positive) if i not in matched]
    if other:
        lines.append("\nPositive amounts matching no credit (refunds, payments, or credits to add to the config):")
        lines += [f"  {d}  ${a:>9.2f}  {t[:48]}" for d, a, t in other]
    return lines


def main(argv=None, out=print):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--account", default="Platinum")
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = parser.parse_args(argv)
    try:
        for line in report(credits(args.db, args.account), load_config(args.config), args.today):
            out(line)
        return 0
    except (OSError, ValueError, KeyError, sqlite3.Error, json.JSONDecodeError, re.error) as exc:
        print(f"amex_credits: {type(exc).__name__}: {str(exc)[:120] if isinstance(exc, ValueError) else ''}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
