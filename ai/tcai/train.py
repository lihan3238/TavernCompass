"""Self-play training: the arena plays, the network learns from the search's improved policy, the
final placements and the damage each turn's combat dealt (expert iteration with a Gumbel root
search over the real simulator).

  python -m tcai.train RUN_DIR [--games 256] [--k 8] ...

One process on one GPU, acting and learning in turn. A quarter of the games seat an earlier
version of the network in seats 4-7 (a league in the spirit of AlphaStar's, so self-play does
not only learn to beat itself); their decisions are not trained on. Beside the searched games,
--value-games lobbies the network plays by its policy alone (one forward pass a decision, not
dozens) give the value head many more games than the search could: a share of their decisions,
with no policy target; in --value-bot-games of them the engine's bots play seats 4-7. Every
--eval-every updates the network plays seat 0 against seven of the engine's scripted bots,
without search (vs_bots_*) and with it (vs_bots_search_*, what the overlay's advisor does), and
with --ref four seats searching against four of a fixed checkpoint (vs_ref_place); mean
placements (4.5 = as good as the bot, or the reference) go to RUN_DIR/log.jsonl with the losses
and throughput.

The search against the bots is not the measure of strength: it measures how well the value knows
the bots. With bot lobbies gone from training (l2, l3), the value lost a place against them in
2000 updates, and nothing head to head against the value it started from in lobbies without
bots (4.46 against 4.54, standard error 0.09; 2026-12-18). vs_ref_place is the one to follow.

c_q weighs Q against the logits in the search's choice and target. At 8 the search barely moves
the target off the policy (KL 0.014 nats; the policy's first two logits lie 5.3 apart, the
candidates' values 0.21), and 190k updates learnt nothing. A larger c_q is no way out while the
value is what it is: against the bots, 512 games, l1 placed 4.79 without search, 4.51 searching
with c_q 8 and 2.95 with 32, but head to head with its own unsearched policy in lobbies without
bots (96 games) it placed 4.41 with c_q 8 and 4.76 with 32. The value had learnt the bots; in
self-play lobbies its placement loss in turns 1-9 is above a uniform guess's (ln 8). Each
evaluation therefore also plays the network searching against itself unsearched (vs_raw_place):
what the value adds to the policy.

The value of the position right after one recruit action tells candidates apart too little: by
l10 (250000 steps) the one-step search placed 4.39-4.63 against its own unsearched policy, worse
as the policy improved. --depth N lets each copy play on by the policy's first choice until it
would end the turn (at most N actions) and takes the value of the board it ends with. Head to
head, the same network (l10 at 250000) placed 4.31 with depth 12 against 4.69 with the one-step
search (192 games, se 0.063), at about nine times the forward passes per decision.

--human DIR (tcai.human's output) gives real players' games. The evaluation then also reports, on
the held-out lobbies, how often the network's top action is the player's (human_top1) and its
placement loss there (human_vl), and how the boards it ends its turns with fare against real
boards of the same turn (vs_real: wins + ties / 2). With --human-frac, that share of every batch
comes from them: the player's action as the policy target (smoothed as the bots' are), the game's
placement as the value. Off by default: 42 games are too few. A tenth of every batch from them
(4945 decisions) and the network knew all of them (top action the player's 99.8%, placement loss
0.09, against 31% and 1.64 held out); a value that recognizes games and answers sharply misjudged
fresh self-play games by more than a uniform guess (2026-12-18).
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .model import Net, expected_utility

LIVE_RULES = json.dumps({"timewarp_enabled": True, "lesser_trinket_turn": 0, "greater_trinket_turn": 999,
                         "dark_gift_unlock_turn": 999})
BUCKETS = (256, 1024, 4096)  # inference batch sizes (padded): few shapes, so CUDA graphs fit


F16_MAX = 65504.0


EVAL_SEED = 10_000
# Lobbies of networks alone drift into a meta of their own: l11 at 253000 was at tier 2.9 on turn 10
# and never left tier 3, beside four engine bots it was at 4.9, and real players are at 5.7 (5.4 on
# turn 8; the bots 4.0). Its boards there were tier 1-3 cards no real late board held. The log
# keeps every lobby kind's mean tier on this turn (tier8_self, tier8_anchor).
TIER_TURN = 8
# A player's levelling schedule as a comp with no cards (sim/src/comp.rs): 6 本 by turn 10. Among
# l12 at 257000's own seats (policy only, 512 games a weight), four seats levelling on it placed
# 4.41 against the free seats' 4.59 at weight 4 (se 0.07; tier 3.3 on turn 10), 4.43 against 4.57
# at 8 (3.9), 4.46 against 4.54 at 12 (4.6, and 5.2 on turn 12): the drift is a blind spot of
# self-play, not the engine's best play. --level-seats puts it on self-play seats, whose games then teach the value
# what levelling is worth (the arena keeps no policy target of a seat following a comp). It did not
# make the network level: l13 (2 such seats) after 9000 steps still stopped at tier 3 among networks
# and beside four bots reached 4.3 on turn 12 (l11: 5.7), while it got stronger against l1, the bots
# and real boards.
LEVEL = {"core": [], "tier": 6, "turn": 10}
# Real players with this many boards (combats seen) a seat can follow (--real-seats): the overlay's
# own player in almost every game, an opponent seldom.
REAL_MIN = 6


def finite(x):
    """Observations come in float16, where a number past 65504 (a minion grown past about 655,000
    Attack or Health in a long self-play game) is inf, and one inf turns the network's outputs to
    NaN: that game's samples were all skipped, so the network never learned from the boards that
    grow the most. Saturated instead (after symlog the difference is small)."""
    return np.nan_to_num(x, nan=0.0, posinf=F16_MAX, neginf=-F16_MAX)


def one_per(s, k=1):
    """A function of indices `among` into an arena's batch `s`: k random ones of each game and seat."""
    key = np.frombuffer(s["game"], np.uint32).astype(np.int64) * 8 + np.frombuffer(s["seat"], np.uint8)
    return lambda among: _first_k(among, key, k)


