"""categorize.py (Mac) and categorize_apply.py (Pi side) on fictional data; the ssh step is injected."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from test_export_scrubbed import make_source          # also puts deploy/ on sys.path
import categorize as cz
import categorize_apply as ca
import seed_fictional

SRC = seed_fictional.TX_SOURCE


class Categorize(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.db = make_source(self.dir)
        with closing(sqlite3.connect(self.db)) as db, db:
            acct = db.execute("SELECT id FROM accounts WHERE nickname='Fictional Checking'").fetchone()[0]
            for i, (merchant, amount) in enumerate([("ZZ NEWSHOP #12", "-40.00"), ("ZZ NEWSHOP #98", "-10.00"),
                                                    ("ZZ OTHERSHOP", "-5.00")]):
                db.execute("""INSERT INTO account_transactions (account_id,tx_id,source,posted_date,amount,currency,description,
                    payee,merchant,pending,pending_active) VALUES (?,?,?,'2026-11-03',?,'USD',?,'',?,0,0)""",
                           (acct, f"zz-{i}", SRC, amount, merchant, merchant))
        self.rules = lambda: dict(db_rules(self.db))

    def test_list_groups_by_clean_key_and_skips_ruled_merchants(self):
        rows = {r[0]: r for r in cz.unresolved(self.db)}
        self.assertEqual(rows["zz newshop"][1], 2)
        self.assertIn("zz othershop", rows)
        self.assertNotIn("zz-sentinel-coffee", rows)          # has a rule
        out = self.dir / "d" / "u.csv"
        cz.write_list(cz.unresolved(self.db), cz.allowed_categories(self.db), out)
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        data = json.loads(out.read_text())
        self.assertIn("Shopping", data["allowed_categories"])
        self.assertNotIn("Income", data["allowed_categories"])
        self.assertEqual({m["key"] for m in data["merchants"]}, set(rows))

    def test_dry_run_changes_nothing_then_yes_saves_with_backup(self):
        rules = {"zz newshop": "Shopping"}
        before = db_rules(self.db)
        dry = ca.apply(self.db, rules, commit=False)
        self.assertEqual((dry["merchants_ruled"], dry["rows_affected"]), (2, 2))
        self.assertEqual(db_rules(self.db), before)
        done = ca.apply(self.db, rules, commit=True)
        self.assertTrue(done["backup"])
        self.assertEqual(stat.S_IMODE((self.db.parent / done["backup"]).stat().st_mode), 0o600)
        self.assertNotIn("zz newshop", {r[0] for r in cz.unresolved(self.db)})
        again = ca.apply(self.db, {"zz newshop": "Dining"}, commit=True)       # existing rules kept
        self.assertEqual((again["merchants_ruled"], again["merchants_kept"]), (0, 2))
        over = ca.apply(self.db, {"zz newshop": "Dining"}, commit=True, overwrite=True)
        self.assertEqual(over["merchants_ruled"], 2)

    def test_unknown_category_refused_unless_allowed_and_nothing_changes(self):
        before = db_rules(self.db)
        with self.assertRaises(ValueError):
            ca.apply(self.db, {"zz newshop": "Nonexistent"}, commit=True)
        self.assertEqual(db_rules(self.db), before)
        made = ca.apply(self.db, {"zz newshop": "Nonexistent"}, commit=True, new_categories=True)
        self.assertEqual(made["categories_created"], 1)

    def test_review_flags_and_apply_sends_pairs_only_over_stdin(self):
        prop = self.dir / "p.json"
        prop.write_text(json.dumps(dict(proposals={
            "zz newshop": dict(category="Shopping", reason="store"),
            "zz othershop": dict(category="Wizardry", reason=""),
            "zz skipped": dict(category="Dining", reason="x")})))
        proposals = cz.load_proposals(prop, skip={"zz skipped"})
        self.assertEqual(set(proposals), {"zz newshop", "zz othershop"})
        info = {"zz newshop": (2, "-50.00", "ZZ NEWSHOP #12"), "zz othershop": (1, "5.00", "ZZ OTHERSHOP")}
        text = "\n".join(cz.review_lines(proposals, info, cz.allowed_categories(self.db)))
        self.assertIn("unknown category", text)
        self.assertIn("no reason", text)
        self.assertEqual(text.count("!!"), 1)
        seen = {}

        def fake(argv, input, **kw):
            seen.update(argv=argv, input=json.loads(input))
            return type("R", (), dict(returncode=0, stderr=b"", stdout=json.dumps(dict(
                saved=False, keys=1, keys_matched=1, merchants_ruled=2, merchants_kept=0, rows_affected=2,
                categories_created=0, backup=""))))()
        r = cz.send("pi", {"zz newshop": "Shopping"}, [], run=fake)
        self.assertEqual(seen["input"], {"rules": {"zz newshop": "Shopping"}})
        self.assertNotIn("zz newshop", " ".join(seen["argv"]))
        self.assertEqual(r["rows_affected"], 2)
        with self.assertRaises(cz.Failure):
            cz.send("-oProxyCommand=x", {"a": "b"}, [], run=fake)
        with self.assertRaises(cz.Failure):
            cz.load_proposals(self.dir / "missing.json")


def db_rules(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT merchant, category, clean_key FROM transaction_merchant_rules ORDER BY 1").fetchall()


if __name__ == "__main__":
    unittest.main()
