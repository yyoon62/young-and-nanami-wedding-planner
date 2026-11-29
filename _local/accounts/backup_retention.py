"""L25: keep the backup folder small. Policy: every archive from the last 14 days, then the newest one of each month.

The folder grows by about 95 KB a day, so unpruned it is only ~35 MB a year; this keeps it near 1.4 MB + 1 MB a year.
Safety rules (all tested): only files named like our archives are ever considered; the newest 7 are always kept; nothing
is pruned unless the newest archive is fresh (a stale newest means the backup is broken, so keep every older copy);
a name whose timestamp cannot be read is kept. `prune` returns how many it removed: a number, never a name.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
import time

import backup_check

KEEP_DAILY_FOR = 14 * 86400
KEEP_NEWEST = 7
FRESH = 36 * 3600
NAME = re.compile(r"accounts-(\d{8}T\d{6})Z-[0-9a-f]{8}\.sqlite3\.gpg")


def stamp(name):
    m = NAME.fullmatch(name)
    if not m:
        return None
    try:
        return datetime.strptime(m[1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def doomed(names, now):
    """Which of these archive names to delete (pure function)."""
    stamped = sorted(((stamp(n), n) for n in names if stamp(n) is not None), reverse=True)
    if not stamped or now - stamped[0][0] > FRESH:
        return []
    keep = {n for _, n in stamped[:KEEP_NEWEST]}
    months = {}
    for when, name in stamped:                                 # newest first: first seen = newest of its month
        if now - when > KEEP_DAILY_FOR:
            months.setdefault(datetime.fromtimestamp(when, timezone.utc).strftime("%Y%m"), name)
        else:
            keep.add(name)
    keep.update(months.values())
    return sorted(n for _, n in stamped if n not in keep)


def prune(directory, now=None, dry_run=False):
    now = time.time() if now is None else now
    names = [f.name for f in backup_check.archives(directory)]
    gone = doomed(names, now)
    if not dry_run:
        for name in gone:
            (Path(directory) / name).unlink()
    return len(gone)