def _first_k(idx, key, k):
    order = idx[np.lexsort((np.random.random(len(idx)), key[idx]))]  # by game and seat, shuffled within
    g = key[order]
    first = np.r_[0, np.flatnonzero(g[1:] != g[:-1]) + 1] if len(g) else np.zeros(0, np.int64)
    rank = np.arange(len(order)) - np.repeat(first, np.diff(np.r_[first, len(order)]))
    return order[rank < k]


class Buffer:
    """The last `size` decisions, in host memory as the arena hands them over. `value` marks the
    samples the placement loss learns from: `per_seat` of each game's seats' decisions, picked at
    random. A game gives each seat a hundred or more decisions that share one placement, and the
    lobby's eight heroes tell one game from another: shown a tenth of them, the value learnt the
    games by heart (placement loss 0.8 on what it trained on, 2.16 on fresh samples) and judged
    fresh self-play games worse than a uniform guess; two a game and seat, replayed, still 0.84
    against 2.16. AlphaGo's value network met the same and took one position a game. The value
    lobbies' samples go to Fresh instead, trained on once."""

    def __init__(self, L, size, per_seat=1):
        self.size, self.n, self.i, self.per_seat = size, 0, 0, per_seat
        self.value = np.zeros(size, np.bool_)
        self.floats = np.zeros((size, L["OBS_FLOATS"]), np.float16)
        self.cards = np.zeros((size, L["OBS_CARDS"]), np.int16)
        self.masks = np.zeros((size, L["N_ACTIONS"]), np.bool_)
        self.policy = np.zeros((size, L["N_ACTIONS"]), np.float16)
        self.place = np.zeros(size, np.int64)
        self.damage = np.zeros(size, np.int64)
        self.ret = np.zeros(size, np.float16)

    def add(self, s):
        """Store a batch of samples; returns the rows they went to."""
        n = s["n"]
        rows = (self.i + np.arange(n)) % self.size
        if n == 0:
            return rows
        self.floats[rows] = finite(np.frombuffer(s["floats"], np.float16).reshape(n, -1))
        self.cards[rows] = np.frombuffer(s["cards"], np.uint16).reshape(n, -1).astype(np.int16)
        self.masks[rows] = np.frombuffer(s["masks"], np.uint8).reshape(n, -1).astype(bool)
        self.policy[rows] = np.frombuffer(s["policy"], np.float16).reshape(n, -1)
        self.place[rows] = np.frombuffer(s["placement"], np.uint8).astype(np.int64) - 1
        self.damage[rows] = np.frombuffer(s["damage"], np.uint8)
        self.ret[rows] = np.frombuffer(s["ret"], np.float16)
        keep = np.zeros(n, np.bool_)
        if "game" in s:
            keep[one_per(s, self.per_seat)(np.arange(n))] = True
        else:
            keep[:] = True
        self.value[rows] = keep
        self.i = (self.i + n) % self.size
        self.n = min(self.size, self.n + n)
        return rows

    def batch(self, b, dev, idx=None):
        idx = np.random.randint(0, self.n, b) if idx is None else idx
        t = lambda a, dt: torch.from_numpy(a[idx]).to(dev, non_blocking=True).to(dt)  # noqa: E731
        return (t(self.floats, torch.float32), t(self.cards, torch.long), t(self.masks, torch.bool),
                t(self.policy, torch.float32), t(self.place, torch.long), t(self.damage, torch.long), t(self.ret, torch.float32),
                t(self.value, torch.float32))


