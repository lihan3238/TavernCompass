"""Guides checked before players follow them: plain mistakes by rule, and whether the core cards do
anything together by playing them.

  python -m tcai.audit CHECKPOINT OUT.jsonl [--guides DIR] [--only NAME...] [--games 512]

By playing: on turn 9 a seat is given tavern tier 6 and the core cards in hand and nothing else, and the network plays
on by the guide (set_deals) against seven real players' boards. The other
half of the games deal decoys: for each core card another of its tier and tribes, played by the same
bias. `gain` is how many places the core finishes above its decoys. This asks what the cards are worth
once held, not whether the network can collect them (it can not, tcai.comps), so an unusual comp is not
marked down for being hard to put together.

Verdicts, lenient on purpose:
- "bad": a plain mistake. Under two core cards, half the core out of the pool, or the core worse than its
  decoys (by WORSE places, or by two standard errors) when under PROVEN real players ever held half of it.
  Real games come first: the network plays some comps badly (亡灵挤爆, Deathrattle loops: 0.4 places
  below its decoys, and seven real players who had it placed 2.6 on average), so its word alone never
  makes a guide bad.
- "check": worth a look, never blocked for it: most of the core of tribes the guide does not name, all
  of its core in other guides too, nobody of the real boards ever
  held half its core, or a gain below zero.
- "ok": the rest.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from taverncompass import cards  # noqa: E402
from taverncompass.guides import GuideBook, outside, review  # noqa: E402
from taverncompass.sim import comp_request  # noqa: E402

TURN, TIER = 9, 6
DECOYS = 32  # sets of them a guide is compared with
WORSE = 0.3
PROVEN = 2


def pool() -> dict:
    """name -> (tier, tribes) of the minions a solo tavern can offer."""
    return {name: (tier, frozenset(races or ())) for _c, name, kind, tier, races, duos in cards.pool()
            if kind == "MINION" and tier and not duos}


def by_rule(comp, others) -> tuple[list, list]:
    """(mistakes, things to look at) that need no play."""
    bad, look = review(comp)
    shared = {n for o in others if o.name != comp.name for n in o.core}
    if comp.core and set(comp.core) <= shared:
        look.append("没有自己独有的核心")
    return bad, look


def decoys(comp, minions, rng) -> list:
    """Each core card's stand-in: another minion of its tier and tribes (of its tier and the guide's, or
    of no tribe, when there is none; then any of its tier)."""
    out: list = []
    for n in comp.core:
        tier, tribes = minions[n]
        free = [m for m in minions if m not in comp.core and m not in out]
        same = [m for m in free if minions[m] == (tier, tribes)]
        near = [m for m in free if minions[m][0] == tier and (not minions[m][1] or minions[m][1] & set(comp.tribes))]
        out.append(rng.choice(same if len(same) > 1 else near or same or [m for m in free if minions[m][0] == tier]))
    return out


def play(fn, L, dev, comp, minions, games: int, seed: int, rows: str) -> dict:
    import tcarena

    from . import train as T
    from .ppo import REAL_MIN, act
    rng, ids = random.Random(seed), cards.ids_by_name()
    req = comp_request(comp)
    real = dict(req, core=[ids[n] for n in comp.core])
    deals = [real if k % 2 == 0 else dict(real, core=[ids[n] for n in decoys(comp, minions, rng)], support=[], early=[])
             for k in range(2 * DECOYS)]
    rules = json.loads(T.LIVE_RULES)
    far = {t for n in outside(comp) for t in list(minions[n][1])[:1]}
    rules["lobby_types"] = sorted({t for t in comp.tribes if t != "ALL"} | far)[:5]
    a = tcarena.Arena(games, seed, json.dumps(rules), phases=[], explore=False, record=0.0)
    a.set_real_seats(rows, list(range(1, 8)), REAL_MIN)
    a.set_book("[]", json.dumps(comp_request(None)))
    unknown = a.set_deals(json.dumps(deals), TURN, TIER)
    got = defaultdict(list)
    while sum(map(len, got.values())) < games:
        act(a, (fn, None), L, dev)
        for p, d in zip(a.take_placements(), a.take_dealt()):
            if d is not None:
                got[d].append(p[0])
    mine = np.array([x for d, v in got.items() if d % 2 == 0 for x in v], float)
    sets = np.array([np.mean(v) for d, v in got.items() if d % 2])
    return {"place": round(float(mine.mean()), 2), "decoys": round(float(sets.mean()), 2),
            "gain": round(float(sets.mean() - mine.mean()), 2),
            "se": round(float(np.hypot(mine.std() / len(mine) ** 0.5, sets.std() / len(sets) ** 0.5)), 2),
            "above": round(float((sets > mine.mean()).mean()), 2), "unknown": sorted(set(unknown))}


def held(comp, boards) -> int:
    """Real players who held half its core (two cards at least) from turn 9 on."""
    need = max(2, len(comp.core) / 2)
    return sum(any(len(set(comp.core) & b) >= need for b in v) for v in boards.values())


def main():
    from .comps import load
    from .ppo import harder, real_boards
    import tcarena
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint")
    ap.add_argument("out")
    ap.add_argument("--guides", default=str(ROOT / "guides"))
    ap.add_argument("--only", nargs="*", default=None, help="comp names or ids")
    ap.add_argument("--part", default="0/1", help="i/n: every n-th guide from the i-th, to run several at once")
    ap.add_argument("--games", type=int, default=512)
    ap.add_argument("--scale", type=float, default=1, help="the real players' late stats, times this")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--text", default=str(ROOT / "ai/runs/cardtext.npy"))
    ap.add_argument("--human", default=str(Path.home() / ".local/share/taverncompass/human"))
    ap.add_argument("--gpu-mem", type=float, default=0.25)
    args = ap.parse_args()
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L = tcarena.layout()
    fn = torch.compile(load(args.checkpoint, L, "cuda", np.load(args.text)), mode="reduce-overhead")
    train, _, everyone, _ = real_boards(args.human)
    rows = harder(train, [args.scale])
    boards = defaultdict(list)
    for r in map(json.loads, everyone.splitlines()):
        if r["turn"] >= 9:
            boards[r["who"]].append({cards.name_of(m["card"]) for m in r["side"].get("minions", [])})
    book = GuideBook(Path(args.guides), builtin=ROOT / "guides")
    book.refresh()
    minions, tally = pool(), Counter()
    i, n = map(int, args.part.split("/"))
    with open(args.out, "a", encoding="utf-8") as out:
        for c in [c for c in book.everything if args.only is None or {c.name, c.id} & set(args.only)][i::n]:
            bad, look = by_rule(c, book.everything)
            r = {"name": c.name, "id": c.id, "file": c.file, "core": c.core, "held": held(c, boards)}
            if c.core and all(n in minions for n in c.core):
                r.update(play(fn, L, "cuda", c, minions, args.games, args.seed, rows))
                if r["gain"] < -min(WORSE, 2 * r["se"]):
                    (bad if r["held"] < PROVEN else look).append("AI 打下来核心不如同星级的随机卡")
                elif r["gain"] < 0:
                    look.append("AI 打下来核心没有比随机卡好")
            if not r["held"]:
                look.append("实战没人走成")
            r["verdict"] = "bad" if bad else "check" if look else "ok"
            r["why"] = bad + look
            tally[r["verdict"]] += 1
            print(json.dumps(r, ensure_ascii=False), file=out, flush=True)
            print(f"{r['verdict']:5s} {c.name}  {r.get('gain')}±{r.get('se')}  {'；'.join(r['why'])}", flush=True)
    print(dict(tally))


if __name__ == "__main__":
    main()
