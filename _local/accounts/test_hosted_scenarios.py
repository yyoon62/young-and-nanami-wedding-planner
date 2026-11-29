"""L33 hosted: the Scenarios tab, its slider fragment and its saves on the host (fictional data, no network).

Run with the hosted venv: python -m unittest -q test_hosted_scenarios
"""
from contextlib import closing
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_hosted import HAS_CRYPTO, NOW, ORIGIN, RSA, login, request, running
import seed_fictional                      # test_hosted puts deploy/ on sys.path
import scenarios

FORM = {**{k: str(v) for k, v in scenarios.DEFAULTS.items()}, "view": "Household", "currency": "USD", "years": "10"}


@unittest.skipUnless(HAS_CRYPTO, "install requirements-hosted.txt for hosted acceptance")
class HostedScenarios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.rsa = RSA(tmp.name)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name).resolve() / "fictional.db"
        seed_fictional.seed(self.db, transactions=False)       # includes one fictional saved scenario: the host must start with it
        ctx = running(self.db, self.rsa, lambda: NOW)
        self.server = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.jar = {}
        assert login(self.server, self.rsa, self.jar, email="member.alpha@gmail.com")[0] == 204

    def names(self):
        with closing(sqlite3.connect(self.db)) as db:
            return [r[0] for r in db.execute("SELECT name FROM scenarios ORDER BY name")]

    def get(self, target, jar=None):
        status, headers, body = request(self.server, target, jar=self.jar if jar is None else jar)
        return status, headers, body.decode()

    def token(self):
        return re.search(r'name="token" value="([^"]+)"', self.get("/?chart=scenarios")[2])[1]

    def test_signed_out_requests_are_refused_everywhere(self):
        for target in ("/?chart=scenarios", "/?chart=scenarios&fragment=1"):
            self.assertEqual(request(self.server, target)[0], 401, target)
        self.assertEqual(request(self.server, "/scenarios", dict(FORM, action="save_as", name="X"), origin=ORIGIN)[0], 401)

    def test_page_and_fragment_for_a_member_with_same_origin_fetch_only_here(self):
        status, headers, html = self.get("/?chart=scenarios")
        self.assertEqual(status, 200)
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertIn("Fictional Plan A", html)                  # the seeded scenario survived the hosted start
        status, headers, frag = self.get("/?chart=scenarios&fragment=1&f=1&wed=100000")
        self.assertEqual((status, headers["Cache-Control"]), (200, "no-store"))
        self.assertIn("stack-chart", frag)
        self.assertIn("connect-src 'none'", self.get("/?chart=projection")[1]["Content-Security-Policy"])

    def test_writes_need_session_exact_origin_and_csrf(self):
        token = self.token()
        before = self.names()
        for bad in ("", "wrong"):
            self.assertEqual(request(self.server, "/scenarios", dict(FORM, action="save_as", name="Hosted B", token=bad),
                                     jar=self.jar, origin=ORIGIN)[0], 403, bad)
        self.assertEqual(request(self.server, "/scenarios", dict(FORM, action="save_as", name="Hosted B", token=token),
                                 jar=self.jar, origin="https://evil.example")[0], 403)
        self.assertEqual(request(self.server, "/scenarios", dict(FORM, action="save_as", name="Hosted B", token=token),
                                 jar={}, origin=ORIGIN)[0], 401)
        self.assertEqual(self.names(), before)
        status, headers, _ = request(self.server, "/scenarios", dict(FORM, action="save_as", name="Hosted B", token=token),
                                     jar=self.jar, origin=ORIGIN)
        self.assertEqual(status, 303)
        self.assertEqual(self.names(), sorted(before + ["Hosted B"]))


if __name__ == "__main__":
    unittest.main()
