"""L34 screenshots: Accounts -> Buckets on a FICTIONAL household (never a real database), desktop 1366x900 + phone 390x844.

    $TMPDIR/l05-browser-venv/bin/python buckets_shots.py OUT_DIR

Builds the l29 fictional household plus a 529-style account and five buckets (whole-account, shares, one funded,
one behind, one over-assigned), then screenshots the tab with a drawer open and the New bucket form from a preset.
"""
from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import sys
import tempfile

from playwright.sync_api import sync_playwright

import buckets_store as store
from browser_tx import launch
from l29_fixture import running, seed
from tx_fixture import block_network

PEOPLE = ("Young", "Nanami")


def household(path):
    ids = seed(path)
    with closing(sqlite3.connect(path)) as db, db:
        college = db.execute("""INSERT INTO accounts (institution,nickname,kind,side,currency,balance,asof,owner,update_method)
            VALUES ('Birch Bank','Fictional 529','Brokerage','asset','USD','6200.00','2026-11-27','Joint','Fictional')""").lastrowid
        today = date(2026, 11, 28)

        def make(created, **f):
            bid = store.create(db, f, PEOPLE, 2, "USD", today)
            db.execute("UPDATE buckets SET created_at=? WHERE id=?", (created + "T00:00:00Z", bid))
            return bid
        make("2026-06-01", name="House down payment", emoji="🏠", target="120000", month="2029-06", owner="Joint",
             mode="share", account=str(ids["joint-sav"]), start="9000", monthly="2500")
        make("2026-01-01", name="Wedding", emoji="💍", target="80000", month="2027-10", owner="Joint", mode="share",
             account=str(ids["joint-sav"]), start="5000", monthly="4000")
        make("2026-09-01", name="College fund", emoji="🎓", target="60000", month="2044-09", owner="Joint", mode="account",
             account=str(college), monthly="250")
        tv = make("2026-10-01", name="New TV", emoji="📺", target="1500", month="2027-02", owner="Young", mode="share",
                  account=str(ids["young-chk"]), start="1500")
        store.add(db, tv, "50", "Black Friday deal", 2, "USD", today, spend=True)
        make("2026-11-01", name="Emergency fund", emoji="🛟", target="7000", month="", owner="Joint", mode="account",
             account=str(ids["cedar-sav"]))


SHOTS = {"tab": "/buckets?open=1#bkt-1", "new": "/buckets?new=car#bkt-new"}


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    db = Path(tempfile.mkdtemp()).resolve() / "shots.sqlite3"
    household(db)
    with block_network(allow_loopback=True), sync_playwright() as pw:
        chrome = launch(pw)
        with running(db) as srv:
            origin = f"http://127.0.0.1:{srv.server_port}"
            for width, height, label in ((1366, 900, "desktop"), (390, 844, "phone")):
                page = chrome.new_page(viewport={"width": width, "height": height})
                for name, target in SHOTS.items():
                    page.goto(origin + target)
                    metrics = page.evaluate("[document.documentElement.scrollHeight, document.documentElement.scrollWidth]")
                    if name == "new":
                        page.evaluate("document.getElementById('bkt-new').scrollIntoView()")
                    else:
                        page.evaluate("window.scrollTo(0, 0)")
                    page.screenshot(path=str(out / f"buckets-{name}-{label}.png"), full_page=False)
                    print(f"{name:6} {label:8} scrollHeight={metrics[0]} scrollWidth={metrics[1]}")
        chrome.close()


if __name__ == "__main__":
    main(sys.argv[1])
