"""Games played by networks: arenas (ai/arena) in groups that take turns, so that neither the processor
nor the graphics card waits for the other. While a network answers one group, the games of the others go
on; the arenas write what they see straight into memory the card reads from, and read the answers there."""
from __future__ import annotations

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import torch
import torch.nn.functional as F

from .model import N_TOKENS, UTILITY

ROWS = (64, 256)  # rows to a pass when playing: larger ones are no faster a row
TOKENS = (24, 32, N_TOKENS)  # tokens to a pass: few shapes, each is a compilation
F16_MAX = 65504.0
SPENT: dict[str, float] = {}  # seconds by part of the loop


def tick(part, t0):
    t = time.perf_counter()
    SPENT[part] = SPENT.get(part, 0.0) + t - t0
    return t


def compiled(module, **kw):
    """`module` compiled anew for each shape it meets: compiled for any shape, PyTorch 2.9 now and then
    dies in its own symbolic algebra."""
    torch._dynamo.config.recompile_limit = 64  # a few networks times ROWS times TOKENS
    return torch.compile(module, dynamic=False, **kw)


def tokens_for(count):
    """The smallest shape that holds rows of up to `count` tokens."""
    return next(t for t in TOKENS if t >= count)


def finite(floats):
    """Observations come in float16, where a number past 65504 (a minion grown past about 655,000 Attack or
    Health) is inf, and one inf turns the network's outputs to NaN. Saturated instead (after symlog the
    difference is small)."""
    return torch.nan_to_num(floats.float(), nan=0.0, posinf=F16_MAX, neginf=-F16_MAX)