class Fresh:
    """Value samples trained on once each, oldest first: `per_seat` decisions of each game and seat
    of the value lobbies. With one, the network has seen no other sample of that game and seat
    before it trains on one, so the loss on them before the update (vl_fresh) is a fresh game's."""

    def __init__(self, size=400_000, per_seat=1):
        self.parts, self.n, self.size, self.per_seat = [], 0, size, per_seat
        self.added = self.taken = self.dropped = 0

    def add(self, s):
        n = s["n"]
        if not n:
            return
        pick = one_per(s, self.per_seat)(np.arange(n))
        part = {"floats": finite(np.frombuffer(s["floats"], np.float16).reshape(n, -1))[pick],
                "cards": np.frombuffer(s["cards"], np.uint16).reshape(n, -1).astype(np.int16)[pick],
                "masks": np.frombuffer(s["masks"], np.uint8).reshape(n, -1).astype(bool)[pick],
                "place": np.frombuffer(s["placement"], np.uint8).astype(np.int64)[pick] - 1,
                "damage": np.frombuffer(s["damage"], np.uint8).astype(np.int64)[pick],
                "ret": np.frombuffer(s["ret"], np.float16)[pick]}
        self.parts.append(part)
        self.n += len(pick)
        self.added += len(pick)
        while self.n > self.size:  # more than training takes: the oldest go untrained
            old = self.parts.pop(0)
            self.n -= len(old["place"])
            self.dropped += len(old["place"])

    def take(self, k, dev):
        """The k oldest samples as a batch (Buffer.batch's tensors), or None while fewer are waiting."""
        if self.n < k:
            return None
        got, need = [], k
        while need:
            p = self.parts[0]
            m = min(need, len(p["place"]))
            got.append({key: a[:m] for key, a in p.items()})
            if m == len(p["place"]):
                self.parts.pop(0)
            else:
                self.parts[0] = {key: a[m:] for key, a in p.items()}
            need -= m
        self.n -= k
        self.taken += k
        b = {key: np.concatenate([g[key] for g in got]) for key in got[0]}
        t = lambda a, dt: torch.from_numpy(a).to(dev, non_blocking=True).to(dt)  # noqa: E731
        return (t(b["floats"], torch.float32), t(b["cards"], torch.long), t(b["masks"], torch.bool),
                torch.zeros(k, b["masks"].shape[1], device=dev), t(b["place"], torch.long), t(b["damage"], torch.long),
                t(b["ret"], torch.float32), torch.ones(k, device=dev))

    def stats(self):
        out = {"fresh_added": self.added, "fresh_taken": self.taken, "fresh_dropped": self.dropped, "fresh_waiting": self.n}
        self.added = self.taken = self.dropped = 0
        return out


class Human:
    """Real players' decisions (tcai.human): the held-out lobbies are kept apart. Read again when
    tcai.human has rewritten the directory."""

    KEYS = ("floats", "cards", "masks", "action", "place", "damage")

    def __init__(self, path):
        self.path, self.stamp = Path(path), None
        self.train = self.held = {}
        self.reload()

    def reload(self):
        s = self.path / "summary.json"
        stamp = s.stat().st_mtime if s.exists() else None
        if stamp == self.stamp:
            return
        self.stamp = stamp
        # A game can come from several sources (the player's log, the nodes' copies of its trace,
        # in several trace versions): once, from the newest version.
        files = sorted(self.path.glob("*.npz"))
        newest = {}
        for f in files:
            with np.load(f) as z:
                for g, v in zip(zip(z["lobby"].tolist(), z["hero"].tolist()), z["v"].tolist()):
                    newest[g] = max(v, newest.get(g, v))
        parts, seen = [], set()
        for f in files:
            with np.load(f) as z:
                if not len(z["action"]):
                    continue
                games = list(zip(z["lobby"].tolist(), z["hero"].tolist()))
                new = np.array([g not in seen and v == newest[g] for g, v in zip(games, z["v"].tolist())])
                seen.update(g for g, n in zip(games, new) if n)
                keep = new[z["game"]]
                parts.append({**{k: z[k][keep] for k in self.KEYS}, "held": z["held"][z["game"]][keep]})
        if not parts:
            return
        cat = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        held = cat.pop("held")
        cat["floats"] = finite(cat["floats"])
        self.train = {k: v[~held] for k, v in cat.items()}
        self.held = {k: v[held] for k, v in cat.items()}
        print(json.dumps({"human": {"games": len(seen), "train": len(self.train["action"]), "held": len(self.held["action"])}}), flush=True)

    @staticmethod
    def tensors(d, idx, dev):
        t = lambda k, dt: torch.from_numpy(d[k][idx]).to(dev).to(dt)  # noqa: E731
        m, a, place = t("masks", torch.bool), t("action", torch.long), t("place", torch.long) - 1
        pol = 0.05 * m.float() / m.sum(-1, keepdim=True) + 0.95 * F.one_hot(a, m.shape[1]).float()
        ret = 1.0 - 2.0 * place.float() / 7.0  # tcai.model.UTILITY
        return t("floats", torch.float32), t("cards", torch.long), m, pol, place, t("damage", torch.long), ret, a

    def batch(self, b, dev):
        """Like Buffer.batch, from the training part."""
        return self.tensors(self.train, np.random.randint(0, len(self.train["action"]), b), dev)[:7]

    @torch.inference_mode()
    def evaluate(self, net, dev):
        """Top-1 agreement with the players and the placement loss, on the held-out lobbies."""
        n = len(self.held.get("action", ()))
        hits = vl = 0.0
        for i in range(0, n, 1024):
            f, c, m, _, place, _, _, a = self.tensors(self.held, np.arange(i, min(n, i + 1024)), dev)
            with torch.autocast("cuda", torch.bfloat16):
                logits, v, _ = net(f, c)
            hits += (logits.float().masked_fill(~m, -1e9).argmax(-1) == a).sum().item()
            vl += F.cross_entropy(v.float(), place, reduction="sum").item()
        return {"human_top1": round(hits / n, 4), "human_vl": round(vl / n, 4), "human_n": n} if n else {}


