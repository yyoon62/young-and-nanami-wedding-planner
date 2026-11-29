"""OpenCode as the classifier's second, fixed provider. Fictional data; no socket is ever opened."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import unittest
import urllib.error
from unittest import mock

import tx_classifier as C
from test_classifier import Base, answer, tool_reply
from tx_fixture import block_network

sys.path.insert(0, str(Path(__file__).resolve().parent / "deploy"))
import check_classifier_key
import set_anthropic_key as setter

OKEY = "oc-fictional-OPENCODE-0123456789abcdefXYZ"
AKEY = "sk-ant-fictional-ANTHROPIC-0123456789abcdef"
OPENCODE_URL = "https://opencode.ai/inference/anthropic/v1/messages"


class FakeOpener:
    """Stands in for C.opener(): records the Request, answers by cleaned merchant text, opens no socket."""
    def __init__(self, mapping=None, error=None):
        self.requests, self.mapping, self.error = [], mapping or {}, error

    def __call__(self):
        return self

    def open(self, request, timeout=None):
        self.requests.append(request)
        if self.error:
            raise self.error
        status, payload = answer(self.mapping)(json.loads(request.data))
        return _Response(status, payload)


class _Response:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.payload if n < 0 else self.payload[:n]


class Provider(Base, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.data = self.path.parent
        self.put("2026-11-03", "-12.40", "Maple Cafe")
        self.enable()

    def place(self, name, value, mode=0o600):
        target = self.data / name
        target.write_text(value + "\n")
        os.chmod(target, mode)

    def run_production(self, opener, environ):
        """The real path: transport=None, so the key files choose the destination."""
        with block_network(), mock.patch.object(C, "opener", opener):
            return C.run_classifier(self.path, now=1_000_000, environ=environ)

    # ---- choosing the provider
    def test_the_key_files_choose_the_provider_and_the_default_is_anthropic(self):
        self.assertEqual(C.provider_for(self.data, {}), "anthropic")
        self.assertEqual(C.provider_for(None, {}), "anthropic")
        self.place("opencode.key", OKEY)
        self.assertEqual(C.provider_for(self.data, {}), "opencode")
        self.assertEqual(C.provider_for(self.data, {"ANTHROPIC_API_KEY": AKEY}), "anthropic")   # an env key always wins
        self.assertEqual(C.load_key(self.data, {})[:2], (OKEY, "file"))
        self.assertEqual(C.load_key(self.data, {"ANTHROPIC_API_KEY": AKEY})[:2], (AKEY, "environment"))

    def test_an_opencode_key_beats_an_anthropic_key_file_and_removing_it_goes_back(self):
        self.place("anthropic.key", AKEY)
        self.assertEqual((C.provider_for(self.data, {}), C.load_key(self.data, {})[0]), ("anthropic", AKEY))
        self.place("opencode.key", OKEY)
        self.assertEqual((C.provider_for(self.data, {}), C.load_key(self.data, {})[0]), ("opencode", OKEY))
        (self.data / "opencode.key").unlink()
        self.assertEqual((C.provider_for(self.data, {}), C.load_key(self.data, {})[0]), ("anthropic", AKEY))

    def test_the_opencode_key_file_must_be_private_like_the_other_one(self):
        self.place("opencode.key", OKEY, mode=0o644)
        key, source, problem = C.load_key(self.data, {})
        self.assertIsNone(key)
        self.assertIn("mode 0600", problem)
        opener = FakeOpener()
        self.run_production(opener, {})
        self.assertEqual(opener.requests, [])                      # nothing is sent without a usable key

    # ---- what goes over the wire
    def test_production_sends_to_the_one_fixed_opencode_url_with_both_auth_forms(self):
        self.place("opencode.key", OKEY)
        opener = FakeOpener({"maple cafe": ("Dining", "🍽️", 0.95)})
        result = self.run_production(opener, {})
        self.assertEqual(len(opener.requests), 1)
        request = opener.requests[0]
        self.assertEqual(request.full_url, OPENCODE_URL)
        headers = {k.lower(): v for k, v in request.header_items()}
        self.assertEqual(headers["authorization"], f"Bearer {OKEY}")
        self.assertEqual(headers["x-api-key"], OKEY)
        self.assertEqual(headers["anthropic-version"], C.API_VERSION)
        body = json.loads(request.data)
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertNotIn("12.40", request.data.decode())           # still only cleaned merchant names
        self.assertEqual((result.sent, result.stored), (1, 1))
        self.assertEqual(self.cache()["maple cafe"][0], "Dining")

    def test_the_anthropic_path_is_unchanged_and_has_no_bearer_header(self):
        self.place("opencode.key", OKEY)                           # present, but an environment key means Anthropic
        opener = FakeOpener({"maple cafe": ("Dining", "🍽️", 0.95)})
        self.run_production(opener, {"ANTHROPIC_API_KEY": AKEY})
        request = opener.requests[0]
        self.assertEqual(request.full_url, C.URL)
        headers = {k.lower(): v for k, v in request.header_items()}
        self.assertEqual(headers["x-api-key"], AKEY)
        self.assertNotIn("authorization", headers)

    def test_destinations_are_a_closed_fixed_set_and_the_host_guard_holds(self):
        self.assertEqual(set(C.PROVIDERS), {"anthropic", "opencode"})
        for name, p in C.PROVIDERS.items():
            self.assertTrue(p["url"].startswith("https://" + p["host"] + "/"), name)
        with self.assertRaises(C.TransportError):
            C.real_transport({}, b"{}", provider="somewhere-else")
        bad = dict(C.PROVIDERS["opencode"], url="https://evil.example/inference/anthropic/v1/messages")
        with mock.patch.dict(C.PROVIDERS, {"opencode": bad}), mock.patch.object(C, "opener") as opener, \
                self.assertRaises(C.TransportError):
            C.real_transport({}, b"{}", provider="opencode")
        opener.assert_not_called()

    # ---- messages
    def test_failures_name_the_provider_that_answered(self):
        self.place("opencode.key", OKEY)
        for code, words in ((401, "OpenCode rejected the key (HTTP 401)"), (400, "OpenCode did not accept the request (HTTP 400)"),
                            (429, "OpenCode is rate limiting")):
            with self.subTest(code=code):
                with self.db:
                    C.set_setting(self.db, "next_try_at", 0)
                    C.set_setting(self.db, "failures", 0)
                err = urllib.error.HTTPError(OPENCODE_URL, code, "x", {}, None)
                result = self.run_production(FakeOpener(error=err), {})
                self.assertIn(words, result.status)
        self.assertIn("credit", self.run_production_message_400())

    def run_production_message_400(self):
        with self.db:
            C.set_setting(self.db, "next_try_at", 0)
        err = urllib.error.HTTPError(OPENCODE_URL, 400, "x", {}, None)
        return self.run_production(FakeOpener(error=err), {}).status

    def test_the_page_says_when_it_sends_through_opencode(self):
        clean = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertNotIn("Sending through OpenCode", self.page())
            self.place("opencode.key", OKEY)
            html = self.page()
            self.assertIn("Key found (file). Sending through OpenCode.", html)
            self.assertNotIn(OKEY, html)


class Helpers(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve() / "data"

    def test_the_key_helper_writes_the_providers_own_file(self):
        self.assertEqual(setter.save(self.dir, OKEY, provider="opencode"), self.dir / "opencode.key")
        self.assertEqual(setter.save(self.dir, AKEY), self.dir / "anthropic.key")
        self.assertEqual(oct((self.dir / "opencode.key").stat().st_mode & 0o777), "0o600")
        self.assertEqual(C.provider_for(self.dir, {}), "opencode")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("getpass.getpass", return_value=OKEY) as ask, redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(setter.main(["--provider", "opencode", "--dir", str(self.dir / "second"), "--replace"]), 0)
        self.assertIn("OpenCode API key (hidden)", ask.call_args.args[0])
        self.assertNotIn(OKEY, out.getvalue() + err.getvalue())
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            setter.main(["--provider", "elsewhere"])

    def run_check(self, opener):
        lines = []
        clean = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}      # an env key would (rightly) win
        with mock.patch.object(C, "opener", opener), mock.patch.dict(os.environ, clean, clear=True):
            return check_classifier_key.check(self.dir, out=lines.append), lines

    def test_the_check_reports_credit_problems_in_the_providers_words_and_never_the_key(self):
        setter.save(self.dir, OKEY, provider="opencode")
        body = json.dumps({"error": {"type": "invalid_request_error",
                                     "message": f"Your credit balance is too low ({OKEY} rejected)."}}).encode()
        err = urllib.error.HTTPError(OPENCODE_URL, 400, "Bad", {}, io.BytesIO(body))
        code, lines = self.run_check(FakeOpener(error=err))
        self.assertEqual(code, 1)
        text = "\n".join(lines)
        self.assertIn("Provider: OpenCode", text)
        self.assertIn("HTTP 400 | invalid_request_error | Your credit balance is too low", text)
        self.assertNotIn(OKEY, text)

    def test_the_check_sends_no_financial_data_and_succeeds_on_a_200(self):
        setter.save(self.dir, OKEY, provider="opencode")
        opener = FakeOpener()
        opener.open = lambda request, timeout=None: (opener.requests.append(request), _Response(200, b"{}"))[1]
        code, lines = self.run_check(opener)
        self.assertEqual(code, 0)
        self.assertIn("accepted", lines[-1])
        sent = json.loads(opener.requests[0].data)
        self.assertEqual(sent["messages"][0]["content"], "Reply with the word ok.")
        self.assertEqual(opener.requests[0].full_url, OPENCODE_URL)

    def test_the_check_without_a_key_says_so(self):
        code, lines = self.run_check(FakeOpener())
        self.assertEqual(code, 1)
        self.assertIn("No usable key", lines[0])


if __name__ == "__main__":
    unittest.main()
