"""Build an anonymized test fixture from a real Power.log.

Keeps only GameState lines (PowerTaskList repeats them), replaces every player name
(BattleTags and the per-combat opponent names) and account ids, and gzips the result.
Usage: python3 tools/make_fixture.py IN.log OUT.log.gz
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from taverncompass.gamelog import write  # noqa: E402

if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        print(f"{write(f, Path(sys.argv[2]))} lines")
