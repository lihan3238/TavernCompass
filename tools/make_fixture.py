"""Build an anonymized test fixture from a real Power.log.

Keeps only GameState lines (PowerTaskList repeats them), replaces every player name
(BattleTags and the per-combat opponent names) and account ids, and gzips the result.
Usage: python3 tools/make_fixture.py IN.log OUT.log.gz
"""
import gzip
import re
import sys

src, out = sys.argv[1], sys.argv[2]
NAME_POS = [
    re.compile(r"(DebugPrintGame\(\) - PlayerID=\d+, PlayerName=)(.*)$"),
    re.compile(r"(TAG_CHANGE Entity=)(?!\[|GameEntity |\d+ )(.+?)( tag=)"),
    re.compile(r"(BLOCK_START BlockType=\w+ Entity=)(?!\[|GameEntity |\d+ )(.+?)( EffectCardId=)"),
    re.compile(r"((?:DebugPrintEntityChoices|DebugPrintEntitiesChosen|SendChoices|DebugPrintOptions)\(\) - id=\d+ Player=)(.+?)( (?:TaskList|EntitiesCount|ChoiceType)=)"),
    re.compile(r"(DebugPrintOptions\(\) - id=\d+ Player=)(.+?)$"),
]
names = {}

def alias(n):
    n = n.strip()
    if n not in names:
        names[n] = f"Player{len(names) + 1}"
    return names[n]

def scrub(line):
    for rx in NAME_POS:
        line = rx.sub(lambda m: m.group(1) + alias(m.group(2)) + (m.group(3) if m.lastindex >= 3 else ""), line)
    return re.sub(r"GameAccountId=\[hi=(\d+) lo=\d+\]",
                  lambda m: "GameAccountId=[hi=0 lo=0]" if m.group(1) == "0" else "GameAccountId=[hi=144115193835963207 lo=1]",
                  line)

n = 0
with open(src, encoding="utf-8", errors="replace") as f, gzip.open(out, "wt", encoding="utf-8") as w:
    for line in f:
        if " GameState." in line:
            w.write(scrub(line))
            n += 1
print(f"{n} lines, {len(names)} names replaced")
