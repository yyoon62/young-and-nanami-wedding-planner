"""Subscriptions tab: names (known services, yours), notes, subscription vs other, likely cancelled, the POST. Fictional."""
from datetime import date
import re
import unittest
from urllib.parse import urlsplit

import subscriptions_ui as ui
from tx_fixture import Fixture, put_row, source_of

TODAY = date(2026, 11, 28)
VIEWS = {"Household", "Young", "Nanami"}
TOKEN = "t" * 32


class Base(Fixture):
    def setUp(self):
        super().setUp()
        self.card = self.account("Fictional Card", kind="Credit Card", owner="Joint")
        self.src = source_of(self.db, self.card)
        self.nanami = self.account("Nanami Card", kind="Credit Card", owner="Nanami")

    def put(self, days, amount, description, account=None):
        account = account or self.card
        for day in days:
            put_row(self.db, account, source_of(self.db, account), "USD", day, amount, description)

    def html(self, query=""):
        with self.db:
            return ui.render(self.db, query, token=TOKEN, allowed_views=VIEWS, today=TODAY)

    def post(self, **data):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return ui.post(self.db, {"view": "Household", "action": "save", **data}, allowed_views=VIEWS)

    def card_html(self, html, name):
        cards = re.findall(r'<article class="bkt-card sub-card[^"]*" id="sub-\d+">.*?</article>', html, re.S)
        return next(c for c in cards if f"<h3>{name}</h3>" in c)

    def row_of(self, description):
        return self.db.execute("SELECT max(row_id) FROM account_transactions WHERE description=?", (description,)).fetchone()[0]


