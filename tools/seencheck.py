#!/usr/bin/env python3
"""Check that the network sees everything the rules go by: what the overlay reads of a real position and gives the engine,
but not the network, is a difference the network can neither learn from nor play to.

  python3 tools/seencheck.py [FILE ...]     (default: the games of this computer, tcai/games.py)
Each number, mark and card of real positions is changed, one at a time: when the engine's state changes with it, what the
network sees has to change too, or `UNSEEN` has to say why not: it fails else.
And the other way round: the numbers a card was seen to show in real games are put on it in one and the same position. The
engine's state has to differ between them, or `UNREAD` has to say why not (a card whose script has no `shown` is read as
new: a Timewarped Sergeant at +45 gave +3, 2027-01-02).
Needs sim/ built (cargo build --release).
"""
from __future__ import annotations

import argparse
import copy
import random
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
from enginecheck import name  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

TRIES, ENOUGH = 3, 30  # of each thing: in one game, and in all
ENCH = ("ench", "ench_data", "ench_data2", "ench_n")  # of a minion, in step
UNSEEN = {
    "opponents.board.": "of a warband seen in a fight: its cards, stats, keywords, types and how many cards are attached",
    "opponents.board_turn": "told where there is a warband",
    "me.player.CARAPACE_": "what a Haunted Carapace gives: that it is on is told, and the minions there have it",
    "me.player.1853": "the damage taken: the log told it in a third of the positions where there was some (2026-12-25)",
    "me.minions.used": "whether it can be used again is told by what is legal",
    "me.extras TB_BaconShop_": "a Triple Reward or Prize was had this turn: what it gave is there",
    "me.loaded.": "of a minion a Hero Power holds: its stats",
    "me.quests.types": "the types a Quest was drawn with (1 of 578 games)",
    "choice.by.": "what was done to open a choice: which card it was is told",
    "hand.plays": "how many of a linked group can be played: that they are linked is told",
}
LIFE = "of the damage it took back: nothing its text goes by"
CASTS = "goes on and off with its casts at the end of a turn: it does the same either way"
OWED = "on while a choice is open whose price filled its count: what it owes comes with the choice (48 positions of 137,000)"
ONCE = "it has given since the turn or the fight began"
UNREAD = {  # card -> which of its numbers, from 0, and why they are of no account
    **dict.fromkeys(("BG20_GEM", "BG20_GEM_Taunt", "BG20_GEM_DivineShield", "BG20_GEM_Reborn"), ((0,), "the player's gems are in `me.player`")),
    "BG28_810": ((0,), "it gives 1 Gold whatever number it carries"), "EBG_Spell_032": ((0,), "its text has no number"),
    "BG35_911": ((0,), "half the Attack of a minion in the Tavern, which is there"),
    "BG26_174": ((0, 1), LIFE), "BG32_873": ((2, 3), LIFE), "BG34_Giant_300": ((0, 1), LIFE), "BG34_Giant_596": ((0, 1, 2), LIFE),
    "BG33_823": ((1,), OWED), "BG34_858": ((1,), OWED), "BG37_038": ((1,), OWED),
    "BG30_129": ((2,), ONCE), "BG37_039": ((2,), ONCE),
    "BG34_Giant_209": ((0,), CASTS), "BG34_PreMadeChamp_022": ((0,), CASTS), "BG37_023": ((0,), CASTS),
    "BG37_035": ((0,), "it counts the Bonus Keywords of its warband, which the position here has not"),
    "BG37_Giant_306": ((0,), "it was used this turn: `used` says so"),
    "BG37_Giant_522": ((2,), "how often it was used: a name for the spells it linked"),
}


