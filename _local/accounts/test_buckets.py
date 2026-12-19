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
        self.assertIn('<a href="/subscriptions">Subscriptions</a><a href="/buckets" aria-current="page">Buckets</a>', body)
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
        self.assertIn("<small>💸 Planned a month</small><strong>$0</strong>", body)
        self.assertIn("needed $1,583 · you save $1,800", body)   # 5,200 - 3,400 in the fixture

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

    def test_delete_a_live_bucket_from_manage_needs_the_confirm(self):
        self.create(start="250")
        self.create(name="TV", emoji="📺", target="1500")
        house, tv = self.bucket_ids()
        body = self.get(f"open={house}")
        self.assertIn("🗑️ Delete bucket", body)
        self.assertIn("Delete <strong>House and its 1 entry</strong>? This can’t be undone.", body)
        self.assertIn(f'<a class="button secondary" href="/buckets?open={house}#bkt-{house}">Cancel</a>', body)
        _, headers, _ = self.post(action="delete", bucket=house)            # no confirm: refused, nothing removed
        self.assertEqual(self.error_of(headers["Location"]), "active")
        self.assertEqual(self.bucket_ids(), [house, tv])
        status, headers, _ = self.post(action="delete", bucket=house, confirm="1")
        self.assertEqual((status, headers["Location"]), (303, "/buckets"))
        self.assertEqual(self.bucket_ids(), [tv])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM bucket_moves WHERE bucket_id=?", (house,)), [(0,)])
        self.assertIn("<small>💵 Free cash</small><strong>$26,500</strong>", self.get())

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


class Plans(Base):
    """L34 B2: $X a month, credited on the 1st."""

    def db(self):
        return closing(sqlite3.connect(self.path))

    def credit(self, day):
        with self.db() as db, db:
            return store.credit_due(db, day)

    def plan_rows(self):
        return self.rows("SELECT at, amount, plan_month FROM bucket_moves WHERE plan_month != '' ORDER BY at")

    def test_credits_on_the_first_from_next_month_catch_up_and_never_twice(self):
        self.create(monthly="500")
        bid, = self.bucket_ids()
        self.assertEqual(self.rows("SELECT monthly, credited_through FROM buckets"), [("500.00", "2026-11")])
        self.assertEqual(self.credit(date(2026, 11, 30)), 0)              # the month it was set: nothing
        self.assertEqual(self.credit(date(2026, 12, 1)), 1)
        self.assertEqual(self.credit(date(2026, 12, 20)), 0)              # never twice
        self.assertEqual(self.credit(date(2027, 3, 10)), 3)               # Jan, Feb, Mar caught up
        self.assertEqual(self.plan_rows(), [("2026-12-01", "500.00", "2026-12"), ("2027-01-01", "500.00", "2027-01"),
                                            ("2027-02-01", "500.00", "2027-02"), ("2027-03-01", "500.00", "2027-03")])
        self.assertEqual(self.rows("SELECT note FROM bucket_moves WHERE plan_month='2027-01'"), [("💸 Monthly plan · Jan 2027",)])
        with self.db() as db, db:                                          # the unique index refuses a duplicate month
            db.execute("UPDATE buckets SET credited_through='2026-11'")
            self.assertEqual(store.credit_due(db, date(2027, 3, 10)), 0)

    def test_catch_up_is_capped(self):
        self.create(monthly="10")
        self.assertEqual(self.credit(date(2030, 1, 1)), store.CATCH_UP)
        self.assertEqual(self.credit(date(2030, 2, 1)), 1)

    def test_pause_skips_months_and_resume_starts_next_month(self):
        self.create(monthly="500")
        bid, = self.bucket_ids()
        self.credit(date(2026, 12, 1))
        with self.db() as db, db:
            store.set_paused(db, bid, "USD", True, date(2026, 12, 15))
        self.assertEqual(self.credit(date(2027, 3, 1)), 0)
        with self.db() as db, db:
            store.set_paused(db, bid, "USD", False, date(2027, 3, 2))
        self.assertEqual(self.credit(date(2027, 3, 20)), 0)               # March was paused: not caught up
        self.assertEqual(self.credit(date(2027, 4, 1)), 1)

    def test_done_buckets_are_not_credited_and_restore_does_not_backfill(self):
        self.create(monthly="500")
        bid, = self.bucket_ids()
        with self.db() as db, db:
            store.set_archived(db, bid, "USD", True, date(2026, 12, 15))
        self.assertEqual(self.credit(date(2027, 2, 1)), 0)
        with self.db() as db, db:
            store.set_archived(db, bid, "USD", False, date(2027, 2, 2))
        self.assertEqual(self.credit(date(2027, 2, 28)), 0)
        self.assertEqual(self.credit(date(2027, 3, 1)), 1)

    def test_whole_account_plan_only_predicts(self):
        self.create(mode="account", account=str(self.ids["cedar-sav"]), target="10000", month="2027-06", monthly="400")
        self.assertEqual(self.credit(date(2027, 1, 1)), 0)
        body = self.get()
        # 2,400 left at 400 a month: 6 credits from December -> May 2027, before the June date
        self.assertIn("💸 $400/mo → done by May 2027 · follows the account", body)
        self.assertIn("🟢 On track", body)

    def test_adding_a_plan_by_edit_starts_next_month(self):
        self.create()
        bid, = self.bucket_ids()
        with self.db() as db, db:
            db.execute("UPDATE buckets SET credited_through='2025-01'")    # a B1 bucket from long ago
        self.post(action="edit", bucket=bid, name="House", emoji="🏠", target="80000", month="2028-06", monthly="1,000",
                  owner="Joint", mode="share", account=str(self.ids["joint-sav"]))
        self.assertEqual(self.rows("SELECT monthly, credited_through FROM buckets"), [("1000.00", "2026-11")])
        self.assertEqual(self.credit(date(2026, 12, 1)), 1)

    def test_page_plan_line_status_tile_and_pause_button(self):
        self.create(target="12000", month="2027-11", monthly="500", start="1000")
        body = self.get("open=1")
        # 11,000 left at 500: 22 months from December -> Sep 2028, 10 months after the Nov 2027 date
        self.assertIn("💸 $500/mo → done by Sep 2028 · 10 months after your date · next Dec 1", body)
        self.assertIn("🟡 Behind", body)            # needs 917/mo; the 500 plan covers more than half of it
        self.assertIn("<small>💸 Planned a month</small><strong>$500</strong>", body)
        self.assertIn("⏸️ Pause the monthly plan", body)
        self.post(action="pause", bucket=1)
        body = self.get()
        self.assertIn("⏸️ $500/mo plan paused", body)
        self.assertIn("<small>💸 Planned a month</small><strong>$0</strong>", body)

    def test_bad_monthly_is_refused(self):
        location = self.create(monthly="lots")
        self.assertEqual(self.error_of(location), "monthly")
        self.assertIn("n_monthly=lots", location)

    def test_account_growing_less_than_its_plans_is_flagged_and_counted_for_the_digest(self):
        self.create(monthly="600")
        with self.db() as db, db:
            db.execute("UPDATE buckets SET credited_through='2026-10'")
            store.credit_due(db, date(2026, 11, 1))                         # one credit: the plan is running
            # Joint Savings: 15,000 now (2026-11-27); 14,850 thirty days earlier -> grew 152/month
            db.execute("INSERT OR REPLACE INTO balance_history (account_id, asof, balance, currency, side) "
                       "VALUES (?, '2026-10-28', '14850.00', 'USD', 'asset')", (self.ids["joint-sav"],))
        body = self.get()
        self.assertIn("⚠️ Joint Savings should grow $600/mo for its bucket plans; it grew $152 in the last month.", body)
        import pi_health
        self.assertEqual(pi_health.buckets_short(self.path), 1)
        line = [l for l in pi_health.digest_text(dict(pi_health_facts(), buckets_short=1)).splitlines() if "🪣" in l]
        self.assertEqual(line, ["• 🪣 1 account grew less than its bucket plans last month"])
        with self.db() as db, db:
            db.execute("UPDATE balance_history SET balance='14000.00' WHERE asof='2026-10-28' AND account_id=?",
                       (self.ids["joint-sav"],))
        self.assertNotIn("should grow", self.get())                        # grew 1,013: fine
        self.assertEqual(pi_health.buckets_short(self.path), 0)


