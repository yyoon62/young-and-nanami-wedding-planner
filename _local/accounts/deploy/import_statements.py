"""Send parsed statement rows to the Pi (the one main copy) and add the missing ones.

    python3 deploy/import_statements.py [--transfers FILE] [--since 2026-01-01] [--host pi]          # dry run
    python3 deploy/import_statements.py --transfers FILE --yes                                       # writes, after a backup

Parses ~/private-statements on this Mac (every statement must reconcile to its printed balances or totals), then
streams ONE python script over ssh stdin to `python3 -` as the dashboard's user: stmt_apply.py, the payload, and
deploy/import_statements_apply.py. Nothing is installed on the Pi and no file is left behind; the Pi's tree is not
redeployed. Without --yes the Pi only counts. Only you run --yes. Never writes the Mac's databases.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pdf_import import load, transfer_set

HERE = Path(__file__).resolve().parent
REMOTE = "sudo -H -u acctdash python3 -"
PREFIX = "/home/acctdash/planner/_local/accounts"


def bundle(payload):
    stmt = (HERE.parent / "stmt_apply.py").read_text()
    runner = (HERE / "import_statements_apply.py").read_text()
    return "\n".join([
        "import sys, types",
        f"sys.path.insert(0, {PREFIX!r})",
        "_m = types.ModuleType('stmt_apply'); sys.modules['stmt_apply'] = _m",
        f"exec(compile({stmt!r}, 'stmt_apply.py', 'exec'), _m.__dict__)",
        f"PAYLOAD = {payload!r}",
        runner.replace("sys.path.insert(0, str(Path(__file__).resolve().parents[1]))", "pass")
              .replace('if __name__ == "__main__":\n    main()', "main()"),
    ])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--statements", type=Path, default=Path.home() / "private-statements")
    ap.add_argument("--since", default="2026-01-01")
    ap.add_argument("--transfers", type=Path)
    ap.add_argument("--host", default="pi")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    from datetime import date
    rows, problems = load(a.statements, date.fromisoformat(a.since))
    if problems:
        print("\n".join(problems))
        raise SystemExit("aborting: fix the statements above first")
    payload = {"since": a.since,
               "rows": {k: [{"date": str(t.posted), "amount": str(t.amount), "description": t.description} for t in v]
                        for k, v in rows.items()},
               "transfers": [{"account": x, "date": d, "amount": m} for x, d, m in sorted(transfer_set(a.transfers))]}
    cmd = ["ssh", a.host, REMOTE + (" --yes" if a.yes else "")]
    done = subprocess.run(cmd, input=bundle(payload), text=True)
    raise SystemExit(done.returncode)


if __name__ == "__main__":
    main()
