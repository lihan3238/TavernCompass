"""Run on the Windows machine: copy the GameState lines of the newest Power.log to a gzip file
(Power_old.log once the client has quit).

Usage: python extract.py OUT.gz
"""
import gzip
import sys
from pathlib import Path

logs = Path(r"C:\Program Files (x86)\Hearthstone\Logs")
newest = max((p / name for p in logs.iterdir() for name in ("Power.log", "Power_old.log") if (p / name).exists()),
             key=lambda p: p.stat().st_mtime)
n = 0
with open(newest, encoding="utf-8", errors="replace") as f, gzip.open(sys.argv[1], "wt", encoding="utf-8") as w:
    w.write(f"# source {newest.parent.name}\n")
    for line in f:
        if " GameState." in line:
            w.write(line)
            n += 1
print(f"{newest.parent.name} {n}")
