#!/usr/bin/env python3
"""Measure the refresh odds (taverncompass/pool.py) against the shops the game really showed.

Replays Power.log files (plain or .gz). Every time new minions appear in the shop together (a
refresh, a new turn, or a card effect), it records what our model predicts for that draw and
what came. Draws can be appended to a JSON-lines file, so evidence piles up over many games:
  python3 tools/pooleval.py LOG [LOG...] [--append draws.jsonl] [--report draws.jsonl]

The report checks the model two ways:
  - by tier: copies drawn from each tavern tier vs the model's expectation (n * share of the
    copies left). A wrong copy count or tier weighting shows up here first;
  - calibration: for every minion that could have come, the predicted chance it shows vs how
    often it did, by bucket.
It also lists drawn minions the model says cannot come (above your tier, absent tribe, not in
the pool): rule changes after a patch, or card effects.
The model is fed the lobby's tribes as known at the end of the game (what the overlay reads from
game memory at the hero choice).
"""
import argparse
import copy
import gzip
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taverncompass import cards, pool  # noqa: E402
from taverncompass import events as ev  # noqa: E402
from taverncompass.game import REROLL, Tracker  # noqa: E402


def lines_of(path: Path) -> list[str]:
    data = gzip.open(path).read() if path.suffix == ".gz" else path.read_bytes()
    return data.decode("utf-8", "replace").splitlines(keepends=True)


def folder_of(path: Path) -> str:
    return path.parent.name if path.parent.name.startswith("Hearthstone_") else "Hearthstone_2026_12_14_00_00_00"


def final_tribes(lines, folder) -> dict[str, list[str]]:
    t = Tracker()
    t.set_log_path(folder)
    events = t.feed_lines(lines) + t.close()
    return {e.game.game_seed: list(e.game.lobby_races) for e in events if isinstance(e, ev.GameEnded)}


def draws_of(path: Path):
    """Yield one dict per group of shop minions that appeared at the same moment, with the game
    state as it was when the group began."""
    lines = lines_of(path)
    folder = folder_of(path)
    tribes = final_tribes(lines, folder)
    t = Tracker()
    t.set_log_path(folder)
    seen: set[int] = set()
    group, group_ts = None, None  # the open group: (state, names)
    rerolled, last_turn = False, None
    for line in lines:
        ts = line[2:18] if line[:2] in ("D ", "I ", "W ", "E ") else None
        if REROLL in line and "BLOCK_START" in line and "BlockType=PLAY" in line:
            rerolled = True
        t.feed(line)
        g = t.parser.game
        bg = t.game
        if group is not None and (ts != group_ts or bg is None or bg.game_seed != group[0]["seed"]):
            if group[0]["seed"] in tribes:
                yield record(group[0], tribes[group[0]["seed"]], group[1])
            group = None
        if bg is None or bg.finished or not t._shop_phase(g):
            continue
        pid = str(g.local_player_id)
        new = [e for eid, e in t._minions.items() if eid not in seen and e.tag("CARDTYPE") == "MINION"
               and e.tag("ZONE") == "PLAY" and e.tag("CONTROLLER") != pid]
        if not new:
            continue
        if group is None:
            why = "reroll" if rerolled else "turn" if (bg.game_seed, bg.turn) != last_turn else "other"
            rerolled, last_turn = False, (bg.game_seed, bg.turn)
            state = {"seed": bg.game_seed, "build": bg.build, "game_type": bg.game_type, "turn": bg.turn,
                     "tier": bg.tier, "owned": list(bg.owned), "golden": list(bg.golden), "merged": list(bg.merged),
                     "opponents": copy.deepcopy(bg.opponents), "why": why}
            group, group_ts = (state, []), ts
        for e in new:
            seen.add(e.id)
            group[1].append(e.name or g.card_names.get(e.card_id, "") or cards.name_of(e.card_id))
    if group is not None and group[0]["seed"] in tribes:
        yield record(group[0], tribes[group[0]["seed"]], group[1])


