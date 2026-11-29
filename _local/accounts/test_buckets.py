"""L34 Buckets tab: storage rules, status, free cash, the page and every POST action, token, migration. Fictional data only."""
from contextlib import closing
from datetime import date
from decimal import Decimal
import re
import sqlite3
import tempfile
from pathlib import Path
import unittest
from urllib.parse import parse_qs, urlsplit

import buckets_store as store
import buckets_ui
from l29_fixture import fetch, running, seed
from server import init_db

TODAY = date(2026, 11, 28)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="fictional-l34-", dir=Path(tempfile.gettempdir()).resolve()))
        self.path = Path(tmp) / "accounts.sqlite3"
        self.ids = seed(self.path)
        self.srv = self.enterContext(running(self.path))

    def get(self, query=""):
        return fetch(self.srv, "/buckets" + ("?" + query if query else ""))[2]

    def post(self, **data):
        return fetch(self.srv, buckets_ui.PATH, {"view": "Household", "currency": "USD", **data})

    def create(self, **data):
        fields = dict(action="create", name="House", emoji="🏠", target="80000", month="2028-06", owner="Joint",
                      mode="share", account=str(self.ids["joint-sav"]))
        fields.update(data)
        status, headers, _ = self.post(**fields)
        self.assertEqual(status, 303)
        return headers["Location"]

    def bucket_ids(self):
        return [r[0] for r in self.rows("SELECT id FROM buckets ORDER BY id")]

    def rows(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql, args).fetchall()

    def error_of(self, location):
        return parse_qs(urlsplit(location).query).get("bkt_error", [None])[0]


class Page(Base):
    def test_own_page_in_the_top_nav_and_empty_state_opens_new_form(self):
        body = self.get()
        self.assertIn('<a href="/transactions">Transactions</a><a href="/buckets" aria-current="page">Buckets</a>', body)
        self.assertIn("<h1>Buckets</h1>", body)
        self.assertNotIn('id="net-worth"', body)             # no accounts table or net-worth tabs on this page
        self.assertNotIn("Edit</a>", body)
        self.assertIn("No buckets yet", body)
        self.assertIn('<details class="stack-fold bkt-new" id="bkt-new" open>', body)
        for word in ("🏠 House", "💍 Wedding", "🎓 College fund", "📺 New TV"):
            self.assertIn(word, body)
        section = body[body.index('id="bkt"'):body.index("</section>", body.index('id="bkt"'))]
        self.assertNotIn("<select", section)     # pills and chips, never dropdowns

    def test_preset_link_prefills_name_and_icon(self):
        body = self.get("new=college")
        self.assertIn('name="name" maxlength="40" value="College fund"', body)
        self.assertIn('value="🎓" checked', body)

    def test_accounts_tabs_no_longer_include_buckets_but_the_nav_does(self):
        for chart in ("history", "projection", "scenarios"):
            status, _, body = fetch(self.srv, f"/?chart={chart}")
            self.assertEqual(status, 200, chart)
            self.assertIn('<a href="/buckets">Buckets</a>', body)
            self.assertNotIn("chart=buckets", body)

    def test_old_tab_links_redirect_keeping_view_currency_and_drawer(self):
        status, headers, _ = fetch(self.srv, "/?chart=buckets&view=Young&currency=USD&open=3&x=1")
        self.assertEqual((status, headers["Location"]), (303, "/buckets?view=Young&currency=USD&open=3"))
        self.assertEqual(fetch(self.srv, "/?chart=buckets")[1]["Location"], "/buckets")

    def test_owner_and_currency_pills_and_bad_scope(self):
        body = fetch(self.srv, "/buckets?view=Nanami")[2]
        self.assertIn('<a href="/buckets?view=Nanami" aria-current="page">Nanami</a>', body)
        self.assertIn('<a href="/buckets?view=Nanami&amp;currency=EUR">EUR</a>', body)
        self.assertIn("<small>💵 Free cash</small><strong>$22,600</strong>", body)   # her view: the two joint savings
        eur = fetch(self.srv, "/buckets?view=Nanami&currency=EUR")[2]
        self.assertIn("<small>💵 Free cash</small><strong>€9,000</strong>", eur)
        for bad in ("view=Bob", "currency=usd", "view=Young&currency=EUR"):
            self.assertEqual(fetch(self.srv, "/buckets?" + bad)[0], 400, bad)

    def test_free_cash_tile_counts_liquid_minus_claims(self):
        body = self.get()
        # fictional Household USD liquid: 3,900 + 15,000 + 7,600 = 26,500, nothing claimed yet
        self.assertIn("<small>💵 Free cash</small><strong>$26,500</strong>", body)
        self.create(target="10000", start="4000")
        self.create(name="Emergency", emoji="🛟", mode="account", account=str(self.ids["cedar-sav"]), target="7000", month="")
        body = self.get()
        self.assertIn("<small>💵 Free cash</small><strong>$14,900</strong>", body)   # 26,500 - 4,000 - 7,600
        self.assertIn("<small>🪣 In buckets</small><strong>$11,600</strong>", body)
        self.assertIn("of $17,000 goal · 2 buckets", body)
        self.assertIn("✅ Funded", body)        # 7,600 of 7,000

    def test_needed_a_month_against_projection_saving(self):
        self.create(target="19000", month="2027-11")      # 12 months from Nov 2026, nothing yet
        body = self.get()
        self.assertIn("<small>📆 Needed a month</small><strong>$1,583</strong>", body)
        self.assertIn("of $1,800/mo you save (Projection)", body)   # 5,200 - 3,400 in the fixture

    def test_owner_view_filters_buckets_joint_counts_once(self):
        self.create(name="Young laptop", emoji="💻", owner="Young", account=str(self.ids["young-chk"]), target="2000")
        self.create(name="Nanami trip", emoji="✈️", owner="Nanami", target="3000")
        self.create(name="Joint TV", emoji="📺", owner="Joint", target="1500")
        young = fetch(self.srv, "/buckets?view=Young")[2]
        self.assertIn("Young laptop", young)
        self.assertIn("Joint TV", young)
        self.assertNotIn("Nanami trip", young)
        house = self.get()
        self.assertEqual(house.count('class="bkt-card'), 3)

    def test_names_are_escaped(self):
        self.create(name='<b>x</b> & "y"')
        body = self.get()
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; &quot;y&quot;", body)
        self.assertNotIn("<b>x</b>", body)


