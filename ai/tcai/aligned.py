"""Whether the network sees in real games what it learnt from: card by card and number by number, in how many games it is
there at all.

    python -m tcai.aligned NET [--human DIR] [--games 264]

Real positions are read by sim/src/side.rs, the arena's come from the engine: a number that one of them fills in and the other
leaves at 0 is a fault of a script or of the reading, and no check of the rules finds it (on 2027-01-02: every Tavern spell with the
number its text shows, a minion without its Divine Shield, two Missions kept where their scripts do not look, a Tier of 0, no opponent
with triples or a lost fight).
So is a card that comes up in one only: random spells brought some the game never gives at random.
The opponents the leaderboard shows and what the player and the Tavern have are looked at likewise.
Counted by game, for the positions of one are alike. Printed first: cards, then what one side has in a fifth of its games with
a card and the other in none. The rest differs by how the network plays (it freezes more, likes Magnetic Mechs) and is there to look over.
Runs on the processor, about two minutes: after the samples are made anew and before anything trains on them.
"""
import argparse
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from scipy.stats import fisher_exact

ROOT = Path(__file__).resolve().parents[2]
KINDS = ("fair", "hard", "fair")
MINION = ["here", "attack", "health", "most health", "tier", "golden", "attached", "shields", *(f"keyword {i}" for i in range(13)), *(f"type {i}" for i in range(11))]
ITEM = ["there", "minion", "cost", "locked", "temporary", "combined", "frozen", "kept", "marked", *MINION]
GROWN = [*(f"number {i}" for i in range(1, 5)), *(f"number {i} over the printed one" for i in range(1, 5)), "Attack a turn", "Health a turn",
         "Mission left", "keywords that leave", "Attack a won fight", "Health a won fight", "Attack that leaves", "Health that leaves", "comes in",
         "ends with the turn", "hats", "Mission done"]
# What belongs to no card of ours, by the network's own names: the opponents the leaderboard shows (the living apart: one who is out keeps
# its last numbers), and PLAYER: what the whole Tavern and the player have, by place (engine/src/obs.rs, sim/src/comp.rs, `tally` in sim/src/grown.rs).
OPPONENT = ["there", "alive", "health", "armor", "tier", "minions seen", "place", "fought last", "fought next"]
PLAYER = ("glob", "tavern", "tally")
LOOSE = {"opp": OPPONENT, "theirs": ["health lost in the last fight", "triples"], "seen": ["turns since its board was seen"]}


def zones(net):
    """(name, its floats' start, its cards' start, places, floats a place, what they are, its first row in `grown`)."""
    at = 0
    for name in ("board", "hand", "shop", "choice"):
        (f, end), (c, last) = net.fs[name], net.cs[name]
        yield name, f, c, last - c, (end - f) // (last - c), MINION if name == "board" else ITEM, at
        at += last - c


