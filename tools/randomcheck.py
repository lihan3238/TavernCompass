#!/usr/bin/env python3
"""Look for crashes and broken states where real games get to: full hands, cards that wait for a place, boards of stacked
effects. Random actions from a made game's first turn (engine/examples/fuzz.rs) rarely come there.

  python3 tools/randomcheck.py [--each 4] [FILE ...]     (default: the games of this computer, tcai/games.py)
From real positions, the fuller the hand the more of them, every seat plays random legal actions on. An engine that
panics, refuses an action it called legal, or breaks one of its invariants fails. So does one that lacks a card of any
position, or its effect, unless a patch left it behind (patch.py names those): there the overlay shows no advice. And so does a position with more of something than the
engine takes (MOST in sim/src/side.rs): then the limit has to be raised, or a number is misread.
Needs sim/ built (cargo build --release).
"""
from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
import patch  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

STEPS = 300  # about three turns of all eight seats


def play(job: tuple) -> tuple[int, list[str]]:
    lobby, rules, t, each, of, waiting = job
    rng, n, bad = random.Random(lobby), 0, []
    states = trace.states(t)
    picks = rng.choices(range(len(states)), [1 + len(s["hand"]) ** 2 for s in states], k=of)
    sim = Simulator(ROOT / "sim/target/release/bgsim", rules)
    ask = lambda i, steps, seed: sim.ask({"advise": {**states[i], "tribes": t["tribes"]}, "random": steps, "seed": seed}) or {}  # noqa: E731
    for i in range(len(states)):
        got = ask(i, 0, 1)
        bad += [f"{lobby[:8]} decision {i}: lacks {c}" for c in got.get("unknown", []) if c not in waiting]
        bad += [f"{lobby[:8]} decision {i}: {x} (MOST in sim/src/side.rs)" for x in got.get("over", [])]
    for i in picks:
        for seed in range(each):
            got = ask(i, STEPS, 1000 * i + seed)
            n += got.get("actions", 0)
            if got.get("wrong") or got.get("error") == "engine panic":
                bad.append(f"{lobby[:8]} decision {i}, seed {1000 * i + seed}: {got.get('wrong') or got['error']}")
    sim.close()
    return n, bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--positions", type=int, default=20000, help="in all")
    ap.add_argument("--each", type=int, default=1, help="how often to play on from each")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None) if g.rules]
    # What a patch left behind is known to have no effect yet.
    waiting = {v.rules: {i for i, r in v.rows.items() if "stale" in r} for v in patch.load()[1]}
    of = max(1, args.positions // max(len(found), 1))
    with ProcessPoolExecutor(args.jobs) as pool:
        parts = list(pool.map(play, [(g.lobby, g.rules, g.trace, args.each, of, waiting[g.rules]) for g in found]))
    bad = [x for _, b in parts for x in b]
    print(f"{sum(n for n, _ in parts)} random actions from {of * len(found)} positions of {len(found)} games: {len(bad)} went wrong")
    for what, k in Counter(x.split(": ", 1)[1] for x in bad).most_common(20):
        print(f"  {k} times {what}; first {next(x for x in bad if x.endswith(what)).split(': ', 1)[0]}")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