class Actions(Base):
    def test_create_redirects_with_the_new_drawer_open(self):
        location = self.create(start="1250.50")
        bid, = self.bucket_ids()
        self.assertEqual(location, f"/buckets?open={bid}#bkt-{bid}")
        self.assertEqual(self.rows("SELECT amount, kind FROM bucket_moves"), [("1250.50", "add")])
        body = self.get(f"open={bid}")
        self.assertIn('<details class="bkt-drawer" open>', body)
        self.assertIn("+$1,250.50", body)

    def test_add_spend_and_refuse_overspend(self):
        self.create()
        bid, = self.bucket_ids()
        self.post(action="add", bucket=bid, amount="1,000", note="Bonus")
        self.post(action="spend", bucket=bid, amount="300")
        _, headers, _ = self.post(action="spend", bucket=bid, amount="800")
        self.assertEqual(self.error_of(headers["Location"]), "short")
        self.assertEqual(sorted(r[0] for r in self.rows("SELECT amount FROM bucket_moves")), ["-300.00", "1000.00"])
        self.assertIn("<strong>$700</strong> / $80,000", self.get())

    def test_move_between_share_buckets(self):
        self.create(start="500")
        self.create(name="TV", emoji="📺", target="1500")
        a, b = self.bucket_ids()
        self.post(action="move", bucket=a, to=b, amount="200")
        self.assertEqual(self.rows("SELECT bucket_id, amount, note FROM bucket_moves WHERE kind='move' ORDER BY bucket_id"),
                         [(a, "-200.00", "to 📺 TV"), (b, "200.00", "from 🏠 House")])
        _, headers, _ = self.post(action="move", bucket=a, to=a, amount="1")
        self.assertEqual(self.error_of(headers["Location"]), "target_b")

    def test_whole_account_rules(self):
        self.create(mode="account", account=str(self.ids["cedar-sav"]))
        location = self.create(name="TV", mode="share", account=str(self.ids["cedar-sav"]))
        self.assertEqual(self.error_of(location), "whole")
        self.create(name="TV", account=str(self.ids["joint-sav"]))
        location = self.create(name="Car", mode="account", account=str(self.ids["joint-sav"]))
        self.assertEqual(self.error_of(location), "whole")
        whole, = [r[0] for r in self.rows("SELECT id FROM buckets WHERE mode='account'")]
        _, headers, _ = self.post(action="add", bucket=whole, amount="5")
        self.assertEqual(self.error_of(headers["Location"]), "whole")

    def test_refusals_keep_typed_values_and_store_nothing(self):
        for field, value, code in (("name", "", "name"), ("target", "abc", "target"), ("target", "0", "target"),
                                   ("month", "2028-13", "month"), ("emoji", "x", "emoji"), ("owner", "Bob", "owner"),
                                   ("account", str(self.ids["maple-a"]), "account"),       # a debt
                                   ("account", str(self.ids["nanami-eur"]), "account"),    # other currency
                                   ("start", "-5", "start")):
            location = self.create(**{field: value})
            self.assertEqual(self.error_of(location), code, field)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM buckets"), [(0,)])
        self.assertIn("n_name=House", location)
        body = fetch(self.srv, location.split("#")[0])[2]
        self.assertIn("“Already set aside” must be", body)
        self.assertIn('value="House"', body)

    def test_edit_changes_goal_and_date(self):
        self.create()
        bid, = self.bucket_ids()
        self.post(action="edit", bucket=bid, name="Bigger house", emoji="🏠", target="120000", month="2029-01",
                  owner="Joint", mode="share", account=str(self.ids["joint-sav"]))
        self.assertEqual(self.rows("SELECT name, target, target_month FROM buckets"), [("Bigger house", "120000.00", "2029-01")])

    def test_archive_releases_money_then_restore_and_delete(self):
        self.create(start="4000")
        bid, = self.bucket_ids()
        _, headers, _ = self.post(action="delete", bucket=bid)
        self.assertEqual(self.error_of(headers["Location"]), "active")
        self.post(action="archive", bucket=bid)
        body = self.get()
        self.assertIn("<small>💵 Free cash</small><strong>$26,500</strong>", body)
        self.assertIn("✅ Done (1)", body)
        self.post(action="restore", bucket=bid)
        self.assertIn("<strong>$22,500</strong>", self.get())
        self.post(action="archive", bucket=bid)
        self.post(action="delete", bucket=bid)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM buckets"), [(0,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM bucket_moves"), [(0,)])

    def test_over_assigned_account_is_flagged(self):
        self.create(start="15000")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE accounts SET balance='12000.00' WHERE id=?", (self.ids["joint-sav"],))
        body = self.get()
        self.assertIn("⚠️ Joint Savings is $3,000 short", body)
        self.assertIn('<tr class=bkt-over>', body)

    def test_removed_account_keeps_the_bucket(self):
        self.create(mode="account", account=str(self.ids["cedar-sav"]))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM accounts WHERE id=?", (self.ids["cedar-sav"],))
        body = self.get()
        self.assertIn("account removed", body)


