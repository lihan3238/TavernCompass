#!/usr/bin/env python3
"""Check engine/ against real games: run it after every change of a rule or of the card data.

  python3 tools/enginecheck.py [TRACE.json | LOG(.gz) ...] [--rules VERSION]     (default: all of tcai.games)
Each game is checked under the version of the rules it was played by; one of a version the engine does not
know (tools/patch.py) is left out.
Four things a unit test of one card cannot see:
  fights   how often the likeliest result was right, and how far the damage was off;
  growth   what a fight left on my warband for good and what the next turn's start gave it (next turn's stats less
           this fight's), minion by minion, against the nearest of the engine's 200 fights of the same two boards;
  actions  the stats each buy, play, power or activation added, to the point: where chance has a part, against
           the nearest of 256 outcomes, and more until one is it (a Discover's rest counts with its "choose");
           not of games whose log does not tell all the player did ("lacks" has "plays");
  life     the hero's Health and Armor each of them cost or gave (cards paid with Health, rewinds).
Then the fights and the cards that are furthest off. A gap is a lead, not a verdict: fights are random,
and a trace does not hold everything.
Looked at and left, 2027-01-02, 728 games; whatever is not here is new.
Of 142714 actions 6:
  not explained  30f0683f turn 8, a33598e4 turn 12: a Tumultuous Growth beside Timecap'n Hooktail and a Timewarped Whelp Smuggler,
               which answers once more than the engine has it (+3 Health): of the two spells cast within the first, one does not
               share its answer with Hooktail's;
  not in the state  4b91e384 turn 8: a card that waited for a place in the full hand; 91b56b6e and a624c9bc turn 6: whether the
               Prize Winner lived through its fight (new recordings tell it);
  the game     c5f1c773 turn 9: an Easterly Winds due while a choice was open never came; two others did.
Growth of 8058 fights, 8:
  chance       that 200 fights seldom give: the Crypt Pest (de7cda24 turn 13), a Puzzle Box's spell (5a766024 turn 11, 3c69316d
               turn 6), a Wheel of Yogg-Saron (970fcc1c turn 6), the Prize Winner's spells (29402b64 turn 7), a Wild Growth's choice
               as the turn begins (de7cda24 turn 11);
  the log      shows the turn's start before a Winner's Bread gives its part, which waits for the Timewarp's choices (2bf74e8e turn 7);
  not explained  95ef37d8 turn 10: a Timewarped Chimera gave to itself and an Amalgam twice, as if damage had not killed it the
               first time, though nothing there hit for less than it had; its turn 9 was the same.
Of 8804 fights 22 had a result or a damage that none of the engine's 20000 had:
  15  the opponent had Y'Shaarj's power, and an old trace does not tell whether it was used (new ones do);
  2   its Choral Mrrrglr takes the stats of a hand we never see (06768f7d turn 5, 1a71328c turn 13);
  1   its Timewarped Graverobber gives back a minion we never saw (ea5c3978 turn 6);
  4   not explained: a loss the engine always wins, the only one against two Stitched Salvagers side by side (f038739a turn 10), and
      the damage of three losses, one off (0fcb225f turn 4: 3 for 4 or 5; 06768f7d turn 7: 9 for 8 or 10; cdce8782 turn 9: 11 for
      10 or 13).
Needs sim/ built, with its example (cargo build --release --example meet).
"""
from __future__ import annotations

import argparse
import functools
import json
import math
import os
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ai")]
from taverncompass import cards, trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

BATCH = 8  # decisions asked for at once: one whose outcome chance hides takes seven seconds, and an answer has a minute
RESULT = {"W": "win", "L": "loss", "T": "tie"}
HURT = {"BG37_007": (1, 2), "BG37_007_G": (2, 4)}  # grows by each damage to the hero, the lost fight's too


@functools.cache
def card_table() -> dict[str, dict]:
    return {c["id"]: c for c in json.loads((ROOT / "engine/data/cards.json").read_text(encoding="utf-8"))["cards"]}


def base(card: str) -> str:
    """The normal form of a Golden card."""
    return card_table().get(card, {}).get("normal") or card


def total(board: list[dict]) -> int:
    return sum(m["atk"] + m["hp"] for m in board)


def kept(fights: list, real: int) -> tuple[int, int, float]:
    """Of the growth the fights gave, the one nearest the real sum; and the mean sum of all."""
    if not fights:
        return 0, 0, 0
    a, h, _ = min(fights, key=lambda x: abs(x[0] + x[1] - real))
    return a, h, sum((x + y) * n for x, y, n in fights) / sum(n for *_, n in fights)


