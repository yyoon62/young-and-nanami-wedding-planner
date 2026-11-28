"""L30b: pull_snapshot (Mac side) and snapshot_stream (Pi side). Fictional data; the ssh step is injected."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
from test_export_scrubbed import make_source           # also puts deploy/ on sys.path
import backup_sqlite
import pull_snapshot as ps

STREAM = str(HERE / "deploy" / "snapshot_stream.py")
FLAG = {"ACCOUNTS_BACKUP_TRANSACTIONS": "1"}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = make_source(self.root)                       # pins, a session, transactions, rules, classifier data
        self.dest = self.root / "data" / "analysis.sqlite3"
        self.lines = []
        with mock.patch.dict(os.environ, FLAG):
            self.image = backup_sqlite.online_image(self.source)

    def mark_synced(self, minutes_ago=5):
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE source_links SET status='Updated', "
                       f"checked=strftime('%Y-%m-%d %H:%M UTC','now','-{minutes_ago} minutes')")
        with mock.patch.dict(os.environ, FLAG):
            self.image = backup_sqlite.online_image(self.source)

    def pull(self, data=None, **kw):
        return ps.pull(self.dest, (lambda: self.image if data is None else data), out=self.lines.append, **kw)

    def rows(self, sql, path=None):
        with closing(sqlite3.connect(path or self.dest)) as db:
            return db.execute(sql).fetchall()


class Pull(Base):
    def test_writes_a_private_validated_copy_and_never_touches_the_source(self):
        self.mark_synced(5)
        before = sha(self.source)
        self.assertEqual(self.pull(), 0)
        self.assertEqual(sha(self.source), before)
        self.assertEqual(oct(self.dest.stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct(self.dest.parent.stat().st_mode & 0o777), "0o700")
        self.assertEqual(self.rows("PRAGMA integrity_check"), [("ok",)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_transactions"), [(4,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM accounts"), self.rows("SELECT COUNT(*) FROM accounts", self.source))
        self.assertEqual(sorted(p.name for p in self.dest.parent.iterdir()), ["analysis.sqlite3"])   # no temp files

    def test_sign_in_identities_and_sessions_are_not_in_the_copy_even_in_free_pages(self):
        self.pull()
        for table in ps.SIGN_IN_TABLES:
            self.assertEqual(self.rows(f"SELECT COUNT(*) FROM {table}"), [(0,)], table)
        data = self.dest.read_bytes()
        for marker in (b"member.one@gmail.com", b"sub-1"):
            self.assertNotIn(marker, data)
        self.assertEqual(self.rows("PRAGMA freelist_count"), [(0,)])

    def test_prints_how_old_the_data_is_and_warns_when_it_is_stale(self):
        self.mark_synced(5)
        self.pull()
        text = "\n".join(self.lines)
        self.assertIn("Analysis copy updated", text)
        self.assertIn("Data is current", text)
        self.assertIn("5 min ago", text)
        self.assertIn("4 transactions", text)
        self.assertIn("sqlite3 -readonly", text)
        self.lines.clear()
        self.pull(now=lambda: __import__("time").time() + 3 * 86400)             # the same data, seen 3 days later
        self.assertIn("STALE", "\n".join(self.lines))
        self.lines.clear()
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE source_links SET status='Missing or provider error; retained'")
        with mock.patch.dict(os.environ, FLAG):
            self.image = backup_sqlite.online_image(self.source)
        self.pull()
        self.assertIn("no successful sync recorded", "\n".join(self.lines))

    def test_each_pull_replaces_the_previous_copy(self):
        self.pull()
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("""INSERT INTO account_transactions (account_id,tx_id,source,posted_date,amount,currency,description,
                payee,merchant,pending,pending_active) VALUES (1,'later','s','2026-11-28','-2.00','USD','ZZ later','','zz',0,0)""")
        with mock.patch.dict(os.environ, FLAG):
            self.image = backup_sqlite.online_image(self.source)
        self.pull()
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_transactions"), [(5,)])

    def test_a_reader_with_the_old_file_open_is_not_disturbed_by_a_pull(self):
        self.pull()
        reader = sqlite3.connect(f"file:{self.dest}?mode=ro", uri=True)
        self.addCleanup(reader.close)
        before = reader.execute("SELECT COUNT(*) FROM account_transactions").fetchone()[0]
        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("DELETE FROM account_transactions")
        with mock.patch.dict(os.environ, FLAG):
            self.image = backup_sqlite.online_image(self.source)
        self.pull()
        self.assertEqual(reader.execute("SELECT COUNT(*) FROM account_transactions").fetchone()[0], before)  # atomic swap
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_transactions"), [(0,)])


class Failures(Base):
    """Whatever goes wrong, the copy you already have is left exactly as it was."""

    def setUp(self):
        super().setUp()
        self.pull()
        self.kept = sha(self.dest)
        self.lines.clear()

    def assertKept(self):
        self.assertEqual(sha(self.dest), self.kept)
        self.assertEqual(sorted(p.name for p in self.dest.parent.iterdir()), ["analysis.sqlite3"])

    def test_not_a_database(self):
        with self.assertRaisesRegex(ps.Failure, "did not send a SQLite database"):
            self.pull(b"Permission denied\n" * 50)
        self.assertKept()

    def test_truncated_or_corrupt_database(self):
        for bad in (self.image[:5000], self.image[:2048] + b"\xff" * (len(self.image) - 2048), ps.HEADER + b"\0" * 100):
            with self.subTest(size=len(bad)), self.assertRaises(ps.Failure):
                self.pull(bad)
            self.assertKept()

    def test_a_database_that_is_not_the_dashboard(self):
        other = self.root / "other.sqlite3"
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("CREATE TABLE notes (x)")
        with self.assertRaisesRegex(ps.Failure, "not a dashboard database"):
            self.pull(other.read_bytes())
        self.assertKept()

    def test_oversized(self):
        with mock.patch.object(ps, "MAX_BYTES", 1000), self.assertRaisesRegex(ps.Failure, "larger than"):
            self.pull()
        self.assertKept()

    def test_a_loose_data_directory_is_refused_before_anything_is_fetched(self):
        os.chmod(self.dest.parent, 0o755)
        called = []
        with self.assertRaisesRegex(ps.Failure, "mode 0700"):
            ps.pull(self.dest, lambda: called.append(1) or self.image)
        self.assertEqual(called, [])
        os.chmod(self.dest.parent, 0o700)
        self.assertKept()

    def test_a_symlinked_destination_is_not_followed(self):
        target = self.root / "elsewhere.sqlite3"
        target.write_bytes(b"keep me")
        self.dest.unlink()
        self.dest.symlink_to(target)
        with self.assertRaisesRegex(ps.Failure, "symlink"):
            self.pull()
        self.assertEqual(target.read_bytes(), b"keep me")


class Transport(unittest.TestCase):
    def test_the_ssh_command_is_constant_and_the_host_is_validated(self):
        done = subprocess.CompletedProcess([], 0, stdout=ps.HEADER + b"x", stderr=b"")
        with mock.patch.object(subprocess, "run", return_value=done) as run:
            self.assertEqual(ps.fetch("pi"), ps.HEADER + b"x")
        argv = run.call_args.args[0]
        self.assertEqual(argv, ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "pi", ps.REMOTE])
        self.assertIn("ACCOUNTS_BACKUP_TRANSACTIONS=1", ps.REMOTE)
        self.assertNotIn("{", ps.REMOTE)
        self.assertNotIn("%", ps.REMOTE)
        for evil in ("-oProxyCommand=touch /tmp/x", "pi;rm -rf ~", "pi extra", "", "$(id)", "pi\nx"):
            with self.subTest(host=evil), mock.patch.object(subprocess, "run") as run, self.assertRaises(ps.Failure):
                ps.fetch(evil)
            run.assert_not_called()

    def test_ssh_failures_are_one_clear_line(self):
        done = subprocess.CompletedProcess([], 255, stdout=b"", stderr=b"ssh: connect to host pi port 22: Operation timed out\n")
        with mock.patch.object(subprocess, "run", return_value=done), self.assertRaisesRegex(ps.Failure, "exit 255.*timed out"):
            ps.fetch("pi")
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 1)), \
                self.assertRaisesRegex(ps.Failure, "did not answer"):
            ps.fetch("pi")
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("/secret/path/ssh")), \
                self.assertRaises(ps.Failure) as caught:
            ps.fetch("pi")
        self.assertNotIn("/secret/path", str(caught.exception))

    def test_main_reports_failures_without_a_traceback_and_keeps_the_exit_code(self):
        with mock.patch.object(ps, "fetch", side_effect=ps.Failure("boom")), mock.patch("sys.stderr") as err:
            self.assertEqual(ps.main(["--dest", str(Path(tempfile.mkdtemp()).resolve() / "d" / "a.sqlite3")]), 1)
        self.assertIn("Pull failed: boom", "".join(c.args[0] for c in err.write.call_args_list))
        with mock.patch("sys.stderr"):
            self.assertEqual(ps.main(["--host=-oBad"]), 1)


class PiSide(Base):
    def run_stream(self, db, **env):
        base = {k: v for k, v in os.environ.items() if k != "ACCOUNTS_BACKUP_TRANSACTIONS"}
        return subprocess.run([sys.executable, STREAM, "--db", str(db)], capture_output=True, env=base | env)

    def test_streams_a_valid_scrubbed_snapshot_when_the_host_opted_in(self):
        before = sha(self.source)
        done = self.run_stream(self.source, **FLAG)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith(ps.HEADER))
        self.assertEqual(sha(self.source), before)                 # the live file is not changed
        self.assertEqual(ps.pull(self.dest, lambda: done.stdout, out=self.lines.append), 0)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM account_transactions"), [(4,)])
        for sidecar in ("-wal", "-shm", "-journal"):
            self.assertFalse(os.path.lexists(str(self.source) + sidecar))

    def test_refuses_with_nothing_on_stdout_when_the_host_did_not_opt_in(self):
        done = self.run_stream(self.source)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, b"")
        self.assertIn(b"Snapshot refused", done.stderr)

    def test_a_missing_or_unreadable_database_is_one_line_not_a_traceback(self):
        done = self.run_stream(self.root / "absent.sqlite3", **FLAG)
        self.assertEqual((done.returncode, done.stdout), (1, b""))
        self.assertNotIn(b"Traceback", done.stderr)
        self.assertIn(b"snapshot failed", done.stderr)


if __name__ == "__main__":
    unittest.main()