def to_dev(d, L, dev):
    n = d["n"]
    f = torch.from_numpy(finite(np.frombuffer(d["floats"], np.float16).reshape(n, L["OBS_FLOATS"]))).to(dev).float()
    c = torch.from_numpy(np.frombuffer(d["cards"], np.int16).reshape(n, L["OBS_CARDS"])).to(dev).long()
    return f, c


@torch.inference_mode()
def infer(net, f, c):
    """Policy logits and expected utilities, in padded chunks of the bucket sizes."""
    n = f.shape[0]
    logits = torch.empty(n, 245, device=f.device)
    values = torch.empty(n, device=f.device)
    i = 0
    while i < n:
        m = min(n - i, BUCKETS[-1])
        b = next(x for x in BUCKETS if x >= m)
        fp, cp = f[i:i + m], c[i:i + m]
        if b > m:
            fp = torch.cat([fp, fp.new_zeros(b - m, fp.shape[1])])
            cp = torch.cat([cp, cp.new_zeros(b - m, cp.shape[1])])
        with torch.autocast("cuda", torch.bfloat16):
            lg, v, _ = net(fp, cp)
        logits[i:i + m] = lg[:m].float()
        values[i:i + m] = expected_utility(v[:m])
        i += m
    return logits, values


def infer_split(nets, f, c, which):
    """Rows where `which` is True go to nets[1] (the league opponent), the rest to nets[0]."""
    if nets[1] is None or not which.any():
        return infer(nets[0], f, c)
    lg = torch.empty(f.shape[0], 245, device=f.device)
    v = torch.empty(f.shape[0], device=f.device)
    for k, sel in ((0, ~which), (1, which)):
        if sel.any():
            lg[sel], v[sel] = infer(nets[k], f[sel], c[sel])
    return lg, v


SPENT: dict[str, float] = {}  # seconds per part of the loop, reported with each evaluation


def tick(part, t0):
    t = time.perf_counter()
    SPENT[part] = SPENT.get(part, 0.0) + t - t0
    return t


ACTS = {"end": (0, 1), "refresh": (1, 2), "freeze": (2, 3), "upgrade": (3, 4), "power": (4, 6), "buy": (8, 16),
        "sell": (16, 23), "activate": (23, 30), "choose": (30, 46), "play": (46, 196)}


def recent_stats(buf, k=100_000):
    """What the latest samples look like: their placement labels and the searched actions."""
    k = min(buf.n, k)
    idx = (buf.i - 1 - np.arange(k)) % buf.size
    pol = buf.policy[idx]
    best = pol[pol.max(1) > 0].argmax(1)
    return {"places": np.bincount(buf.place[idx], minlength=8).tolist(),
            "acts": {a: round(float(((best >= lo) & (best < hi)).mean()), 3) for a, (lo, hi) in ACTS.items()}}


def act(arena, nets, L, dev, league_games=0):
    """One round of the arena; returns the number of decisions made."""
    t = time.perf_counter()
    r = arena.roots()
    t = tick("roots", t)
    n = r["n"]
    if n == 0:
        arena.commit()
        return 0
    f, c = to_dev(r, L, dev)
    game = torch.from_numpy(np.frombuffer(r["game"], np.uint32).astype(np.int64)).to(dev)
    seat = torch.from_numpy(np.frombuffer(r["seat"], np.uint8).astype(np.int64)).to(dev)
    league = (game < league_games) & (seat >= 4)
    logits, rv = infer_split(nets, f, c, league)
    mask = torch.from_numpy(np.frombuffer(r["masks"], np.uint8).reshape(n, -1)).to(dev).bool()
    logits = logits.masked_fill(~mask, -1e9)
    lb, vb = logits.cpu().numpy().tobytes(), rv.cpu().numpy().astype(np.float32).tobytes()
    t = tick("net", t)
    e = arena.expand(lb, vb)
    t = tick("copies", t)
    while e["n"]:  # rounds of sequential halving
        cf, cc = to_dev(e, L, dev)
        root = torch.from_numpy(np.frombuffer(e["root"], np.uint32).astype(np.int64)).to(dev)
        lg, cv = infer_split(nets, cf, cc, league[root])
        vb = cv.cpu().numpy().astype(np.float32).tobytes()
        lb = lg.float().cpu().numpy().tobytes() if e.get("rollout") else None  # copies that play on
        t = tick("net", t)
        e = arena.refine(vb, lb)
        t = tick("copies", t)
    arena.commit((~league).to(torch.uint8).cpu().numpy().tobytes())
    tick("commit", t)
    return n