def things(x, path: tuple = (), of: str = ""):
    """(what it is, where it stands, a change of it) of everything in a state."""
    if isinstance(x, dict):
        of = x.get("card", of) if isinstance(x.get("card", of), str) else of
        for k, v in x.items():
            yield from things(v, (*path, k), of)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from things(v, (*path, i), of)
            if isinstance(v, str) and path[-1] not in ("keywords", "kw"):
                yield path, i, None
    elif isinstance(x, bool):
        yield path[:-1], path[-1], not x
    elif isinstance(x, (int, float)):
        yield path[:-1], path[-1], x - 1 if x > 0 else x + 1
        yield path[:-1], path[-1], 2 * x + 3


def called(state: dict, where: tuple, key) -> str:
    """Its name: the way to it, and for what hangs on a card or an enchantment, which."""
    at, out, card = state, [], ""
    for k in (*where, key):
        if isinstance(at, dict):
            out.append(str(k))
            card = at.get("card", card) if isinstance(at.get("card", card), str) else card
        at = at[k]
    out = ".".join(out)
    if key in ("data", "counter") or where and where[-1] in ("parts",):
        return f"{out} {card}"
    if where and where[-1] in ENCH:
        m = state
        for k in where[:-1]:
            m = m[k]
        return f"{out} {m['ench'][key]}"
    return f"{out} {at}" if isinstance(key, int) and isinstance(at, str) else out


def changed(state: dict, where: tuple, key, to) -> dict:
    """The state with that changed, and nothing else copied."""
    out = copy.copy(state)
    at = out
    for k in where:
        at[k] = copy.copy(at[k])
        at = at[k]
    if to is None and where[-1] == "ench":  # its numbers go with it
        m = out
        for k in where[:-1]:
            m = m[k]
        m.update({k: m[k][:key] + m[k][key + 1:] for k in ENCH if k in m})
    elif to is None:
        del at[key]
    else:
        at[key] = to
    return out


def check(job: tuple[str, str, dict, set, set]) -> tuple[dict, Counter]:
    """what -> [changes the engine noticed, of those the network did, the first it did not]; and how often each was tried."""
    lobby, rules, t, counters, done = job
    rng, out, n = random.Random(lobby), defaultdict(lambda: [0, 0, ""]), Counter(dict.fromkeys(done, TRIES))
    sim = Simulator(ROOT / "sim/target/release/bgsim", rules)
    sees = lambda s: sim.ask({"advise": s, "sees": True}) or {}  # noqa: E731
    states = list(enumerate(trace.states(t)))
    rng.shuffle(states)
    for i, s in states:
        s = {**s, "tribes": t["tribes"]}
        todo = [(called(s, w, k), w, k, to) for w, k, to in things({k: v for k, v in s.items() if k != "tribes"})]
        todo += [(f"me.player.{k}", ("me", "player"), k, 2) for k in counters - set(s["me"].get("player", {}))] if "player" in s["me"] else []
        rng.shuffle(todo)
        now = None
        for what, where, key, to in todo:
            if n[what] >= TRIES:
                continue
            now = now or sees(s)
            if "state" not in now:
                break
            n[what] += 1
            then = sees(changed(s, where, key, to))
            if "state" in then and then["state"] != now["state"]:
                row = out[what]
                row[0] += 1
                row[1] += then["net"] != now["net"]
                if then["net"] == now["net"] and not row[2]:
                    row[2] = f"{lobby[:8]} turn {s['turn']}, decision {i}, {key} -> {to}"
    sim.close()
    return dict(out), n


def numbers(t: dict) -> dict:
    """(zone, card) -> {the numbers it showed: a card that did} of one game."""
    out = defaultdict(dict)
    for s in trace.states(t):
        for zone, cards in (("board", s["me"]["minions"]), ("hand", s["hand"])):
            for m in cards:
                if m.get("data"):
                    out[zone, m["card"]].setdefault(str(m["data"]), m)
    for c in t["combats"]:
        for m in (m for side in c["sides"] for m in side["minions"] if m.get("data")):
            out["board", m["card"]].setdefault(str(m["data"]), m)
    return dict(out)


