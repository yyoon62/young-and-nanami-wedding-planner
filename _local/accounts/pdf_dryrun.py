"""Dry run: parse statement PDFs and print only counts, totals and the reconcile check (no descriptions)."""
import subprocess
import sys
from pathlib import Path

from pdf_bofa import parse

for path in sorted(Path(sys.argv[1]).glob("*.pdf")):
    text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, check=True).stdout
    try:
        s = parse(text)
    except ValueError as e:
        print(f"{path.name}: ERROR {e}")
        continue
    inc = sum(r.amount for r in s.rows if r.amount > 0)
    out = sum(r.amount for r in s.rows if r.amount < 0)
    print(f"{path.name}: {s.begin_date}..{s.end_date} n={len(s.rows):3d} in={inc:>10} out={out:>10} "
          f"{'OK' if s.reconciles else 'MISMATCH off by ' + str(s.end - s.begin - s.total)}")
