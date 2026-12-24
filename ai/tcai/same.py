"""Whether two builds of the arena play the same games: what a change made only for speed has to show.

  PYTHONPATH=BUILD:.:.. python3 -m tcai.same [SEED ...]        for both builds; every line must agree

A fixed rule that looks at each position alone answers, in lobbies of the network's seats and among real players,
and every sample of the games that end goes into a digest, in order: two builds agree byte by byte or they do not
play the same. A network would not do: its answers change in the last digits with the size of the batch."""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import numpy as np

import tcarena
from .lobbies import arenas, bend_of, book_of, real_boards
from .play import Rows

HUMAN = Path.home() / ".local/share/taverncompass/human"
ASKED = 45_000  # decisions of each kind of lobby, about 10 seconds


def rule(floats):
    """Scores and a value for each position, from its own numbers alone."""
    x = np.nan_to_num(floats[:, 100:345].astype(np.float32), nan=0, posinf=1, neginf=1)
    z = np.sin(x * 7 + np.arange(x.shape[1], dtype=np.float32) * 0.37) * 1.5
    z[:, 16:23] -= 2.5  # sells less, ends the turn less: games that go somewhere
    z[:, 0] -= 1
    z[:, 2] -= 2
    return z.astype(np.float32), np.sin(floats[:, 0].astype(np.float32)) * 0.5


def digests(a, L):
    rows, sums, asked, ends = Rows(ASKED, L), {}, 0, []
    raw = lambda x: x.view(np.uint8)  # noqa: E731
    while asked < ASKED:
        n = a.ask([])["n"]
        at, floats, cards = np.arange(n, dtype=np.int64), np.zeros((n, L["OBS_FLOATS"]), np.float16), np.zeros((n, L["OBS_CARDS"]), np.int16)
        a.fill(raw(at), raw(floats), raw(cards))
        scores, values = rule(floats)
        a.play(raw(at), raw(scores), raw(values))
        asked += n
        if m := a.finished():
            rows.clear()
            a.take(rows.bytes, rows.reserve(m, a, None))
            for k in rows.bytes:
                sums.setdefault(k, hashlib.sha256()).update(rows[k].tobytes())
        ends += [(bytes(p), str(x)) for p, x in zip(a.take_placements(), a.take_marks())]
    return asked, len(ends), {k: v.hexdigest()[:8] for k, v in sums.items()}, hashlib.sha256(str(ends).encode()).hexdigest()[:8]


def main():
    L, lines = tcarena.layout(), real_boards(HUMAN)[0]
    for seed in map(int, sys.argv[1:] or (5, 6)):
        for kind, (a,) in arenas(lines, bend_of(HUMAN), book_of("../guides"), games=24, real_games=96, groups=1, seed=seed).items():
            a.set_marks([8, 10])
            print(seed, kind, *digests(a, L), flush=True)
    sys.stdout.flush()
    os._exit(0)  # the arena's threads need no goodbye


if __name__ == "__main__":
    main()
