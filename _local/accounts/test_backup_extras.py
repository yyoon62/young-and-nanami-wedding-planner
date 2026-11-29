"""L25: retention, backup/rehearsal stamps, the dashboard note, and pull_backups. Fictional files in temp directories."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import backup_check
import backup_retention
import backup_status
import pi_health
from test_notify import Case, facts

sys.path.insert(0, str(Path(__file__).resolve().parent / "deploy"))
import pull_backups

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def name(when, tag="aaaaaaaa"):
    return f"accounts-{when:%Y%m%dT%H%M%S}Z-{tag}.sqlite3.gpg"


def daily(days, start=0):
    return [name(NOW - timedelta(days=d, hours=1)) for d in range(start, days)]


class Retention(unittest.TestCase):
    def test_recent_days_all_kept_old_ones_thinned_to_one_a_month(self):
        names = daily(120)
        gone = set(backup_retention.doomed(names, NOW.timestamp()))
        kept = [n for n in names if n not in gone]
        recent = [n for n in names if NOW.timestamp() - backup_retention.stamp(n) <= 14 * 86400]
        self.assertTrue(set(recent) <= set(kept))
        old = [n for n in kept if n not in recent]
        months = {backup_retention.stamp(n) and datetime.fromtimestamp(backup_retention.stamp(n), timezone.utc).strftime("%Y%m") for n in old}
        self.assertEqual(len(months), len(old))                       # exactly one per month
        self.assertLess(len(kept), 25)
        for month in months:                                           # and it is the NEWEST of that month
            in_month = [n for n in names if f"accounts-{month}" in n]
            self.assertEqual(max(n for n in kept if f"accounts-{month}" in n), max(in_month))

    def test_a_stale_newest_archive_blocks_all_pruning(self):
        names = [n for n in daily(120, start=5)]                        # newest is 5 days old
        self.assertEqual(backup_retention.doomed(names, NOW.timestamp()), [])
        self.assertEqual(backup_retention.doomed([], NOW.timestamp()), [])

    def test_newest_seven_are_always_kept_and_foreign_names_are_never_touched(self):
        names = [name(NOW - timedelta(days=60 + d, hours=1)) for d in range(3)] + [name(NOW - timedelta(hours=1))]
        names += ["notes.txt", "accounts-garbage.sqlite3.gpg", "accounts-20269999T999999Z-aaaaaaaa.sqlite3.gpg"]
        self.assertEqual(backup_retention.doomed(names, NOW.timestamp()), [])        # all in the newest 7
        many = daily(30) + [name(NOW - timedelta(days=200), "bbbbbbbb")]
        gone = backup_retention.doomed(many + ["notes.txt"], NOW.timestamp())
        self.assertNotIn("notes.txt", gone)

    def test_prune_deletes_only_fictional_old_files_and_reports_a_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in daily(60):
                (Path(tmp) / n).write_bytes(b"x")
            (Path(tmp) / "other.txt").write_text("keep")
            planned = backup_retention.prune(tmp, NOW.timestamp(), dry_run=True)
            self.assertEqual(len(os.listdir(tmp)), 61)       # a dry run removes nothing
            before = len(os.listdir(tmp))
            count = backup_retention.prune(tmp, NOW.timestamp())
            self.assertEqual(count, planned)
            self.assertGreater(count, 20)
            self.assertEqual(len(os.listdir(tmp)), before - count)
            self.assertTrue((Path(tmp) / "other.txt").exists())
            self.assertEqual(backup_retention.prune(tmp, NOW.timestamp()), 0)         # idempotent


class Stamps(Case):
    def test_backup_stamp_note_and_staleness(self):
        db = self.dir / "accounts.sqlite3"
        self.assertIn("Not backed up yet", backup_status.note(db))
        backup_status.record_backup(db, 1_800_000_000)
        self.assertEqual(oct(os.stat(self.dir / "last-backup").st_mode & 0o777), "0o600")
        self.assertIn("🗄️ Backed up 3 h ago", backup_status.note(db, 1_800_000_000 + 3 * 3600))
        stale = backup_status.note(db, 1_800_000_000 + 40 * 3600)
        self.assertIn("sync-stale", stale)
        self.assertIn("Last backed up 2 days ago", stale)
        (self.dir / "last-backup").write_text("garbage")
        self.assertIn("Not backed up yet", backup_status.note(db))

    def test_rehearsal_reminder_in_the_digest_only(self):
        self.assertIn("never rehearsed", pi_health.digest_text(facts(rehearsal_age=None)))
        self.assertIn("rehearsed 2 h ago", pi_health.digest_text(facts(rehearsal_age=7200)))
        late = pi_health.digest_text(facts(rehearsal_age=100 * 86400))
        self.assertIn("100 days ago: do one soon", late)
        self.assertEqual(pi_health.problems(facts(rehearsal_age=None)), {})          # a reminder, never an alert
        db = self.dir / "a.sqlite3"
        with patch("sys.stdout", new=__import__("io").StringIO()):
            self.assertEqual(pi_health.main(["rehearsed", "--db", str(db)]), 0)
        self.assertLess(pi_health.probe(db, self.dir)["rehearsal_age"], 60)


@unittest.skipUnless(shutil.which("gpg"), "GnuPG is needed")
class Pull(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="l25b-", dir="/tmp")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = Path(tmp).resolve()
        self.home = self.root / "h"
        self.home.mkdir(mode=0o700)
        self.addCleanup(lambda: subprocess.run(["gpgconf", "--homedir", str(self.home), "--kill", "gpg-agent"], capture_output=True))
        args = ["gpg", "--no-options", "--homedir", str(self.home), "--batch", "--pinentry-mode", "loopback", "--passphrase", ""]
        subprocess.run([*args, "--quick-generate-key", "Fictional", "ed25519", "cert", "1d"], capture_output=True, check=True)
        fpr = next(l.split(":")[9] for l in subprocess.run(["gpg", "--homedir", str(self.home), "--with-colons", "--list-keys"],
                   capture_output=True, text=True).stdout.splitlines() if l.startswith("fpr:"))
        subprocess.run([*args, "--quick-add-key", fpr, "cv25519", "encr", "1d"], capture_output=True, check=True)
        self.fpr = fpr
        self.dest = self.root / "mac"

    def blob(self, payload=b"FICTIONAL " * 3000):
        return subprocess.run(["gpg", "--no-options", "--homedir", str(self.home), "--batch", "--trust-model", "always",
                               "--recipient", self.fpr, "--encrypt"], input=payload, capture_output=True, check=True).stdout

    @staticmethod
    def stream(items):
        return b"".join(f"{n} {len(d)}\n".encode() + d for n, d in items) + b"END\n"

    def run_pull(self, items, now=NOW.timestamp()):
        lines = []
        code = pull_backups.pull(self.dest, lambda: self.stream(items), now=lambda: now, gnupghome=self.home, out=lines.append)
        return code, "\n".join(lines)

    def test_copies_new_files_once_with_private_modes_and_fixed_messages(self):
        items = [(name(NOW - timedelta(days=d, hours=1), f"{d:08x}"), self.blob()) for d in range(3)]
        code, text = self.run_pull(items)
        self.assertEqual(code, 0)
        self.assertIn("3 new, 0 already here", text)
        self.assertEqual(oct(self.dest.stat().st_mode & 0o777), "0o700")
        for n, d in items:
            self.assertEqual((self.dest / n).read_bytes(), d)
            self.assertEqual(os.stat(self.dest / n).st_mode & 0o777, 0o600)
        code, text = self.run_pull(items)
        self.assertIn("0 new, 3 already here", text)
        self.assertNotIn("accounts-2026", text)                       # no file names printed
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), sorted(n for n, _ in items))   # no temp leftovers

    def test_broken_archive_is_not_copied_and_conflicts_are_not_overwritten(self):
        good = self.blob()
        a, b = name(NOW - timedelta(hours=1), "00000001"), name(NOW - timedelta(hours=2), "00000002")
        code, text = self.run_pull([(a, good), (b, good[: len(good) // 2])])
        self.assertEqual(code, 1)
        self.assertIn("1 archive(s) from the Pi were not complete", text)
        self.assertTrue((self.dest / a).exists() and not (self.dest / b).exists())
        code, text = self.run_pull([(a, self.blob(b"different"))])
        self.assertEqual(code, 1)
        self.assertIn("differ", text)
        self.assertEqual((self.dest / a).read_bytes(), good)

    def test_old_copies_are_thinned_by_the_same_policy(self):
        good = self.blob()
        items = [(name(NOW - timedelta(days=d, hours=1), f"{d:08x}"), good) for d in range(0, 90)]
        code, text = self.run_pull(items)
        self.assertEqual(code, 0)
        self.assertLess(len(list(self.dest.iterdir())), 25)

    def test_malformed_streams_are_refused_before_anything_is_written(self):
        good = self.blob()
        for bad in (b"", b"END", self.stream([("../evil.sqlite3.gpg", good)]), self.stream([("notes.txt", good)]),
                    f"{name(NOW)} 999999\nshort".encode(), self.stream([(name(NOW), good)])[:-4]):
            with self.subTest(bad[:20]), self.assertRaises(pull_backups.Failure):
                pull_backups.pull(self.dest, lambda: bad, now=lambda: NOW.timestamp(), gnupghome=self.home, out=lambda *_: None)
        self.assertEqual(list(self.dest.iterdir()), [])
        with self.assertRaises(pull_backups.Failure):
            pull_backups.fetch("-oProxyCommand=x")


if __name__ == "__main__":
    unittest.main()
