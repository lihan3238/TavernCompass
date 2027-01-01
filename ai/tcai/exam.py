"""How well a network plays: its first choices, one seat among seven that hold real players' boards.

  python -m tcai.exam NET... [--human DIR] [--kinds fair hard start taken] [--games 2048] [--seeds 32 33 34 35]

All opponents and positions are of a test set (tcai.testset; DIR, or the newest there is), which no training of ours meets.
- fair: opponents as strong, turn by turn, as those real games met (lobbies.met, bent by tcai.calibrate);
- hard: as fair, the opponents stronger than the ones met (HARD): first place is one game in five, where fair is
  nearly won;
- start: it takes over a held-out player's side of a turn from 5 to 10;
- taken: it goes on from a held-out game's whole position at the beginning of a turn, hand, Tavern and Gold too, against opponents as in fair.

`leaning`: of the lobbies that have a tribe, in how many it is the network's main one in the end, the three highest. Near 1 it
has stopped looking at anything else (win5 at 576: mechs in 26 of 26, 2026-12-26).

Two networks play the same games under one seed, lobby by lobby, and `better` compares them so: that takes a third off
the games needed in fair, and four in five in start. Each plays with the bonuses it was trained with
(tcai.ppo --tactics; those of lobbies.TACTICS otherwise). A training run sits all of them every few iterations (tcai.ppo).

What an exam finds is places, game by game, and those may come from anywhere: --out FILE.npz keeps them, and such a file stands for its
networks where a network is asked for. So a network of another shape, other inputs or another way to learn, even one that no code here can
run, sits the exam with its own code and is compared all the same, as long as the lobbies are the same ones (Sat).

A trial is judged beside the same training done several times over, for one done twice differs too:
  python -m tcai.exam CONTROL... TRIAL... --controls 3 --kinds fair hard
says at the end how much better each trial is than the mean of the controls, and all of them together, which are to be one change
under different seeds; the error counts both the games and the luck of a training (RUN_SD at least).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from taverncompass import cards

from .lobbies import LIVE_RULES, REAL_MIN, TACTICS, bend_of, carried_on, met, on_turns, real_boards, test_set
from .model import net_of
from .play import finish, finite, player

KINDS = ("fair", "hard", "start", "taken")
MAIN = 3  # so many of a tribe, and more than of any other, make it the main one
HARD = 0.35  # lobbies.met's `hard`: 0.6 is first place in two games of five, 0.2 in one of twelve (2026-12-26)
MARKS = [6, 8, 10, 12, 14]
RUN_SD = 0.042  # how much trainings from nothing that differ in nothing that matters lie apart after 160 rounds, fair and hard together: four of 2026-12-29 (0.03), three of 2026-12-31 (0.056)


def of_kin(human, kin=False):
    """Whether the opponents hold boards of the lobby's own tribes only: where a test set says so, or asked for."""
    about = Path(human) / "about.json"
    return kin or about.exists() and json.loads(about.read_text())["kin"]


