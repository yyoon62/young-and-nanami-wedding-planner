"""amex_credits.py on a fictional card; report logic is a pure function of rows, entitlements and today's date."""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from test_export_scrubbed import make_source          # also puts deploy/ on sys.path
import amex_credits as ac

ENT = [dict(name="Ent", match="entertainment credit", amount="25", period="monthly"),
       dict(name="Hotel", match="hotel credit", amount="300", period="semiannual"),
       dict(name="Resy", match="resy credit", amount="100", period="quarterly")]


class Credits(unittest.TestCase):
    def test_periods(self):
        self.assertEqual(ac.period_bounds("quarterly", date(2026, 11, 5)), (date(2026, 10, 1), date(2027, 1, 1)))
        self.assertEqual(ac.period_bounds("semiannual", date(2026, 12, 31)), (date(2026, 7, 1), date(2027, 1, 1)))
        self.assertEqual(ac.period_bounds("semiannual", date(2026, 3, 1)), (date(2026, 1, 1), date(2026, 7, 1)))
        self.assertEqual(ac.period_bounds("monthly", date(2026, 12, 9)), (date(2026, 12, 1), date(2027, 1, 1)))

    def test_statuses(self):
        rows = [("2026-08-30", "-5.00", "coffee"), ("2026-09-21", "25.00", "fictional entertainment credit"),
                ("2026-10-23", "10.00", "fictional entertainment credit"), ("2026-09-21", "300.00", "hotel credit"),
                ("2026-09-25", "50.00", "amextravel refund"), ("2026-11-26", "-1.00", "x")]
        text = "\n".join(ac.report(rows, ENT, date(2026, 11, 29)))
        self.assertIn("2026-09-01..2026-09-30  $   25.00  collected", text)
        self.assertIn("partial (40%)", text)                       # October: 10 of 25
        self.assertIn("2026-11-01..2026-11-30  $    0.00  open", text)   # November still open
        self.assertIn("2026-08-01..2026-08-31  $    0.00  before data", text)
        self.assertIn("2026-07-01..2026-12-31  $  300.00  collected", text)      # hotel: full credit even though the half-year began before the data
        later = "\n".join(ac.report(rows, ENT, date(2026, 12, 3)))
        self.assertIn("2026-11-01..2026-11-30  $    0.00  MISSED", later)      # November is over and nothing posted
        self.assertIn("2026-10-01..2026-12-31  $    0.00  open", text)        # Resy quarter still open
        self.assertIn("amextravel refund", text)                    # unmatched positive is listed

    def test_config_seeded_0600_and_reads_a_fictional_db(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = make_source(Path(tmp.name))
        with closing(sqlite3.connect(db)) as con, con:
            acct = con.execute("""INSERT INTO accounts (institution,nickname,kind,side,currency,balance,asof,owner)
                VALUES ('American Express','Platinum Card (0000)','Credit card','debt','USD','0','2026-11-01','Young')""").lastrowid
            con.execute("""INSERT INTO account_transactions (account_id,tx_id,source,posted_date,amount,currency,description,
                payee,merchant,pending,pending_active) VALUES (?,?,?,'2026-11-17','25.00','USD','Platinum Digital Entertainment Credit',
                '','x',0,0)""", (acct, "c1", "fictional-src"))
        cfg, lines = Path(tmp.name) / "d" / "amex.json", []
        self.assertEqual(ac.main(["--db", str(db), "--config", str(cfg), "--today", "2026-11-29"], out=lines.append), 0)
        self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)
        self.assertTrue(any("collected" in l for l in lines))
        cfg.write_text(json.dumps(dict(credits=[dict(name="x", match="(", amount="1", period="monthly")])))
        self.assertEqual(ac.main(["--db", str(db), "--config", str(cfg)], out=lines.append), 1)


if __name__ == "__main__":
    unittest.main()