class Transfers(Base):
    """L34 B3: plans credited when the transfer lands in the account (bank feed)."""

    def setUp(self):
        super().setUp()
        from tx_fixture import cover
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("INSERT INTO source_links (source,local,stamp,sign,snapshot,status) VALUES (?,?,0,1,'','ok')",
                           ("fictional-joint-sav", self.ids["joint-sav"]))
            cover(db, "2026-08-01", "2027-06-01")

    def deposit(self, day, amount, text="TRANSFER FROM CHECKING"):
        from tx_fixture import put_row
        with closing(sqlite3.connect(self.path)) as db:
            put_row(db, self.ids["joint-sav"], "fictional-joint-sav", "USD", day, amount, text)

    def credit(self, day):
        with closing(sqlite3.connect(self.path)) as db, db:
            return store.credit_due(db, day)

    def plan_rows(self, bucket):
        return self.rows("SELECT at, amount, plan_month, note FROM bucket_moves WHERE bucket_id=? AND plan_month != '' "
                         "ORDER BY plan_month", (bucket,))

    def two(self):
        self.create(name="House", monthly="500", credit_by="transfer")
        self.create(name="TV", emoji="📺", target="1500", monthly="100", credit_by="transfer")
        return self.bucket_ids()

    def test_one_deposit_pays_both_plans_on_its_day_and_never_twice(self):
        house, tv = self.two()
        self.deposit("2026-11-20", "600.00")                       # November: before the plans start
        self.deposit("2026-12-03", "600.00")
        self.assertEqual(self.credit(date(2026, 12, 4)), 2)
        self.assertEqual(self.credit(date(2026, 12, 20)), 0)
        self.assertEqual(self.plan_rows(house), [("2026-12-03", "500.00", "2026-12", "💸 Monthly plan · Dec 2026 · transfer")])
        self.assertEqual(self.plan_rows(tv), [("2026-12-03", "100.00", "2026-12", "💸 Monthly plan · Dec 2026 · transfer")])

    def test_short_month_waits_then_is_marked_missed_after_the_grace(self):
        house, tv = self.two()
        self.deposit("2027-01-05", "500.00")                       # enough for House only
        self.assertEqual(self.credit(date(2027, 1, 10)), 1)         # also closes December: both missed
        self.assertEqual([r[1] for r in self.plan_rows(tv)], ["0"])  # Dec missed
        self.assertEqual(self.credit(date(2027, 2, 5)), 0)          # January still in its grace days
        self.assertEqual(len(self.plan_rows(tv)), 1)
        self.credit(date(2027, 2, 6))
        self.assertEqual(self.plan_rows(tv)[-1][1:], ("0", "2027-01", "⚠️ No transfer seen · Jan 2027"))
        body = self.get()
        self.assertIn("⚠️ No $100 transfer into Joint Savings seen in Jan 2027: nothing was added.", body)
        self.assertIn("🏦 when the transfer lands", body)
        self.assertIn("<strong>$500</strong> / $80,000", body)        # misses add nothing

    def test_deposits_add_up_and_the_credit_is_dated_when_they_cover_it(self):
        house, tv = self.two()
        self.deposit("2026-12-02", "300.00")
        self.deposit("2026-12-09", "40.00")
        self.deposit("2026-12-15", "300.00")
        self.deposit("2026-12-16", "-900.00", "WITHDRAWAL")          # money out never counts
        self.assertEqual(self.credit(date(2026, 12, 20)), 2)
        self.assertEqual(self.plan_rows(house)[0][0], "2026-12-15")  # 300 + 40 + 300 >= 500
        self.assertEqual(self.plan_rows(tv)[0][0], "2026-12-15")     # >= 600

    def test_calendar_plans_ignore_deposits(self):
        self.create(monthly="500")
        bid, = self.bucket_ids()
        self.deposit("2026-12-03", "5000.00")
        self.credit(date(2026, 12, 4))
        self.assertEqual([r[:3] for r in self.plan_rows(bid)], [("2026-12-01", "500.00", "2026-12")])

    def test_no_feed_waits_and_never_records_a_miss(self):
        house, tv = self.two()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM transaction_coverage WHERE account_id=?", (self.ids["joint-sav"],))
        self.assertEqual(self.credit(date(2027, 3, 1)), 0)
        self.assertEqual(self.plan_rows(house), [])
        self.assertIn("has no bank feed yet, so no transfer can be seen: the plan waits.", self.get())

    def test_transfer_credit_needs_a_feed(self):
        location = self.create(name="Car", account=str(self.ids["cedar-sav"]), monthly="200", credit_by="transfer")
        self.assertEqual(self.error_of(location), "feed")
        self.assertEqual(self.bucket_ids(), [])
        self.create(name="Car", account=str(self.ids["cedar-sav"]), credit_by="transfer")   # no plan: stored as calendar
        self.assertEqual(self.rows("SELECT credit_by FROM buckets"), [("calendar",)])