class Page(Base, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.put(("2026-08-14", "2026-09-14", "2026-10-14", "2026-11-14"), "-15.49", "NETFLIX.COM")
        self.put(("2026-09-02", "2026-10-02", "2026-11-02"), "-12.00", "ZQX DIGITAL SVCS")       # unknown merchant
        self.put(("2026-09-01", "2026-10-01", "2026-11-01"), "-2400.00", "MAPLE PROPERTY MGMT")  # rent: not a sub
        self.put(("2026-03-20", "2026-04-20", "2026-05-20", "2026-06-20"), "-10.99", "SPOTIFY USA")   # stopped in June
        self.put(("2025-12-05", "2026-01-05", "2026-02-05"), "-9.99", "HULU")                    # stopped > 6 months ago
        self.put(("2026-09-09", "2026-10-09", "2026-11-09"), "-6.99", "DISNEY PLUS", account=self.nanami)

    def test_known_services_are_named_and_unknown_ones_ask_for_a_name(self):
        html = self.html()
        self.assertIn("<h3>Netflix</h3>", html)
        unknown = self.card_html(html, "Zqx Digital Svcs")
        self.assertIn("Not sure what this is?", unknown)
        self.assertNotIn("Not sure what this is?", self.card_html(html, "Netflix"))

    def test_tiles_count_active_subscriptions_only(self):
        tiles = self.html().split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("<strong>2</strong>", tiles)                       # Netflix and Disney+ (known services)
        self.assertIn("$22.48", tiles)                                    # 15.49 + 6.99 a month
        self.assertIn("$269.76", tiles)                                   # x 12
        self.assertIn("2 other recurring charges", tiles)                # rent and the unknown $12

    def test_rent_is_under_other_recurring_and_spotify_is_likely_cancelled(self):
        html = self.html()
        other = html.split("🧾 Other recurring charges (2)", 1)[1].split("🛑", 1)[0]
        self.assertIn("Maple Property Mgmt", other)
        self.assertIn("Zqx Digital Svcs", other)
        cancelled = html.split("🛑 Likely cancelled (1)", 1)[1].split("</details>", 1)[0]
        self.assertIn("Spotify", cancelled)
        self.assertIn("last charged Jun 20", cancelled)
        self.assertNotIn("Hulu", html)                                   # stopped more than 6 months ago

    def test_a_person_view_shows_their_accounts_and_joint_ones(self):
        self.assertNotIn("Disney+", self.html("view=Young"))
        self.assertIn("Disney+", self.html("view=Nanami"))
        self.assertIn("Netflix", self.html("view=Nanami"))               # joint card

    def test_name_note_and_kind_are_saved_and_shown(self):
        row = self.row_of("ZQX DIGITAL SVCS")
        location = self.post(row=str(row), name="Cloud backup", note="Young's laptop backup, 2 TB", kind="sub")
        self.assertEqual(location, f"/subscriptions?open={row}#sub-{row}")
        card = self.card_html(self.html(urlsplit(location).query), "Cloud backup")
        self.assertIn("Young&#x27;s laptop backup, 2 TB", card)
        self.assertIn('<details class="bkt-drawer" open>', card)
        self.post(row=str(self.row_of("MAPLE PROPERTY MGMT")), name="", note="", kind="sub")
        self.assertIn("<strong>4</strong>", self.html())                 # the backup and rent moved to subscriptions
        self.post(row=str(self.row_of("NETFLIX.COM")), name="", note="", kind="other")
        self.assertIn("<strong>3</strong>", self.html())

    def test_a_label_survives_a_price_change(self):
        self.post(row=str(self.row_of("NETFLIX.COM")), name="Netflix family", note="", kind="auto")
        self.put(("2026-12-14",), "-17.99", "NETFLIX.COM")
        with self.db:
            html = ui.render(self.db, "", token=TOKEN, allowed_views=VIEWS, today=date(2026, 12, 20))
        card = self.card_html(html, "Netflix family")
        self.assertIn("▲ Up from $15.49", card)

    def test_bad_input_is_refused_without_saving(self):
        row = self.row_of("NETFLIX.COM")
        self.assertIn("error=name", self.post(row=str(row), name="x" * 41, note="", kind="auto"))
        self.assertIn("error=kind", self.post(row=str(row), name="", note="", kind="maybe"))
        self.assertIn("error=gone", self.post(row=str(self.row_of("HULU") + 999), name="", note="", kind="auto"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM subscription_labels").fetchone(), (0,))
        with self.assertRaises(ui.Problem):
            self.post(row=str(row), view="Bob")
        with self.assertRaises(ui.Problem):
            self.html("view=Young&view=Nanami")
        with self.assertRaises(ui.Problem) as caught:
            ui.render(self.db, "view=Nanami", token=TOKEN, allowed_views={"Young"}, today=TODAY)
        self.assertEqual(caught.exception.status, 403)


class Empty(Base, unittest.TestCase):
    def test_no_subscriptions_yet(self):
        self.put(("2026-11-02",), "-40.00", "BOOKSHOP")
        self.assertIn("No subscriptions found yet", self.html())


class Server(Base, unittest.TestCase):
    def test_the_tab_is_in_the_nav_and_a_post_needs_the_token(self):
        from l29_fixture import fetch, running
        self.put(("2026-09-14", "2026-10-14", "2026-11-14"), "-15.49", "NETFLIX.COM")
        row = self.row_of("NETFLIX.COM")
        with running(self.path) as srv:
            status, _h, body = fetch(srv, "/subscriptions")
            self.assertEqual(status, 200)
            self.assertIn('<a href="/subscriptions" aria-current="page">Subscriptions</a>', body)
            self.assertIn("<h3>Netflix</h3>", body)
            from contextlib import closing
            from http.client import HTTPConnection
            with closing(HTTPConnection("127.0.0.1", srv.server_port, timeout=5)) as conn:
                conn.request("POST", "/subscriptions", f"action=save&row={row}&name=X&note=&kind=auto",
                             {"Content-Type": "application/x-www-form-urlencoded"})
                self.assertEqual(conn.getresponse().status, 403)
            status, headers, _ = fetch(srv, "/subscriptions", dict(view="Household", action="save", row=str(row),
                                                                   name="Netflix (Nanami)", note="", kind="auto"))
            self.assertEqual(status, 303)
            self.assertIn("<h3>Netflix (Nanami)</h3>", fetch(srv, headers["Location"].split("#")[0])[2])


if __name__ == "__main__":
    unittest.main()
