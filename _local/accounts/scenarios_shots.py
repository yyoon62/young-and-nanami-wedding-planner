"""L33 screenshots: Accounts -> Scenarios on a FICTIONAL household (never a real database), desktop 1366x900 + phone 390x844.

    $TMPDIR/l05-browser-venv/bin/python scenarios_shots.py OUT_DIR [--db PATH]

Without --db it builds the fictional household (l29_fixture plus a brokerage and a 401(k)). With --db it opens a COPY
of a database you give it (e.g. a temporary copy of the analysis snapshot) read-write on a free port; never pass the
real database itself, and delete the copy afterwards.
"""
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import sqlite3
import sys
import tempfile

from playwright.sync_api import sync_playwright

from browser_tx import launch
from l29_fixture import running, seed
from projections import Assumptions, save_assumptions
from tx_fixture import block_network

SHOTS = {
    "defaults": "/?chart=scenarios",
    "young": "/?chart=scenarios&view=Young",
    "tight": "/?chart=scenarios&f=1&take=9000&live=6000&price=2400000&down=10&years=20",
}


def household(path):
    seed(path)
    with closing(sqlite3.connect(path)) as db, db:
        for nick, kind, balance in (("Fictional Brokerage", "Brokerage", "180000.00"), ("Fictional 401k", "401(k)", "240000.00"),
                                    ("Fictional Savings", "Savings", "60000.00")):
            db.execute("""INSERT INTO accounts (institution,nickname,kind,side,currency,balance,asof,owner,update_method)
                VALUES ('Birch Bank',?,?,'asset','USD',?,'2026-11-27','Joint','Fictional')""", (nick, kind, balance))
        save_assumptions(db, "Household", "USD", replace(Assumptions(), income=Decimal("14000"), spending=Decimal("11000")))


def main(out, db=None):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if db is None:
        db = Path(tempfile.mkdtemp()).resolve() / "shots.sqlite3"
        household(db)
    with block_network(allow_loopback=True), sync_playwright() as pw:
        chrome = launch(pw)
        with running(Path(db)) as srv:
            origin = f"http://127.0.0.1:{srv.server_port}"
            for width, height, label in ((1366, 900, "desktop"), (390, 844, "phone")):
                page = chrome.new_page(viewport={"width": width, "height": height})
                for name, target in SHOTS.items():
                    page.goto(origin + target)
                    metrics = page.evaluate("[document.documentElement.scrollHeight, document.documentElement.scrollWidth]")
                    page.screenshot(path=str(out / f"scenarios-{name}-{label}.png"), full_page=True)
                    page.evaluate("window.scrollTo(0, 0)")
                    page.screenshot(path=str(out / f"scenarios-{name}-{label}-first-screen.png"))
                    print(f"{name:10} {label:8} scrollHeight={metrics[0]} scrollWidth={metrics[1]}")
        chrome.close()


if __name__ == "__main__":
    args = sys.argv[1:]
    main(args[0], args[args.index("--db") + 1] if "--db" in args else None)