def evaluate(net, L, dev, games, seed, real_boards=None, phases=(), c_q=0.0, depth=0):
    """Seat 0 is the network (searching with `phases` and `c_q` if given), seats 1-7 the engine's
    bot: mean placement and top-4 rate of seat 0, and with `real_boards` (boards.jsonl) the share
    of fights its end-of-turn boards win against real boards of the same turn (ties count half),
    and how many."""
    a = tcarena.Arena(games, seed, LIVE_RULES, bots=list(range(1, 8)), phases=list(phases), c_q=c_q, explore=False, depth=[depth],
                      record=0.0)
    if real_boards:
        a.set_real_boards(real_boards, 4)
    places = []
    while len(places) < games:
        act(a, (net, None), L, dev)
        places += [p[0] for p in a.take_placements()]
    places = np.array(places[:games])
    w, t, n = a.take_real()
    real = {"vs_real": round((w + t / 2) / n, 4), "vs_real_n": n} if n else {}
    return float(places.mean()), float((places <= 4).mean()), real


class Raw:
    """`net` with every value 0: searching, it plays its policy's top action (UTILITY is symmetric:
    a uniform placement distribution is worth 0)."""

    def __init__(self, net):
        self.net = net

    def __call__(self, f, c):
        logits, v, d = self.net(f, c)
        return logits, torch.zeros_like(v), d


