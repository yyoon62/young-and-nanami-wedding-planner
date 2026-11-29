"""Saved scenarios (L33): named sets of slider INPUTS per (view, currency). Balances are never stored: they always come
live from the accounts, so a saved scenario stays correct as money moves. The table is plan data, allow-listed in
hosted_guard.EXPORT_TABLES (exported, backed up and restored like projection_assumptions)."""
from datetime import datetime, timezone
import json
import re
import sqlite3

import scenarios

NAME_MAX = 40
LIMIT = 24          # per (view, currency): pills, not a library
NEVER_STORED = ("liquid", "retire")


class Refused(ValueError):
    """A save the user can fix. `code` is what travels in the redirect (never free text: nothing is reflected)."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def install(db):
    """Additive and idempotent; runs inside the accounts schema migration. Creates no rows."""
    db.execute("""CREATE TABLE IF NOT EXISTS scenarios (
        id INTEGER PRIMARY KEY, view TEXT NOT NULL, currency TEXT NOT NULL, name TEXT NOT NULL,
        inputs TEXT NOT NULL, created_at TEXT, updated_at TEXT, UNIQUE(view, currency, name))""")


def clean_name(raw):
    name = re.sub(r"\s+", " ", (raw or "")).strip()
    if not name:
        raise Refused("Give the scenario a name.", "name")
    if len(name) > NAME_MAX or any(not ch.isprintable() for ch in name):
        raise Refused(f"Names are up to {NAME_MAX} characters, no control characters.", "name")
    return name


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _encode(inputs):
    values = scenarios.normalize(inputs)
    return json.dumps({k: values[k] for k in scenarios.DEFAULTS if k not in NEVER_STORED}, sort_keys=True,
                      separators=(",", ":"))


def list_all(db, view, currency):
    return [dict(id=r[0], name=r[1]) for r in db.execute(
        "SELECT id, name FROM scenarios WHERE view=? AND currency=? ORDER BY lower(name), id", (view, currency))]


def load(db, scenario_id, view, currency):
    """(name, normalized inputs) or None. A row that no longer parses is treated as missing, not a 500."""
    row = db.execute("SELECT name, inputs FROM scenarios WHERE id=? AND view=? AND currency=?",
                     (scenario_id, view, currency)).fetchone()
    if row is None:
        return None
    try:
        return row[0], scenarios.normalize(json.loads(row[1]))
    except (ValueError, TypeError, AttributeError):
        return None


def create(db, view, currency, name, inputs):
    name = clean_name(name)
    if db.execute("SELECT COUNT(*) FROM scenarios WHERE view=? AND currency=?", (view, currency)).fetchone()[0] >= LIMIT:
        raise Refused(f"At most {LIMIT} saved scenarios here; delete one first.", "limit")
    now = _now()
    try:
        return db.execute("INSERT INTO scenarios (view, currency, name, inputs, created_at, updated_at) "
                          "VALUES (?, ?, ?, ?, ?, ?)", (view, currency, name, _encode(inputs), now, now)).lastrowid
    except sqlite3.IntegrityError:
        raise Refused(f"There is already a scenario called “{name}”.", "dup") from None


def overwrite(db, scenario_id, view, currency, inputs):
    cur = db.execute("UPDATE scenarios SET inputs=?, updated_at=? WHERE id=? AND view=? AND currency=?",
                     (_encode(inputs), _now(), scenario_id, view, currency))
    if not cur.rowcount:
        raise Refused("That scenario no longer exists.", "gone")


def rename(db, scenario_id, view, currency, name):
    name = clean_name(name)
    try:
        cur = db.execute("UPDATE scenarios SET name=?, updated_at=? WHERE id=? AND view=? AND currency=?",
                         (name, _now(), scenario_id, view, currency))
    except sqlite3.IntegrityError:
        raise Refused(f"There is already a scenario called “{name}”.", "dup") from None
    if not cur.rowcount:
        raise Refused("That scenario no longer exists.", "gone")


def delete(db, scenario_id, view, currency):
    db.execute("DELETE FROM scenarios WHERE id=? AND view=? AND currency=?", (scenario_id, view, currency))
