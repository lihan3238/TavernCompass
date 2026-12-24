#!/usr/bin/env python3
"""How games go when the advice is followed: for each kept real game, how often what the player did is
what the network would do first (at up to 40 of its decisions from turn 3 on), and the place.

  python3 tools/followed.py NETWORK.safetensors [LOG.log.gz ...]    (all kept games without logs)

The simulated games only say how the network does among the arena's opponents; this is what it is for.
Needs sim/ built (cargo build --release). About a minute for 60 games."""
from __future__ import annotations

import random
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import enginecheck  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402

ASK, FOLLOWED, WORKERS = 40, 0.6, 7


def same(best: dict, did: dict) -> bool:
    if best["kind"] != did["k"] and (best["kind"], did["k"]) != ("magnetize", "play"):
        return False
    return best["kind"] in ("refresh", "upgrade", "freeze", "end") or None in (best.get("i"), did.get("i")) or best["i"] == did["i"]


def agreement(sim: Simulator, net: str, t: dict) -> tuple[int, int]:
    pairs = [(s, d["a"]) for s, d in zip(trace.states(t), t["decisions"]) if s["turn"] >= 3]
    hits = n = 0
    for s, did in random.Random(1).sample(pairs, min(ASK, len(pairs))):
        r = sim.ask({"advise": s, "net": net, "ms": 25, "seed": 1})
        if r.get("best"):
            hits, n = hits + same(r["best"], did), n + 1
    return hits, n


def main() -> None:
    net, logs = str(Path(sys.argv[1]).resolve()), [Path(x) for x in sys.argv[2:]]
    games = [(p, t) for p in logs or sorted((enginecheck.HOME / "games").rglob("*.log.gz")) for _, t in enginecheck.games(p) if t["place"]]
    sims = [Simulator(ROOT / "sim/target/release/bgsim") for _ in range(WORKERS)]
    with ThreadPoolExecutor(WORKERS) as ex:
        parts = list(ex.map(lambda k: [(p, t["place"], *agreement(sims[k], net, t)) for p, t in games[k::WORKERS]], range(WORKERS)))
    rows = sorted(((h / n, place, p) for part in parts for p, place, h, n in part if n >= ASK // 2), key=lambda r: r[0])
    for share, place, p in rows:
        if share >= FOLLOWED or logs:
            print(f"{p.parent.name}/{p.name}: {share:.0%} as advised, place {place}")
    for name, places in (("followed", [r[1] for r in rows if r[0] >= FOLLOWED]), ("not", [r[1] for r in rows if r[0] < FOLLOWED])):
        if places:
            se = statistics.stdev(places) / len(places) ** 0.5 if len(places) > 1 else float("nan")
            print(f"{name}: {len(places)} games, place {statistics.mean(places):.2f} ± {se:.2f}, top four {sum(p <= 4 for p in places) / len(places):.0%}")


if __name__ == "__main__":
    main()
