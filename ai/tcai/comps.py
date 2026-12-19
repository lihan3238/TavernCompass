"""Guides played by the network: what following a comp costs, and how often it comes together.

  python -m tcai.comps CHECKPOINT OUT.jsonl [--guides DIR] [--only NAME...] [--games 64] [--weight 4]
                       [--depth 0] [--seed 1]

For each comp (taverncompass.guides: the seed guides in guides/, or the folder given), lobbies
with its tribes (RulesConfig.lobby_types): seats 0-3 follow it with the bias the overlay puts on
a comp the player follows (sim/src/comp.rs), seats 4-7 play the network's own way. By the policy
alone, or with --depth N the training search with turn rollouts (16x1,8x2,4x4, much slower).
One JSON line per comp:
  {"name", "file", "id", "games", "follow": mean placement of seats 0-3, "free": of seats 4-7,
   "se": standard error of follow - free over games, "core": its core cards' share of the
   followers' final boards, "half": share of followers' final boards with half the core or more,
   "together": the mean placement of those (null without any), "apart": of the other followers,
   "boards": the followers' commonest final cards with their share}
`follow - free` is what the comp costs (or gains) against the network's own play in lobbies that
suit it; `half` says whether the network can put it together at all. The free seats meet the
comp's tribes too, so this compares ways to play the same lobbies, not lobbies. `together` is
flattered (a player still alive late has had more shops to find the cards in): compare it between
comps, not with `follow`. How it went with l11 at 253000 is in sim/src/comp.rs (WEIGHT): the
network does not put the players' comps together, so `follow` mostly measures the network's skill
with a comp, not the comp; real games rate guides (docs/comp-rating.md).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import tcarena  # noqa: E402

from taverncompass import cards  # noqa: E402
from taverncompass.guides import GuideBook  # noqa: E402
from taverncompass.sim import comp_request  # noqa: E402

from . import train as T  # noqa: E402
from .model import Net  # noqa: E402


def load(path: str, L, dev, text):
    net = Net(L, d=256, layers=6, text=text).to(dev).eval()
    net.load_state_dict(torch.load(path, map_location=dev, weights_only=False)["net"])
    return net


def base_id(cid: str) -> str:
    """The normal card of a golden id (the pool card the guide names)."""
    return cards.ids_by_name().get(cards.name_of(cid), cid)


def measure(net, L, dev, comp, games: int, seed: int, weight: float, depth: int) -> dict:
    req = comp_request(comp)
    rules = json.loads(T.LIVE_RULES)
    rules["lobby_types"] = [t for t in comp.tribes if t != "ALL"]
    phases = [(16, 1), (8, 2), (4, 4)] if depth else []
    a = tcarena.Arena(games, seed, json.dumps(rules), phases=phases, c_q=8.0, explore=False, record=0.0,
                      depth=[depth])
    unknown = a.set_comps(json.dumps([dict(req, weight=weight)] * 4 + [None] * 4))
    places, finals = [], []
    while len(places) < games:
        T.act(a, (net, None), L, dev)
        places += [np.frombuffer(bytes(p), np.uint8) for p in a.take_placements()]
        finals += a.take_finals()
    p = np.array(places[:games], float)
    follow, free = p[:, :4].mean(1), p[:, 4:].mean(1)
    core = set(req["core"])
    boards = [[base_id(c) for c in seat] for f in finals[:games] for seat in f[:4]]
    held = [len(core & set(b)) for b in boards]
    mine = p[:, :4].reshape(-1)[:len(held)]
    full = [2 * h >= len(core) for h in held]
    together = [x for x, f in zip(mine, full) if f]
    apart = [x for x, f in zip(mine, full) if not f]
    common = Counter(c for b in boards for c in set(b)).most_common(12)
    return {"name": comp.name, "file": comp.file, "id": comp.id, "games": len(p),
            "follow": round(follow.mean(), 3), "free": round(free.mean(), 3),
            "se": round(float((follow - free).std() / len(p) ** 0.5), 3),
            "core": round(float(np.mean(held)) / max(len(core), 1), 3),
            "half": round(float(np.mean(full)), 3),
            "together": round(float(np.mean(together)), 3) if together else None,
            "apart": round(float(np.mean(apart)), 3) if apart else None,
            "boards": [[cards.name_of(c), round(n / len(boards), 2)] for c, n in common],
            "unknown": unknown, "weight": weight, "depth": depth}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("out")
    ap.add_argument("--guides", default=str(ROOT / "guides"))
    ap.add_argument("--only", nargs="*", default=None, help="comp names")
    ap.add_argument("--games", type=int, default=64)
    ap.add_argument("--weight", type=float, default=4.0)
    ap.add_argument("--depth", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--text", default=str(ROOT / "ai/runs/cardtext.npy"))
    args = ap.parse_args()
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    L = tcarena.layout()
    net = load(args.checkpoint, L, dev, np.load(args.text) if args.text else None)
    book = GuideBook(Path(args.guides))
    book.refresh()
    comps = [c for c in book.everything if args.only is None or c.name in args.only]
    with open(args.out, "a", encoding="utf-8") as out:
        for c in comps:
            r = measure(net, L, dev, c, args.games, args.seed, args.weight, args.depth)
            print(json.dumps(r, ensure_ascii=False), file=out, flush=True)
            print(f"{r['name']}: follow {r['follow']} free {r['free']} (se {r['se']}) core {r['core']} half {r['half']}",
                  flush=True)


if __name__ == "__main__":
    main()