def keeps(meet: list[dict], rules: str) -> list:
    """What each minion keeps of these fights and of the next turn's start (sim/examples/meet.rs)."""
    p = subprocess.run([str(ROOT / "sim/target/release/examples/meet")], input=json.dumps({"meet": meet, "fights": 200}), capture_output=True,
                       text=True, check=True, env=os.environ | ({"HSBG_RULES": rules} if rules else {}))
    return [json.loads(line) for line in p.stdout.splitlines()]


def came(states: list[dict], decisions: list[dict]) -> list[list[int]]:
    """When each minion came, for every state: as the warband stood when the turn began, then one after another.
    Blood Gems on all of them go round in this order, which the state does not tell."""
    out, old, turn, top = [], [], None, 0
    for k, s in enumerate(states):
        board = [(m["card"], m["atk"], m["hp"]) for m in s["me"]["minions"]]
        if s["turn"] != turn:
            turn, top, ranks = s["turn"], len(board), list(range(len(board)))
        else:
            act = decisions[k - 1]["a"]
            ranks, left = [None] * len(board), list(old)
            new = act.get("pos") if act["k"] == "play" and len(board) > len(old) else None
            for same in (lambda x, y: x == y, lambda x, y: x[0] == y[0]):  # itself, or with other stats
                for i, m in enumerate(board):
                    hit = ranks[i] is None and i != new and next((x for x in left if same(x[0], m)), None)
                    if hit:
                        ranks[i] = hit[1]
                        left.remove(hit)
            for i, r in enumerate(ranks):
                if r is None:
                    ranks[i], top = top, top + 1
        old = list(zip(board, ranks))
        out.append(ranks)
    return out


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
        if same:
            meet.append({"turn": turn, "tribes": t["tribes"], "side": mine, "opp": theirs})
            asked.append((turn, mine["minions"], after["me"]["minions"], c.get("taken") or 0))
    for (turn, a, b, taken), r in zip(asked, keeps(meet, rules)):
        rows = []
        for x, y, g in zip(a, b, r):
            atk, hp = (y[k] - x[k] - taken * n for k, n in zip(("atk", "hp"), HURT.get(x["card"], (0, 0))))
            rows.append((base(x["card"]), atk, hp, *kept(g, atk + hp)))
        out["growth"].append((lobby, turn, rows))
    items, meta, paid, void = [], [], [], trace.void(t)
    fought = {c["t"]: c["sides"][0]["minions"] for c in t["combats"] if c.get("sides")}
    for s, ranks in zip(states, came(states, t["decisions"])):
        s["me"] = {**s["me"], "came": ranks}
    for k, (s, d) in enumerate(zip(states, t["decisions"])):
        a, nxt = d["a"], states[k + 1] if k + 1 < len(states) else None
        if a["k"] == "end":
            then = fought.get(s["turn"])
        else:
            then = nxt["me"]["minions"] if nxt and nxt["turn"] == s["turn"] else None
        if t["conceded"] or "plays" in t["lacks"] or a["k"] == "move" or then is None or k in void:
            continue
        zone = {"play": s["hand"], "activate": s["me"]["minions"]}.get(a["k"], [])
        card = zone[a["i"]].get("card") if a.get("i") is not None and a["i"] < len(zone) else a.get("card")
        items.append({"state": s, "action": a, "size": len(then), "real": total(then)})
        meta.append((lobby, s["turn"], a["k"], base(card or "")))
        paid.append(life(nxt["me"]) - life(s["me"]) if a["k"] != "end" else None)
    told = [r for k in range(0, len(items), BATCH) for r in sim.ask({"replay": items[k:k + BATCH], "seed": 1, "audit": True})]
    for m, hurt, i, r in zip(meta, paid, items, told):
        if r["got"]:
            real, ends = i["real"] - r["was"], [g[0] - r["was"] for g in r["got"]]
            out["actions"].append((*m, real, min(ends, key=lambda x: abs(x - real)), statistics.mean(ends)))
            if hurt is not None:
                had = life(i["state"]["me"])
                out["life"].append((*m, hurt, min((g[1] - had for g in r["got"]), key=lambda x: abs(x - hurt))))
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
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--show", type=int, default=12, help="how many of the worst to print")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None, args.rules) if g.rules is not None]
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
