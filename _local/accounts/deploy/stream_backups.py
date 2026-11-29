"""Run on the Pi (as acctdash, over ssh) by pull_backups.py: stream the ENCRYPTED archives to stdout. Read-only.

Format, repeated: "<name> <size>\\n" then exactly <size> bytes; finally "END\\n". Only files named like our archives
are sent. They are OpenPGP ciphertext (useless without the recovery key), so the stream carries no readable data.
"""
import os
from pathlib import Path
import re
import sys

NAME = re.compile(r"accounts-\d{8}T\d{6}Z-[0-9a-f]{8}\.sqlite3\.gpg")


def main():
    folder = Path(os.environ.get("ACCOUNTS_BACKUP_DIR") or Path.home() / "backups/accounts")
    out = sys.stdout.buffer
    for f in sorted(folder.iterdir()):
        if NAME.fullmatch(f.name) and f.is_file() and not f.is_symlink():
            data = f.read_bytes()
            out.write(f"{f.name} {len(data)}\n".encode() + data)
    out.write(b"END\n")
    out.flush()


if __name__ == "__main__":
    main()
