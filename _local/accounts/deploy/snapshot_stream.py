"""Pi side of pull_snapshot.py (L30b): write ONE consistent, scrubbed snapshot of the dashboard database to stdout.

    ACCOUNTS_BACKUP_TRANSACTIONS=1 python3 deploy/snapshot_stream.py [--db PATH]

Binary on stdout; on failure nothing on stdout, one line on stderr, exit 1. It goes through exactly the code and
checks of the nightly backup (SQLite online-backup API including committed WAL data, integrity and schema checks,
sign-in sessions and challenges removed, and the host's table policy), so a host that did not opt in to
transactions refuses here just as the backup does. Nothing is written to the Pi's disk, and the live database is
opened with SQL writes switched off.
"""
import argparse
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from backup_sqlite import online_image

DEFAULT_DB = Path.home() / ".local/share/planner-accounts/accounts.sqlite3"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)
    if sys.stdout.isatty():
        print("Refusing to write a binary database to a terminal; pipe it (pull_snapshot.py does).", file=sys.stderr)
        return 1
    try:
        image = online_image(args.db.resolve() if args.db.exists() else args.db)
    except ValueError as exc:                    # our own checks: fixed, safe sentences
        print(f"snapshot failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:      # anything else: the type only
        print(f"snapshot failed ({type(exc).__name__}); is the database path right and readable?", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(image)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
