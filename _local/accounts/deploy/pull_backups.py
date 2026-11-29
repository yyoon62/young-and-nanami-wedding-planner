"""Copy the Pi's ENCRYPTED backup archives to this Mac (L25). Run it by hand, whenever you like.

    python3 deploy/pull_backups.py [--host pi] [--dest ~/.local/share/planner-accounts/backups]

The archives are OpenPGP ciphertext encrypted to the recovery key: safe to keep anywhere, unreadable without the key and
its passphrase (Bitwarden). Only files that are missing here are added; an existing file is never overwritten (a name
with different content is reported as a conflict and left alone). Each new file is checked to be a complete encrypted
message, then the same retention as on the Pi applies here (every archive for 14 days, then one per month; the newest 7
are always kept; nothing is removed unless the newest archive is fresh). Nothing is sent back to the Pi.
Like pull_snapshot.py there is no schedule: the laptop sleeps and travels.
"""
import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backup_check
import backup_retention
from sync_status import ago

DEFAULT_DEST = Path.home() / ".local/share/planner-accounts/backups"
REMOTE = "sudo -H -u acctdash python3 /home/acctdash/planner/_local/accounts/deploy/stream_backups.py"
NAME = re.compile(r"accounts-\d{8}T\d{6}Z-[0-9a-f]{8}\.sqlite3\.gpg")
MAX_FILE = 500 * 1024 * 1024


class Failure(Exception):
    pass


def fetch(host, timeout=300):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,100}", host):
        raise Failure("The host must be an ssh host name or alias.")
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


def parse(stream):
    """[(name, bytes)] from the stream, or Failure if it is malformed or cut short."""
    items, pos = [], 0
    while True:
        end = stream.find(b"\n", pos)
        if end < 0 or end - pos > 200:
            raise Failure("The stream from the Pi was cut short.")
        line = stream[pos:end].decode("ascii", "replace")
        pos = end + 1
        if line == "END":
            return items
        name, _, size = line.partition(" ")
        if not NAME.fullmatch(name) or not size.isdigit() or int(size) > MAX_FILE:
            raise Failure("The Pi sent something that is not a backup archive; nothing was copied.")
        if pos + int(size) > len(stream):
            raise Failure("The stream from the Pi was cut short.")
        items.append((name, stream[pos:pos + int(size)]))
        pos += int(size)


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.stat()
    if path.resolve() != path or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise Failure(f"{path} must be your own directory with mode 0700, without symlinks.")
    for ancestor in (path, *path.parents):
        if (ancestor / ".git").exists():
            raise Failure(f"{path} is inside a Git checkout; keep backups out of Git.")


def pull(dest, fetcher, *, now=time.time, gnupghome=None, out=print):
    dest = Path(os.path.abspath(dest))
    private_dir(dest)
    items = parse(fetcher())
    if not items:
        raise Failure("The Pi has no backup archives.")
    added = conflicts = bad = 0
    for name, data in items:
        target = dest / name
        if target.exists() or target.is_symlink():
            conflicts += target.is_symlink() or target.stat().st_size != len(data)
            continue
        fd, tmp = tempfile.mkstemp(prefix=".pull-", dir=dest)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            if backup_check.archive_problem(tmp, None, gnupghome):
                bad += 1                                   # not copied: a broken archive is not a backup
                continue
            os.link(tmp, target)
            added += 1
        finally:
            os.unlink(tmp)
    removed = backup_retention.prune(dest, now())
    newest = backup_retention.stamp(max(n for n, _ in items))
    out(f"Backups copied: {added} new, {len(items) - added - conflicts - bad} already here, {removed} old removed.")
    if bad:
        out(f"  ⚠️ {bad} archive(s) from the Pi were not complete encrypted files and were NOT copied.")
    if conflicts:
        out(f"  ⚠️ {conflicts} archive(s) differ from the copy here under the same name; left untouched.")
    out(f"  Newest archive on the Pi was made {ago(now() - newest)}; {len(backup_check.archives(dest))} kept in {dest}")
    return 1 if bad or conflicts else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="pi")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        return pull(args.dest, lambda: fetch(args.host))
    except Failure as exc:
        print(f"Pull failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
