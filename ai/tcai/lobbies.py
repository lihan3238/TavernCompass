"""Who a network plays against, and by what: the boards of real games (tcai.human's boards.jsonl) made into
players that seats follow (Arena.set_real_seats), the guides and bonuses the overlay plays by, and the lobbies a
network learns in."""
from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from pathlib import Path

import tcarena
from .games import DATA

# Real players with this many boards (combats seen) a seat can follow: the overlay's own player in almost
# every game, an opponent seldom.
REAL_MIN = 6
# The arena's version of the rules (engine/data/cards.json), the live game's configuration in it, and where
# tcai.human puts the real games of that version.
RULES, LIVE_RULES = (tcarena.layout()[k] for k in ("RULES", "LIVE"))
HUMAN = DATA / "human" / RULES
# What the overlay adds to the logits besides the comp's (sim/src/tactics.rs LIVE): the seats that play
# by the guides play with it too.
TACTICS = {"gold": 8.0, "hand": 2.0, "target": 100.0, "save": 3.0}


def power(r):
    """A board's stats added up."""
    return sum(m["atk"] + m["hp"] for m in r["side"].get("minions", []))


def real_boards(path):
    """boards.jsonl's lines: of the lobbies trained on, of the held-out ones, all."""
    rows = [json.loads(x) for x in (Path(path) / "boards.jsonl").read_text().splitlines() if x.strip()]
    text = lambda keep: "\n".join(json.dumps(r) for r in rows if keep(r))  # noqa: E731
    return text(lambda r: not r["held"]), text(lambda r: r["held"]), text(lambda r: True)


def carried_on(lines, pool, upto=18, copies=3, seed=1):
    """The players of `lines` a seat can follow, their games carried on past their last board: each later
    turn a real board of that turn from `pool`, about as strong among that turn's as their last one was
    among its turn's (the arena keeps the health then). Left at the last board, the opponents of turn 14
    had 700 total stats where real ones have 3800, and tavern tiers were never needed (2026-12-23)."""
    boards, of, out, rng = {}, {}, [], random.Random(seed)
    for r in map(json.loads, pool.splitlines()):
        boards.setdefault(r["turn"], []).append(r)
    late = [r for t, rs in boards.items() if t >= 14 for r in rs]
    for t in range(1, upto + 1):  # few games last longer: those turns share their boards
        boards[t] = sorted(boards.get(t, []) if len(boards.get(t, [])) >= 8 else late, key=power)
    for r in map(json.loads, lines.splitlines()):
        of.setdefault(r["who"], []).append(r)
    for who, rs in sorted(of.items()):
        if len(rs) < REAL_MIN:
            continue
        last = max(rs, key=lambda r: r["turn"])
        there = boards[min(last["turn"], upto)]
        rank = sum(power(r) < power(last) for r in there) / max(1, len(there))
        for c in range(copies):
            out += [dict(r, who=f"{who}#{c}") for r in rs]
            u = rank
            for t in range(last["turn"] + 1, upto + 1):
                u = min(1.0, max(0.0, u + rng.uniform(-0.15, 0.15)))
                b = boards[t][round(u * (len(boards[t]) - 1))]
                out.append(dict(b, turn=t, who=f"{who}#{c}", side=dict(b["side"], health=None)))
    return "\n".join(map(json.dumps, out))


def met_boards(lines, upto=18, least=20):
    """The boards real games met on each turn, weakest first: of the opponents, not of the overlay's own player. A turn
    with fewer than `least` takes all of the late ones."""
    of, boards = {}, {}
    for r in map(json.loads, lines.splitlines()):
        of.setdefault(r["who"], []).append(r)
    for rs in of.values():
        turns = [r["turn"] for r in rs]
        if len(rs) < REAL_MIN or len(rs) < 0.8 * (max(turns) - min(turns) + 1):  # not the overlay's own player
            for r in rs:
                boards.setdefault(r["turn"], []).append(r)
    late = [r for t, rs in boards.items() if t >= 13 for r in rs]
    # few games last longer: those turns share their boards
    return {t: sorted(boards.get(t, []) if len(boards.get(t, [])) >= least else late, key=power) for t in range(1, upto + 1)}


def bend_of(path):
    """tcai.calibrate's draw of the boards met, for `met`."""
    return {int(t): b for t, b in json.loads((Path(path) / "bend.json").read_text()).items()}


def varied(side, by, rng):
    """`side`, the stats of all its minions and of each a little other (`by`: about the share), as often up as down."""
    every = rng.gauss(0, by)
    def of(x, least):
        return max(least, round(x * math.exp(every + rng.gauss(0, by))))
    return dict(side, minions=[dict(m, atk=of(m["atk"], 0), hp=of(m["hp"], 1)) for m in side["minions"]])


