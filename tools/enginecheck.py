#!/usr/bin/env python3
"""Check engine/ against real games: run it after every change of a rule or of the card data.

  python3 tools/enginecheck.py [TRACE.json | LOG(.gz) ...] [--rules VERSION]     (default: all of tcai.games)
Each game is checked under the version of the rules it was played by; one of a version the engine does not
know (tools/patch.py) or of an old trace format that lacks something is left out.
Four things a unit test of one card cannot see:
  fights   how often the likeliest result was right, and how far the damage was off;
  growth   what a fight left on my warband for good (next turn's stats less this fight's), minion by
           minion, against the nearest of the engine's 200 fights of the same two boards;
  actions  the stats each buy, play, power or activation added, to the point: where chance has a part, against
           the nearest of 256 outcomes (a Discover's rest counts with its "choose");
  life     the hero's Health and Armor each of them cost or gave (cards paid with Health, rewinds).
Then the fights and the cards that are furthest off. A gap is a lead, not a verdict: fights are random,
and a trace does not hold everything (what a Timewarped Grave Robber destroyed, say).
Looked at and left (2026-12-26, 6 of 9168 actions): 9496c03d turns 12 and 13, two Lullabots on one minion, of which
the trace names each kind once (1 Health); 9c49345a turn 6, chance; f1dac15c turn 7, a Smuggler that answered a
Reverb Whelp once more (3 Health); a9c720b6 turn 11, a Golden Amalgam's first pick made its triple before the second
Discover, with the same end; b6cc8672 turn 6, a combat's Attack still on as the Timewarp opens.
Growth: c3ad9394 turn 7, +10/+10 that no fight gave: Incubation doubled its minion as the next turn began.
Needs sim/ and tools/complab built (cargo build --release).
"""
from __future__ import annotations

import argparse
import functools
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
import complab  # noqa: E402
from taverncompass import cards, trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

RESULT = {"W": "win", "L": "loss", "T": "tie"}
# Given as the next turn starts, not by the fight: Time Management, Winner's Bread, Friendly Bounty, and Peggy
# Sturdybone for the cards that come then.
LATER = {"BG31_881te3", "BG36_883e2", "BG31_886te", "BG25_032e"}
HURT = {"BG37_007": (1, 2), "BG37_007_G": (2, 4)}  # grows by each damage to the hero, the lost fight's too
DAWN = "BG37_HERO_301p"  # its cards unlock as a turn starts


@functools.cache
def card_table() -> dict[str, dict]:
    return {c["id"]: c for c in json.loads((ROOT / "engine/data/cards.json").read_text(encoding="utf-8"))["cards"]}


def base(card: str) -> str:
    """The normal form of a Golden card."""
    return card_table().get(card, {}).get("normal") or card


def total(board: list[dict]) -> int:
    return sum(m["atk"] + m["hp"] for m in board)


def later(m: dict) -> list:
    """Its enchantments of LATER with their numbers."""
    each = zip(m.get("ench") or [], m.get("ench_data") or [], m.get("ench_data2") or [])
    return sorted(x for x in each if x[0] in LATER)


def kept(fights: list, real: int) -> tuple[int, int, float]:
    """Of the growth the fights gave, the one nearest the real sum; and the mean sum of all."""
    if not fights:
        return 0, 0, 0
    a, h, _ = min(fights, key=lambda x: abs(x[0] + x[1] - real))
    return a, h, sum((x + y) * n for x, y, n in fights) / sum(n for *_, n in fights)


def check(game: games.Game) -> dict[str, list]:
    """What its fights and actions came to."""
    lobby, rules, t, _ = game
    out = {"fights": [], "growth": [], "actions": [], "life": []}
    sim = Simulator(ROOT / "sim/target/release/bgsim", rules)
    states, first = trace.states(t), {}
    for s in states:
        first.setdefault(s["turn"], s)
    meet, asked = [], []
    for c in t["combats"]:
        if len(c.get("sides") or []) != 2:
            continue
        (mine, theirs), turn = c["sides"], c["t"]
        if c.get("result") in RESULT:
            r = sim.run(mine, theirs, 1000, 1, c.get("ghost"), turn, t["tribes"])
            lost = c.get("taken") if c["result"] == "L" else None
            hits, cap = r.get("dmg_loss") or [], c.get("cap") or 10 ** 6
            off = abs(lost - sum(min(d, cap) * n for d, n in enumerate(hits)) / sum(hits)) if lost and sum(hits) else None
            out["fights"].append((r[RESULT[c["result"]]] / r["n"], off))
        after = first.get(turn + 1)
        same = after and [m["card"] for m in mine["minions"]] == [m["card"] for m in after["me"]["minions"]]
        if same and DAWN not in mine["powers"]:
            meet.append({"turn": turn, "side": mine, "opps": [theirs]})
            asked.append((turn, mine["minions"], after["me"]["minions"], c.get("taken") or 0))
    for (turn, a, b, taken), r in zip(asked, complab.send({"meet": meet, "fights": 200, "threads": 1}, rules=rules) if meet else []):
        rows = []
        for x, y, g in zip(a, b, r["gains"]):
            if later(x) == later(y):
                atk, hp = (y[k] - x[k] - taken * n for k, n in zip(("atk", "hp"), HURT.get(x["card"], (0, 0))))
                rows.append((base(x["card"]), atk, hp, *kept(g, atk + hp)))
        out["growth"].append((lobby, turn, rows))
    items, meta, real, void = [], [], [], trace.void(t)
    fought = {c["t"]: c["sides"][0]["minions"] for c in t["combats"] if c.get("sides")}
    for k, (s, d) in enumerate(zip(states, t["decisions"])):
        a, nxt = d["a"], states[k + 1] if k + 1 < len(states) else None
        if a["k"] == "end":
            then = fought.get(s["turn"])
        else:
            then = nxt["me"]["minions"] if nxt and nxt["turn"] == s["turn"] else None
        if t["conceded"] or a["k"] == "move" or then is None or k in void:
            continue
        zone = {"play": s["hand"], "activate": s["me"]["minions"]}.get(a["k"], [])
        card = zone[a["i"]].get("card") if a.get("i") is not None and a["i"] < len(zone) else a.get("card")
        items.append({"state": s, "action": a, "size": len(then)})
        meta.append((lobby, s["turn"], a["k"], base(card or ""), total(then) - total(s["me"]["minions"])))
        real.append(life(nxt["me"]) - life(s["me"]) if a["k"] != "end" else None)
    for m, hurt, i, r in zip(meta, real, items, sim.ask({"replay": items, "seed": 1, "audit": True}) if items else []):
        if r["got"]:
            ends = [g[0] - r["was"] for g in r["got"]]
            out["actions"].append((*m, min(ends, key=lambda x: abs(x - m[4])), statistics.mean(ends)))
            if hurt is not None:
                had = life(i["state"]["me"])
                out["life"].append((*m[:4], hurt, min((g[1] - had for g in r["got"]), key=lambda x: abs(x - hurt))))
    sim.close()
    return out


