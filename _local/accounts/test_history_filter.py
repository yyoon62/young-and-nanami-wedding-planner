"""Clicking account names in the Accounts table filters Net worth history to those accounts."""
from pathlib import Path
import tempfile
import unittest

from test_history import populate, request, running, table
from server import init_db


class AccountFilter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "accounts.sqlite3"
        init_db(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_names_link_and_filter_history(self):
        with running(self.path) as server:
            populate(server)
            status, html = request(server, "/")
            self.assertEqual(status, 200)
            self.assertIn('href="/?acct=1" aria-pressed="false"', html)          # Harbor savings
            self.assertNotIn('href="/?acct=4"', html)                             # excluded: not a filter link
            self.assertEqual(table(html, "USD")[-1], ("2024-11-05", "USD 100.00"))  # 120 - 20

            status, html = request(server, "/?acct=1")
            self.assertEqual(status, 200)
            self.assertEqual(table(html, "USD"), [("2024-11-01", "USD 100.00"), ("2024-11-05", "USD 120.00")])
            self.assertNotIn("JPY net worth", html)
            self.assertIn('class="nw-acct-filter"', html)
            self.assertIn('href="/" title="Remove from the filter"', html)
            self.assertIn('href="/?acct=1%2C2" aria-pressed="false"', html)      # Elm card adds to the filter
            self.assertIn('href="/" aria-pressed="true"', html)                  # again = remove

            status, html = request(server, "/?acct=1,2")
            self.assertEqual(table(html, "USD")[-1], ("2024-11-05", "USD 100.00"))

            # a form post keeps the filter in the redirect
            status, _ = request(server, "/rename/2", nickname="Elm card", view="Household", nw_acct="1,2")
            self.assertEqual(status, 303)

    def test_bad_or_stale_filters(self):
        with running(self.path) as server:
            populate(server)
            self.assertEqual(request(server, "/?acct=x")[0], 400)
            status, html = request(server, "/?acct=4,99")      # excluded and missing ids drop out
            self.assertEqual(status, 200)
            self.assertNotIn('class="nw-acct-filter"', html)
            self.assertEqual(table(html, "USD")[-1], ("2024-11-05", "USD 100.00"))
            status, html = request(server, "/?view=Nanami&acct=1")   # not in this owner view
            self.assertNotIn('class="nw-acct-filter"', html)


if __name__ == "__main__":
    unittest.main()