def evaluate_ref(net, ref, L, dev, games, seed, phases, c_q, depth=(0, 0)):
    """Head to head with a fixed network `ref`, no bots: seats 0-3 play `net`, seats 4-7 `ref`, all
    searching (with depth[0] and depth[1]). The mean placement of seats 0-3 (4.5: as strong as the
    reference) and its standard error over games."""
    a = tcarena.Arena(games, seed, LIVE_RULES, phases=list(phases), c_q=c_q, explore=False, record=0.0,
                      depth=[depth[0]] * 4 + [depth[1]] * 4)
    places = []
    while len(places) < games:
        act(a, (net, ref), L, dev, league_games=games)
        places += a.take_placements()
    mine = np.array([np.frombuffer(bytes(p), np.uint8)[:4].mean() for p in places[:games]])
    return float(mine.mean()), float(mine.std() / len(mine) ** 0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--games", type=int, default=256)
    ap.add_argument("--phases", default="16x1,8x2,4x4",
                    help="sequential halving: candidates kept x copies per random action, per round")
    ap.add_argument("--c-q", type=float, default=8.0, help="weight of Q against the logits in the search")
    ap.add_argument("--depth", type=int, default=0,
                    help="actions each copy of the search plays on by the policy before its value is taken (0: none)")
    ap.add_argument("--d", type=int, default=256)
    ap.add_argument("--layers", type=int, default=6)
    ap.add_argument("--buffer", type=int, default=1_500_000)
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--aux", type=float, default=0.5, help="weight of the damage loss")
    ap.add_argument("--replay", type=float, default=2.0, help="times each decision is trained on")
    ap.add_argument("--league", type=float, default=0.25, help="share of games with an earlier network in seats 4-7")
    ap.add_argument("--eval-every", type=int, default=2000)
    ap.add_argument("--eval-games", type=int, default=512)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--text", help="card text embeddings (cardtext.py), .npy")
    ap.add_argument("--warmup", type=int, default=1000, help="steps of linear learning-rate warmup")
    ap.add_argument("--imitate", type=int, default=0, help="bot decisions to learn from before self-play (fresh runs)")
    ap.add_argument("--teach-record", type=float, default=0.05, help="share of the bots' decisions kept")
    ap.add_argument("--value-games", type=int, default=128,
                    help="lobbies the network plays without search for the value (0: none); 128 keep a round within "
                         "the 1024-row inference bucket")
    ap.add_argument("--value-rounds", type=int, default=16, help="their rounds per round of the searched games")
    ap.add_argument("--value-record", type=float, default=0.03, help="share of their decisions kept as value samples")
    ap.add_argument("--anchor-games", type=int, default=0,
                    help="searched self-play lobbies with engine bots on seats 4-7 (their decisions not kept): "
                         "opponents who level, against the self-play meta's drift (see TIER_TURN)")
    ap.add_argument("--real-seats", type=int, default=0,
                    help="the anchor lobbies' last bot seats that follow real players (--human's boards.jsonl, lobbies "
                         "not held out; tcarena set_real_seats): late opponents as strong as a real lobby's")
    ap.add_argument("--level-seats", type=int, default=0,
                    help="self-play seats (the first ones) that level on a player's schedule (LEVEL): value samples only")
    ap.add_argument("--level-weight", type=float, default=12.0,
                    help="the schedule's bias on levelling (sim/src/comp.rs): 12 is about a player's pace, at no cost")
    ap.add_argument("--value-bot-games", type=int, default=64,
                    help="more such lobbies with the engine's bots in seats 4-7: the value meets weaker players too")
    ap.add_argument("--ref", help="a checkpoint to play head to head at each evaluation (vs_ref_place)")
    ap.add_argument("--ref-games", type=int, default=96, help="games of vs_ref and of vs_raw")
    ap.add_argument("--td", type=float, default=1.0, help="weight of the TD(lambda) value loss")
    ap.add_argument("--value-per-seat", type=int, default=1, help="decisions of each searched game's seat the placement loss learns from")
    ap.add_argument("--value-batch", type=int, default=128, help="rows of each batch from the value lobbies, each trained on once")
    ap.add_argument("--fresh-per-seat", type=int, default=1, help="decisions of each value lobby's game and seat kept for it")
    ap.add_argument("--pool", type=int, default=20, help="past networks kept as league opponents")
    ap.add_argument("--threads", type=int, default=0, help="arena threads (0: all cores)")
    ap.add_argument("--gpu-mem", type=float, help="cap on this process's share of GPU memory (a GPU that also runs a game)")
    ap.add_argument("--human", help="real players' decisions (tcai.human's output directory)")
    ap.add_argument("--human-frac", type=float, default=0.0, help="share of each batch from --human")
    ap.add_argument("--place-smoothing", type=float, default=0.1,
                    help="label smoothing of the placement targets: the value head recognizes self-play games "
                         "it was shown and is sure of their placement; new positions pay for that certainty")
    ap.add_argument("--human-value", type=float, default=4.0, help="weight of a real game's sample in the value losses")
    args = ap.parse_args()

    run = Path(args.run)
    run.mkdir(parents=True, exist_ok=True)
    (run / "pool").mkdir(exist_ok=True)
    dev = "cuda"
    if args.gpu_mem:
        torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    torch.backends.cuda.matmul.allow_tf32 = True
    L = tcarena.layout()
    net = Net(L, d=args.d, layers=args.layers, text=np.load(args.text) if args.text else None).to(dev)
    ckpt = run / "net.pt"
    step = 0
    if ckpt.exists():
        state = torch.load(ckpt, map_location=dev)
        net.load_state_dict(state["net"])
        step = state["step"]
    train_fn = torch.compile(net)
    play_fn = torch.compile(net, mode="reduce-overhead")
    old = copy.deepcopy(net).eval()
    old_fn = torch.compile(old, mode="reduce-overhead")
    pool = sorted((run / "pool").glob("*.pt"))

    def pick_opponent():
        if pool:
            old.load_state_dict(torch.load(random.choice(pool), map_location=dev))
        return old_fn if pool else None

    muon = [p for n, p in net.named_parameters() if p.ndim == 2 and n.startswith("blocks.")]
    rest = [p for n, p in net.named_parameters() if not (p.ndim == 2 and n.startswith("blocks."))]
    opts = [torch.optim.Muon(muon, lr=args.lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW(rest, lr=args.lr, weight_decay=0.01)]
    phases = [tuple(int(x) for x in p.split("x")) for p in args.phases.split(",")]
    arena = tcarena.Arena(args.games, args.seed + step, LIVE_RULES, phases=phases, c_q=args.c_q, threads=args.threads,
                          depth=[args.depth])
    anchor = (tcarena.Arena(args.anchor_games, args.seed + step + 7, LIVE_RULES, bots=[4, 5, 6, 7], phases=phases,
                            c_q=args.c_q, threads=args.threads, depth=[args.depth]) if args.anchor_games else None)
    lobbies = {"self": arena, **({"anchor": anchor} if anchor else {})}
    real_lines = real_late = None
    if args.human and (Path(args.human) / "boards.jsonl").exists():
        rows = [json.loads(x) for x in (Path(args.human) / "boards.jsonl").read_text().splitlines() if x.strip()]
        boards_of = Counter(r["who"] for r in rows if not r["held"])
        real_lines = "\n".join(json.dumps(r) for r in rows if not r["held"])
        # Boards from turn 10 on that no seat follows (held-out lobbies, players seen in fewer than
        # REAL_MIN combats): vs_real_late, how the network's late boards fare against real ones.
        real_late = "\n".join(json.dumps(r) for r in rows
                               if r["turn"] >= 10 and (r["held"] or boards_of[r["who"]] < REAL_MIN))
    if args.real_seats:
        assert anchor is not None and real_lines, "--real-seats needs --anchor-games and --human's boards.jsonl"
        n = anchor.set_real_seats(real_lines, list(range(8 - args.real_seats, 8)), REAL_MIN)
        print(json.dumps({"real players": n}), flush=True)
    tiers = {k: [] for k in lobbies}
    for k, a in lobbies.items():  # the boards of TIER_TURN, for tier8_*
        level = args.level_seats if k == "self" else 0
        a.set_comps(json.dumps([dict(LEVEL, weight=args.level_weight)] * level + [None] * (8 - level)), [TIER_TURN])
    league_games = int(args.games * args.league)
    buf = Buffer(L, args.buffer, args.value_per_seat)
    fresh = Fresh(per_seat=args.fresh_per_seat)
    human = Human(args.human) if args.human else None
    ref = None
    if args.ref:
        ref = Net(L, d=args.d, layers=args.layers, text=np.load(args.text) if args.text else None).to(dev).eval()
        ref.load_state_dict(torch.load(args.ref, map_location=dev, weights_only=False)["net"])
    log = open(run / "log.jsonl", "a")
    opponent = pick_opponent()
    decisions = trained = owed = skipped = 0
    base_lr = args.lr
    t0 = time.time()
    acc = {"pl": 0.0, "vl": 0.0, "dl": 0.0, "tl": 0.0, "n": 0, "vn": 0.0, "tn": 0.0, "nn": 0, "vf": 0.0, "fn": 0}
    print(json.dumps({"start": step, "params": sum(p.numel() for p in net.parameters()), "pool": len(pool)}), flush=True)
    # Imitation first (a fresh run): the engine's bots play whole lobbies with no network, fast, and
    # their decisions become samples, so the policy starts at the bots' level and the value head
    # learns from many games before self-play's few.
    teacher = (tcarena.Arena(args.games, args.seed + 1, LIVE_RULES, bots=list(range(8)), phases=[], record=args.teach_record,
                             threads=args.threads, teach=True) if args.imitate and step == 0 else None)
    # During self-play, lobbies the network plays by its policy alone add value samples: many cheap
    # games keep the value head judging positions rather than recognizing games. (Bot lobbies did
    # this until 2026-12-18; their sharp choices also held the policy at the bots' own: it chose
    # as the bot did in 99% of their positions after 190k updates.)
    valuers = [tcarena.Arena(g, args.seed + k, LIVE_RULES, bots=bots, phases=[], record=args.value_record,
                             threads=args.threads, value_only=True)
               for k, g, bots in ((2, args.value_games, []), (3, args.value_bot_games, [4, 5, 6, 7])) if g]
    while True:
        net.eval()
        if teacher is not None and decisions < args.imitate:
            t = time.perf_counter()
            teacher.roots()
            teacher.commit()
            t = tick("bots", t)
            rows = buf.add(teacher.take_samples())
            decisions += len(rows)
            owed += len(rows)  # plenty of games: each sample once
        else:
            teacher = None
            n = act(arena, (play_fn, opponent), L, dev, league_games if opponent else 0)
            if anchor is not None:
                n += act(anchor, (play_fn, None), L, dev)
            decisions += n
            owed += n * args.replay
            before, tv = dict(SPENT), time.perf_counter()  # the value lobbies' time on a key of its own
            for v in valuers:
                for _ in range(args.value_rounds):
                    act(v, (play_fn, None), L, dev)
            SPENT.clear()
            SPENT.update(before)
            t = tick("value", tv)
            for v in valuers:
                fresh.add(v.take_samples())
            rows = buf.add(arena.take_samples())
            if anchor is not None:
                rows = np.concatenate([rows, buf.add(anchor.take_samples())])
            for k, a in lobbies.items():
                a.take_finals()
                tiers[k] += [t for m in a.take_marks() for seats in m for t, _ in seats]
        if buf.n >= 50_000 and len(rows):  # value loss on samples not trained on yet: what generalizes
            f, c, _, _, place, _, ret, _ = buf.batch(0, dev, rows[np.random.permutation(len(rows))[:1024]])
            with torch.inference_mode(), torch.autocast("cuda", torch.bfloat16):
                v = net(f, c)[1].float()
                acc["vn"] += F.cross_entropy(v, place).item()
                acc["tn"] += F.mse_loss(expected_utility(v), ret).item()
                acc["nn"] += 1
        t = tick("buffer", t)
        if buf.n < 50_000:
            continue
        net.train()
        while trained < owed:  # keep the replay ratio (of the arena's samples)
            h = int(args.batch * args.human_frac) if human is not None and len(human.train.get("action", ())) else 0
            parts = [buf.batch(args.batch - h, dev)]
            fr = fresh.take(args.value_batch, dev) if args.value_batch else None
            if fr is not None:  # rows [args.batch - h, args.batch - h + value_batch)
                parts.append(fr)
            if h:  # the last h rows
                parts.append((*human.batch(h, dev), torch.ones(h, device=dev)))
            f, c, m, pol, place, dmg, ret, vk = (torch.cat(x) for x in zip(*parts)) if len(parts) > 1 else parts[0]
            with torch.autocast("cuda", torch.bfloat16):
                logits, v, d = train_fn(f, c)
            z = logits.float().masked_fill(~m, -1e9)
            lse = torch.logsumexp(z, -1)
            has = (pol.sum(-1) > 0.5).float()  # the value-only samples have no policy target
            pl = -((pol * (z - lse[:, None])).sum(-1) * has).sum() / has.sum().clamp(min=1)
            # The placement loss on the samples Buffer marked (a few per game and seat; all of the
            # bots' while imitating).
            keep = torch.ones_like(vk) if teacher else vk.clone()
            # Real games (the batch's last h rows) all teach the value, --human-value times as much:
            # what the value learns from bots and self-play is too hopeful in real lobbies.
            tw = torch.ones_like(keep)
            if h:
                keep[-h:] = args.human_value
                tw[-h:] = args.human_value
            vl = (F.cross_entropy(v.float(), place, reduction="none", label_smoothing=args.place_smoothing) * keep).sum() / keep.sum().clamp(min=1)
            if fr is not None:
                lo = args.batch - h
                vf = F.cross_entropy(v[lo:lo + args.value_batch].float().detach(), place[lo:lo + args.value_batch])
            # Damage and the TD(lambda) target for the expected utility, on every sample: they differ
            # from turn to turn and from position to position within a game, so they cannot be met by
            # recognizing the game.
            dl = (F.cross_entropy(d.float(), dmg, reduction="none") * tw).sum() / tw.sum()
            tl = ((expected_utility(v.float()) - ret) ** 2 * tw).sum() / tw.sum()
            # z-loss (PaLM): keeps the policy's logits from growing without bound on sharp targets.
            loss = pl + vl + args.aux * dl + args.td * tl + 1e-4 * (lse ** 2).mean()
            for o in opts:
                o.zero_grad(set_to_none=True)
                for g in o.param_groups:
                    g["lr"] = base_lr * min(1.0, (step + 1) / args.warmup)
            trained += args.batch - h
            if not torch.isfinite(loss):  # a bad batch: skip it rather than poison the weights
                skipped += 1
                continue
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            for o in opts:
                o.step()
            step += 1
            if fr is not None:
                acc["vf"] += vf.item()
                acc["fn"] += 1
            if step % 50 == 0:
                acc["pl"] += pl.item()
                acc["vl"] += vl.item()
                acc["dl"] += dl.item()
                acc["tl"] += tl.item()
                acc["n"] += 1
            if step % args.eval_every == 0:
                t = tick("train", t)
                net.eval()
                boards = Path(args.human) / "boards.jsonl" if args.human else None
                # The same games every time: with a new seed per evaluation vs_real moved 0.03 by the seed
                # alone, as much as 36k steps of training moved it (2026-12-18), and a trend could not be read.
                place_mean, top4, real = evaluate(play_fn, L, dev, args.eval_games, EVAL_SEED,
                                                  boards.read_text() if boards and boards.exists() else None)
                s_mean, s_top4, _ = evaluate(play_fn, L, dev, args.eval_games, EVAL_SEED, phases=phases, c_q=args.c_q,
                                             depth=args.depth)
                real.update({"vs_bots_search_place": s_mean, "vs_bots_search_top4": s_top4})
                if real_late:
                    _, _, late = evaluate(play_fn, L, dev, args.eval_games // 2, EVAL_SEED, real_late)
                    real.update({"vs_real_late": late.get("vs_real"), "vs_real_late_n": late.get("vs_real_n")})
                if ref is not None:
                    r_mean, r_se = evaluate_ref(play_fn, ref, L, dev, args.ref_games, EVAL_SEED, phases, args.c_q,
                                                (args.depth, args.depth))
                    real.update({"vs_ref_place": round(r_mean, 4), "vs_ref_se": round(r_se, 4)})
                r_mean, r_se = evaluate_ref(play_fn, Raw(play_fn), L, dev, args.ref_games, EVAL_SEED, phases, args.c_q,
                                            (args.depth, 0))
                real.update({"vs_raw_place": round(r_mean, 4), "vs_raw_se": round(r_se, 4)})
                if human is not None:
                    real.update(human.evaluate(net, dev))
                    human.reload()
                t = tick("eval", t)
                dt = time.time() - t0
                rec = {"step": step, "time": round(dt), "decisions": decisions, "dec_per_s": round(decisions / dt),
                       **{k: round(acc[k] / max(acc["n"], 1), 4) for k in ("pl", "vl", "dl", "tl")},
                       "vl_new": round(acc["vn"] / max(acc["nn"], 1), 4), "tl_new": round(acc["tn"] / max(acc["nn"], 1), 4),
                       "vl_fresh": round(acc["vf"] / max(acc["fn"], 1), 4), "fresh_steps": acc["fn"], **fresh.stats(),
                       "vs_bots_place": place_mean, "vs_bots_top4": top4, **real, "stuck": arena.stuck,
                       "lr": base_lr, "c_q": args.c_q, "skipped": skipped,
                       "spent": {k: round(v / sum(SPENT.values()), 3) for k, v in SPENT.items()},
                       "phase": "imitate" if teacher else "self-play", "turn": round(arena.mean_turn, 1), "games": len(arena.take_placements()),
                       **{f"tier{TIER_TURN}_{k}": round(float(np.mean(v)), 2) if v else None for k, v in tiers.items()},
                       **recent_stats(buf)}
                if anchor is not None:
                    anchor.take_placements()
                tiers = {k: [] for k in lobbies}
                SPENT.clear()
                print(json.dumps(rec), flush=True)
                log.write(json.dumps(rec) + "\n")
                log.flush()
                acc = {"pl": 0.0, "vl": 0.0, "dl": 0.0, "tl": 0.0, "n": 0, "vn": 0.0, "tn": 0.0, "nn": 0, "vf": 0.0, "fn": 0}
                state = {"net": net.state_dict(), "step": step, "args": vars(args)}
                torch.save(state, ckpt)
                torch.save(net.state_dict(), run / "pool" / f"{step:08d}.pt")
                if (run / "adopt.json").exists():  # population-based training (tcai.pbt): a better run's weights
                    hp = json.loads((run / "adopt.json").read_text())
                    net.load_state_dict(torch.load(run / "adopt.pt", map_location=dev))
                    base_lr = hp["lr"]
                    arena.c_q = args.c_q = hp["c_q"]
                    (run / "adopt.json").unlink()
                    log.write(json.dumps({"step": step, "adopted": hp}) + "\n")
                    log.flush()
                pool = sorted((run / "pool").glob("*.pt"))
                for old_ckpt in pool[:-args.pool]:
                    old_ckpt.unlink()
                pool = pool[-args.pool:]
                opponent = pick_opponent()
                net.train()
        tick("train", t)


if __name__ == "__main__":
    main()
