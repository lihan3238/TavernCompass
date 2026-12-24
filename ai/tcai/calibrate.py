"""How strong the real seats must be drawn so that the opponents still in the game are as strong, turn by
turn, as those real games met.

    python -m tcai.calibrate NET [--human DIR] [--guides DIR]

lobbies.met gives each seat a rank among the boards met on a turn. Those boards are already of players
who lived to that turn, and in the arena the weak seats go out first as well: drawn evenly, the
opponents left on turn 13 had 2.5 times the stats real games meet there, and 14 times with giants
and doubled boards on top; first place was out of reach, and the runs learned to come second
(2026-12-24). So a rank u counts as u ** bend[turn], bend found by playing, from the last one found:
the mean of the later rounds goes to DIR/bend.json, which training and the exam `fair` read.
Again after new boards, or with a network that plays very differently.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import tcarena
import torch

from .lobbies import LIVE_RULES, REAL_MIN, TACTICS, bend_of, book_of, met, met_boards, power, real_boards
from .model import net_of
from .play import finish, player

MARKS = list(range(3, 19))


def alive(marks):
    """For each turn, the stats of the opponents (seats 1-7) that fought it while seat 0 was in the game."""
    out = {t - 1: [] for t in MARKS[1:]}
    for g in marks:
        for j in range(1, len(g)):
            live = [k for k in range(8) if g[j][k] != g[j - 1][k]]  # a seat that is out keeps its last board
            if 0 not in live:
                break
            out[MARKS[j] - 1] += [g[j][k][2] for k in live if k]
    return out


def play(net, fn, L, opponents, games, seed, book):
    a = tcarena.Arena(games, seed, LIVE_RULES)
    a.set_real_seats(opponents, list(range(1, 8)), REAL_MIN)
    a.set_marks(MARKS)
    a.set_book(*book)
    a.set_tactics(**TACTICS)
    (places, marks), = finish([(a, 0)], net, (fn, None), L, games)
    return places[:, 0], alive(marks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("net")
    ap.add_argument("--human", default=str(Path.home() / ".local/share/taverncompass/human"))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--games", type=int, default=384)
    ap.add_argument("--rounds", type=int, default=6)
    ap.add_argument("--fresh", action="store_true", help="from even draws, not from DIR/bend.json")
    ap.add_argument("--gpu-mem", type=float, default=0.2)
    args = ap.parse_args()
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L = tcarena.layout()
    net = net_of(torch.load(args.net, map_location="cpu", weights_only=False)["net"], L, np.load(args.text)).cuda().eval()
    fn = player(net)
    lines = real_boards(args.human)[2]
    book = book_of(args.guides)
    seen_there = {t: np.array([power(r) for r in rs]) for t, rs in met_boards(lines).items()}
    file = Path(args.human) / "bend.json"
    bend = {t: 1.0 for t in seen_there} if args.fresh or not file.exists() else bend_of(args.human)
    found = []
    for k in range(args.rounds + 1):
        places, seen = play(net, fn, L, met(lines, seed=k, bend=bend), args.games, 70 + k, book)
        ranks = {t: (np.searchsorted(seen_there[t], x, "left") + np.searchsorted(seen_there[t], x, "right")) / 2 / len(seen_there[t])
                 for t, x in seen.items() if len(x) >= 60}
        print(json.dumps({"round": k, "place": round(float(places.mean()), 2), "first": round(float((places == 1).mean()), 3),
                          "rank of the opponents left": {t: round(float(r.mean()), 2) for t, r in ranks.items()}}), flush=True)
        if k == args.rounds:
            break
        for t, r in ranks.items():  # the power that brings their mean rank to a half
            grid = np.linspace(0.3, 4, 371)
            by = grid[np.argmin([abs((np.maximum(r, 1e-3) ** g).mean() - 0.5) for g in grid])]
            bend[t] = float(np.clip(bend[t] * by ** (0.8 / (1 + k / 3)), 0.3, 30))
        last = max(ranks)
        bend.update({t: bend[last] for t in bend if t > last})
        found.append(dict(bend))
        if k == args.rounds - 1:  # the last round plays the mean, as a check
            bend = {t: float(np.exp(np.mean([np.log(b[t]) for b in found[len(found) // 2:]]))) for t in bend}
    file.write_text(json.dumps({t: round(b, 3) for t, b in bend.items()}))
    print(json.dumps({t: [int(x) for x in np.percentile(seen[t], [25, 50, 75, 90])] + ["real"] + [int(x) for x in np.percentile(seen_there[t], [25, 50, 75, 90])]
                      for t in ranks}))


if __name__ == "__main__":
    main()
