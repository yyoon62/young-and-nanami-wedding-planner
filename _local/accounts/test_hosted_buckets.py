"""L34 hosted: the Buckets tab and its writes on the host (fictional data, no network).

Run with the hosted venv: python -m unittest -q test_hosted_buckets
"""
from contextlib import closing
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_hosted import HAS_CRYPTO, NOW, ORIGIN, RSA, login, request, running
import seed_fictional                      # test_hosted puts deploy/ on sys.path


@unittest.skipUnless(HAS_CRYPTO, "install requirements-hosted.txt for hosted acceptance")
class HostedBuckets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.rsa = RSA(tmp.name)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name).resolve() / "fictional.db"
        seed_fictional.seed(self.db, transactions=False)       # includes one fictional bucket: the host must start with it
        ctx = running(self.db, self.rsa, lambda: NOW)
        self.server = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.jar = {}
        assert login(self.server, self.rsa, self.jar, email="member.alpha@gmail.com")[0] == 204

    def moves(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute("SELECT COUNT(*) FROM bucket_moves").fetchone()[0]

    def page(self):
        status, headers, body = request(self.server, "/buckets", jar=self.jar)
        return status, headers, body.decode()

    def test_signed_out_is_refused(self):
        self.assertEqual(request(self.server, "/buckets")[0], 401)
        self.assertEqual(request(self.server, "/buckets", dict(action="add", bucket="1", amount="5", view="Household",
                                                               currency="USD"), origin=ORIGIN)[0], 401)

    def test_page_shows_the_seeded_bucket_with_no_scripts(self):
        status, headers, html = self.page()
        self.assertEqual(status, 200)
        self.assertIn("Fictional TV", html)
        csp = headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)          # no scripts and no fetch on this page at all
        self.assertNotIn("script-src", csp)
        self.assertNotIn("<script", html)

    def test_writes_need_session_exact_origin_and_csrf(self):
        _, _, html = self.page()
        token = re.search(r'name="token" value="([^"]+)"', html)[1]
        bucket = re.search(r'name="bucket" value="(\d+)"', html)[1]
        form = dict(action="add", bucket=bucket, amount="25", note="", view="Household", currency="USD")
        before = self.moves()
        for bad in ("", "wrong"):
            self.assertEqual(request(self.server, "/buckets", dict(form, token=bad), jar=self.jar, origin=ORIGIN)[0], 403)
        self.assertEqual(request(self.server, "/buckets", dict(form, token=token), jar=self.jar,
                                 origin="https://evil.example")[0], 403)
        self.assertEqual(self.moves(), before)
        status, headers, _ = request(self.server, "/buckets", dict(form, token=token), jar=self.jar, origin=ORIGIN)
        self.assertEqual(status, 303)
        self.assertIn(f"#bkt-{bucket}", headers["Location"])
        self.assertEqual(self.moves(), before + 1)


if __name__ == "__main__":
    unittest.main()
