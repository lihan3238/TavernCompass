"""What an action is really worth, and which of the network's values tell: the two likeliest actions of close decisions, each played to
the end many times.

  python -m tcai.truth NET OUT.npz [--kinds fair hard] [--positions 600] [--pairs 150]      plays, saves and reports
  python -m tcai.truth - OUT.npz ...                                                        reports again, of several together

Decisions of its exam games, from turn 3 on, at which the policy gives its first choice less than --sure and its second at least
--least. From each the game goes on --pairs times by either action, both under the same random numbers, every later action drawn from
the policy. The mean difference in what the placement is worth is the truth. Held against it: the values on the way (the next
decision's, the last of the turn, the first of the next turn), and the action's advantage as training would reckon it (JUDGES).

A judge is as good as `signal`: the part of its verdict on one pair of games that is true, over its spread, luck and error and all; the
games it needs go down with the square. The outcome itself is the truth but nearly all luck: `by outcome` is unbiased and wide. `by next
turn` takes the next turn's value for the truth: narrow, and too kind to values, which may err alike a turn later. `slope`: what a
difference of 1 in the judge stands for; far under 1 it is mostly error. `gain`: places won at such a decision by going by the judge's
mean instead of the policy's first choice. Products are of two halves of the pairs, so no luck is shared; errors are over positions."""
from __future__ import annotations

import argparse
import json
import time

import numpy as np
import torch

import tcarena
from .exam import KINDS, Exams
from .lobbies import HUMAN, TACTICS
from .model import UTILITY, net_of
from .play import Group, Turns, player

END, FIRST = 0, 3  # the action that ends the turn; the turn from which values tell anything
SEEN = {"next decision": 1, "turn's end": 2, "next turn": 3}  # of what Trial.seen holds
JUDGES = {  # the lambda inside a turn, the one from turn to turn, the share of what follows the turn's last decision (tcai.ppo --lam, --beyond)
    "0.99": (0.99, 0.99, 1), "0.9": (0.9, 0.9, 1), "1, then 0.9": (1, 0.9, 1), "1, then 0": (1, 0, 1),
    **{f"{x}, 0.1 beyond": (x, 0.9, 0.1) for x in (0.8, 0.9, 0.95, 0.98, 1)}, "1, 0.3 beyond": (1, 0.9, 0.3), "1, 0 beyond": (1, 0.9, 0)}
AT_ONCE, ARENAS = 2400, 3


def positions(exams, kind, games, fn, net, L, args, rng):
    """An arena that holds the positions, and (turn, action, its probability, the second, its probability) of each."""
    a, kept, found = exams.arena(kind, games, args.seed, args.threads), exams.arena(kind, 0, args.seed, args.threads), []
    g = Group([(a, 0)], L, [(net.cs["board"][0], net.cs["choice"][1]), net.cs["opp"]]).ask()
    while a.running:
        g.answer((fn, None))
        g.event.synchronize()
        leads = a.leads(g.rows[0].view(np.uint8), g.logits.numpy().view(np.uint8))
        close = [x for x in leads if x[1] >= FIRST and x[3] < args.sure and x[5] >= args.least]
        picked = [x for x, u in zip(close, rng.random(len(close))) if u < args.share]
        kept.branch(a, [(x[0], None, 0) for x in picked])
        found += [x[1:] for x in picked]
        g.go_on(None)
    return kept, np.array(found)


def outcomes(exams, kind, kept, at, pairs, fn, net, L, args):
    """(places [positions, 2, pairs, 1], the values seen [.., 4], the first action's advantages [.., JUDGES])."""
    jobs = [(i, int(at[i, 1 + 2 * k]), args.seed << 40 | i << 16 | j) for i in np.argsort(at[:, 0], kind="stable") for j in range(pairs) for k in (0, 1)]
    got, t = ([], [], []), time.time()
    for first in range(0, len(jobs), AT_ONCE * ARENAS):  # positions of about the same turn together: their games end together
        arenas = []
        for n in range(first, min(len(jobs), first + AT_ONCE * ARENAS), AT_ONCE):
            arenas.append(exams.arena(kind, 0, args.seed, args.threads))
            arenas[-1].set_utility(UTILITY.tolist())
            arenas[-1].branch(kept, jobs[n:n + AT_ONCE], list(JUDGES.values()))
        turns = Turns([[(a, 0)] for a in arenas], net, L)
        while turns.queue:
            turns.step((fn, None), done=lambda g: not g.arenas[0][0].running)
        for a in arenas:
            for to, x in zip(got, zip(*a.take_trials())):
                to.extend(x)
        print(json.dumps({"kind": kind, "played": len(got[0]), "of": len(jobs), "seconds": round(time.time() - t)}), flush=True)
    back = np.empty(len(jobs), int)
    back[[i * 2 * pairs + j % (2 * pairs) for j, (i, _, _) in enumerate(jobs)]] = np.arange(len(jobs))
    return [np.array(x, t)[back].reshape(len(at), pairs, 2, -1).swapaxes(1, 2) for x, t in zip(got, (np.uint8, np.float32, np.float32))]


def differences(z):
    """Of each pair, the first action less the second: {"outcome": in utility, "places": places won, each of SEEN and JUDGES}."""
    u = z["utility"][z["place"].astype(int) - 1]
    out = {"outcome": u, "places": -z["place"].astype(float), **{k: np.where(np.isnan(z["seen"][..., i]), u, z["seen"][..., i]) for k, i in SEEN.items()},
           **{k: z["ways"][..., i] for i, k in enumerate(JUDGES)}}
    return {k: v[:, 0] - v[:, 1] for k, v in out.items()}


