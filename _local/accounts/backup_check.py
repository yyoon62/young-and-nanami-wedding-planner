"""L25: checks on the backup archives and their folder, run by pi_health (hourly) on the Pi.

None of these needs the private key. Every result is a FIXED phrase (never a path, file name, key id or amount), so
it is safe for Discord (see notify.py). `check()` returns {problem_key: phrase}; empty means all is well.
"""
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess

PATTERN = "accounts-*.sqlite3.gpg"
SIZE_WINDOW = 7             # compare the newest archive with the median of up to this many before it
SIZE_MIN_HISTORY = 3        # ...but only once that many earlier archives exist
SIZE_RATIO = 0.5            # "much smaller" = under half of that median
MIN_FREE_BYTES = 100 * 1024 * 1024
FREE_FACTOR = 50            # and at least this many times the newest archive
GPG = ["gpg", "--no-options", "--batch", "--no-tty", "--quiet"]

SIZE_PHRASE = "Newest backup is much smaller than usual"
EMPTY_PHRASE = "Newest backup is empty"
FORMAT_PHRASE = "Newest backup is not a complete encrypted file"
RECIPIENT_PHRASE = "Newest backup is not encrypted to the recovery key"
UNCHECKED_PHRASE = "Backup recovery key cannot be checked"
MODE_PHRASE = "Newest backup is readable by other users"
FOLDER_PHRASE = "Backup folder is missing or not writable"
SPACE_PHRASE = "Backup folder is almost out of space"
DRIVE_PHRASE = "Backup folder is on the system disk, not the backup drive"


def archives(directory):
    """Regular archive files, newest first (by modification time, name as tie-break)."""
    try:
        files = [f for f in Path(directory).glob(PATTERN) if f.is_file() and not f.is_symlink()]
    except (OSError, TypeError):
        return []
    return sorted(files, key=lambda f: (f.stat().st_mtime, f.name), reverse=True)


def size_problem(sizes):
    """sizes: archive sizes, newest first. A phrase when the newest is far below the recent median."""
    earlier = list(sizes[1:1 + SIZE_WINDOW])
    if not sizes or len(earlier) < SIZE_MIN_HISTORY:
        return None
    return SIZE_PHRASE if sizes[0] < SIZE_RATIO * statistics.median(earlier) else None


def recipient_key_ids(fingerprint, gnupghome=None):
    """Long key ids of the pinned key and all its subkeys (a message names the encryption SUBKEY), or None."""
    env = dict(os.environ, **({"GNUPGHOME": str(gnupghome)} if gnupghome else {}))
    try:
        out = subprocess.run([*GPG, "--with-colons", "--list-keys", fingerprint], capture_output=True, text=True,
                             timeout=30, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode:
        return None
    ids = {line.split(":")[9][-16:].upper() for line in out.stdout.splitlines() if line.startswith("fpr:")}
    return ids or None


def _walk(path):
    """Tags of the OpenPGP packets in the file, and whether they end exactly at the end of the file.

    `gpg --list-packets` neither fails nor complains about a file cut short inside its last packet, so the packet
    headers are walked here (seeking over the bodies): new-format partial lengths must end in a final chunk."""
    size = os.stat(path).st_size
    tags, pos = [], 0
    with open(path, "rb") as f:
        while pos < size:
            f.seek(pos)
            first = f.read(1)[0]
            if not first & 0x80:
                return tags, False
            if first & 0x40:                                    # new format
                tag, pos = first & 0x3F, pos + 1
                while True:
                    f.seek(pos)
                    head = f.read(5)
                    if not head:
                        return tags, False
                    if head[0] < 192:
                        length, hlen, partial = head[0], 1, False
                    elif head[0] < 224:
                        if len(head) < 2:
                            return tags, False
                        length, hlen, partial = ((head[0] - 192) << 8) + head[1] + 192, 2, False
                    elif head[0] < 255:
                        length, hlen, partial = 1 << (head[0] & 0x1F), 1, True
                    else:
                        if len(head) < 5:
                            return tags, False
                        length, hlen, partial = int.from_bytes(head[1:5], "big"), 5, False
                    pos += hlen + length
                    if pos > size:
                        return tags, False
                    if not partial:
                        break
            else:                                               # old format
                tag, kind = (first >> 2) & 0x0F, first & 3
                if kind == 3:                                   # indeterminate: runs to the end, cannot be checked
                    tags.append(tag)
                    return tags, True
                width = (1, 2, 4)[kind]
                f.seek(pos + 1)
                raw = f.read(width)
                if len(raw) < width:
                    return tags, False
                pos += 1 + width + int.from_bytes(raw, "big")
                if pos > size:
                    return tags, False
            tags.append(tag)
    return tags, pos == size


def packet_info(path, gnupghome=None):
    """(recipient key ids, complete?) read from the OpenPGP packets: no decryption, no private key.

    Complete = a public-key-encrypted session key first, an encrypted-data packet last, nothing cut off."""
    env = dict(os.environ, **({"GNUPGHOME": str(gnupghome)} if gnupghome else {}))
    try:
        tags, whole = _walk(path)
        out = subprocess.run([*GPG, "--list-packets", str(path)], capture_output=True, text=True, timeout=30, env=env)
    except (OSError, IndexError, subprocess.SubprocessError):
        return set(), False
    ids = {m.upper() for m in re.findall(r"keyid ([0-9A-Fa-f]{16})", out.stdout)}     # exit status is 2 without the secret key: ignore
    return ids, whole and bool(tags) and tags[0] == 1 and tags[-1] in (9, 18, 20)


def archive_problem(path, fingerprint=None, gnupghome=None):
    """A fixed phrase if the archive is empty, loose, malformed or not for the pinned key; else None."""
    try:
        info = Path(path).stat()
    except OSError:
        return FORMAT_PHRASE
    if info.st_size == 0:
        return EMPTY_PHRASE
    if info.st_mode & 0o077:
        return MODE_PHRASE
    ids, complete = packet_info(path, gnupghome)
    if not ids or not complete:
        return FORMAT_PHRASE
    if fingerprint:
        wanted = recipient_key_ids(fingerprint, gnupghome)
        if wanted is None:
            return UNCHECKED_PHRASE
        if not ids & wanted:
            return RECIPIENT_PHRASE
    return None


def _device(path):
    return os.stat(path).st_dev


def folder_problems(directory, newest_size=0, *, require_drive=False):
    """{key: phrase} for the folder itself: exists and writable, enough free space, not the system disk if a drive is meant."""
    path = Path(directory) if directory else None
    if path is None or not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        return {"backup_folder": FOLDER_PHRASE}
    found = {}
    try:
        if shutil.disk_usage(path).free < max(MIN_FREE_BYTES, FREE_FACTOR * newest_size):
            found["backup_space"] = SPACE_PHRASE
        if require_drive and _device(path) == _device("/"):
            found["backup_drive"] = DRIVE_PHRASE
    except OSError:
        found["backup_folder"] = FOLDER_PHRASE
    return found


def check(directory, fingerprint=None, *, require_drive=False, gnupghome=None):
    """All backup checks for one folder. An empty or missing archive list is left to pi_health's 'backup' problem."""
    found = folder_problems(directory, newest_size=0, require_drive=require_drive)
    files = archives(directory)
    if not files:
        return found
    sizes = [f.stat().st_size for f in files]
    found.update(folder_problems(directory, newest_size=sizes[0], require_drive=require_drive))
    phrase = size_problem(sizes)
    if phrase:
        found["backup_size"] = phrase
    phrase = archive_problem(files[0], fingerprint, gnupghome)
    if phrase:
        found["backup_valid"] = phrase
    return found