def pi_health_facts():
    return dict(now=1_800_000_000, uptime=None, load=None, temp=None, disk_pct=10, disk_gb=128, mem_pct=None,
                dashboard=True, units={}, failed=[], backup_age=3600, backup_bytes=2048, backup_checks={},
                rehearsal_age=3600, sync_age=3600, requests=2)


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
    def test_b1_database_gains_plan_columns_and_keeps_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "b1.sqlite3"
            init_db(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DROP TABLE buckets")
                db.execute("DROP TABLE bucket_moves")
                db.execute("""CREATE TABLE buckets (id INTEGER PRIMARY KEY, name TEXT NOT NULL, emoji TEXT NOT NULL,
                    owner TEXT NOT NULL, currency TEXT NOT NULL, target TEXT NOT NULL, target_month TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL CHECK(mode IN ('share','account')), account_id INTEGER,
                    archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
                db.execute("""CREATE TABLE bucket_moves (id INTEGER PRIMARY KEY, bucket_id INTEGER NOT NULL, at TEXT NOT NULL,
                    amount TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('add','spend','move','adjust')),
                    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
                db.execute("INSERT INTO buckets VALUES (1,'TV','📺','Joint','USD','1500.00','','share',1,0,'2026-11-01T00:00:00Z','x')")
                db.execute("INSERT INTO bucket_moves VALUES (1,1,'2026-11-01','300.00','add','','x')")
            init_db(path)
            init_db(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT name, monthly, paused, credited_through FROM buckets").fetchall(),
                                 [("TV", "", 0, "")])
                self.assertEqual(db.execute("SELECT amount, plan_month FROM bucket_moves").fetchall(), [("300.00", "")])
                self.assertEqual(store.credit_due(db, date(2027, 1, 1)), 0)      # no plan: nothing credited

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