def tell(d, draws):
    """{judge: [its true size, the luck of one pair, slope, signal by outcome, by next turn, gain]}, each for the positions
    themselves and for each of `draws` (weights)."""
    half = {k: (v[:, ::2].mean(1), v[:, 1::2].mean(1)) for k, v in d.items()}
    mean = lambda x: draws @ x / draws.sum(1)  # noqa: E731
    cross = lambda a, b: mean((half[a][0] * half[b][1] + half[a][1] * half[b][0]) / 2)  # noqa: E731
    out = {}
    for k in (*SEEN, *JUDGES, "outcome"):
        own, luck, true, near = cross(k, k), mean(d[k].var(1, ddof=1)), cross(k, "outcome"), cross(k, "next turn")
        gain = mean(sum(-half["places"][1 - i] * (half[k][i] < 0) for i in (0, 1)) / 2)
        spread = np.sqrt(np.maximum(own, 0) + luck)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[k] = np.stack([np.sqrt(np.maximum(own, 0)), np.sqrt(luck), true / own, 1000 * true / spread, 1000 * near / spread, gain])
    return out


def report(paths, seed=0):
    parts = [np.load(p) if isinstance(p, str) else p for p in paths]
    z = {k: np.concatenate([x[k] for x in parts]) for k in ("place", "seen", "ways", "at")}
    whole = (z["place"] > 0).all((1, 2))
    z = {**{k: x[whole] for k, x in z.items()}, "utility": parts[0]["utility"]}
    d, turn, ends = differences(z), z["at"][:, 0], (z["at"][:, [1, 3]] == END).any(1)
    print(f"{len(turn)} positions ({(~whole).sum()} left out: a game got stuck), {z['place'].shape[2]} pairs each; the first choice is really better by "
          f"{d['places'].mean():+.3f} ± {d['places'].mean(1).std() / len(turn) ** .5:.3f} places")
    for name, m in (("two actions inside the turn", ~ends), ("  turns 3-6", ~ends & (turn < 7)), ("  turns 7+", ~ends & (turn >= 7)), ("going on or ending the turn", ends)):
        if m.sum() < 30:
            continue
        rng = np.random.default_rng(seed)
        draws = np.concatenate([np.ones((1, m.sum())), rng.multinomial(m.sum(), np.full(m.sum(), 1 / m.sum()), 400)])
        print(f"{name}: {m.sum()} positions\n{'':18}{'true size':>16}{'luck':>8}{'slope':>14}{'signal by outcome':>20}{'by next turn':>15}{'gain, places':>18}")
        for k, x in tell({k: v[m] for k, v in d.items()}, draws).items():
            print(f"  {k:16}" + "".join(f"{x[i, 0]:{w}.{p}f}" + (f" ±{np.nanstd(x[i, 1:]):.{p}f}" if i != 1 else "")
                                        for i, w, p in ((0, 8, 4), (1, 8, 3), (2, 8, 2), (3, 14, 2), (4, 9, 2), (5, 10, 4))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("net")
    ap.add_argument("out", nargs="+")
    ap.add_argument("--values", metavar="NET", help="judge this network's values, NET still choosing every action: the games are the same ones whatever is judged")
    ap.add_argument("--human", default=str(HUMAN))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--kinds", nargs="+", default=("fair", "hard"), choices=KINDS)
    ap.add_argument("--positions", type=int, default=600, help="of each kind, about")
    ap.add_argument("--pairs", type=int, default=150)
    ap.add_argument("--games", type=int, default=1024, help="the games they are found in")
    ap.add_argument("--share", type=float, default=0.05, help="of the close decisions; more than --positions are thinned out")
    ap.add_argument("--sure", type=float, default=0.9)
    ap.add_argument("--least", type=float, default=0.05)
    ap.add_argument("--win", type=float, default=0.5)
    ap.add_argument("--gpu-mem", type=float, default=0.4)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--seed", type=int, default=41)
    args = ap.parse_args()
    if args.net != "-":
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
        L, exams, state = tcarena.layout(), Exams(args.human, args.guides), torch.load(args.net, map_location="cpu", weights_only=False)
        net = net_of(state["net"], L, np.load(args.text)).cuda().eval()
        UTILITY.copy_(UTILITY * (1 - args.win) + args.win * torch.tensor([1.0] + [-1.0] * 7))
        TACTICS.update(state.get("args", {}).get("tactics", {}))
        judged = net_of(torch.load(args.values, map_location="cpu", weights_only=False)["net"], L, np.load(args.text)).cuda().eval() if args.values else None
        fn, rng, parts = player(net, judged), np.random.default_rng(args.seed), []
        for kind in args.kinds:
            kept, at = positions(exams, kind, args.games, fn, net, L, args, rng)
            few = np.sort(rng.permutation(len(at))[:args.positions])
            thin = exams.arena(kind, 0, args.seed, args.threads)
            thin.branch(kept, [(int(i), None, 0) for i in few])
            print(json.dumps({"kind": kind, "close decisions found": len(at), "kept": len(few), "by turn": np.bincount(at[few, 0].astype(int)).tolist()}), flush=True)
            parts.append((*outcomes(exams, kind, thin, at[few], args.pairs, fn, net, L, args), at[few], np.full(len(few), KINDS.index(kind))))
        place, seen, ways, at, of = (np.concatenate(x) for x in zip(*parts))
        np.savez_compressed(args.out[0], place=place[..., 0], seen=seen, ways=ways, at=at, kind=of, utility=UTILITY.numpy().astype(float))
    report(args.out)


if __name__ == "__main__":
    main()
