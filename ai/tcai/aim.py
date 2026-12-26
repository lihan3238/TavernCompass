"""How well an iteration's gradient points: which part of what is learnt from is signal, and which is noise.

  python -m tcai.aim NET DATA [--batches 16] [--decisions 131072]     the gradients
  python -m tcai.aim NET DATA --values [NET ...]                      only how true the values are, NET's and those of others

A run of 160 rounds cannot tell two ways to learn apart that differ by a third in speed (EXPERIMENTS.md). This can, in
minutes and at one network: it plays batches with fixed weights and takes the policy gradient of each, with the
advantage cut into pieces by how far ahead they look. A step's surprise is d = v' - v; an advantage is a weighted sum of
the surprises after it, and with all weights 1 it is unbiased (the placement less the value). Every lambda, also one
for the steps inside a turn and another from turn to turn, is a weighting of the PIECES, so its gradient is that sum of
theirs. Over independent batches a and b, g_a . g_b has no noise in its mean: that gives each way's true length and its
true agreement with the unbiased gradient, and |g_a|^2 less that its noise ("alignment" and "noise scale", arXiv 2611.32013).

The report gives, for the gradient of --iteration decisions, the gain of a step of a set length: its product with the true
gradient over its own length. Where a network hardly improves any more the true gradient is short, and millions of
decisions do not tell the ways apart: measure at a network that still learns.

The values (`truth`): were they right, no surprise would be taken back by those after it. The values' error at the position between
two steps is in both with opposite signs, and an error is in two steps: twice the share taken back is the share of the
surprises inside turns that is error, and the rest is what a move there was worth.
"""
from __future__ import annotations

import argparse
import json
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .exam import Exams
from .lobbies import HUMAN, arenas, bend_of
from .model import UTILITY, expected_utility, net_of
from .play import Rows, Turns, finite, player

TURN = 0  # where the observation's floats have the turn, over 20
GAME = 190  # decisions of a seat in a game, about
PIECE = 4096  # rows
# The surprises after a decision: its own, the rest of its turn's, the one from the turn's end to the next turn's start
# (the combat, the new shop), and so on.
PIECES = ("own", "turn", "combat", "turn+1", "combat+1", "turn+2, combat+2", "later")


def pieces(d, last, turn):
    """[n, PIECES]: each decision's surprises by how far ahead. `d` [n]: the surprises; `last`: a game's last decision;
    the decisions of a game follow each other."""
    n, k = len(d), len(PIECES)
    out, ahead = np.zeros((n, k), np.float64), np.zeros(k)
    for i in range(n - 1, -1, -1):
        crosses = last[i] or turn[i + 1] != turn[i]
        if last[i]:
            ahead = np.zeros(k)
        elif crosses:  # what lay in this turn or its combat lies one turn on: turn (+ own) -> turn+1, combat -> combat+1, ...
            moved = np.zeros(k)
            moved[3] = ahead[0] + ahead[1]
            moved[4] = ahead[2]
            moved[5] = ahead[3] + ahead[4]
            moved[6] = ahead[5] + ahead[6]
            ahead = moved
        else:
            ahead = ahead.copy()
            ahead[1] += ahead[0]
            ahead[0] = 0.0
        ahead[2 if crosses else 0] += d[i]
        out[i] = ahead
    return out


def discounted(d, last, turn, inside, across):
    """The advantages by GAE with one lambda for the steps inside a turn and one from a turn to the next."""
    out, a = np.empty(len(d)), 0.0
    for i in range(len(d) - 1, -1, -1):
        a = d[i] if last[i] else d[i] + a * (across if turn[i + 1] != turn[i] else inside)
        out[i] = a
    return out


WAYS = {
    **{f"gae {x}": (x, x) for x in (0.8, 0.9, 0.95, 0.97, 0.99, 1.0)},
    **{f"gae {x}/{y}": (x, y) for x in (0.9, 0.95, 1.0) for y in (0.0, 0.2, 0.4, 0.6, 0.8)},
}
GOLD, NOW = ("gae 1.0", "gae 1.0/0.6", "gae 1.0/0.0"), "gae 0.99 top"


