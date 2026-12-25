#!/usr/bin/env python3
"""Check what engine/ offers and pays against real games: run it with tools/enginecheck.py after every
change of a rule, a pool or what the log gives the simulator.

  python3 tools/offercheck.py [TRACE.json | LOG(.gz) ...] [--rules VERSION]     (default as enginecheck.py)
Each decision of the games is done again in the engine from the logged state, with several seeds:
  not done   the player did it and the engine does not allow it;
  prices     of the Tavern's cards before it;
  gold ...   the numbers after it: one no seed gives is off;
  stats      what the minions of a Refresh have over their print, for those the engine drew too;
             what is off with the few seeds is done again with MANY (a random minion of the Tavern
             gets +10/+10, a spell casts two random others);
  cards      how many are in hand, on board and in the Tavern after it, and the choice that opens;
  pools      cards that real Refreshes had and the engine's never, the reverse, and the rest's chi-squared;
  Discovers  options the engine never gives (beside the share a right model of so few seeds misses), and
             their mean Tier.
A gap is a lead, not a verdict: the log's next state may come before or after what the action set off
(a choice still open, the Timewarp's visit), so look at one before changing a rule.
Looked at and left (2026-12-25): a play from the eleventh place of the hand (a Timewarp card comes to a full
hand; the engine has ten), a Discover from the next opponent's board of now, which we do not see, and one
Refresh of a468984d turn 13 whose +3/+3 came twice, with nothing in the log that says why.
Needs sim/ built (cargo build --release).
"""
from __future__ import annotations

import argparse
import functools
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
from enginecheck import base, name  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

BATCH = 40
MANY = 1500
NUMBERS = {"gold": "Gold", "upgrade": "upgrade price", "free": "free Refreshes", "tier": "Tier"}


def view(s: dict) -> dict:
    """A logged state as bgsim's `offers` shows one."""
    c = s.get("choice")
    return {"gold": s["gold"], "tier": s["me"]["tier"], "upgrade": s.get("upgrade"), "free": s.get("free_refreshes", 0),
            "hand": [base(x["card"]) for x in s["hand"]], "board": [base(x["card"]) for x in s["me"]["minions"]],
            "shop": [[base(x["card"]), x.get("cost"), [x["atk"], x["hp"]] if "atk" in x else None] for x in s["shop"]],
            "choice": [c["kind"], [base(x["card"]) for x in c["options"]]] if c else None}


def check(game: games.Game, seeds: int) -> list[dict]:
    """Its decisions: what was there, what came, what the engine makes of it."""
    lobby, rules, t, _ = game
    sim = Simulator(ROOT / "sim/target/release/bgsim", rules)
    states, items, rows = trace.states(t), [], []
    void = trace.void(t)
    for k, (s, after, d) in enumerate(zip(states, states[1:], t["decisions"])):
        a, c = d["a"], s.get("choice")
        if a["k"] in ("move", "end") or k in void or after["turn"] != s["turn"]:
            continue
        zone = {"play": s["hand"], "activate": s["me"]["minions"], "sell": s["me"]["minions"], "buy": s["shop"]}.get(a["k"], [])
        card = zone[a["i"]].get("card") if a.get("i") is not None and a["i"] < len(zone) else a.get("card")
        if a["k"] == "choose" and c:
            card = "the Timewarp" if c["kind"] == "timewarp" else c.get("source")
        items.append({"state": s, "action": a, "size": len(after["me"]["minions"])})
        rows.append({"game": lobby[:8], "turn": s["turn"], "act": a["k"], "last": t["decisions"][k + 1]["a"]["k"] == "end", "card": base(card or ""), "was": view(s), "real": view(after)})
    for i in range(0, len(items), BATCH):
        for row, r in zip(rows[i:i + BATCH], sim.ask({"replay": items[i:i + BATCH], "seed": 1, "offers": seeds})):
            row["engine"] = r
    # Chance can hide from a few seeds what it gave.
    for row, item in zip(rows, items):
        if "drop" not in row["engine"] and doubtful(row):
            row["engine"] = sim.ask({"replay": [item], "seed": 1, "offers": MANY})[0]
    sim.close()
    return rows


def doubtful(row: dict) -> bool:
    return bool(any(number(k)(row) for k in NUMBERS) or any(count(z)(row) for z in ("hand", "board", "shop")) or choice(row)
                or any(over(r) for r in stats([row], printed())))


