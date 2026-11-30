"""Dark mode: the nav toggle (cookie, no script) and the dark palette in style.css."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import server
from test_projections import request

CSS = (Path(__file__).with_name("style.css")).read_text()




class ThemeLink(unittest.TestCase):
    def test_link_cycles_auto_dark_light(self):
        self.assertIn("to=dark", server.theme_link("auto"))
        self.assertIn("to=light", server.theme_link("dark"))
        self.assertIn("to=auto", server.theme_link("light"))

    def test_return_only_to_this_site(self):
        host = "http://localhost:8765"
        self.assertEqual(server.theme_return("http://localhost:8765/transactions?period=30d", host),
                         "/transactions?period=30d")
        for bad in ("https://evil.example/", "http://evil.example/x", "", None, "javascript:x",
                    "http://localhost:8765//evil.example/", "https://localhost:8765/"):
            self.assertEqual(server.theme_return(bad, host), "/", bad)


class Endpoint(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(tmp) / "fictional.sqlite3"
        server.init_db(path)
        self.fixture = SimpleNamespace(db=path, token="local-fixture-token", auth=None, server_port=8765,
                                       batch=None, logo_dir=None, notices=[])

    def get(self, target, cookie=None):
        headers = (("Cookie", cookie),) if cookie else ()
        return request(server.Handler, self.fixture, target, headers=headers)

    def test_default_is_auto_with_no_data_theme(self):
        status, _, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertNotIn("data-theme", html)
        self.assertIn('class="theme-toggle"', html)
        self.assertIn("◐ Auto", html)

    def test_cookie_pins_the_theme_on_html(self):
        _, _, html = self.get("/transactions", cookie="other=1; theme=dark")
        self.assertIn('<html lang="en" data-theme="dark">', html)
        self.assertIn("☾ Dark", html)
        _, _, html = self.get("/", cookie="theme=bogus")
        self.assertNotIn("data-theme", html)

    def test_toggle_sets_cookie_and_returns_to_the_page(self):
        status, headers, _ = request(server.Handler, self.fixture, "/theme?to=light",
                                    headers=(("Referer", "http://localhost:8765/transactions?period=30d"),))
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/transactions?period=30d")
        self.assertTrue(headers["Set-Cookie"].startswith("theme=light; Max-Age="))
        status, headers, _ = request(server.Handler, self.fixture, "/theme?to=auto",
                                    headers=(("Referer", "https://evil.example/"),))
        self.assertEqual(headers["Location"], "/")
        self.assertIn("Max-Age=0", headers["Set-Cookie"])

    def test_no_script_added_and_csp_unchanged(self):
        _, headers, html = self.get("/", cookie="theme=dark")
        self.assertNotIn("theme.js", html)
        self.assertEqual(headers["Content-Security-Policy"].count("script-src"), 1)   # Accounts already had one


class Palette(unittest.TestCase):
    def test_dark_palette_both_ways(self):
        self.assertIn("@media (prefers-color-scheme: dark)", CSS)
        self.assertIn(":root:not([data-theme=light])", CSS)
        self.assertIn(":root[data-theme=dark]", CSS)

    def test_rules_use_variables_not_light_literals(self):
        rules = CSS.split("--shadow: 0 0 0;", 2)[-1]       # everything after the dark palette blocks
        for literal in ("#2b2320", "#fff;", "#faf5ef", "#f0e8df", "#e6ddd4", "#fdf0d5", "#fbe3e1"):
            self.assertNotIn(literal, rules, literal)


if __name__ == "__main__":
    unittest.main()