def record(st: dict, tribes, drawn) -> dict:
    """What the model expects of a draw of len(drawn) minions in state `st`, and what came."""
    game = SimpleNamespace(lobby_races=tribes, duos="DUO" in (st["game_type"] or ""), tier=st["tier"], owned=st["owned"],
                           golden=st["golden"], merged=st["merged"],
                           opponents=st["opponents"])
    left = pool._left(game)
    offered = pool.offered(game)
    total = sum(left.values())
    n = len(drawn)
    by_tier: dict[int, int] = defaultdict(int)
    for name, c in left.items():
        by_tier[offered[name][0]] += c
    probs = {name: 1 - pool._none_shown(left, [name], n) for name, c in left.items() if c}
    return {"seed": st["seed"], "build": st["build"], "turn": st["turn"], "tier": st["tier"], "why": st["why"],
            "drawn": drawn,
            "total": total, "left_by_tier": dict(by_tier), "probs": {k: round(v, 5) for k, v in probs.items()},
            "outside": [d for d in drawn if d not in left]}


def report(rows: list[dict]) -> None:
    if not rows:
        return print("no draws")
    use = [r for r in rows if r["why"] in ("reroll", "turn") and 2 <= len(r["drawn"]) <= pool.SHOP_MINIONS.get(r["tier"], 6)]
    kinds = Counter(r["why"] for r in rows)
    games = len({r["seed"] for r in rows})
    print(f"{len(rows)} draws in {games} games ({dict(kinds)}); judged: {len(use)} refreshes and new turns"
          f" of 2 minions up to the shop's size, {sum(len(r['drawn']) for r in use)} minions")
    tiers = cards.tier_by_name()
    print("by tier: drawn vs expected (n x share of the copies left)")
    obs, exp = Counter(), Counter()
    for r in use:
        n, total = len(r["drawn"]), r["total"]
        for t, c in r["left_by_tier"].items():
            exp[int(t)] += n * c / total if total else 0
        for d in r["drawn"]:
            if d in r["probs"]:
                obs[tiers.get(d, 0)] += 1
    chi = 0.0
    for t in sorted(exp):
        e = exp[t]
        chi += (obs[t] - e) ** 2 / e if e else 0
        print(f"  tier {t}: {obs[t]:>5} vs {e:7.1f}  ({obs[t] / e:.2f}x)" if e else f"  tier {t}: {obs[t]} vs 0")
    print(f"  chi-square {chi:.1f} on {max(len(exp) - 1, 1)} degrees of freedom"
          " (about the degrees of freedom when the model fits; above ~3x that is suspicious)")
    print("calibration: minions a draw could show, by predicted chance -> how often they came")
    bins = [0, .01, .02, .03, .05, .08, .12, .2, 1.01]
    acc = defaultdict(lambda: [0, 0.0, 0])  # count, sum of p, hits
    brier = 0.0
    m = 0
    for r in use:
        drawn = set(r["drawn"])
        for name, p in r["probs"].items():
            hit = name in drawn
            b = next(i for i in range(len(bins) - 1) if bins[i] <= p < bins[i + 1])
            a = acc[b]
            a[0] += 1
            a[1] += p
            a[2] += hit
            brier += (p - hit) ** 2
            m += 1
    for b in sorted(acc):
        n, sp, h = acc[b]
        mean, rate = sp / n, h / n
        se = math.sqrt(mean * (1 - mean) / n) if n else 0
        flag = "  <- off by more than 3 standard errors" if se and abs(rate - mean) > 3 * se else ""
        print(f"  {bins[b]:.0%}-{min(bins[b + 1], 1):.0%}: {n:>6} cases, predicted {mean:6.2%}, came {rate:6.2%}{flag}")
    print(f"  Brier {brier / m:.5f} over {m} cases")
    outside = Counter(d for r in use for d in r["outside"])
    effects = sum(len(r["drawn"]) for r in rows if r not in use)
    print(f"minions from card effects and partial draws, not judged: {effects}")
    if outside:
        print("drawn by a refresh but outside the model (above tier, absent tribe, not in the pool):")
        for name, k in outside.most_common(20):
            print(f"  {name} x{k} (tier {tiers.get(name, '?')})")
    builds = Counter(r["build"] for r in rows)
    print("builds:", dict(builds))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="*")
    ap.add_argument("--append", help="add this run's draws to a JSON-lines file (skips games already in it)")
    ap.add_argument("--report", help="report on every draw in this JSON-lines file (after appending)")
    args = ap.parse_args()
    known = set()
    if args.append and Path(args.append).exists():
        known = {json.loads(line)["seed"] for line in open(args.append, encoding="utf-8")}
    rows = []
    for log in args.logs:
        rows += [r for r in draws_of(Path(log)) if r["seed"] not in known]
    if args.append and rows:
        with open(args.append, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    if args.report:
        rows = [json.loads(line) for line in open(args.report, encoding="utf-8")]
    report(rows)


if __name__ == "__main__":
    main()
