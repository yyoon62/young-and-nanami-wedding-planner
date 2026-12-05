"""Backfill importer: synthetic, fictional data only."""
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "deploy"))
import backfill_history as bf
from server import init_db


class Backfill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db_path = self.dir / "a.sqlite3"
        init_db(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("""INSERT INTO accounts (institution,nickname,kind,side,currency,balance,asof)
                VALUES ('Fict Bank','Checking','checking','asset','USD','500.00','2026-11-20'),
                       ('Fict Card','Card','credit','debt','USD','80.00','2026-11-20')""")

    def run_cli(self, csv_text, *flags):
        f = self.dir / "in.csv"
        f.write_text(csv_text)
        out = io.StringIO()
        with redirect_stdout(out):
            code = bf.main(["--db", str(self.db_path), "--csv", str(f), *flags])
        return code, out.getvalue()

    def rows(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute("SELECT account_id,asof,balance,side,source FROM balance_history ORDER BY 1,2").fetchall()

    GOOD = "account,asof,balance\nChecking,2026-01-31,100\n1,2026-02-28,\"1,200.5\"\nCard,2026-01-31,40.25\n"

    def test_dry_run_writes_nothing(self):
        before = self.rows()
        code, out = self.run_cli(self.GOOD)
        self.assertEqual(code, 0)
        self.assertIn("3 to add", out)
        self.assertEqual(self.rows(), before)

    def test_apply_idempotent_and_live_untouched(self):
        self.run_cli(self.GOOD, "--apply")
        rows = self.rows()
        self.assertIn((1, "2026-01-31", "100.00", "asset", "backfill"), rows)
        self.assertIn((1, "2026-02-28", "1200.50", "asset", "backfill"), rows)
        self.assertIn((2, "2026-01-31", "40.25", "debt", "backfill"), rows)
        self.assertIn((1, "2026-11-20", "500.00", "asset", None), rows)
        _, out = self.run_cli(self.GOOD, "--apply")
        self.assertIn("0 to add", out)
        self.assertEqual(self.rows(), rows)
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT balance,asof FROM accounts WHERE id=1").fetchone(), ("500.00", "2026-11-20"))

    def test_refusals_block_apply(self):
        bad = ("account,asof,balance,currency\nNope,2026-01-31,1,\nChecking,2026-13-40,1,\nChecking,2026-01-31,$5,\n"
               "Checking,2999-01-01,1,\nChecking,2026-11-20,1,\nChecking,2026-03-31,1,EUR\n")
        before = self.rows()
        code, out = self.run_cli(bad, "--apply")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("REFUSED"), 6)
        self.assertEqual(self.rows(), before)

    def test_existing_row_skipped_unless_overwrite(self):
        self.run_cli(self.GOOD, "--apply")
        csv = "account,asof,balance\nChecking,2026-01-31,111\n"
        _, out = self.run_cli(csv, "--apply")
        self.assertIn("1 skipped", out)
        self.assertIn((1, "2026-01-31", "100.00", "asset", "backfill"), self.rows())
        self.run_cli(csv, "--apply", "--overwrite")
        self.assertIn((1, "2026-01-31", "111.00", "asset", "backfill"), self.rows())

    def test_undo_removes_only_backfilled(self):
        self.run_cli(self.GOOD, "--apply")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("""INSERT INTO balance_history (account_id,asof,balance,currency,side)
                VALUES (1,'2026-06-30','5.00','USD','asset')""")
        with redirect_stdout(io.StringIO()):
            bf.main(["--db", str(self.db_path), "--undo", "--apply"])
        self.assertEqual(self.rows(), [(1, "2026-06-30", "5.00", "asset", None),
                                       (1, "2026-11-20", "500.00", "asset", None),
                                       (2, "2026-11-20", "80.00", "debt", None)])

    def test_estimate_source_and_scoped_undo(self):
        self.run_cli("account,asof,balance\nChecking,2026-03-31,10\n", "--apply", "--source", "estimate")
        self.run_cli("account,asof,balance\nChecking,2026-04-30,20\n", "--apply")
        self.assertIn((1, "2026-03-31", "10.00", "asset", "estimate"), self.rows())
        with redirect_stdout(io.StringIO()):
            bf.main(["--db", str(self.db_path), "--undo", "--apply", "--source", "estimate"])
        rows = self.rows()
        self.assertNotIn((1, "2026-03-31", "10.00", "asset", "estimate"), rows)
        self.assertIn((1, "2026-04-30", "20.00", "asset", "backfill"), rows)


if __name__ == "__main__":
    unittest.main()
