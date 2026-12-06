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
import json
from datetime import date
from pathlib import Path
import sqlite3
import subprocess
import sys

import pdf_ally, pdf_amex, pdf_bofa, pdf_bofa_card
from stmt_apply import apply, plan, report
from transactions import install_transactions

MATCH_DAYS = 4
LIVE = [Path.home() / ".local/share/planner-accounts/accounts.sqlite3"]
KINDS = {"bofa": pdf_bofa, "card": pdf_bofa_card, "amex": pdf_amex}


def read_sources(root):
    """Private mapping, kept next to the statements (never in the repo): <root>/sources.json is
    [{"folder": "<bank>/<account>", "kind": "bofa|card|amex|ally", "accounts": {"": "<last4>"}}], where `accounts`
    maps the statement's account name ("Spending"/"Savings" for the combined Ally PDF, "" otherwise) to the
    last four digits in the dashboard account's nickname."""
    path = root / "sources.json"
    if not path.exists():
        raise SystemExit(f"missing {path}: describe your statement folders there (see read_sources)")
    return [(s["folder"], s["kind"], s["accounts"]) for s in json.loads(path.read_text())]


def _text(path):
    return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout


def load(root, since):
    """-> ({last4: [Tx]}, [problem strings]). Rows before `since` are dropped."""
    rows, problems = {}, []
    for folder, kind, accounts in read_sources(root):
        for pdf in sorted((root / folder).glob("*.pdf")):
            try:
                text = _text(pdf)
                if kind == "ally":
                    parsed = [(accounts[a.product.split()[0]], a.rows, a.reconciles) for a in pdf_ally.parse(text)]
                else:
                    s = KINDS[kind].parse(text)
                    parsed = [(accounts[""], s.rows, s.reconciles)]
            except (ValueError, KeyError) as e:
                problems.append(f"{folder}/{pdf.name}: {e}")
                continue
            for last4, tx_rows, ok in parsed:
                if not ok:
                    problems.append(f"{folder}/{pdf.name} ({last4}): does not reconcile")
                rows.setdefault(last4, []).extend(r for r in tx_rows if r.posted >= since)
    return rows, problems


def transfer_set(path):
    if not path:
        return frozenset()
    return frozenset((str(r["account"]), r["date"], r["amount"]) for r in json.loads(path.read_text()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, type=Path, help="a COPY of the accounts database")
    ap.add_argument("--statements", type=Path, default=Path.home() / "private-statements")
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 1, 1))
    ap.add_argument("--transfers", type=Path, help='JSON list of {"account","date","amount"} rows to store as transfers')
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
    plans = plan(db, rows, transfer_set(a.transfers))
    print("\n".join(report(plans)))
    if a.apply:
        apply(db, plans, a.since)
        print("applied to", a.db)
    else:
        print("dry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()