def loose(net):
    """(name, its floats' start, rows, floats a row) of LOOSE and PLAYER."""
    spans = {k: net.fs[k] for k in (*LOOSE, *PLAYER)}
    rows = lambda k, n: n // len(LOOSE[k]) if k in LOOSE else 1  # noqa: E731
    return [(k, f, rows(k, end - f), (end - f) // rows(k, end - f)) for k, (f, end) in spans.items()]


def seen(floats, cards, where, grown, others):
    """{(zone, card): which of its inputs were ever not 0} of one game; of `others` by zone alone, card 0 (-1: of the opponents who are out)."""
    out, (f, n, w) = {}, next(x[1:] for x in others if x[0] == "opp")
    alive = floats[:, f:f + n * w].reshape(len(floats), n, w)[:, :, OPPONENT.index("alive")] > 0
    for name, f, n, w in others:
        x = floats[:, f:f + n * w].reshape(len(floats), n, w) != 0
        if name in PLAYER:
            out[name, 0] = x.any((0, 1))
        else:
            out[name, 0] = (x & alive[:, :, None]).any((0, 1))
            out[name, -1] = (x & ~alive[:, :, None]).any((0, 1))
    for name, f, c, n, w, _, at in where:
        ids = cards[:, c:c + n].astype(int)
        x = np.concatenate([floats[:, f:f + n * w].reshape(len(floats), n, w),
                            floats[:, grown + at * len(GROWN):grown + (at + n) * len(GROWN)].reshape(len(floats), n, -1)], 2) != 0
        for i in np.unique(ids[ids > 0]):
            out[name, int(i)] = x[ids == i].any(0)
    return out


def real(job):
    path, where, grown, others = job
    with np.load(path) as z:
        return seen(z["floats"], z["cards"], where, grown, others)


def arena(job):
    """Games the network plays against real boards, on the processor: what it saw in each."""
    import torch

    from . import play
    from .exam import Exams
    from .model import UTILITY
    path, text, test, kind, seed, games = job
    torch.set_num_threads(4)
    net, L = load(path, text)
    a = Exams(test, kin=True).arena(kind, games, seed, threads=3)
    present = [(net.cs["board"][0], net.cs["choice"][1]), net.cs["opp"]]
    floats, cards, game = [], [], []
    while (r := a.ask(present))["n"]:
        n = r["n"]
        rows = np.arange(n, dtype=np.int64).view(np.uint8)
        f, c = np.zeros((n, L["OBS_FLOATS"]), np.float16), np.zeros((n, L["OBS_CARDS"]), np.int16)
        a.fill(rows, f.view(np.uint8), c.view(np.uint8))
        with torch.inference_mode(), torch.autocast("cpu", torch.bfloat16):
            logits, v, _ = net(play.finite(torch.from_numpy(f)), torch.from_numpy(c).long())
        v = (torch.softmax(v.float(), -1) @ UTILITY).numpy()
        a.play(rows, logits.float().numpy().view(np.uint8), v.view(np.uint8), np.ones(n, np.uint8))
        floats.append(f)
        cards.append(c)
        game.append(np.frombuffer(r["game"], np.uint32).copy())
    floats, cards, game = map(np.concatenate, (floats, cards, game))
    kept = floats[:, net.fs["glob"][0] + 1] == 0  # the choice of a hero, which no trace has (engine/src/obs.rs)
    floats, cards, game = floats[kept], cards[kept], game[kept]
    where, grown, others = list(zones(net)), net.fs["grown"][0], loose(net)
    return [seen(floats[game == k], cards[game == k], where, grown, others) for k in np.unique(game)]


def load(path, text):
    import tcarena
    import torch

    from .model import net_of
    L, sd = tcarena.layout(), torch.load(path, map_location="cpu", weights_only=True)
    return net_of(sd.get("net", sd), L, np.load(text)).eval(), L


def main():
    from .lobbies import HUMAN, test_set
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("net")
    ap.add_argument("--human", type=Path, default=HUMAN, help="samples (tcai.human), calibrated or not")
    ap.add_argument("--test", type=Path, default=test_set(), help="whom the arena's games are against, as in an exam")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--games", type=int, default=264)
    args = ap.parse_args()
    net, _ = load(args.net, args.text)
    where, grown, others = list(zones(net)), net.fs["grown"][0], loose(net)
    with ProcessPoolExecutor(len(KINDS), mp_context=get_context("spawn")) as pool:
        theirs = pool.map(arena, [(args.net, args.text, args.test, k, 41 + i, args.games // len(KINDS)) for i, k in enumerate(KINDS)])
        ours = list(map(real, [(p, where, grown, others) for p in sorted(args.human.glob("*.npz"))]))
        theirs = sum(theirs, [])
    names = {w[0]: [*w[5], *GROWN] for w in where} | LOOSE | {k: [f"number {i}" for i in range(net.fs[k][1] - net.fs[k][0])] for k in PLAYER}
    table = json.loads((ROOT / "engine/data/cards.json").read_text())["cards"]
    called = lambda c: table[c - 1]["name_zh"] if c > 0 else "of the living" if c == 0 else "of those out"  # noqa: E731
    rows = []
    for key in {k for x in ours for k in x} & {k for x in theirs for k in x}:
        u, v = ([x[key] for x in side if key in x] for side in (ours, theirs))
        for j, (p, q) in enumerate(zip(np.sum(u, 0), np.sum(v, 0))):
            a, b = p / len(u), q / len(v)
            if max(a, b) >= 0.1 and max(a, b) > 3 * min(a, b) and (e := fisher_exact([[p, len(u) - p], [q, len(v) - q]])[1]) < 1e-4:
                rows.append((min(p, q) > 0 or max(a, b) < 0.2, e, f"{key[0]} {called(key[1])}: {names[key[0]][j]}, real {p} of {len(u)} games, arena {q} of {len(v)}"))
    often = lambda side: Counter(k for x in side for k in x if k[1] > 0)  # noqa: E731
    u, v = often(ours), often(theirs)
    only = sorted(((u[k] / len(ours), v[k] / len(theirs), k) for k in {*u, *v} if (u[k] == 0 or v[k] == 0) and table[k[1] - 1]["kind"] != "hero"  # samples begin after that choice
                   and fisher_exact([[u[k], len(ours) - u[k]], [v[k], len(theirs) - v[k]]])[1] < 1e-4), key=lambda x: -max(x[:2]))
    print(f"{len(only)} cards only one side has in a zone")
    print("\n".join(f"  {k[0]} {table[k[1] - 1]['id']} {table[k[1] - 1]['name_zh']}: real {a:.0%} of the games, arena {b:.0%}" for a, b, k in only))
    rows.sort()
    never = [x for x in rows if not x[0]]
    print(f"{len(ours)} real games, {len(theirs)} of the arena: {len(never)} numbers only one side has")
    print("\n".join("  " + x[2] for x in never))
    print(f"{len(rows) - len(never)} that one side has far more often, the surest first")
    print("\n".join("  " + x[2] for x in rows[len(never):len(never) + 25]))


if __name__ == "__main__":
    main()