@functools.cache
def printed() -> dict:
    """Attack and Health of each minion's print."""
    table_ = json.loads((ROOT / "engine/data/cards.json").read_text(encoding="utf-8"))["cards"]
    return {c["id"]: (c["atk"], c["hp"]) for c in table_ if c["kind"] == "minion"}


def table(title: str, rows: list[dict], off, show: int) -> None:
    """Per action and card, how often `off(row)` finds something (None: not comparable)."""
    n, bad = Counter(), defaultdict(list)
    for r in rows:
        what = off(r)
        if what is None:
            continue
        key = r["act"], "" if r["act"] in ("refresh", "upgrade", "freeze") else r["card"]
        n[key] += 1
        if what:
            bad[key].append((what, r))
    print(f"{title}: {sum(map(len, bad.values()))} of {sum(n.values())} off")
    for key, v in sorted(bad.items(), key=lambda x: -len(x[1]))[:show]:
        what, k = Counter(w for w, _ in v).most_common(1)[0]
        print(f"  {key[0]} {name(key[1]) if key[1] else ''}: {len(v)} of {n[key]}, {len({r['game'] for _, r in v})} games; "
              f"{k} times {what}; first {v[0][1]['game']} turn {v[0][1]['turn']}")


def number(key: str):
    def off(r):
        was, real, e = r["was"][key], r["real"][key], {a[key] for a in r["engine"]["after"]}
        if was is None or real is None or r["engine"]["was"][key] != was:
            return None
        return "" if real in e else f"real {real}, engine {'/'.join(map(str, sorted(e)[:3]))}"
    return off


def count(zone: str):
    def off(r):
        if r["card"] == "the Timewarp" or r["act"] == "choose" and r["real"]["choice"] or timed_out(r):
            return None
        real, e = len(r["real"][zone]) - len(r["was"][zone]), {len(a[zone]) - len(r["was"][zone]) for a in r["engine"]["after"]}
        return "" if real in e else f"real {real:+}, engine {'/'.join(f'{x:+}' for x in sorted(e)[:3])}"
    return off


def timed_out(r: dict) -> bool:
    """The turn ended on an open choice: the game picked, and the trace has no such decision."""
    return r["last"] and not r["real"]["choice"] and all(a["choice"] for a in r["engine"]["after"])


def choice(r: dict) -> str | None:
    if timed_out(r) or r["card"] == "the Timewarp" or (r["real"]["choice"] or [""])[0] == "timewarp":
        return None
    shape = lambda c: f"{c[0]} of {len(c[1])}" if c else "none"  # noqa: E731
    real, e = shape(r["real"]["choice"]), {shape(a["choice"]) for a in r["engine"]["after"]}
    return "" if real in e else f"real {real}, engine {'/'.join(sorted(e)[:2])}"


def stats(rows: list[dict], printed: dict) -> list[dict]:
    """One row for each minion of a real Refresh that the engine's also drew: its stats over the print, real and engine's."""
    out = []
    for r in rows:
        got = defaultdict(set)
        for a in r["engine"]["after"] if r["act"] == "refresh" else []:
            for card, _, s in a["shop"]:
                if s and card in printed:
                    got[card].add((s[0] - printed[card][0], s[1] - printed[card][1]))
        out += [{**r, "act": "refreshed", "card": card, "over": (s[0] - printed[card][0], s[1] - printed[card][1]), "engine_over": got[card]}
                for card, _, s in r["real"]["shop"] if s and card in got]
    return out


def over(r: dict) -> str:
    show = lambda x: f"{x[0]:+}/{x[1]:+}"  # noqa: E731
    return "" if r["over"] in r["engine_over"] else f"real {show(r['over'])}, engine {show(sorted(r['engine_over'])[0])}"