def met(lines, n=400, step=0.25, seed=1, bend=None, least=20, vary=0.0):
    """`n` players as strong turn by turn as the opponents real games met: each turn a board of that turn
    met in `lines`, their rank among the turn's drifting by up to `step` a turn (seen: 0.12 a turn).
    A player with enough boards to follow is nearly always the overlay's own (71 of 73), and those
    are weaker on turns 4 to 8 than the opponents they met: 16 total stats to 22 on turn 4, 21 to 35 on
    turn 5, 70 to 83 on turn 7 (2026-12-24). `bend` (tcai.calibrate): a rank u counts as u ** bend[turn],
    because the weak go out first. `vary`: no two of them have quite the same board (`varied`)."""
    boards, out, rng, bend = met_boards(lines, least=least), [], random.Random(seed), bend or {}
    other = random.Random(seed + 1)  # the players are the same ones with it and without
    for i in range(n):
        u = rng.random()
        for t, rs in boards.items():
            b = rs[min(len(rs) - 1, int(u ** bend.get(t, 1.0) * len(rs)))]
            side = varied(b["side"], vary, other) if vary else b["side"]
            out.append(dict(b, turn=t, who=f"met{i}", side=dict(side, health=None)))
            u += rng.uniform(-step, step)
            u = min(0.9999, max(0.0, -u if u < 0 else 2 - u if u > 1 else u))
    return "\n".join(map(json.dumps, out))


def giant_players(lines, pool, n, upto=18, seed=1):
    """`n` players of `lines` who from turn 8 on hold one of the strongest tenth of that turn's boards in
    `pool`, and go on holding one: from that turn on the strongest real boards are 11 to 45 times the
    median (2026-12-23), and carried_on has nobody stay among them, so a lobby hardly ever had one."""
    boards, of, out, rng = {}, {}, [], random.Random(seed)
    for r in map(json.loads, pool.splitlines()):
        boards.setdefault(r["turn"], []).append(r)
    late = [r for t, rs in boards.items() if t >= 14 for r in rs]
    top = {}
    for t in range(8, upto + 1):
        rs = sorted(boards.get(t, []) if len(boards.get(t, [])) >= 20 else late, key=power)
        top[t] = rs[-max(3, len(rs) // 10):]
    for r in map(json.loads, lines.splitlines()):
        of.setdefault(r["who"], []).append(r)
    follow = [rs for _, rs in sorted(of.items()) if len(rs) >= REAL_MIN]
    for i in range(n):
        out += [dict(r, who=f"giant{i}") for r in rng.choice(follow) if r["turn"] < 8]
        for t in top:
            b = rng.choice(top[t])
            out.append(dict(b, turn=t, who=f"giant{i}", side=dict(b["side"], health=None)))
    return "\n".join(map(json.dumps, out))


def with_giants(ladder, lines, pool, share, seed=1):
    """`ladder` with this share of its players giants."""
    n = len({json.loads(x)["who"] for x in ladder.splitlines()})
    return ladder + "\n" + giant_players(lines, pool, round(n * share / (1 - share)), seed=seed) if share else ladder


def stronger(lines, share):
    """Of each turn's boards the strongest `share`, by their stats added up."""
    turns = defaultdict(list)
    for r in map(json.loads, lines.splitlines()):
        turns[r["turn"]].append(r)
    return "\n".join(json.dumps(r) for _, rs in sorted(turns.items()) for r in sorted(rs, key=power, reverse=True)[:max(1, round(len(rs) * share))])


def book_of(folder):
    """(the guides, the pace without one) for Arena.set_book, as the overlay sends them to bgsim."""
    from taverncompass.guides import GuideBook
    from taverncompass.sim import comp_request
    b = GuideBook(Path("/nonexistent"), builtin=Path(folder))
    b.refresh()
    return json.dumps([dict(comp_request(c), tribes=c.tribes) for c in b.comps]), json.dumps(comp_request(None))


def on_turns(lines, first, last):
    """The boards of `lines` of the turns `first` to `last`."""
    return "\n".join(x for x in lines.splitlines() if first <= json.loads(x)["turn"] <= last)


def arenas(lines, bend, book, games=72, real_games=576, groups=2, real_seats=7, giants=0.0, gifts=0.2, starts=0.5, starts_top=0.5,
           starts_turns=(5, 10), lam=0.99, seed=1, threads=0, players=400, vary=0.0):
    """The lobbies a network learns in, one arena of each kind for every group: {"self": of networks alone,
    "real": the last `real_seats` seats follow `players` players made of `lines` (`met`)}. `gifts`, `starts`: the shares of the
    network's seats given tavern tiers for free, and going on from the strongest `starts_top` of real boards of
    `starts_turns`."""
    opponents, out = with_giants(met(lines, n=players, bend=bend, vary=vary), lines, lines, giants), {"self": [], "real": []}
    sides = stronger(on_turns(lines, *starts_turns), starts_top)
    for j in range(groups):
        for k, (name, n) in enumerate((("self", games // groups), ("real", real_games // groups))):
            if n:
                bots = list(range(8 - real_seats, 8)) if name == "real" else []
                a = tcarena.Arena(n, seed + k + 100 * j, LIVE_RULES, bots=bots, learn=True, lam=lam, threads=threads)
                if bots:
                    a.set_real_seats(opponents, bots, REAL_MIN)
                a.set_book(*book)
                a.set_tactics(**TACTICS)
                a.set_gifts(gifts)
                a.set_starts(sides, starts)
                out[name].append(a)
    return out
