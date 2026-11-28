"""Pull a read-only analysis copy of the Pi's database onto this Mac (L30b). Run it by hand, whenever you want fresh data.

    python3 deploy/pull_snapshot.py [--host pi] [--dest ~/.local/share/planner-accounts/analysis.sqlite3]

The Pi is the one main copy. This asks it, over SSH, for a consistent snapshot (SQLite's online-backup API, the same
code and checks as the nightly backup; nothing is written on the Pi) and replaces the analysis file here, atomically:
a failed or half-finished pull never damages the copy you already have. Nothing is ever sent back to the Pi, and the
Mac's own dashboard uses a different file (accounts.sqlite3), so the two can not write to the same database.

There is deliberately no schedule: the laptop sleeps and travels. Pull before an analysis session. The command prints
how old the DATA is (the Pi's last successful sync), because the snapshot itself is always taken at that moment.

Open the result read-only, for example:  sqlite3 -readonly ~/.local/share/planner-accounts/analysis.sqlite3
The file holds real balances and transactions: mode 0600, in a 0700 directory, outside Git and synced folders. Google
sign-in identities are removed from it (analysis does not need them).
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sync_status import STALE_AFTER, ago, last_ok

DEFAULT_DEST = Path.home() / ".local/share/planner-accounts/analysis.sqlite3"
# A constant command: nothing the user types is ever placed in it (the host is a separate argv element).
REMOTE = ("sudo -H -u acctdash env ACCOUNTS_BACKUP_TRANSACTIONS=1 python3 "
          "/home/acctdash/planner/_local/accounts/deploy/snapshot_stream.py")
HEADER = b"SQLite format 3\x00"
MAX_BYTES = 500 * 1024 * 1024
REQUIRED = {"accounts", "balance_history", "account_transactions"}
SIGN_IN_TABLES = ("hosted_identities", "hosted_sessions", "hosted_challenges")


class Failure(Exception):
    pass


def check_host(host):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,100}", host):
        raise Failure("The host must be an ssh host name or alias (letters, digits, . _ - @; not starting with -).")


def fetch(host, timeout=180):
    """The snapshot bytes from the Pi. The only thing that touches the network."""
    check_host(host)
    try:
        done = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, REMOTE],
                              capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Failure(f"The Pi did not answer within {timeout} seconds.") from None
    except OSError as exc:
        raise Failure(f"Could not run ssh ({type(exc).__name__}).") from None
    if done.returncode != 0:
        lines = done.stderr.decode("utf8", "replace").strip().splitlines()
        raise Failure(f"ssh to {host} failed (exit {done.returncode}): {(lines[-1] if lines else 'no message')[:200]}")
    return done.stdout


def private_parent(path):
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = parent.stat()
    if parent.resolve() != parent or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise Failure(f"{parent} must be your own directory with mode 0700, without symlinks.")
    if path.is_symlink():
        raise Failure(f"{path} is a symlink; not replacing it.")
    for ancestor in (parent, *parent.parents):
        if (ancestor / ".git").exists():
            raise Failure(f"{parent} is inside a Git checkout; keep real data out of Git.")


def finish(stage):
    """Validate the downloaded file in place and remove what analysis does not need; returns (accounts, transactions)."""
    try:
        with closing(sqlite3.connect(stage)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise Failure("The downloaded snapshot failed SQLite's integrity check; kept your previous copy.")
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if not REQUIRED <= names:
                raise Failure("The downloaded file is not a dashboard database with transactions; kept your previous copy.")
            with db:
                for table in SIGN_IN_TABLES:
                    if table in names:
                        db.execute(f"DELETE FROM {table}")
            db.execute("VACUUM")                                  # leave no deleted sign-in rows in free pages
            db.execute("PRAGMA journal_mode=DELETE")
            counts = (db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
                      db.execute("SELECT COUNT(*) FROM account_transactions").fetchone()[0])
    except sqlite3.Error as exc:
        raise Failure(f"The downloaded file is not a readable database ({type(exc).__name__}); kept your previous copy.") from None
    return counts


def pull(dest, fetcher, *, now=time.time, out=print):
    """Replace `dest` with a fresh, validated snapshot. Returns 0, or raises Failure with the old file untouched."""
    dest = Path(os.path.abspath(dest))
    private_parent(dest)
    data = fetcher()
    if not data.startswith(HEADER):
        raise Failure("The Pi did not send a SQLite database; kept your previous copy.")
    if len(data) > MAX_BYTES:
        raise Failure(f"The snapshot is larger than {MAX_BYTES // 2**20} MB; refusing it.")
    fd, name = tempfile.mkstemp(prefix=".analysis-", suffix=".tmp", dir=dest.parent)       # 0600, same filesystem
    stage = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        accounts, transactions = finish(stage)
        synced = last_ok(stage)
        os.replace(stage, dest)                                    # atomic: readers see the old or the new file, never half
        dir_fd = os.open(dest.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            if os.path.lexists(str(stage) + suffix):
                os.unlink(str(stage) + suffix)
    with closing(sqlite3.connect(f"file:{dest}?mode=ro", uri=True)) as db:
        newest = db.execute("SELECT MAX(posted_date) FROM account_transactions").fetchone()[0] or "none"
    out(f"Analysis copy updated: {dest}")
    if synced is None:
        out("  ⚠️ The Pi has no successful sync recorded yet, so this data may be old.")
    else:
        age = now() - synced
        exact = datetime.fromtimestamp(synced, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        out(f"  {'⚠️ Data is STALE: the' if age > STALE_AFTER else 'Data is current: the'} Pi's last successful sync was "
            f"{ago(age)} ({exact}); this snapshot was taken just now.")
    out(f"  {accounts} accounts · {transactions} transactions (newest posted {newest})")
    out(f"  Open read-only: sqlite3 -readonly {dest}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="pi", help="ssh host name or alias of the Pi (default: pi)")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        check_host(args.host)
        return pull(args.dest, lambda: fetch(args.host))
    except Failure as exc:
        print(f"Pull failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
