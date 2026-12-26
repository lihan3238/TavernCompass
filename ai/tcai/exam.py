"""How well a network plays: its first choices, one seat among seven that hold real players' boards.

  python -m tcai.exam NET... --human DIR [--kinds fair unseen hard start guided midway suited] [--games 2048] [--seeds 32 33 34 35]

- fair: opponents as strong, turn by turn, as those real games met (lobbies.met, bent by tcai.calibrate); the
  network by no guide, as the overlay plays when the player picks none;
- unseen: as fair, the opponents made only of boards of lobbies no training met: a network that learnt its opponents
  by heart does better in fair alone. They are weaker, for they are few: compare networks, not the two exams;
- hard: as fair, the opponents stronger than the ones met (HARD): first place is one game in five, where fair is
  nearly won;
- start: it takes over a held-out player's side of a turn from 5 to 10;
- guided: as fair, by a guide drawn from those the lobby can play, as when the player picks one: `own`, how often the guide's
  tribe is its main one in the end, and `core`, how much of the guide's core it has then, say whether it is followed;
- midway: the guide is picked on turn 4 to 9, with a board that has nothing to do with it;
- suited: as start, going on by the guide that the board taken over is the most of, as a player who looks before picking; beside start,
  what following it costs.

`leaning`: of the lobbies that have a tribe, in how many it is the network's main one in the end, the three highest. Near 1 it
has stopped looking at anything else (win5 at 576: mechs in 26 of 26, 2026-12-26).

Two networks play the same games under one seed, lobby by lobby, and `better` compares them so: that takes a third off
the games needed in fair, and four in five in start. Each plays with the bonuses it was trained with
(tcai.ppo --tactics; those of lobbies.TACTICS otherwise). A training run sits all of them every few iterations (tcai.ppo).
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from taverncompass import cards

from .lobbies import HUMAN, LIVE_RULES, REAL_MIN, TACTICS, bend_of, book_of, carried_on, met, on_turns, real_boards
from .model import net_of
from .play import finish, finite, player

KINDS = ("fair", "unseen", "hard", "start", "guided", "midway", "suited")
LED = ("guided", "midway", "suited")
MAIN = 3  # so many of a tribe, and more than of any other, make it the main one
HARD = 0.35  # lobbies.met's `hard`: 0.6 is first place in two games of five, 0.2 in one of twelve (2026-12-26)
MARKS = [6, 8, 10, 12, 14]


class Exams:
    """The exams, from the real boards in `human` and the guides in `guides`."""

    def __init__(self, human, guides, strange=0.0):
        self.strange = strange
        self.train, self.held, everyone = real_boards(human)
        self.book = book_of(guides)
        bend = bend_of(human)
        self.opponents = {"fair": met(everyone, seed=2, bend=bend), "unseen": met(self.held, seed=7, bend=bend, least=4),
                          "hard": met(everyone, seed=3, bend=bend, hard=HARD), "start": carried_on(self.held, everyone)}
        self.opponents["suited"] = self.opponents["start"]
        self.opponents["guided"] = self.opponents["midway"] = self.opponents["fair"]

    def arena(self, kind, games, seed, threads=0):
        a = tcarena.Arena(games, seed, LIVE_RULES, once=True, threads=threads)
        a.set_real_seats(self.opponents[kind], list(range(1, 8)), REAL_MIN)
        a.set_marks(MARKS)
        a.set_strange(self.strange)
        a.set_book(*self.book, float(kind in LED), float(kind == "midway"), float(kind == "suited"))
        a.set_tactics(**TACTICS)
        if kind in ("start", "suited"):
            a.set_starts(on_turns(self.held, 5, 10), 1.0)
        return a

    def sit(self, net, fn, L, kinds, seeds, games, threads=0):
        """{kind: {seed: (places [games], the boards of MARKS, (tribes, guide) of each)}}, all at once. The k-th game of a seed is the same for
        every network: the same lobby and opponents."""
        rooms = [(k, s) for k in kinds for s in seeds]
        done = finish([(self.arena(k, games, s, threads), 0) for k, s in rooms], net, (fn, None), L)
        out = {k: {} for k in kinds}
        for (k, s), (places, marks, about) in zip(rooms, done):
            out[k][s] = (places[:, 0], marks, about)
        return out


def main_tribe(board):
    """The tribe a board has most of, MAIN at least (Amalgams, of every tribe, left out), or None."""
    n = Counter(t for c in board for t in set(cards.races_of(c)) - {"ALL"})
    most = n.most_common(1)
    return most[0][0] if most and most[0][1] >= MAIN else None


def leaning(marks, about):
    """{tribe: of the lobbies that have it, in how many it is seat 0's main one in the end}, the three highest."""
    there, main = Counter(), Counter()
    for g, (tribes, _) in zip(marks, about):
        if g:
            there.update(tribes)
            main[main_tribe(g[-1][0][1])] += 1
    return dict(sorted(((t, round(main[t] / n, 2)) for t, n in there.items()), key=lambda x: -x[1])[:3])


def followed(marks, about, book):
    """How far the guide of seat 0 was followed: its tribe the main one in the end, and the share of its core had then."""
    own, core = [], []
    for g, (_, k) in zip(marks, about):
        if g and k is not None:
            c, board = book[k], g[-1][0][1]
            own.append(main_tribe(board) in c["tribes"] if c["tribes"] else np.nan)
            core.append(np.mean([x in board for x in c["core"]]))
    return {"own": round(float(np.nanmean(own)), 2), "core": round(float(np.mean(core)), 2)} if core else {}


def summary(places, marks, about, name="", book=None):
    """Mean placement with its standard error, the shares of first and of the top four, tavern tiers by turn, what it leans to and,
    given the `book`, how far it followed its guides."""
    p, flat = np.concatenate(places), ([g for m in marks for g in m], [x for a in about for x in a])
    tiers = {t: [g[j][0][0] for m in marks for g in m if len(g) > j] for j, t in enumerate(MARKS)}
    return {f"{name}place": round(float(p.mean()), 3), f"{name}se": round(float(p.std() / len(p) ** 0.5), 3),
            f"{name}first": round(float((p == 1).mean()), 3), f"{name}top4": round(float((p <= 4).mean()), 3),
            f"{name}tiers": [round(float(np.mean(x)), 2) if x else None for x in tiers.values()], f"{name}leaning": leaning(*flat),
            **{name + k: v for k, v in (followed(*flat, book) if book else {}).items()}}


@torch.inference_mode()
def as_players(net, human):
    """On the decisions of held-out real games (tcai.human): how often its first choice is the player's, and how
    well it foretells their placement (cross entropy)."""
    parts = []
    for f in sorted(Path(human).glob("*.npz")):
        with np.load(f) as z:
            if z["held"] and len(z["action"]):
                parts.append([z[k] for k in ("floats", "cards", "masks", "action")] + [np.full(len(z["action"]), z["place"])])
    if not parts:
        return {}
    hits = loss = n = 0
    for x in parts:
        for i in range(0, len(x[3]), 1024):
            f, c, m, a, place = (torch.from_numpy(y[i:i + 1024]).cuda() for y in x)
            with torch.autocast("cuda", torch.bfloat16):
                logits, v, *_ = net(finite(f), c.long())
            hits += (logits.float().masked_fill(~m.bool(), -1e9).argmax(-1) == a).sum().item()
            loss += F.cross_entropy(v.float(), place.long() - 1, reduction="sum").item()
            n += len(a)
    return {"human_top1": round(hits / n, 4), "human_vl": round(loss / n, 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("nets", nargs="+")
    ap.add_argument("--human", default=str(HUMAN))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--kinds", nargs="+", default=KINDS, choices=KINDS)
    ap.add_argument("--games", type=int, default=2048)
    ap.add_argument("--seeds", type=int, nargs="+", default=[32, 33, 34, 35])
    ap.add_argument("--tactics", type=json.loads, default={}, help="other weights for lobbies.TACTICS, for every network: '{\"target\": 0}' for what they know by themselves")
    ap.add_argument("--strange", type=float, default=0.0, help="share of the cards that show no number, in each game others, the same for every "
                    "network (Arena.set_strange): how each would fare in a new patch")
    ap.add_argument("--gpu-mem", type=float, default=0.4)
    ap.add_argument("--threads", type=int, default=0)
    args = ap.parse_args()
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, exams, text = tcarena.layout(), Exams(args.human, args.guides, args.strange), np.load(args.text)
    first, live = {}, dict(TACTICS)
    for path in args.nets:
        state, t = torch.load(path, map_location="cpu", weights_only=False), time.time()
        net = net_of(state["net"], L, text).cuda().eval()
        TACTICS.update({**live, **state.get("args", {}).get("tactics", {}), **args.tactics})
        for kind in args.kinds:  # the seeds of a kind at once: more at a time only take more memory
            got = exams.sit(net, player(net), L, [kind], args.seeds, args.games, args.threads)[kind]
            out = summary(*zip(*got.values()), book=json.loads(exams.book[0]) if kind in LED else None)
            mine = np.concatenate([p for p, *_ in got.values()]).astype(float)
            d = mine - first.setdefault(kind, mine)
            better = {"better": round(-float(d.mean()), 3), "better_se": round(float(d.std() / len(d) ** 0.5), 3)} if d.any() else {}
            print(json.dumps({"net": path, "exam": kind, **out, **better, "by_seed": [round(float(p.mean()), 3) for p, *_ in got.values()],
                              "seconds": round(time.time() - t)}), flush=True)
            t = time.time()


if __name__ == "__main__":
    main()
