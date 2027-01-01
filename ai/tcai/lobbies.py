"""Who a network plays against, and by what: the boards of real games (tcai.human's boards.jsonl) made into
players that seats follow (Arena.set_real_seats), the bonuses the overlay plays by, and the lobbies a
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
TESTS = DATA / "tests" / RULES


def test_set() -> Path:
    """What exams are made of: the newest test set (tcai.testset), or the lobbies held out of HUMAN where there is none."""
    return max((p for p in TESTS.glob("*/") if (p / "bend.json").exists()), default=HUMAN)


# What the program adds to the logits while a network learns (sim/src/tactics.rs TRAINED): facts it cannot know, what wins with a
# buff here or there and whom the next opponent was seen with. When to go up, refresh, buy, play and save is the network's.
TACTICS = {"target": 100.0, "guess": 30.0}
# A hand to hold for a network that knows nothing yet: how real players do those (`ppo --wean` takes it away again). Worth 0.27 places
# after 160 rounds and none after 1920 (ai/experiments/tactics.md).
SCAFFOLD = {"level": 6.0, "refresh": 2.0, "gold": 8.0, "hand": 2.0, "save": 3.0}


def scaffold(first, last, it):
    """`SCAFFOLD` with all its weight up to round `first` and none from round `last`."""
    left = min(max((last - it) / (last - first), 0.0), 1.0)
    return {k: v * left for k, v in SCAFFOLD.items()}


def power(r):
    """A board's stats added up."""
    return sum(m["atk"] + m["hp"] for m in r["side"].get("minions", []))


def real_boards(path):
    """boards.jsonl's lines: of the lobbies trained on, of the held-out ones."""
    rows = [json.loads(x) for x in (Path(path) / "boards.jsonl").read_text().splitlines() if x.strip()]
    text = lambda keep: "\n".join(json.dumps(r) for r in rows if keep(r))  # noqa: E731
    return text(lambda r: not r["held"]), text(lambda r: r["held"])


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


def bend_of(path, part):
    """tcai.calibrate's draw of the boards met, for `met`: of the lobbies trained on ("train") or of the held-out ones ("held")."""
    return {int(t): b for t, b in json.loads((Path(path) / "bend.json").read_text())[part].items()}


def varied(side, by, rng):
    """`side`, the stats of all its minions and of each a little other (`by`: about the share), as often up as down."""
    every = rng.gauss(0, by)
    def of(x, least):
        return max(least, round(x * math.exp(every + rng.gauss(0, by))))
    return dict(side, minions=[dict(m, atk=of(m["atk"], 0), hp=of(m["hp"], 1)) for m in side["minions"]])


def met(lines, n=400, step=0.25, seed=1, bend=None, vary=0.0, hard=1.0):
    """`n` players as strong turn by turn as the opponents real games met: each turn a board of that turn
    met in `lines`, their rank among the turn's drifting by up to `step` a turn (seen: 0.12 a turn).
    A player with enough boards to follow is nearly always the overlay's own (71 of 73), and those
    are weaker on turns 4 to 8 than the opponents they met: 16 total stats to 22 on turn 4, 21 to 35 on
    turn 5, 70 to 83 on turn 7 (2026-12-24). `bend` (tcai.calibrate): a rank u counts as u ** bend[turn],
    because the weak go out first; `hard` multiplies the powers: below 1 they are stronger than the ones met.
    `vary`: no two of them have quite the same board (`varied`)."""
    boards, out, rng, bend = met_boards(lines), [], random.Random(seed), bend or {}
    other = random.Random(seed + 1)  # the players are the same ones with it and without
    for i in range(n):
        u = rng.random()
        for t, rs in boards.items():
            b = rs[min(len(rs) - 1, int(u ** (bend.get(t, 1.0) * hard) * len(rs)))]
            side = varied(b["side"], vary, other) if vary else b["side"]
            out.append(dict(b, turn=t, who=f"met{i}", side=dict(side, health=None)))
            u += rng.uniform(-step, step)
            u = min(0.9999, max(0.0, -u if u < 0 else 2 - u if u > 1 else u))
    return "\n".join(map(json.dumps, out))


def stronger(lines, share):
    """Of each turn's boards the strongest `share`, by their stats added up."""
    turns = defaultdict(list)
    for r in map(json.loads, lines.splitlines()):
        turns[r["turn"]].append(r)
    return "\n".join(json.dumps(r) for _, rs in sorted(turns.items()) for r in sorted(rs, key=power, reverse=True)[:max(1, round(len(rs) * share))])


def on_turns(lines, first, last):
    """The boards of `lines` of the turns `first` to `last`."""
    return "\n".join(x for x in lines.splitlines() if first <= json.loads(x)["turn"] <= last)


def arenas(lines, bend, games=72, real_games=576, groups=2, gifts=0.2, starts=0.5, starts_top=0.5,
           starts_turns=(5, 10), lam=(0.99, 0.99), value_lam=(0.99, 0.99), seed=1, threads=0, players=400, vary=0.0, hard=((1.0, 1.0),),
           tribes=((5, 1.0),), kin=False):
    """The lobbies a network learns in, one arena of each kind for every group: {"self": of networks alone,
    "real": all seats but the first follow `players` players made of `lines` (`met`)}. `hard`: (how strong they are, as `met` has it,
    its share of those lobbies), all of a lobby alike; the first is "real", the others are kinds of their own ("real 0.6").
    `tribes`: (how many tribes a lobby has, its share of the lobbies of either kind); those without the live game's 5 are kinds of their own ("self 2 tribes").
    `kin`: the real seats hold boards of the lobby's own tribes only (Arena.set_real_seats).
    `gifts`, `starts`: the shares of the network's seats given tavern tiers for free, and going on from the strongest `starts_top` of real
    boards of `starts_turns`."""
    rungs = {f"real {h}" if i else "real": (met(lines, n=players, bend=bend, vary=vary, hard=h), share) for i, (h, share) in enumerate(hard)}
    full = json.loads(LIVE_RULES)
    call = lambda name, k: name if k == 5 else f"{name} {k} tribes"  # noqa: E731
    out = {call(name, k): [] for k, _ in tribes for name in ("self", *rungs)}
    sides = stronger(on_turns(lines, *starts_turns), starts_top)
    for j in range(groups):
        of = [("self", games // groups), *((name, round(real_games // groups * share)) for name, (_, share) in rungs.items())]
        for k, (name, n, many) in enumerate((name, round(n * part), many) for many, part in tribes for name, n in of):
            if n:
                rules = LIVE_RULES if many == 5 else json.dumps({**full, "lobby_races": many})
                a = tcarena.Arena(n, seed + k + 100 * j, rules, learn=True, lam=tuple(lam), value_lam=tuple(value_lam), threads=threads)
                if name in rungs:
                    a.set_real_seats(rungs[name][0], list(range(1, 8)), REAL_MIN, *([True] if kin else []))
                a.set_tactics(**TACTICS)
                a.set_gifts(gifts)
                a.set_starts(sides, starts)
                out[call(name, many)].append(a)
    return out