def unread(job: tuple[dict, str, list]) -> list[tuple[str, str]]:
    """Of each (zone, card, cards of it with other numbers): two that are one to the engine, and how many more there are."""
    base, rules, todo = job
    sim, out = Simulator(ROOT / "sim/target/release/bgsim", rules), []
    for zone, card, shown in todo:
        by, free = defaultdict(list), UNREAD.get(card.removesuffix("_G"), ((), ""))[0]
        for m in shown:
            m = {**shown[0], "data": m["data"]}
            s = {**base, "hand": [m]} if zone == "hand" else {**base, "me": {**base["me"], "minions": [m]}}
            by[(sim.ask({"advise": s, "sees": True}) or {}).get("state")].append(m["data"])
        rest = lambda d: [x for i, x in enumerate(d if isinstance(d, list) else [d]) if i not in free]  # noqa: E731
        same = [(x[0], y) for x in by.values() for y in x[1:] if rest(x[0]) != rest(y)]
        if same:
            out.append((card, f"{zone}: {same[0][0]} and {same[0][1]} are one" + f", and {len(same) - 1} more" * (len(same) > 1)))
    sim.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--all", action="store_true", help="also what UNSEEN gives a reason for")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None) if g.rules]
    counters = {k for g in found for s in trace.states(g.trace) for k in s["me"].get("player", {})}
    total, tried, done, at, part = defaultdict(lambda: [0, 0, ""]), Counter(), set(), 0, args.jobs
    with ProcessPoolExecutor(args.jobs) as pool:
        while todo := found[at:at + part]:  # what was tried often enough is left out of the games that follow
            at, part = at + part, 2 * part
            for got, n in pool.map(check, [(g.lobby, g.rules, g.trace, counters, done) for g in todo]):
                tried.update({k: v for k, v in n.items() if k not in done})
                for what, (a, b, first) in got.items():
                    row = total[what]
                    row[0], row[1], row[2] = row[0] + a, row[1] + b, row[2] or first
            done = {k for k, v in tried.items() if v >= ENOUGH}
    told = {k for k in total if any(k.startswith(x) for x in UNSEEN)}
    # (A change can be of no account in one position, and another is none a game could show.)
    off = {k: v for k, v in total.items() if 2 * v[1] < v[0] and v[0] - v[1] > 2 and (args.all or k not in told)}
    print(f"{len(found)} games: {len(total)} things the engine goes by, {len(told)} of them not for the network, {len(off)} more it does not see")
    for what, (a, b, first) in sorted(off.items(), key=lambda x: -(x[1][0] - x[1][1])):
        print(f"  {what} {name(what.split()[-1]) if ' ' in what else ''}: not seen {a - b} of {a}; first {first}")
    shown, rng = defaultdict(dict), random.Random(1)
    with ProcessPoolExecutor(args.jobs) as pool:
        for part in pool.map(numbers, [g.trace for g in found], chunksize=8):
            for k, v in part.items():
                shown[k] = {**v, **shown[k]}
    todo = [(*k, rng.sample(list(v.values()), min(len(v), 24))) for k, v in sorted(shown.items()) if len(v) > 1]
    g = next(g for g in found if any(s["me"]["minions"] for s in trace.states(g.trace)))
    base = next({**s, "tribes": g.trace["tribes"]} for s in trace.states(g.trace) if s["me"]["minions"] and not s.get("choice"))
    with ProcessPoolExecutor(args.jobs) as pool:
        lost = sorted(x for part in pool.map(unread, [(base, g.rules, todo[i::args.jobs]) for i in range(args.jobs)]) for x in part)
    print(f"{len(todo)} cards seen with other numbers, {len(lost)} of them with some the engine does not tell apart")
    for card, what in lost:
        print(f"  {card} {name(card)} {what}")
    return bool(off or lost)


if __name__ == "__main__":
    sys.exit(main())
