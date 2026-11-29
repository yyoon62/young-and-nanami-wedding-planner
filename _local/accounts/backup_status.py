"""L25: when did a backup last succeed, and when was a restore last rehearsed? Two tiny stamp files next to the database.

Plain epoch seconds, mode 0600, written atomically. No names, paths or data inside. `note()` is the one-line text for
the Accounts page in hosted mode (static text plus a computed age, nothing user-supplied), like sync_status.note().
"""
from datetime import datetime, timezone
from html import escape
import os
from pathlib import Path
import tempfile
import time

from sync_status import STALE_AFTER, ago

BACKUP_STAMP = "last-backup"
REHEARSAL_STAMP = "restore-rehearsed"
REHEARSAL_DUE = 90 * 86400


def _write(path, when):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".stamp-")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(f"{int(when)}\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read(path):
    try:
        value = float(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None
    return value if value > 0 else None


def record_backup(db, now=None):
    _write(Path(db).parent / BACKUP_STAMP, time.time() if now is None else now)


def last_backup(db):
    return _read(Path(db).parent / BACKUP_STAMP)


def record_rehearsal(db, now=None):
    _write(Path(db).parent / REHEARSAL_STAMP, time.time() if now is None else now)


def last_rehearsal(db):
    return _read(Path(db).parent / REHEARSAL_STAMP)


def note(db, now=None):
    now = time.time() if now is None else now
    last = last_backup(db)
    if last is None:
        return '<span class="sync-note" title="No successful backup has been recorded yet.">🗄️ Not backed up yet</span>'
    age = now - last
    exact = escape(datetime.fromtimestamp(last, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    if age > STALE_AFTER:
        return (f'<span class="sync-note sync-stale" role="status" title="Last backup: {exact}">'
                f'⚠️ Last backed up {ago(age)}</span>')
    return f'<span class="sync-note" title="Last backup: {exact}">🗄️ Backed up {ago(age)}</span>'
