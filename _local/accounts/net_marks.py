"""Rough net worth marks (L19c): a few hand-entered net worth figures for one owner from before account balances were
saved ("Jun 30, 2020: -63,773"). They carry no account detail, so the History chart draws them as a dashed net-worth line
that stops where the account-level chart starts. Balance-level data: allow-listed in hosted_guard.EXPORT_TABLES, exported,
backed up and restored with the accounts. Amounts are text and may be negative (debt exceeds assets)."""
from datetime import date
from decimal import Decimal


def install(db):
    """Additive and idempotent; runs inside the accounts schema migration. Creates no rows."""
    db.execute("""CREATE TABLE IF NOT EXISTS net_worth_marks (
        owner TEXT NOT NULL, asof TEXT NOT NULL, balance TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'USD',
        note TEXT, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        PRIMARY KEY (owner, asof, currency))""")


def for_view(db, view, currency):
    """(marks, who): what the History chart draws before account balances begin. A person's own view shows their marks.
    The Household view has no total of its own, so it shows the one owner who has marks (labelled "Young only" by the chart);
    if both people have marks the two series would need adding on shared dates, so it shows none."""
    if view != "Household":
        return load(db, view, currency), ""
    owners = [r[0] for r in db.execute("SELECT DISTINCT owner FROM net_worth_marks WHERE currency=? ORDER BY owner", (currency,))]
    if len(owners) != 1:
        return [], ""
    return load(db, owners[0], currency), owners[0]


def load(db, owner, currency):
    """[(date, Decimal)] for one owner's view, oldest first. Only an owner's own view shows them (never the household)."""
    rows = db.execute("SELECT asof, balance FROM net_worth_marks WHERE owner=? AND currency=? ORDER BY asof",
                      (owner, currency)).fetchall()
    return [(date.fromisoformat(a), Decimal(b)) for a, b in rows]
