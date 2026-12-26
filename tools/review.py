#!/usr/bin/env python3
"""What the overlay did in one game, from its trace (postgame.sh fetches it): combat views held
while the client animated, how they were released, whether the combat odds came in time; the
guides the player picked and the cards they lit.
  python3 tools/review.py TRACE.jsonl [SEED]     (default: the last game in the trace)
"""
import json
import statistics
import sys
from datetime import datetime


def secs(t: str) -> float:
    d = datetime.strptime(t, "%H:%M:%S.%f")
    return d.hour * 3600 + d.minute * 60 + d.second + d.microsecond / 1e6


def main():
    rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8")]
    live = [r for r in rows if r.get("live") and r.get("seed")]
    seed = sys.argv[2] if len(sys.argv) > 2 else (live[-1]["seed"] if live else "")
    game = [r for r in live if r["seed"] == seed and ("panel" in r or "fight" in r)]
    print(f"game {seed}: {len(game)} panel changes")
    holds, open_at, odds_in, timeouts = [], None, 0, 0
    for r in game:
        ev = r["event"]
        text = r["fight"] if "fight" in r else " ".join(c["text"] for row in r["panel"]["rows"] for c in row)
        if ev == "CombatStarted":
            open_at, got = secs(r["t"]), False
        elif open_at is not None and ("本场 胜" in text or (ev == "FightStrip" and " 胜 " in text)):
            odds_in += not got
            got = True
        elif open_at is not None and ev in ("ScreenCaughtUp", "ScreenTimeout", "GameEnded"):
            holds.append((secs(r["t"]) - open_at) % 86400)  # past midnight
            timeouts += ev == "ScreenTimeout"
            open_at = None
    if holds:
        print(f"combats held: {len(holds)}, {min(holds):.0f}-{max(holds):.0f} s (median {statistics.median(holds):.0f} s); "
              f"released by timeout: {timeouts}; combat odds shown in {odds_in} of them")
    else:
        print("no combat was held (no PowerTaskList clock, or the overlay was not live)")
    panels = [r for r in game if "panel" in r]
    flips = sum(1 for a, b in zip(panels, panels[1:]) if a["panel"]["kind"] != b["panel"]["kind"])
    print(f"panel kind changes: {flips}")
    guide = [r for r in live if r["seed"] == seed and r["event"] == "Guide"]
    comps = list(dict.fromkeys(r["guide"].removeprefix("攻略 ").split("  ")[0] for r in guide if r["guide"].startswith("攻略 ")))
    lit = {style: [x for r in guide for x in r["lit"].get(style, [])] for style in ("hot", "gold")}
    picks = list(dict.fromkeys(c["text"] for r in panels if r["panel"]["kind"] == "ingame"
                               for row in r["panel"]["rows"] for c in row if c["style"] == "hot"))
    print(f"guides picked: {', '.join(comps) or 'none'}; core cards lit {len(lit['hot'])} times {sorted(set(lit['hot']))}; "
          f"support cards lit {len(lit['gold'])} times; timewarp picks lit {picks}")


if __name__ == "__main__":
    main()