class Guards(Base):
    def test_post_without_token_or_bad_scope_is_refused(self):
        from http.client import HTTPConnection
        with closing(HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)) as conn:
            conn.request("POST", "/buckets", "action=create&view=Household&currency=USD",
                         {"Content-Type": "application/x-www-form-urlencoded"})
            self.assertEqual(conn.getresponse().status, 403)
        self.assertEqual(self.post(action="create", view="Bob")[0], 422)
        self.assertEqual(self.post(action="create", currency="GBP")[0], 422)
        self.assertEqual(self.post(action="nope", bucket="1")[0], 422)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM buckets"), [(0,)])


class Status(unittest.TestCase):
    def b(self, have, target="12000", month="2027-11", created="2026-11-01"):
        return dict(target=target, balance=Decimal(have), target_month=month, created_at=created + "T00:00:00Z")

    def test_levels(self):
        self.assertEqual(buckets_ui._status(self.b("12000"), TODAY), ("done", None))
        self.assertEqual(buckets_ui._status(self.b("0", month=""), TODAY), ("nodate", None))
        self.assertEqual(buckets_ui._status(self.b("100", month="2026-10"), TODAY), ("late", Decimal("11900")))
        self.assertEqual(buckets_ui._status(self.b("0"), TODAY)[0], "good")          # made this month
        level, needed = buckets_ui._status(self.b("5000", created="2026-05-01"), TODAY)   # 6 of 18 months: 4,000 due
        self.assertEqual((level, needed), ("good", Decimal("7000") / 12))
        self.assertEqual(buckets_ui._status(self.b("3000", created="2026-05-01"), TODAY)[0], "behind")
        self.assertEqual(buckets_ui._status(self.b("0", created="2025-05-01"), TODAY)[0], "far")


class Migration(unittest.TestCase):
    def test_install_twice_on_an_older_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite3"
            init_db(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DROP TABLE buckets")
                db.execute("DROP TABLE bucket_moves")
            init_db(path)
            init_db(path)
            with closing(sqlite3.connect(path)) as db:
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
                self.assertTrue({"buckets", "bucket_moves"} <= names)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM buckets").fetchone(), (0,))

    def test_amount_cleaning(self):
        self.assertEqual(store.clean_amount("$1,234.5", 2, "x"), Decimal("1234.50"))
        for bad in ("1.234", "1e5", "-1", "", "0"):
            with self.assertRaises(store.Refused):
                store.clean_amount(bad, 2, "x")
        with self.assertRaises(store.Refused):
            store.clean_amount("1.5", 0, "x")


if __name__ == "__main__":
    unittest.main()
