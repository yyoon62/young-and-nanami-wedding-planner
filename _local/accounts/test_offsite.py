"""Offsite B2 copy: the uploader (deploy/offsite_b2.py) and pi_health's offsite age. Fictional files; no network."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "deploy"))
import offsite_b2  # noqa: E402
import pi_health  # noqa: E402
from test_notify import facts  # noqa: E402

GOOD_CAPS = ["writeFiles", "deleteFiles", "bypassGovernance", "writeFileRetentions"]
NAMES = ["accounts-20261210T050058Z-5c1ddb87.sqlite3.gpg", "accounts-20261211T050758Z-c2966c0d.sqlite3.gpg"]


class FakeB2:
    """Stands in for offsite_b2.call: records uploads, can fail uploads or report a bad checksum."""
    def __init__(self, caps=GOOD_CAPS, bucket_id="b1", fail_uploads=0, bad_sha=False):
        self.caps, self.bucket_id, self.fail_uploads, self.bad_sha = caps, bucket_id, fail_uploads, bad_sha
        self.uploads, self.upload_urls = [], 0

    def __call__(self, url, headers, body=None, timeout=60):
        if url.endswith("b2_authorize_account"):
            return {"authorizationToken": "t", "apiInfo": {"storageApi": {
                "apiUrl": "https://api.example", "bucketId": self.bucket_id, "bucketName": "accounts-pi",
                "capabilities": self.caps}}}
        if url.endswith("b2_get_upload_url"):
            self.upload_urls += 1
            return {"uploadUrl": "https://up.example", "authorizationToken": "u"}
        if self.fail_uploads:
            self.fail_uploads -= 1
            raise RuntimeError("B2 HTTP 503")
        self.uploads.append(headers)
        sha = "0" * 40 if self.bad_sha else hashlib.sha1(body).hexdigest()
        return {"fileId": f"id{len(self.uploads)}", "contentSha1": sha, "contentLength": len(body)}


class Uploader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.src = d / "backups"
        self.src.mkdir()
        for n in NAMES:
            (self.src / n).write_bytes(os.urandom(4096))
        (self.src / "notes.txt").write_text("ignored")
        key, env = d / "b2.env", d / "backup.env"
        key.write_text("B2_KEY_ID=kid\nB2_APP_KEY=secret\n")
        key.chmod(0o600)
        env.write_text(f"ACCOUNTS_BACKUP_DIR={self.src}\n")
        self.state = d / "offsite-b2.tsv"
        for name, value in (("KEY_FILE", str(key)), ("BACKUP_ENV", str(env)), ("STATE", str(self.state))):
            p = patch.object(offsite_b2, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(offsite_b2.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def run_with(self, fake, *argv):
        with patch.object(offsite_b2, "call", fake), patch.object(sys, "argv", ["offsite_b2.py", *argv]):
            return offsite_b2.main()

    def logged(self):
        return [line.split("\t")[0] for line in self.state.read_text().splitlines()] if self.state.exists() else []

    def test_uploads_new_archives_once_with_a_compliance_lock(self):
        fake = FakeB2()
        self.assertEqual(self.run_with(fake), 0)
        self.assertEqual(sorted(h["X-Bz-File-Name"] for h in fake.uploads), NAMES)
        for h in fake.uploads:
            self.assertEqual(h["X-Bz-File-Retention-Mode"], "compliance")
            until = int(h["X-Bz-File-Retention-Retain-Until-Timestamp"]) / 1000
            self.assertAlmostEqual(until - time.time(), 30 * 86400, delta=120)
        self.assertEqual(self.logged(), NAMES)
        again = FakeB2()
        self.assertEqual(self.run_with(again), 0)
        self.assertEqual(again.uploads, [])                       # nothing new: nothing re-sent

    def test_check_uploads_nothing(self):
        fake = FakeB2()
        self.assertEqual(self.run_with(fake, "--check"), 0)
        self.assertEqual((fake.uploads, self.logged()), ([], []))

    def test_refuses_admin_or_unscoped_keys(self):
        for fake in (FakeB2(caps=GOOD_CAPS + ["deleteBuckets"]), FakeB2(caps=GOOD_CAPS + ["writeKeys"]), FakeB2(bucket_id=None)):
            with self.subTest(fake.caps), self.assertRaisesRegex(RuntimeError, "refusing"):
                self.run_with(fake)
            self.assertEqual(fake.uploads, [])

    def test_refuses_a_readable_key_file(self):
        Path(offsite_b2.KEY_FILE).chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "0600"):
            self.run_with(FakeB2())

    def test_retries_then_fails_loudly_and_keeps_what_was_sent(self):
        self.assertEqual(self.run_with(FakeB2(fail_uploads=2)), 0)    # two hiccups, third try works
        self.assertEqual(self.logged(), NAMES)
        (self.src / "accounts-20261212T051458Z-0116550e.sqlite3.gpg").write_bytes(os.urandom(4096))
        with self.assertRaisesRegex(RuntimeError, "upload of .* failed"):
            self.run_with(FakeB2(fail_uploads=3))
        self.assertEqual(self.logged(), NAMES)                         # the failed one is retried next night

    def test_bad_checksum_or_tiny_archive_fails(self):
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            self.run_with(FakeB2(bad_sha=True))
        self.assertEqual(self.logged(), [])
        (self.src / NAMES[0]).write_bytes(b"x" * 10)
        with self.assertRaisesRegex(RuntimeError, "suspiciously small"):
            self.run_with(FakeB2())

    def test_script_exits_1_with_one_line_when_the_key_is_missing(self):
        env = {**os.environ, "HOME": self.tmp.name}
        run = subprocess.run([sys.executable, "-I", offsite_b2.__file__], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stdout, "")
        self.assertRegex(run.stderr, r"^Offsite copy FAILED: .*b2\.env.*\n$")


class Health(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key, self.log = Path(self.tmp.name) / "b2.env", Path(self.tmp.name) / "offsite-b2.tsv"

    def test_offsite_age_reads_the_newest_upload(self):
        self.assertEqual(pi_health.offsite_age(self.key, self.log), (False, None))      # no key: feature off
        self.key.write_text("x")
        self.assertEqual(pi_health.offsite_age(self.key, self.log), (True, None))       # on, nothing uploaded
        self.log.write_text("a\ts\tid\t2026-12-12T06:00:00Z\nb\ts\tid\t2026-12-13T06:00:00Z\n")
        on, age = pi_health.offsite_age(self.key, self.log, clock=lambda: 1797141600.0 + 3600)  # 2026-12-13T06:00Z + 1 h
        self.assertTrue(on)
        self.assertAlmostEqual(age, 3600, delta=1)

    def test_problems_and_digest(self):
        self.assertNotIn("offsite", pi_health.problems(facts()))                          # off: silent
        self.assertNotIn("offsite", pi_health.problems(facts(offsite_on=True, offsite_age=3 * 3600)))
        self.assertEqual(pi_health.problems(facts(offsite_on=True, offsite_age=None))["offsite"], "No offsite copy uploaded yet")
        self.assertIn("Newest offsite copy is 2 days ago",
                      pi_health.problems(facts(offsite_on=True, offsite_age=50 * 3600)).values())
        self.assertIn("☁️ offsite 3 h ago", pi_health.digest_text(facts(offsite_on=True, offsite_age=3 * 3600)))
        self.assertNotIn("offsite", pi_health.digest_text(facts()))


if __name__ == "__main__":
    unittest.main()
