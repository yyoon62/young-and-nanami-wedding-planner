"""Rough net worth marks: storage, importer and who sees them. Fictional data only."""
from contextlib import closing, redirect_stdout
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "deploy"))
import import_net_marks as inm
import net_marks
from server import init_db


class Marks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db_path = self.dir / "a.sqlite3"
        init_db(self.db_path)

    def run_cli(self, text, *flags):
        f = self.dir / "in.csv"
        f.write_text(text)
        out = io.StringIO()
        with redirect_stdout(out):
            code = inm.main(["--db", str(self.db_path), "--csv", str(f), *flags])
        return code, out.getvalue()

    def stored(self):
        with closing(sqlite3.connect(self.db_path)) as db:
            return db.execute("SELECT owner, asof, balance FROM net_worth_marks ORDER BY owner, asof").fetchall()

    GOOD = "owner,asof,balance\nYoung,2020-06-30,-63773\nYoung,2020-08-31,\"19,057\"\n"

    def test_dry_run_apply_rerun_and_negative_amounts(self):
        code, out = self.run_cli(self.GOOD)
        self.assertEqual((code, self.stored()), (0, []))
        self.assertIn("2 to add", out)
        self.run_cli(self.GOOD, "--apply")
        self.assertEqual(self.stored(), [("Young", "2020-06-30", "-63773.00"), ("Young", "2020-08-31", "19057.00")])
        self.assertIn("0 to add", self.run_cli(self.GOOD, "--apply")[1])
        self.run_cli("owner,asof,balance\nYoung,2020-06-30,-60000\n", "--apply", "--overwrite")
        self.assertEqual(self.stored()[0], ("Young", "2020-06-30", "-60000.00"))

    def test_refusals_block_apply(self):
        bad = "owner,asof,balance\nBob,2020-01-01,1\nYoung,2020-13-01,1\nYoung,2020-01-01,$5k\nYoung,2999-01-01,1\n"
        code, out = self.run_cli(bad, "--apply")
        self.assertEqual((code, self.stored(), out.count("REFUSED")), (1, [], 4))

    def test_undo_removes_one_owner_only_and_load_is_per_owner(self):
        self.run_cli(self.GOOD + "Nanami,2020-01-31,5\n", "--apply")
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual([str(v) for _, v in net_marks.load(db, "Young", "USD")], ["-63773.00", "19057.00"])
            self.assertEqual(net_marks.load(db, "Household", "USD"), [])               # the household never shows marks
        with redirect_stdout(io.StringIO()):
            inm.main(["--db", str(self.db_path), "--undo", "--owner", "Young", "--apply"])
        self.assertEqual(self.stored(), [("Nanami", "2020-01-31", "5.00")])

    def test_household_view_shows_the_only_owner_with_marks_and_none_when_there_are_two(self):
        self.run_cli(self.GOOD, "--apply")
        with closing(sqlite3.connect(self.db_path)) as db:
            marks, who = net_marks.for_view(db, "Household", "USD")
            self.assertEqual((who, len(marks)), ("Young", 2))
            self.assertEqual(net_marks.for_view(db, "Young", "USD")[1], "")           # a person's own view needs no label
            self.assertEqual(net_marks.for_view(db, "Nanami", "USD"), ([], ""))
        self.run_cli("owner,asof,balance\nNanami,2020-01-31,5\n", "--apply")
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(net_marks.for_view(db, "Household", "USD"), ([], ""))    # two owners: nothing to add up


if __name__ == "__main__":
    unittest.main()