def picked(a, logp, share=0.25):
    """The advantages by which rows are chosen to learn from: the others' are 0."""
    kept = lambda score: np.where(score >= np.quantile(score, 1 - share), a, 0.0)  # noqa: E731
    return {"top": kept(np.abs(a)), "doubt": kept(np.abs(a) * (1 - np.exp(logp)))}


def ways(x):
    """{name: weights [n]} of one batch: the pieces, each lambda, and what choosing the rows makes of some."""
    d, last, turn = surprises(x)
    out = dict(zip(PIECES, pieces(d, last, turn).T))
    for name, (inside, across) in WAYS.items():
        out[name] = discounted(d, last, turn, inside, across)
    for name in ("gae 0.99", "gae 0.95", "gae 0.9", "gae 0.95/0.4", "gae 1.0/0.4"):
        out.update({f"{name} {k}": v for k, v in picked(out[name], x["logp"].astype(np.float64)).items()})
    return out


def surprises(x):
    """(v' - v, whether it is its game's last decision, the turn) of each decision of a batch played at lambda 0: a
    sample's return is then the next decision's value, or what the placement is worth."""
    last = np.append(x["ret"][:-1] != x["value"][1:], True)
    return x["ret"].astype(np.float64) - x["value"], last, np.rint(x["floats"][:, TURN].astype(np.float64) * 20).astype(int)


def save(path, arrays):
    """A batch in one file, some fifty times smaller: most of an observation is zeros. As it is, the disk held the games up
    (1.3 GB a batch). Each array is an empty one, which tells its kind, and its rows deflated piece by piece."""
    def deflated(k, i):
        return f"{k}.{i:09}", np.frombuffer(zlib.compress(arrays[k][i:i + PIECE].tobytes(), 1), np.uint8)
    with ThreadPoolExecutor(6) as pool:
        parts = pool.map(deflated, *zip(*((k, i) for k, x in arrays.items() for i in range(0, len(x), PIECE))))
        np.savez(path, **{k: x[:0] for k, x in arrays.items()}, **dict(parts))


def load(path, names=None):
    """The arrays of `save`, or those of `names`."""
    out, jobs = {}, []
    with np.load(path) as z:
        kept = [k.split(".") for k in z.files]
        for k in names or [k[0] for k in kept if len(k) == 1]:
            at, kind = [int(i[0]) for name, *i in kept if name == k and i], z[k]
            jobs += [(k, i, z[f"{k}.{i:09}"]) for i in sorted(at)]
            last = np.frombuffer(zlib.decompress(jobs[-1][2]), kind.dtype).reshape(-1, *kind.shape[1:])
            out[k] = np.empty((max(at) + len(last), *kind.shape[1:]), kind.dtype)

    def inflate(job):
        k, i, x = job
        to = out[k][i:i + PIECE]
        to[:] = np.frombuffer(zlib.decompress(x, bufsize=to.nbytes), to.dtype).reshape(to.shape)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(inflate, jobs))
    return out


