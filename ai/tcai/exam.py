"""How well a network plays: its first choices, one seat among seven that hold real players' boards.

  python -m tcai.exam NET... --human DIR [--kinds fair giant start] [--games 2048] [--seeds 32 33 34 35]

- fair: opponents as strong, turn by turn, as those real games met (lobbies.met, bent by tcai.calibrate); the
  network by the guides, as the overlay plays;
- giant: held-out players, two of the seven with the strongest real boards from turn 8 on (lobbies.giant_players);
- start: it takes over a held-out player's side of a turn from 5 to 10 and plays at a player's pace, by no guide.

Two networks meet the same lobbies under one seed. 2048 games tell places 0.022 apart by one standard error,
four seeds of them 0.011: what is smaller is luck. Each plays with the bonuses it was trained with
(tcai.ppo --tactics; those of lobbies.TACTICS otherwise). A training run sits all three every few iterations (tcai.ppo).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .lobbies import LIVE_RULES, REAL_MIN, TACTICS, bend_of, book_of, carried_on, met, on_turns, real_boards, with_giants
from .model import net_of
from .play import finish, finite, player

KINDS = ("fair", "giant", "start")
MARKS = [6, 8, 10, 12, 14]


class Exams:
    """The exams, from the real boards in `human` and the guides in `guides`."""

    def __init__(self, human, guides):
        self.train, self.held, everyone = real_boards(human)
        self.book = book_of(guides)
        grown = carried_on(self.held, everyone)
        self.opponents = {"fair": met(everyone, seed=2, bend=bend_of(human)), "giant": with_giants(grown, self.held, everyone, 2 / 7), "start": grown}

    def arena(self, kind, games, seed, threads=0):
        a = tcarena.Arena(games, seed, LIVE_RULES, threads=threads)
        a.set_real_seats(self.opponents[kind], list(range(1, 8)), REAL_MIN)
        a.set_marks(MARKS)
        a.set_book(*(("[]", self.book[1]) if kind == "start" else self.book))
        a.set_tactics(**TACTICS)
        if kind == "start":
            a.set_starts(on_turns(self.held, 5, 10), 1.0)
        return a

    def sit(self, net, fn, L, kinds, seeds, games, threads=0):
        """{kind: {seed: (places [games], take_marks)}}, all at once."""
        rooms = [(k, s) for k in kinds for s in seeds]
        done = finish([(self.arena(k, games, s, threads), 0) for k, s in rooms], net, (fn, None), L, games)
        out = {k: {} for k in kinds}
        for (k, s), (places, marks) in zip(rooms, done):
            out[k][s] = (places[:, 0], marks)
        return out


def summary(places, marks, name=""):
    """Mean placement with its standard error, the shares of first and of the top four, tavern tiers by turn."""
    p = np.concatenate(places)
    tiers = {t: [g[j][0][0] for m in marks for g in m if len(g) > j] for j, t in enumerate(MARKS)}
    return {f"{name}place": round(float(p.mean()), 3), f"{name}se": round(float(p.std() / len(p) ** 0.5), 3),
            f"{name}first": round(float((p == 1).mean()), 3), f"{name}top4": round(float((p <= 4).mean()), 3),
            f"{name}tiers": [round(float(np.mean(x)), 2) if x else None for x in tiers.values()]}


@torch.inference_mode()
def as_players(net, human):
    """On the decisions of held-out real games (tcai.human): how often its first choice is the player's, and how
    well it foretells their placement (cross entropy)."""
    files, newest = sorted(Path(human).glob("*.npz")), {}
    for f in files:  # a game can come from several sources and trace versions: once, from the newest
        with np.load(f) as z:
            for g, v in zip(zip(z["lobby"].tolist(), z["hero"].tolist()), z["v"].tolist()):
                newest[g] = max(v, newest.get(g, v))
    parts, seen = [], set()
    for f in files:
        with np.load(f) as z:
            games = list(zip(z["lobby"].tolist(), z["hero"].tolist()))
            new = np.array([g not in seen and v == newest[g] for g, v in zip(games, z["v"].tolist())], bool)
            if not len(z["action"]):
                continue
            seen.update(g for g, n in zip(games, new) if n)
            keep = (new & z["held"].astype(bool))[z["game"]]
            parts.append([z[k][keep] for k in ("floats", "cards", "masks", "action", "place")])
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
    ap.add_argument("nets", nargs="+")
    ap.add_argument("--human", default=str(Path.home() / ".local/share/taverncompass/human"))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--kinds", nargs="+", default=KINDS, choices=KINDS)
    ap.add_argument("--games", type=int, default=2048)
    ap.add_argument("--seeds", type=int, nargs="+", default=[32, 33, 34, 35])
    ap.add_argument("--gpu-mem", type=float, default=0.4)
    ap.add_argument("--threads", type=int, default=0)
    args = ap.parse_args()
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, exams, text = tcarena.layout(), Exams(args.human, args.guides), np.load(args.text)
    first, live = {}, dict(TACTICS)
    for path in args.nets:
        state, t = torch.load(path, map_location="cpu", weights_only=False), time.time()
        net = net_of(state["net"], L, text).cuda().eval()
        TACTICS.update({**live, **state.get("args", {}).get("tactics", {})})
        for kind in args.kinds:  # the seeds of a kind at once: more at a time only take more memory
            got = exams.sit(net, player(net), L, [kind], args.seeds, args.games, args.threads)[kind]
            out = summary([p for p, _ in got.values()], [m for _, m in got.values()])
            mine = np.concatenate([p for p, _ in got.values()]).astype(float)
            d = mine - first.setdefault(kind, mine)
            better = {"better": round(-float(d.mean()), 3), "better_se": round(float(d.std() / len(d) ** 0.5), 3)} if d.any() else {}
            print(json.dumps({"net": path, "exam": kind, **out, **better, "by_seed": [round(float(p.mean()), 3) for p, _ in got.values()],
                              "seconds": round(time.time() - t)}), flush=True)
            t = time.time()


if __name__ == "__main__":
    main()