class Exams:
    """The exams, from the real boards held out in `human`."""

    def __init__(self, human, strange=0.0, kin=False):
        self.strange, self.kin, self.held = strange, of_kin(human, kin), real_boards(human)[1]
        bend = bend_of(human, "held")
        self.opponents = {"fair": met(self.held, seed=2, bend=bend), "hard": met(self.held, seed=3, bend=bend, hard=HARD),
                          "start": carried_on(self.held, self.held)}
        self.opponents["taken"] = self.opponents["fair"]
        positions = map(json.loads, (Path(human) / "positions.jsonl").read_text().splitlines())
        self.taken = [r["state"] for r in positions if r["held"]]

    def arena(self, kind, games, seed, threads=0):
        a = tcarena.Arena(games, seed, LIVE_RULES, once=True, threads=threads)
        a.set_real_seats(self.opponents[kind], list(range(1, 8)), REAL_MIN, *([True] if self.kin else []))
        a.set_marks(MARKS)
        a.set_strange(self.strange)
        a.set_tactics(**TACTICS)
        if kind == "start":
            a.set_starts(on_turns(self.held, 5, 10), 1.0)
        if kind == "taken":
            a.set_positions(self.taken)
        return a

    def sit(self, net, fn, L, kinds, seeds, games, threads=0):
        """{kind: {seed: (places [games], the boards of MARKS, (tribes,) of each)}}, all at once. The k-th game of a seed is the same for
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
    for g, (tribes, *_) in zip(marks, about):
        if g:
            there.update(tribes)
            main[main_tribe(g[-1][0][1])] += 1
    return dict(sorted(((t, round(main[t] / n, 2)) for t, n in there.items()), key=lambda x: -x[1])[:3])


def summary(places, marks, about, name=""):
    """Mean placement with its standard error, the shares of first and of the top four, tavern tiers by turn, what it leans to."""
    p, flat = np.concatenate(places), ([g for m in marks for g in m], [x for a in about for x in a])
    tiers = {t: [g[j][0][0] for m in marks for g in m if len(g) > j] for j, t in enumerate(MARKS)}
    return {f"{name}place": round(float(p.mean()), 3), f"{name}se": round(float(p.std() / len(p) ** 0.5), 3),
            f"{name}first": round(float((p == 1).mean()), 3), f"{name}top4": round(float((p <= 4).mean()), 3),
            f"{name}tiers": [round(float(np.mean(x)), 2) if x else None for x in tiers.values()], f"{name}leaning": leaning(*flat)}


class Sat:
    """The places of networks that sat the exams, by game: {network: {exam: [games]}}, and which games those were."""

    def __init__(self, human, args):
        boards = hashlib.sha256((Path(human) / "boards.jsonl").read_bytes()).hexdigest()[:16]
        self.which = json.dumps({"rules": tcarena.layout()["RULES"], "boards": boards, "games": args.games, "seeds": args.seeds, "strange": args.strange, **({"kin": True} if of_kin(human, args.kin) else {})})
        self.places, self.tribes = {}, {}

    def add(self, name, kind, places, tribes):
        """`tribes`: of each game. They are drawn first of all: where they differ, so do the games."""
        if self.tribes.setdefault(kind, tribes) != tribes:
            raise SystemExit(f"{name}: its games of {kind} are not those of the others")
        self.places.setdefault(name, {})[kind] = places

    def read(self, path, kinds):
        with np.load(path) as z:
            if str(z["which"]) != self.which:
                raise SystemExit(f"{path} is of other games: {z['which']}, not {self.which}")
            for key in z.files:
                name, _, kind = key.rpartition("|")
                if name and kind in kinds:
                    self.add(name, kind, z[key].astype(float), str(z["tribes " + kind]))
                    yield name, kind

    def write(self, path):
        np.savez_compressed(path, which=self.which, **{f"tribes {k}": x for k, x in self.tribes.items()},
                            **{f"{n}|{k}": x.astype(np.uint8) for n, of in self.places.items() for k, x in of.items()})


def beside_controls(places, controls):
    """`places`: {network: {exam: [games]}}, the first `controls` of them the same training again. What the others are better by, over all their exams."""
    names = list(places)
    each = {n: np.stack([places[n][k] for k in places[n]]) for n in names}  # [exams, games]
    mean = np.mean([each[n] for n in names[:controls]], 0)
    of = {n: round(float((mean - each[n]).mean()), 3) for n in names}
    apart = float(np.std([of[n] for n in names[:controls]], ddof=1)) if controls > 1 else 0.0
    rest = names[controls:]
    d = mean - np.mean([each[n] for n in rest], 0)
    games = float((d.var(1) / d.shape[1]).sum() ** 0.5 / len(d))
    luck = max(apart, RUN_SD) * (1 / controls + 1 / len(rest)) ** 0.5
    return {"better": of, "controls_apart": round(apart, 3), "together": round(float(d.mean()), 3), "together_se": round((games ** 2 + luck ** 2) ** 0.5, 3)}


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
                logits, v, _ = net(finite(f), c.long())
            hits += (logits.float().masked_fill(~m.bool(), -1e9).argmax(-1) == a).sum().item()
            loss += F.cross_entropy(v.float(), place.long() - 1, reduction="sum").item()
            n += len(a)
    return {"human_top1": round(hits / n, 4), "human_vl": round(loss / n, 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("nets", nargs="+", help="checkpoints, networks of a pool, or what --out kept of others")
    ap.add_argument("--out", help="keep the places, game by game, of all of them (.npz)")
    ap.add_argument("--human", default=str(test_set()))
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--kinds", nargs="+", default=KINDS, choices=KINDS)
    ap.add_argument("--games", type=int, default=2048)
    ap.add_argument("--seeds", type=int, nargs="+", default=[32, 33, 34, 35])
    ap.add_argument("--tactics", type=json.loads, default={}, help="other weights for lobbies.TACTICS, for every network: '{\"target\": 0}' for what they know by themselves")
    ap.add_argument("--strange", type=float, default=0.0, help="share of the cards that show no number, in each game others, the same for every "
                    "network (Arena.set_strange): how each would fare in a new patch")
    ap.add_argument("--kin", action="store_true", help="the opponents hold boards of the lobby's own tribes only, as strong as ever (Arena.set_real_seats)")
    ap.add_argument("--controls", type=int, default=0, help="the first so many networks are one training under different seeds, the others are judged by them")
    ap.add_argument("--gpu-mem", type=float, default=0.4)
    ap.add_argument("--threads", type=int, default=0)
    args = ap.parse_args()
    if any(not n.endswith(".npz") for n in args.nets):  # what others kept is compared anywhere, without a graphics card
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
        L, exams, text = tcarena.layout(), Exams(args.human, args.strange, args.kin), np.load(args.text)
    sat, first, live = Sat(args.human, args), {}, dict(TACTICS)

    def tell(name, kind, **more):
        mine = sat.places[name][kind]
        d = mine - first.setdefault(kind, mine)
        better = {"better": round(-float(d.mean()), 3), "better_se": round(float(d.std() / len(d) ** 0.5), 3)} if d.any() else {}
        print(json.dumps({"net": name, "exam": kind, **more, **better, "by_seed": [round(float(x.mean()), 3) for x in np.split(mine, len(args.seeds))]}), flush=True)

    for path in args.nets:
        if path.endswith(".npz"):
            for name, kind in list(sat.read(path, args.kinds)):
                p = sat.places[name][kind]
                tell(name, kind, place=round(float(p.mean()), 3), first=round(float((p == 1).mean()), 3), top4=round(float((p <= 4).mean()), 3))
            continue
        state, t = torch.load(path, map_location="cpu", weights_only=False), time.time()
        net = net_of(state.get("net", state), L, text).cuda().eval()
        TACTICS.clear()
        TACTICS.update({**live, **state.get("args", {}).get("tactics", {}), **args.tactics})  # each plays with what it learnt to play with
        for kind in args.kinds:  # the seeds of a kind at once: more at a time only take more memory
            got = exams.sit(net, player(net), L, [kind], args.seeds, args.games, args.threads)[kind]
            out = summary(*zip(*got.values()))
            sat.add(path, kind, np.concatenate([p for p, *_ in got.values()]).astype(float), json.dumps([x for _, _, about in got.values() for x in about]))
            tell(path, kind, **out, seconds=round(time.time() - t))
            t = time.time()
    if args.out:
        sat.write(args.out)
    if 0 < args.controls < len(sat.places):
        print(json.dumps(beside_controls(sat.places, args.controls)), flush=True)


if __name__ == "__main__":
    main()