def play(args, net, L, folder):
    """Batches of decisions, a file each (`save`)."""
    exams = Exams(args.human, args.guides)
    rooms = arenas(exams.train, bend_of(args.human), exams.book, 0, args.games, 2, value_lam=(0.0, 0.0), seed=args.seed, threads=args.threads, players=2000, vary=0.15,
                   hard=[(args.hard, 1.0)], starts=args.starts, starts_turns=args.starts_turns)["real"]
    for a in rooms:
        a.set_utility(UTILITY.tolist())
    turns, fn, t = Turns([[(a, 0)] for a in rooms], net, L), player(net), time.time()
    rows, other = (Rows(args.decisions + args.decisions // 8, L) for _ in range(2))  # one is written to the disk while the other fills

    def write(rows, b):
        save(folder / f"{b:03}.npz", {k: rows[k] for k in rows.at})
        print(json.dumps({"played": b, "n": rows.n, "seconds": round(time.time() - t)}), flush=True)

    def fill():
        rows.clear()
        while rows.n < args.decisions:
            turns.step((fn, None), rows)
        turns.settle()
        return rows.n

    left = 2.5 * GAME * args.games  # left out: the games began together, the short ones are over first
    while left > 0:
        left -= fill()
    folder.mkdir(parents=True)
    with ThreadPoolExecutor(1) as disk:
        written = disk.submit(int)
        for b in range(args.batches):
            fill()
            written.result()
            written = disk.submit(write, rows, b)
            rows, other = other, rows
        written.result()


class PerRow:
    """The gradients of every row's log-probability at some linear layers, weighted and added up in many ways at once: a row's
    own gradient is worked out once, so that forty ways cost about what one does."""

    def __init__(self, net):
        self.net, self.layers, self.seen = net, [m for n, m in net.named_modules() if n.startswith("blocks.") and n.endswith((".qkv", ".out", ".down"))], []
        for m in self.layers:
            m.register_forward_hook(lambda m, x, y: self.seen.append((x[0].detach(), y)))

    def level(self, x, order, tokens, micro, damping=0.01):
        """From now on every layer's gradients are measured with their usual spread divided out, by its inputs and by its
        outputs' gradients (K-FAC): plain, a score of directions held nearly all the noise, and drowned the others. An
        optimizer that sizes its steps by the gradients' spread moves about so too."""
        sums = [[0.0, 0.0] for _ in self.layers]
        for i in range(0, len(order), max(micro, len(order) // 100 // micro * micro)):
            idx = np.sort(order[i:i + micro])
            for of, d, (a, _) in zip(sums, self.read(x, idx, int(tokens[idx].max())), self.seen):
                for k, y in enumerate((a.float().flatten(0, 1), d.float().flatten(0, 1))):
                    of[k] = of[k] + y.T @ y

        def root(c):
            size, axes = torch.linalg.eigh(c.double())
            return ((axes * (size.clamp(min=0) + damping * size.mean()) ** -0.5) @ axes.T).float()
        self.roots = [(root(a), root(d)) for a, d in sums]

    def levelled(self, g):
        """The gradients of every way, [ways, all layers' weights], of sums as `add` keeps them."""
        return torch.cat([(d @ y.view(len(y), len(d), len(a)) @ a).flatten(1) for y, (a, d) in zip(g, self.roots)], 1)

    def read(self, x, idx, tokens):
        """The gradients of the rows' log-probabilities at the layers' outputs; `seen` has their inputs."""
        self.seen.clear()
        f, c, m, bias, act = (torch.from_numpy(np.asarray(x[k][idx])).cuda() for k in ("floats", "cards", "mask", "bias", "action"))
        with torch.autocast("cuda", torch.bfloat16):
            logits = self.net(finite(f), c.long(), tokens)[0]
        logp = F.log_softmax((logits.float() + bias.float()).masked_fill(~m.bool(), -1e9), -1).gather(1, act.long()[:, None])
        return torch.autograd.grad(logp.sum(), [y for _, y in self.seen])

    def add(self, to, x, idx, w, tokens):
        for g, d, (a, _) in zip(to, self.read(x, idx, tokens), self.seen):
            g += w.T @ torch.bmm(d.float().transpose(1, 2), a.float()).flatten(1)


def products(net, folders, groups=16, micro=192):
    """(names, prod [groups, groups, ways, ways]: the inner products of all their gradients, the rows of each group), the
    batches put together to `groups` groups: every gradient kept takes 200 MB."""
    per, kept, names, ns, t, groups = PerRow(net), [], None, [], time.time(), min(groups, len(folders))
    for b, at in enumerate(folders[:len(folders) // groups * groups]):
        x = load(at)
        w = ways(x)
        names, n = list(w), len(x["action"])
        w = torch.from_numpy(np.stack(list(w.values()), 1).astype(np.float32)).cuda()
        tokens = np.concatenate([net.present(x["cards"][i:i + 65536]).sum(1) for i in range(0, n, 65536)])
        order = np.argsort(tokens, kind="stable")
        if not b:
            per.level(x, order, tokens, micro)
        g = [torch.zeros(len(names), m.weight.numel(), device="cuda") for m in per.layers]
        for i in range(0, n, micro):
            idx = np.sort(order[i:i + micro])
            per.add(g, x, idx, w[torch.from_numpy(idx).cuda()], int(tokens[idx].max()))
        whole = per.levelled(g).cpu() / n / (len(folders) // groups)
        if b % (len(folders) // groups):
            kept[-1] += whole
            ns[-1] += n
        else:
            if kept:
                kept[-1] = kept[-1].to(torch.bfloat16)
            kept.append(whole)
            ns.append(n)
        print(json.dumps({"measured": at.name, "n": n, "seconds": round(time.time() - t)}), flush=True)
    B, prod = len(kept), np.zeros((len(kept), len(kept), len(names), len(names)))
    for i in range(B):
        x = kept[i].cuda().float()
        for j in range(i, B):
            prod[i, j] = (x @ kept[j].cuda().float().T).double().cpu().numpy()
            prod[j, i] = prod[i, j].T
    return names, prod, ns


@torch.inference_mode()
def values(net, x):
    """`net`'s values of a batch's positions."""
    out = np.empty(len(x["action"]), np.float32)
    for i in range(0, len(out), 1024):
        c = torch.from_numpy(x["cards"][i:i + 1024]).cuda().long()
        with torch.autocast("cuda", torch.bfloat16):
            v = net.value(net.read(finite(torch.from_numpy(x["floats"][i:i + 1024]).cuda()), c, int(net.present(c).sum(1).max()))[:, 0])
        out[i:i + 1024] = expected_utility(v).cpu().numpy()
    return out


def truth(batches):
    """What the values of batches are worth ([(d, last, turn, v)] each, as `surprises` has them): how much of the placements'
    variance they foretell, and of the surprises inside turns the share that is error, the size of the rest, and the share
    of a turn's end taken back; with standard errors, over games."""
    inside, end, error, ends = [], [], [], []
    for d, last, turn, v in batches:
        at = np.flatnonzero(last)
        game = np.repeat(np.arange(len(at)), np.diff(at, prepend=-1))
        after = np.cumsum(d[::-1])[::-1] - d  # all surprises later in the batch, less those of later games
        after -= np.append(np.cumsum(np.bincount(game, d)[::-1])[::-1][1:], 0)[game]
        crosses = np.append(turn[1:] != turn[:-1], True) & ~last
        for to, m in ((inside, ~crosses & ~last), (end, crosses)):
            to.append(np.stack([np.bincount(game[m], d[m] * after[m], len(at)), np.bincount(game[m], d[m] ** 2, len(at)), np.bincount(game[m], minlength=len(at))], 1))
        error.append((d + after) ** 2)
        ends.append((v + d + after))
    inside, end = np.concatenate(inside), np.concatenate(end)
    draws = np.random.default_rng(0).poisson(1, (200, len(inside)))
    back = lambda x: x[..., 0] / x[..., 1]  # noqa: E731
    noise, size = -2 * back(inside.sum(0)), inside[:, 1].sum() / inside[:, 2].sum()
    return {"explained": 1 - np.concatenate(error).mean() / np.concatenate(ends).var(), "error inside": noise, "±": 2 * back(draws @ inside).std(),
            "true inside": (size * max(0.0, 1 - noise)) ** 0.5, "end taken back": -back(end.sum(0)), "± ": back(draws @ end).std()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("net")
    ap.add_argument("data", type=Path, help="the folder of its batches; played first if it is not there")
    ap.add_argument("--values", nargs="*", metavar="NET", help="only `truth`: of the values played with, and of these networks' on the same positions")
    ap.add_argument("--human", default=str(HUMAN))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--batches", type=int, default=16)
    ap.add_argument("--decisions", type=int, default=131_072, help="a batch's")
    ap.add_argument("--iteration", type=int, default=524_288, help="the decisions to foretell `aim` for")
    ap.add_argument("--games", type=int, default=1152, help="played at once: 288 are two thirds as fast, 2304 a sixth faster but twice as long to begin")
    ap.add_argument("--win", type=float, default=0.5)
    ap.add_argument("--hard", type=float, default=1.0, help="the lobbies it plays in, as tcai.ppo's: which of them teach the most")
    ap.add_argument("--starts", type=float, default=0.5)
    ap.add_argument("--starts-turns", type=int, nargs=2, default=(5, 10))
    ap.add_argument("--gpu-mem", type=float, default=0.25)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--seed", type=int, default=77)
    args = ap.parse_args()
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, text = tcarena.layout(), np.load(args.text)

    def of(path):
        state = torch.load(path, map_location="cpu", weights_only=False)
        return net_of(state.get("raw", state["net"]), L, text).cuda().eval()

    net = of(args.net)
    UTILITY.copy_(UTILITY * (1 - args.win) + args.win * torch.tensor([1.0] + [-1.0] * 7))
    if not args.data.exists():
        play(args, net, L, args.data)
    folders = sorted(args.data.glob("[0-9]*"))[:args.batches]
    if args.values is not None:
        for path in ["as played", *args.values]:
            told, other = [], of(path) if path != "as played" else None
            for at in folders:
                x = load(at)
                d, last, turn = surprises(x)
                v = values(other, x) if other else np.asarray(x["value"])
                told.append((np.where(last, x["ret"], np.append(v[1:], 0)).astype(np.float64) - v, last, turn, v.astype(np.float64)))
            print(json.dumps({"values": path, **{k: round(float(y), 4) for k, y in truth(told).items()}}), flush=True)
        return
    names, prod, ns = products(net, folders)
    np.savez(args.data / "products.npz", names=names, prod=prod, ns=ns)
    report(prod, names, float(np.mean(ns)), args.iteration)


def gains(prod, n, iteration, gold):
    """What a step of a set length along each way's gradient of `iteration` decisions brings, to first order and up to a
    factor all ways share: its product with the true gradient over its own length, noise and all."""
    B = len(prod)
    diag = np.mean([np.diag(prod[i, i]) for i in range(B)], 0)
    signal = (prod.sum((0, 1)) - prod[np.arange(B), np.arange(B)].sum(0)) / (B * (B - 1))
    own = np.maximum(np.diag(signal), 0)
    return signal[:, gold] / np.sqrt(own + (diag - np.diag(signal)) * n / iteration)


def report(prod, names, n, iteration):
    """Every way's gain and what it has over the present one (NOW), in units of the best's, by jackknife over the groups;
    once for each stand-in for the truth: GOLD has no bias and the most noise, the others trust the values of later turns."""
    B, now, names = len(prod), list(names).index(NOW), list(names)
    print("an iteration's own aim: the cosine of its gradient and the true one")
    for name in (NOW, "gae 0.99", "gae 0.95", "gae 0.9"):
        k, i = names.index(name), np.triu_indices(B, 1)
        long, off = np.mean([prod[j, j, k, k] for j in range(B)]), prod[i[0], i[1], k, k]
        share, se = off.mean() / long, off.std() / len(off) ** 0.5 / long  # of the squared length of `n` decisions' gradient
        true = share / (share + (1 - share) * n / iteration)
        print(f"  {name:14} {max(true, 0) ** 0.5:.3f}   (signal in {n:.0f} decisions' gradient: {share:.4f} ± {se:.4f})")
    print(f"{'':20}" + "".join(f"{'by ' + g:>36}" for g in GOLD))
    cols = []
    for g in map(names.index, GOLD):
        full = gains(prod, n, iteration, g)
        left = np.array([gains(np.delete(np.delete(prod, i, 0), i, 1), n, iteration, g) for i in range(B)])
        error = lambda x: np.sqrt((B - 1) / B * ((x - x.mean(0)) ** 2).sum(0))  # noqa: E731
        unit = full[len(PIECES):].max()
        cols.append((full / unit, error(left) / unit, (full - full[now]) / unit, error(left - left[:, [now]]) / unit))
    for k, name in enumerate(names):
        print(f"{name:20}" + "".join(f"   {a[k]:6.2f} ±{b[k]:5.2f}   more {c[k]:+5.2f} ±{d[k]:5.2f}" for a, b, c, d in cols))


if __name__ == "__main__":
    main()
