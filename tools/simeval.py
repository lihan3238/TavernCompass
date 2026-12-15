#!/usr/bin/env python3
"""Measure the combat simulator against real fights.

Replays Power.log files (plain or .gz), takes every combat's recorded input and real outcome,
asks bgsim for odds, and prints how well they match:
  python3 tools/simeval.py --exe sim/target/release/bgsim LOG [LOG...]
Per fight: turn, P(win/tie/loss), what happened, P(what happened). Summary: hit rate of the
most likely outcome, mean probability given to what happened, Brier score, calibration.
"""
import argparse
import gzip
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taverncompass import events as ev  # noqa: E402
from taverncompass.game import Tracker  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402


def games_of(path: Path):
    data = gzip.open(path).read() if path.suffix == ".gz" else path.read_bytes()
    t = Tracker()
    t.set_log_path(path.parent.name if path.parent.name.startswith("Hearthstone_") else "Hearthstone_2026_12_14_00_00_00")
    events = t.feed_lines(data.decode("utf-8", "replace").splitlines(keepends=True)) + t.close()
    return [e.game for e in events if isinstance(e, ev.GameEnded)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default="sim/target/release/bgsim")
    ap.add_argument("-n", type=int, default=2000)
    ap.add_argument("logs", nargs="+")
    args = ap.parse_args()
    sim = Simulator(Path(args.exe))
    rows, unknown, unmatched = [], Counter(), Counter()
    for log in args.logs:
        for g in games_of(Path(log)):
            for turn, c in g.combats.items():
                if c["result"] is None:
                    continue
                o = sim.combat(c, n=args.n)
                unknown.update(o.unknown)
                unmatched.update(o.unmatched)
                p = {"W": o.win, "T": o.tie, "L": o.loss}
                rows.append((g.game_seed, turn, p, c["result"], o))
                best = max(p, key=p.get)
                print(f"{g.game_seed} T{turn:>2} {len(c['sides'][0]['minions'])}v{len(c['sides'][1]['minions'])}"
                      f"  W{o.win:5.0%} T{o.tie:4.0%} L{o.loss:5.0%}  real {c['result']}  P={p[c['result']]:4.0%}"
                      f"{'' if best == c['result'] else '  <- miss'}"
                      f"{'  unknown ' + ','.join(o.unknown) if o.unknown else ''}")
    sim.close()
    n = len(rows)
    if not n:
        return print("no combats")
    hit = sum(max(p, key=p.get) == r for _, _, p, r, _ in rows)
    mean_p = sum(p[r] for _, _, p, r, _ in rows) / n
    brier = sum(sum((p[k] - (k == r)) ** 2 for k in "WTL") for _, _, p, r, _ in rows) / n
    logloss = -sum(math.log(max(p[r], 1e-3)) for _, _, p, r, _ in rows) / n
    print(f"\n{n} fights: most likely outcome right {hit}/{n} ({hit / n:.0%}), mean P(real) {mean_p:.2f}, "
          f"Brier {brier:.3f}, log loss {logloss:.2f}")
    print("calibration of P(win): bucket -> fights, real win rate")
    for lo in (0, .2, .4, .6, .8):
        b = [r for _, _, p, r, _ in rows if lo <= p["W"] < lo + .2 + (lo == .8)]
        if b:
            print(f"  {lo:.0%}-{lo + .2:.0%}: {len(b):>3}  {sum(r == 'W' for r in b) / len(b):.0%}")
    if unknown:
        print("cards the engine lacks:", dict(unknown))
    if unmatched:
        print("cards run with printed numbers (no counter matches the log):", dict(unmatched))


if __name__ == "__main__":
    main()