def pools(rows: list[dict], show: int) -> None:
    real, engine, where = Counter(), Counter(), defaultdict(set)
    refreshes = [r for r in rows if r["act"] == "refresh"]
    for r in refreshes:
        for card, *_ in r["real"]["shop"]:
            real[card] += 1
            where[card].add(r["game"])
        for a in r["engine"]["after"]:
            for card, *_ in a["shop"]:
                engine[card] += 1 / len(r["engine"]["after"])
    print(f"pools, {len(refreshes)} Refreshes of {len({r['game'] for r in refreshes})} games")
    print("  never the engine's: " + ("  ".join(f"{name(c)} {c} {n} times in {len(where[c])} games" for c, n in real.most_common()
                                                if engine[c] < 0.05 * n) or "none"))
    print("  never real, five or more expected: " + ("  ".join(f"{name(c)} {c} {n:.0f}" for c, n in engine.most_common()
                                                               if n >= 5 and not real[c]) or "none"))
    z = {c: (real[c] - n) / n ** 0.5 for c, n in engine.items() if n >= 5}
    print(f"  the other {len(z)} cards: chi-squared {sum(x * x for x in z.values()):.0f} (about their number when right); furthest: "
          + "  ".join(f"{name(c)} {real[c]} for {engine[c]:.0f}" for c in sorted(z, key=lambda c: -abs(z[c]))[:show]))


def discovers(rows: list[dict], tier: dict, show: int) -> None:
    by = defaultdict(list)
    for r in rows:
        x = r["real"]["choice"]
        if x and x[0] == "discover" and r["card"] != "the Timewarp":
            e = [a["choice"][1] for a in r["engine"]["after"] if a["choice"] and a["choice"][0] == "discover" and len(a["choice"][1]) == len(x[1])]
            if len(e) >= 8:
                by[r["act"], r["card"]].append((r["game"], x[1], e))
    out = []
    for key, v in by.items():
        never, expected, drawn, gap, var = [], 0.0, 0, 0.0, 0.0
        for _, x, e in v:
            seen = Counter(c for o in e for c in set(o))
            never += [c for c in x if not seen[c]]
            expected += len(x) * sum(seen[c] == 1 for o in e for c in o) / sum(map(len, e))
            drawn += len(x)
            ts = [tier.get(c, 0) for o in e for c in o]
            mean = sum(ts) / len(ts)
            gap += sum(tier.get(c, 0) for c in x) / len(x) - mean
            var += sum((t - mean) ** 2 for t in ts) / len(ts) / len(x)
        z, more = gap / max(var, 1e-9) ** 0.5, (len(never) - expected) / max(expected, 1) ** 0.5
        out.append((max(abs(z), more), key, v, never, expected, drawn, gap / len(v), z))
    print(f"Discovers: {sum(map(len, by.values()))} from {len(by)} sources; furthest:")
    for _, (act, card), v, never, expected, drawn, gap, z in sorted(out, key=lambda o: -o[0])[:show]:
        print(f"  {act} {name(card)}: {len(v)} in {len({g for g, *_ in v})} games; never the engine's {len(never)} of {drawn} "
              f"({expected:.0f} expected){': ' + '  '.join(name(c) for c, _ in Counter(never).most_common(4)) if never else ''}; "
              f"Tier {gap:+.2f} (z {z:+.1f})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--rules", help="only the games of this version")
    ap.add_argument("--old", action="store_true", help="also games traced before today's format, which lack what is read since")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--seeds", type=int, default=24)
    ap.add_argument("--show", type=int, default=8, help="how many of the worst to print")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None, args.rules) if (g.whole if args.old else g.today)]
    with ProcessPoolExecutor(args.jobs) as pool:
        rows = [r for part in pool.map(check, found, [args.seeds] * len(found)) for r in part]
    print(f"{len(rows)} decisions of {len(found)} games")
    table("not done", rows, lambda r: r["engine"].get("drop", ""), args.show)
    rows = [r for r in rows if "drop" not in r["engine"]]
    prices = Counter((c, p, e[1]) for r in rows for (c, p, _), e in zip(r["was"]["shop"], r["engine"]["was"]["shop"]) if e[0] == c and p not in (None, e[1]))
    print(f"prices: {sum(prices.values())} of {sum(len(r['was']['shop']) for r in rows)} off"
          + "".join(f"\n  {name(c)} real {p}, engine {e}: {n} times" for (c, p, e), n in prices.most_common(args.show)))
    for key, title in NUMBERS.items():
        table(title, rows, number(key), args.show)
    for zone in ("hand", "board", "shop"):
        table(f"cards in {zone}", rows, count(zone), args.show)
    table("choices", rows, choice, args.show)
    table_ = json.loads((ROOT / "engine/data/cards.json").read_text(encoding="utf-8"))["cards"]
    table("stats", stats(rows, printed()), over, args.show)
    pools(rows, args.show)
    discovers(rows, {c["id"]: c["tier"] for c in table_}, args.show)


if __name__ == "__main__":
    main()
