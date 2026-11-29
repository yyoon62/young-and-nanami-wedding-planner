"""L25: backup archive checks. Fictional archives in temp directories; real GnuPG when installed (no private key needed)."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import backup_check
import pi_health
from test_notify import CONFIG, Case, Sink, facts

DEPLOY = Path(__file__).resolve().parent / "deploy"
PHRASES = [v for k, v in vars(backup_check).items() if k.endswith("_PHRASE")]


def gpg(home, *args, raw=None):
    proc = subprocess.run(["gpg", "--no-options", "--homedir", str(home), "--batch", *args], input=raw, capture_output=True)
    if proc.returncode:
        raise AssertionError(proc.stderr.decode())
    return proc.stdout


class Sizes(unittest.TestCase):
    def test_needs_history_and_trips_only_when_much_smaller(self):
        self.assertIsNone(backup_check.size_problem([]))
        self.assertIsNone(backup_check.size_problem([10, 9000, 9000]))             # too little history to judge
        self.assertIsNone(backup_check.size_problem([9000] * 8))
        self.assertIsNone(backup_check.size_problem([4600, 9000, 9100, 8900]))      # a modest dip is fine
        self.assertEqual(backup_check.size_problem([4400, 9000, 9100, 8900]), backup_check.SIZE_PHRASE)
        self.assertEqual(backup_check.size_problem([8800] + [95000] * 7), backup_check.SIZE_PHRASE)

    def test_only_the_last_seven_before_the_newest_count(self):
        self.assertIsNone(backup_check.size_problem([5000] + [5000] * 7 + [95000] * 20))


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def test_missing_unwritable_and_roomy(self):
        self.assertEqual(list(backup_check.folder_problems(self.dir / "absent")), ["backup_folder"])
        self.assertEqual(list(backup_check.folder_problems("")), ["backup_folder"])
        self.assertEqual(backup_check.folder_problems(self.dir), {})
        if os.geteuid():                                      # root ignores permission bits
            self.dir.chmod(0o500)
            self.addCleanup(self.dir.chmod, 0o700)
            self.assertEqual(list(backup_check.folder_problems(self.dir)), ["backup_folder"])

    def test_little_free_space_trips_before_a_backup_fails(self):
        real = shutil.disk_usage(self.dir)
        for free, newest, tripped in ((50 * 2**20, 0, True), (10 * 2**30, 0, False), (2**30, 50 * 2**20, True)):
            with self.subTest(free=free, newest=newest), patch.object(backup_check.shutil, "disk_usage",
                                                                     return_value=real._replace(free=free)):
                found = backup_check.folder_problems(self.dir, newest)
                self.assertEqual(list(found), ["backup_space"] if tripped else [])

    def test_drive_required_but_folder_on_system_disk(self):
        self.assertEqual(list(backup_check.folder_problems(self.dir, require_drive=True)),
                         ["backup_drive"] if os.stat(self.dir).st_dev == os.stat("/").st_dev else [])
        with patch.object(backup_check, "_device", side_effect=lambda p: 1 if str(p) == "/" else 2):
            self.assertEqual(backup_check.folder_problems(self.dir, require_drive=True), {})
        with patch.object(backup_check, "_device", return_value=1):
            self.assertEqual(list(backup_check.folder_problems(self.dir, require_drive=True)), ["backup_drive"])


@unittest.skipUnless(shutil.which("gpg"), "GnuPG is needed for archive validity tests")
class Validity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp(prefix="l25-", dir="/tmp")      # short: gpg-agent socket path limit
        cls.addClassCleanup(shutil.rmtree, tmp, True)
        cls.root = Path(tmp)
        cls.home = cls.root / "h"
        cls.home.mkdir(mode=0o700)
        cls.addClassCleanup(lambda: subprocess.run(["gpgconf", "--homedir", str(cls.home), "--kill", "gpg-agent"],
                                                   capture_output=True))
        cls.fprs = []
        for name in ("Fictional right", "Fictional wrong"):
            gpg(cls.home, "--pinentry-mode", "loopback", "--passphrase", "", "--quick-generate-key", name, "ed25519", "cert", "1d")
            fpr = next(l.split(":")[9] for l in gpg(cls.home, "--with-colons", "--list-keys", name).decode().splitlines()
                       if l.startswith("fpr:"))
            gpg(cls.home, "--pinentry-mode", "loopback", "--passphrase", "", "--quick-add-key", fpr, "cv25519", "encr", "1d")
            cls.fprs.append(fpr)
        cls.right, cls.wrong = cls.fprs
        cls.pub = cls.root / "pub"                              # like the Pi: public keys only, no private key
        cls.pub.mkdir(mode=0o700)
        cls.addClassCleanup(lambda: subprocess.run(["gpgconf", "--homedir", str(cls.pub), "--kill", "gpg-agent"],
                                                   capture_output=True))
        gpg(cls.pub, "--import", raw=gpg(cls.home, "--export", *cls.fprs))

    def archive(self, name, recipient, payload=b"FICTIONAL ROW " * 5000, mode=0o600):
        data = gpg(self.home, "--rfc4880", "--force-mdc", "--trust-model", "always", "--recipient", recipient, "--encrypt", raw=payload)
        path = self.root / name
        path.write_bytes(data)
        path.chmod(mode)
        return path

    def test_good_archive_passes(self):
        self.assertIsNone(backup_check.archive_problem(self.archive("accounts-1.sqlite3.gpg", self.right), self.right, self.pub))

    def test_wrong_recipient_is_reported_without_the_private_key(self):
        path = self.archive("accounts-2.sqlite3.gpg", self.wrong)
        self.assertEqual(backup_check.archive_problem(path, self.right, self.pub), backup_check.RECIPIENT_PHRASE)

    def test_truncated_garbage_empty_and_loose_files(self):
        good = self.archive("accounts-3.sqlite3.gpg", self.right)
        data = good.read_bytes()
        for cut in (len(data) // 2, len(data) - 5, 20):
            part = self.root / f"accounts-cut{cut}.sqlite3.gpg"
            part.write_bytes(data[:cut])
            part.chmod(0o600)
            with self.subTest(cut=cut):
                self.assertEqual(backup_check.archive_problem(part, self.right, self.pub), backup_check.FORMAT_PHRASE)
        junk = self.root / "accounts-junk.sqlite3.gpg"
        junk.write_bytes(b"not a pgp message " * 50)
        junk.chmod(0o600)
        self.assertEqual(backup_check.archive_problem(junk, self.right, self.pub), backup_check.FORMAT_PHRASE)
        empty = self.root / "accounts-empty.sqlite3.gpg"
        empty.write_bytes(b"")
        empty.chmod(0o600)
        self.assertEqual(backup_check.archive_problem(empty, self.right, self.pub), backup_check.EMPTY_PHRASE)
        loose = self.archive("accounts-loose.sqlite3.gpg", self.right, mode=0o644)
        self.assertEqual(backup_check.archive_problem(loose, self.right, self.pub), backup_check.MODE_PHRASE)
        self.assertEqual(backup_check.archive_problem(self.root / "absent", self.right, self.pub), backup_check.FORMAT_PHRASE)

    def test_recipient_key_not_in_keyring_is_its_own_fixed_phrase(self):
        path = self.archive("accounts-4.sqlite3.gpg", self.right)
        self.assertEqual(backup_check.archive_problem(path, "A" * 40, self.pub), backup_check.UNCHECKED_PHRASE)
        self.assertIsNone(backup_check.archive_problem(path, None, self.pub))        # no pin configured: format only

    def test_whole_folder_story(self):
        folder = self.root / "disk"
        folder.mkdir(mode=0o700)
        for i in range(5):
            path = folder / f"accounts-2026010{i}T000000Z-aaaaaaa{i}.sqlite3.gpg"
            path.write_bytes(self.archive(f"tmp{i}", self.right).read_bytes())
            path.chmod(0o600)
            os.utime(path, (1_700_000_000 + i * 86400,) * 2)
        self.assertEqual(backup_check.check(folder, self.right, gnupghome=self.pub), {})
        tiny = folder / "accounts-20260109T000000Z-bbbbbbbb.sqlite3.gpg"
        tiny.write_bytes(self.archive("tiny", self.right, payload=b"x").read_bytes())
        tiny.chmod(0o600)
        os.utime(tiny, (1_700_000_000 + 9 * 86400,) * 2)
        self.assertEqual(backup_check.check(folder, self.right, gnupghome=self.pub), {"backup_size": backup_check.SIZE_PHRASE})
        tiny.unlink()                                          # fictional file made by this test
        wrong = folder / "accounts-20260109T000000Z-cccccccc.sqlite3.gpg"
        wrong.write_bytes(self.archive("w", self.wrong).read_bytes())
        wrong.chmod(0o600)
        os.utime(wrong, (1_700_000_000 + 9 * 86400,) * 2)
        self.assertEqual(backup_check.check(folder, self.right, gnupghome=self.pub), {"backup_valid": backup_check.RECIPIENT_PHRASE})

    def test_no_archives_leaves_it_to_the_age_check(self):
        empty = self.root / "none"
        empty.mkdir(mode=0o700)
        self.assertEqual(backup_check.check(empty, self.right, gnupghome=self.pub), {})


class Wiring(Case):
    def test_probe_runs_the_checks_and_problems_include_them(self):
        with patch.dict(os.environ, {"ACCOUNTS_BACKUP_RECIPIENT": "abc"}):
            f = pi_health.probe(self.dir / "absent.sqlite3", self.dir)
        self.assertEqual(f["backup_checks"], {})                  # empty folder: left to the age check
        found = pi_health.problems(facts(backup_checks={"backup_size": backup_check.SIZE_PHRASE}))
        self.assertEqual(found, {"backup_size": backup_check.SIZE_PHRASE})
        self.assertEqual(pi_health.problems(facts()), {})

    def test_size_problem_is_posted_once_and_clears_when_a_normal_archive_arrives(self):
        state = self.dir / "s.json"
        bad = dict(backup_checks={"backup_size": backup_check.SIZE_PHRASE})
        first = pi_health.check(CONFIG, facts(**bad), state)
        self.assertEqual(first, ["🚨 Newest backup is much smaller than usual"])
        self.assertEqual(pi_health.check(CONFIG, facts(now=1_800_003_600.0, **bad), state), [])
        self.assertEqual(pi_health.check(CONFIG, facts(now=1_800_007_200.0), state), ["✅ Recovered: backup_size"])

    def test_phrases_are_fixed_and_carry_no_paths_keys_or_digits(self):
        self.assertGreaterEqual(len(PHRASES), 8)
        for phrase in PHRASES:
            self.assertNotRegex(phrase, r"[/\\0-9]|\.gpg|sqlite|[A-F0-9]{8}")


class Unit(unittest.TestCase):
    def test_backup_unit_fails_instead_of_skipping(self):
        text = (DEPLOY / "accounts-backup.service").read_text()
        directives = [l for l in text.splitlines() if l and not l.startswith("#")]
        # Condition* skips silently; Assert* leaves the unit inactive, not failed (both proved on the Pi): neither may be used.
        self.assertFalse([l for l in directives if l.startswith(("Condition", "Assert"))])
        pre = [l for l in directives if l.startswith("ExecStartPre=")]
        self.assertEqual(len(pre), 1)
        self.assertIn("mountpoint -q /mnt/accounts-backup", pre[0])
        self.assertIn("exit 1", pre[0])
        self.assertLess(text.index("ExecStartPre="), text.index("ExecStart=/bin/sh"))


if __name__ == "__main__":
    unittest.main()