def life(me: dict) -> int:
    return (me.get("health") or 0) + (me.get("armor") or 0)


def name(card: str) -> str:
    return cards.name_of(card) or card


def far(real: float, got: float) -> bool:
    return abs(real - got) > max(3, 0.15 * abs(real))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--rules", help="only the games of this version")
    ap.add_argument("--old", action="store_true", help="also games traced before today's format, which lack what is read since")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--show", type=int, default=12, help="how many of the worst to print")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None, args.rules) if (g.rules is not None if args.old else g.today)]
    with ProcessPoolExecutor(args.jobs) as pool:
        parts = list(pool.map(check, found))
    fights, growth, actions, lives = ([r for p in parts for r in p[k]] for k in ("fights", "growth", "actions", "life"))

    p = [f[0] for f in fights]
    off = [f[1] for f in fights if f[1] is not None]
    print(f"fights {len(p)}: likeliest right {sum(x > 0.5 for x in p) / len(p):.1%}, "
          f"log loss {-statistics.mean(math.log(max(x, 1e-3)) for x in p):.3f}, damage off by {statistics.mean(off):.2f}")

    rows = [(g[0], g[1], r) for g in growth for r in g[2]]
    gap = [(lobby, turn, r) for lobby, turn, r in rows if far(r[1] + r[2], r[3] + r[4])]
    print(f"growth {len(growth)} fights, {len(rows)} minions: {1 - len(gap) / max(len(rows), 1):.2%} as some of the engine's 200 fights; "
          f"kept in all: real {sum(r[1] + r[2] for *_, r in rows)}, engine {sum(r[5] for *_, r in rows):.0f} (the mean of its fights)")
    worst = defaultdict(list)
    for lobby, turn, r in gap:
        worst[lobby[:8], turn].append(r)
    size = lambda rs: -sum(abs(r[1] + r[2] - r[3] - r[4]) for r in rs)  # noqa: E731
    for (lobby, turn), rs in sorted(worst.items(), key=lambda x: size(x[1]))[:args.show]:
        print(f"  {lobby} turn {turn}: " + "  ".join(f"{name(r[0])} real {r[1]:+}/{r[2]:+} engine {r[3]:+}/{r[4]:+}" for r in rs[:4]))

    real, got = sum(a[4] for a in actions), sum(a[6] for a in actions)
    odd = [a for a in actions if a[4] != a[5]]
    print(f"actions {len(actions)}: {len(odd)} not as the engine has it; "
          f"stats added: real {real}, engine {got:.0f} (the mean of its outcomes)")
    done, by = Counter(a[2:4] for a in actions), defaultdict(list)
    for a in odd:
        by[a[2:4]].append(a)
    for (kind, card), v in sorted(by.items(), key=lambda x: -len(x[1]))[:args.show]:
        print(f"  {kind} {name(card) if card else ''}: {len(v)} of {done[kind, card]} off: "
              + "  ".join(f"{a[0][:8]} turn {a[1]} real {a[4]:+} engine {a[5]:+}" for a in v[:3]))

    off = [a for a in lives if a[4] != a[5]]
    print(f"life {sum(a[4] != 0 for a in lives)} actions that change it, {len(off)} of {len(lives)} not as the engine has it")
    for (kind, card, was, got), n in Counter((a[2], a[3], a[4], round(a[5], 1)) for a in off).most_common(args.show):
        print(f"  {kind} {name(card) if card else ''}: {n} times, real {was:+}, engine {got:+}")


if __name__ == "__main__":
    main()