def passes(count):
    """How rows with `count` tokens (ascending) go through the network: (first row, rows, tokens) of
    each pass. Only the smallest rows are padded, to `ROWS[0]` of them; first row < 0: the padding."""
    left, out = len(count), []
    for t, below in zip(TOKENS[::-1], (*TOKENS[-2::-1], 0)):
        more = left - int(np.searchsorted(count[:max(left, 0)], below, "right"))  # rows too large for the next shape
        take = -(-more // ROWS[0]) * ROWS[0]
        while take > 0:
            b = max(x for x in ROWS if x <= take)
            left, take = left - b, take - b
            out.append((left, b, t))
    return out


class Answer(torch.nn.Module):
    """A network's answer to a pass of decisions, as the arena sends them: the logits, and how likely each
    place is, with how far a guide will be kept to behind them. All in one graph once compiled: every operation outside one costs the graphics card's driver
    some 15 us under WSL, whatever its size."""

    def __init__(self, net, critic):
        super().__init__()
        self.net, self.critic = net, critic

    def forward(self, floats, cards, tokens):
        floats = finite(floats)
        logits, v, _, heed = self.net(floats, cards.long(), tokens)
        if self.critic:
            v = self.critic(floats, cards.long(), tokens)[1]
        return logits.float(), torch.cat([F.softmax(v.float(), -1), heed.float()[:, None]], 1)


def player(net, critic=None):
    """`net`, compiled to play; the places are `critic`'s if there is one."""
    return compiled(Answer(net, critic), mode="reduce-overhead")


class Group:
    """Arenas that are asked together: `arenas` is [(arena, its league games: the second network plays
    seats 4-7 of so many)]."""

    def __init__(self, arenas, L, present):
        self.arenas, self.L, self.present = arenas, L, present
        self.each = ThreadPoolExecutor(len(arenas)).map  # its arenas work at once: each round of one has a slowest game
        self.room, self.event, self.passes = 0, torch.cuda.Event(), None

    def make_room(self, rows):
        pinned = lambda t, *shape: torch.zeros(self.room, *shape, dtype=t, pin_memory=True)  # noqa: E731
        self.room = rows
        self.floats, self.cards = pinned(torch.float16, self.L["OBS_FLOATS"]), pinned(torch.int16, self.L["OBS_CARDS"])
        self.logits, self.places = pinned(torch.float32, self.L["N_ACTIONS"]), pinned(torch.float32, 9)

    def ask(self):
        """The decisions the group waits for, laid out for the passes they take: each network's, and of
        those the ones with about as many tokens together."""
        asked = list(self.each(lambda a: a[0].ask(self.present), self.arenas))
        num = lambda k, t: [np.frombuffer(r[k], t) for r in asked]  # noqa: E731
        second = [(g < league) & (s >= 4) for g, s, (_, league) in zip(num("game", np.uint32), num("seat", np.uint8), self.arenas)]
        self.learn = [(~x).astype(np.uint8) for x in second]
        second, count = np.concatenate(second), np.concatenate(num("count", np.uint8)) + 2
        self.n, rows, self.passes, end = len(count), np.empty(len(count), np.int64), [], 0
        for k in (0, 1):
            mine = np.flatnonzero(second == k)
            mine = mine[np.argsort(count[mine], kind="stable")]
            for i, b, tokens in passes(count[mine]):
                idx = mine[max(i, 0):i + b]
                rows[idx] = np.arange(end, end + len(idx))
                self.passes.append((k, end, b, tokens))
                end += b
        if end > self.room or not self.room:  # none to answer at all: every game ended before a decision
            self.make_room(end + end // 4 or 1)
        self.end, self.rows = end, np.split(rows, np.cumsum([r["n"] for r in asked])[:-1])
        for (a, _), at in zip(self.arenas, self.rows):
            a.fill(at.view(np.uint8), self.floats.numpy().view(np.uint8), self.cards.numpy().view(np.uint8))
        return self

    @torch.inference_mode()
    def answer(self, nets, dev="cuda"):
        """Sets the networks to work on it; `event` tells when the answers are in."""
        f, c = (x[:self.end].to(dev, non_blocking=True) for x in (self.floats, self.cards))
        with torch.autocast("cuda", torch.bfloat16):
            for k, i, b, tokens in self.passes:
                torch.compiler.cudagraph_mark_step_begin()  # the last pass's outputs are on their way: its memory may go
                logits, places = nets[k](f[i:i + b], c[i:i + b], tokens)
                self.logits[i:i + b].copy_(logits, non_blocking=True)
                self.places[i:i + b].copy_(places, non_blocking=True)
        self.event.record()

    def play(self, into=None):
        """The arenas play the answers, the samples waiting in them moved out first (`into`: the arrays and
        each arena's first row)."""
        if into:
            for (a, _), at in zip(self.arenas, into[1]):
                a.take(into[0], at)
        self.event.synchronize()
        foretold = self.places.numpy()
        values = np.stack([foretold[:, :8] @ UTILITY.numpy(), foretold[:, 8]], 1)
        logits, values = self.logits.numpy().view(np.uint8), values.view(np.uint8)
        list(self.each(lambda a, rows, learn: a[0].play(rows.view(np.uint8), logits, values, learn), self.arenas, self.rows, self.learn))
        return self

    def go_on(self, into):
        return self.play(into).ask()


class Turns:
    """Groups that take turns (each as Group's `arenas`), the networks run on the caller's thread (CUDA graphs
    belong to one)."""

    def __init__(self, groups, net, L):
        present = [(net.cs["board"][0], net.cs["choice"][1]), net.cs["opp"]]
        self.pool = ThreadPoolExecutor(len(groups))
        self.queue = deque((g, self.pool.submit(g.ask)) for g in (Group(x, L, present) for x in groups))

    def step(self, nets, rows=None, done=None):
        """One round of the group whose turn it is: `nets` answer it, and the samples of the games it finished
        before go to `rows` (Rows). `done(group)`, asked while its arenas are at rest: it plays no more."""
        t = time.perf_counter()
        g, asked = self.queue.popleft()
        asked.result()
        t = tick("wait", t)
        if done and done(g):
            return
        into = None
        if rows is not None:
            at = [rows.reserve(a.finished(), self.settle) for a, _ in g.arenas]
            into = rows.bytes, at
        g.answer(nets)
        self.queue.append((g, self.pool.submit(g.go_on, into)))
        tick("net", t)

    def settle(self):
        """Waits until no arena is at work, for whoever wants to ask one something."""
        for _, x in self.queue:
            x.result()


def finish(arenas, net, fns, L):
    """Arenas made with `once` play their games to the end, answered by `fns` (Group.answer): [(placements [lobbies, 8],
    the boards of each lobby's marks, (its tribes, the guide of seat 0))] in the order of `arenas` (as Group's), lobby by lobby."""
    turns = Turns([[x] for x in arenas], net, L)
    out = {id(a): {} for a, _ in arenas}

    def done(g):
        (a, _), = g.arenas
        out[id(a)].update((i, (bytes(p), m, about)) for i, p, m, *about in a.take_games())
        return len(out[id(a)]) == a.lobbies

    while turns.queue:
        turns.step(fns, done=done)
    return [(np.frombuffer(b"".join(x[i][0] for i in sorted(x)), np.uint8).reshape(-1, 8), *([x[i][k] for i in sorted(x)] for k in (1, 2))) for x in out.values()]


class Rows:
    """An iteration's decisions, each arena's samples written into place as its games end: a million are 8 GB,
    and there is no room to hold them twice. `room`: how many to expect."""

    def __init__(self, room, L):
        self.n = 0
        one = {"action": np.uint8, "logp": np.float32, "value": np.float32, "adv": np.float32, "ret": np.float32, "heed": np.float32, "place": np.uint8, "damage": np.uint8, "stray": np.uint8, "tried": np.uint8}
        self.at = {"floats": np.empty((room, L["OBS_FLOATS"]), np.float16), "cards": np.empty((room, L["OBS_CARDS"]), np.int16),
                   "mask": np.empty((room, L["N_ACTIONS"]), bool), "bias": np.empty((room, L["N_ACTIONS"]), np.float16),
                   **{k: np.empty(room, t) for k, t in one.items()}}

    def clear(self):
        self.n = 0

    def release(self):
        """Gives the memory back until samples are written again; no arena may be at it."""
        self.n, self.at = 0, {k: np.empty_like(x) for k, x in self.at.items()}

    def reserve(self, n, settle):
        """The first row for `n` samples that an arena writes later. `settle()` waits for those at it."""
        at, self.n = self.n, self.n + n
        if self.n > len(self.at["action"]):
            settle()
            for k, old in self.at.items():
                self.at[k] = np.empty((self.n + len(old) // 8, *old.shape[1:]), old.dtype)
                self.at[k][:at] = old[:at]
        return at

    @property
    def bytes(self):
        return {k: x.view(np.uint8) for k, x in self.at.items()}

    def __getitem__(self, k):
        return self.at[k][:self.n]
