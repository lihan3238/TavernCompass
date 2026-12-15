"""Dev check after a game: compare the tracker with hslog and with HDT's own records.

Usage: python3 tools/compare.py GAMESTATE_LOG.gz ORACLE.json BgsLastGames.xml trace.jsonl
Prints one block per Battlegrounds game found in the log and exits non-zero on any mismatch.
"""
import gzip
import json
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from taverncompass.game import Tracker  # noqa: E402
from taverncompass import events as ev  # noqa: E402

log_path, oracle_path, hdt_path, trace_path = sys.argv[1:5]

with gzip.open(log_path, "rt", encoding="utf-8") as f:
    first = f.readline()
    folder = first.split()[-1] if first.startswith("# source") else ""
    lines = f.readlines()

tracker = Tracker()
tracker.set_log_path(folder)
games, events = [], []
for line in lines:
    for e in tracker.feed(line):
        events.append(e)
        if isinstance(e, ev.GameStarted):
            games.append({"game": e.game, "tiers": [], "offers": []})
        elif isinstance(e, ev.TierChanged):
            games[-1]["tiers"].append(e.state[:2])
        elif isinstance(e, (ev.HeroOffered, ev.ChoiceOffered)) and e.offer not in games[-1]["offers"]:
            games[-1]["offers"].append(e.offer)
for e in tracker.close():
    events.append(e)

ref = {str(g["seed"]): g for g in json.load(open(oracle_path))}
hdt = []
for g in (ET.parse(hdt_path).getroot().findall("Game") if Path(hdt_path).exists() else []):  # no HDT there
    rec = {k: g.get(k) for k in ("StartTime", "EndTime", "Hero", "Placemenent", "Rating", "RatingAfter")}
    board = []
    for m in g.iter("Minion"):
        tags = {t.get("Tag"): t.get("Value") for t in m.findall("Tags")}
        board.append(f"{m.findtext('CardId')}:{tags.get('47', '0')}/{int(tags.get('45', '0')) - int(tags.get('44', '0'))}")
    rec["board"] = board
    hdt.append(rec)

trace = [json.loads(x) for x in open(trace_path, encoding="utf-8")] if Path(trace_path).exists() else []

fails = 0


def check(name, mine, theirs):
    global fails
    ok = mine == theirs
    fails += not ok
    print(f"  {'ok ' if ok else 'BAD'} {name}: {mine!r}" + ("" if ok else f"  (expected {theirs!r})"))


def hdt_for(game):
    starts = [datetime.fromtimestamp(t) for t in [game.started_at, *game.reconnected_at]]
    best = None
    for h in hdt:
        hs = datetime.fromisoformat(h["StartTime"][:26]).replace(tzinfo=None)
        if min(abs((hs - s).total_seconds()) for s in starts) < 120:  # HDT starts a game again on a reconnect
            best = h
    return best


for rec in games:
    g = rec["game"]
    print(f"\n== game seed={g.game_seed} hero={g.hero_name} ({g.hero_card}) "
          f"start={datetime.fromtimestamp(g.started_at):%H:%M:%S} completed={g.completed}")
    r = ref.get(g.game_seed)
    if r:
        check("hero vs hslog", g.hero_card, r["hero_card"])
        check("turn vs hslog", g.turn, r["turn"])
        check("tiers vs hslog", rec["tiers"], [tuple(x) for x in r["tiers"] if x[1] != 1])
        if len(r["races_top5"]) < 5:  # a short game shows fewer tribes than the lobby has
            check("tribes vs hslog-method", set(r["races_top5"]) <= set(g.lobby_races), True)
        else:
            check("tribes vs hslog-method", g.lobby_races, r["races_top5"])
        mine = [([c for c, _ in o.options], [c for c, _ in o.picked]) for o in rec["offers"]]
        theirs = [(c["options"], c.get("picked", [])) for c in r["choices"]]
        check("choices vs hslog", len(mine), len(theirs))
        for i, (m, t) in enumerate(zip(mine, theirs)):
            if m != t:
                check(f"choice {i}", m, t)
    else:
        print("  (no hslog reference for this seed)")
    h = hdt_for(g)
    if h:
        check("hero vs HDT", g.hero_card, h["Hero"])
        if g.completed:
            check("placement vs HDT", g.placement, int(h["Placemenent"]))
            check("final board vs HDT", [f"{m.card_id}:{m.atk}/{m.health}" for m in g.final_board], h["board"])
        print(f"  HDT rating {h['Rating']} -> {h['RatingAfter']}")
    elif g.completed:
        print("  (HDT has no record for this game yet)")
    # latency: when the overlay showed it vs when the log line was written
    mine_trace = [t for t in trace if t.get("live") and t.get("seed") == g.game_seed]
    # By panel, not by event name: events are handled per input batch, so the hero panel can be
    # traced under the tribes event of the same batch; the end panel waits for the last combat's
    # animation (the log line time is GameState's, 12-45 s earlier).
    for name, kind in (("hero panel", "heroes"), ("end panel", "end")):
        hits = [t for t in mine_trace if (t.get("panel") or {}).get("kind") == kind]
        if hits:
            print(f"  overlay {name} at {hits[0]['t']} (log line {hits[0]['logged_at']})")
        elif kind == "heroes" or g.completed:
            print(f"  overlay never showed the {name}")

print(f"\nFAILURES: {fails}")
sys.exit(1 if fails else 0)
