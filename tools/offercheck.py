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
  Timewarps  the cards of the real visits against what the engine would have offered there;
  Discovers  options the engine never gives, not with MANY seeds either, and their mean Tier.
A gap is a lead, not a verdict: the log's next state may come before or after what the action set off
(a choice still open, the Timewarp's visit), so look at one before changing a rule.
What cannot be compared is left out: games whose log does not tell all the player did ("lacks" has "plays"), and what
the cards in UNSEEN offer.
Looked at and left, 2027-01-02, 728 games; whatever is not here is new:
  the log      tells a Tavern's bonus twice until the next action begins: 6 Refreshes (a468984d:205, efe040af:259, 7d24d7f2:81,
               c07519d7:220, 659006f6:190, d4216c64:71); lost a purchase (0399dc24:181);
  the clock    ran out, or the player left, and the game chose: visits of 7027cdd6:5, 9c36d121:23/27, 18d7d068:61, 69a36520:18;
  not in the state  a card that waits for a place in a full hand (be52c136:60, 26edd2b3:118/251, 3c4dfaf2:175, c0bebc30:272,
               4b91e384:122/124, 6f017114:317, 5afb0da8:113, 59a8c30f:66/67); who died when, for Kel'Thuzad's Cat after two deaths
               in one round (bdc3afb6:292, 099cff92:175/200); how many questions the turn's start has still to ask; whether the
               Prize Winner lived (1f55697d:98); what comes after a question of the turn's start (a Spellcraft, 6dd94224:109);
  the engine   has ten places in the hand, a Timewarp card can be the eleventh (017e7857:91, 098c0f6e:67, d05b9252:80, ed97bfdd:117);
  chance       that 1500 seeds seldom give: a Yogg-Saron's spells (a5feecac:68), two Priestesses in one Tavern (3c39eee9:330/352);
  not explained  3fa6592e:134/178, a Timewarped Centurion copied more than once after turns without a spell, in one game;
               234b8114:160, a Primalfin Lookout beside Brann did not ask again once the first had filled the hand, others do;
               33b4ee60:11, a free Refresh picked from Genn's Hero Powers came a turn later, where another power acted at once;
               207a72b3:216/217, a Golden Timewarped Tickatus that asked three times, and twice on the three turns after it;
  the rest     Timewarps, Discovers and Refreshes differ from the engine's as chance has it. A Refresh has fewer of what the other
               players hold, which the trace does not show: Robust Evolution 330 for 397.
Needs sim/ built (cargo build --release).
"""
from __future__ import annotations

import argparse
import functools
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
from enginecheck import base, card_table, name  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

BATCH = 40
MANY = 1500
VISITS = 300
ZONES = ("hand", "board", "shop")
# They offer, or pay for, minions of a board or a fight the trace does not show: Detective for Hire, Spy Scouting,
# Timewarped Steal, Reclaimed Souls, Timewarped Holmes.
UNSEEN = {"BG23_HERO_303p2", "BG21_HERO_010p", "BG34_Treasure_966", "BG23_HERO_306p", "BG37_Giant_910"}
NUMBERS = {"gold": "Gold", "upgrade": "upgrade price", "free": "free Refreshes", "tier": "Tier"}


def view(s: dict) -> dict:
    """A logged state as bgsim's `offers` shows one."""
    c = s.get("choice")
    return {"gold": s["gold"], "tier": s["me"]["tier"], "upgrade": s.get("upgrade"), "free": s.get("free_refreshes", 0),
            "hand": [base(x["card"]) for x in s["hand"]], "board": [base(x["card"]) for x in s["me"]["minions"]],
            "shop": [[base(x["card"]), x.get("cost"), [x["atk"], x["hp"]] if "atk" in x else None] for x in s["shop"]],
            "choice": [c["kind"], [base(x["card"]) for x in c["options"]]] if c else None}


def check(game: games.Game, seeds: int) -> list[dict]:
    """Its decisions and its visits to the Timewarp: what the engine makes of them, and where it differs."""
    lobby, rules, t, _ = game
    sim = Simulator(ROOT / "sim/target/release/bgsim", rules)
    states, items, rows = trace.states(t), [], []
    void = trace.void(t)
    seed = int(lobby[:12], 16)
    for k, (s, after, d) in enumerate(zip(states, states[1:], t["decisions"])):
        a, c = d["a"], s.get("choice")
        if a["k"] in ("move", "end") or k in void or after["turn"] != s["turn"] or "plays" in t["lacks"]:
            continue
        zone = {"play": s["hand"], "activate": s["me"]["minions"], "sell": s["me"]["minions"], "buy": s["shop"]}.get(a["k"], [])
        card = zone[a["i"]].get("card") if a.get("i") is not None and a["i"] < len(zone) else a.get("card")
        if a["k"] == "choose" and c:
            card = "the Timewarp" if c["kind"] == "timewarp" else c.get("source")
        items.append({"state": s, "action": a, "size": len(after["me"]["minions"])})
        rows.append({"game": lobby[:8], "turn": s["turn"], "at": k, "act": a["k"], "last": t["decisions"][k + 1]["a"]["k"] == "end", "card": base(card or ""), "was": view(s), "real": view(after)})
    for i in range(0, len(items), BATCH):
        for row, r in zip(rows[i:i + BATCH], sim.ask({"replay": items[i:i + BATCH], "seed": seed + i, "offers": seeds})):
            row["engine"] = r
    # Chance can hide from a few seeds what it gave.
    for row, item in zip(rows, items):
        if "drop" not in row["engine"] and doubtful(row):
            row["engine"] = sim.ask({"replay": [item], "seed": 1, "offers": MANY})[0]
    seen, visits = set(), []
    for s in states:
        c = s.get("choice")
        if c and c["kind"] == "timewarp" and s["turn"] not in seen:
            seen.add(s["turn"])
            offer = [x["card"] for x in c["options"]]
            major = max(card_table()[x]["tier"] for x in offer) == 5
            got = sim.ask({"replay": [{"state": s, "action": {"k": "visit", "major": major}}], "seed": seed + s["turn"], "offers": VISITS})[0]
            if got.get("after"):
                visits.append({"act": "visit", "major": major, "real": offer, "engine": shares(a["choice"][1] for a in got["after"])})
    sim.close()
    return [findings(r) for r in rows] + visits


def shares(draws) -> dict[str, float]:
    """How many of each card a draw has on average."""
    draws = list(draws)
    return {card: n / len(draws) for card, n in Counter(c for d in draws for c in d).items()}


def findings(r: dict) -> dict:
    """What the report needs of a decision: with all the engine's outcomes of every game the memory ran out."""
    out = {"game": r["game"], "turn": r["turn"], "at": r["at"], "act": r["act"], "card": "" if r["act"] in ("refresh", "upgrade", "freeze") else r["card"]}
    if "drop" in r["engine"]:
        return {**out, "drop": r["engine"]["drop"]}
    sold = list(zip(r["was"]["shop"], r["engine"]["was"]["shop"]))
    out |= {"offers": len(sold), "prices": [(c, p, e[1]) for (c, p, _), e in sold if e[0] == c and p not in (None, e[1])],
            "off": {k: number(k)(r) for k in NUMBERS} | {z: count(z)(r) for z in ZONES} | {"choices": choice(r)}}
    if r["act"] == "refresh":
        out["stats"] = [(x["card"], over(x)) for x in stats([r], printed())]
        out["real"] = [card for card, *_ in r["real"]["shop"]]
        out["engine"] = shares([card for card, *_ in a["shop"]] for a in r["engine"]["after"])
    x, e = discover(r)
    if len(e) >= 8:
        tier = lambda c: card_table().get(c, {}).get("tier", 0)  # noqa: E731
        ts = [tier(c) for o in e for c in o]
        mean = sum(ts) / len(ts)
        out["discover"] = {"odd": strange(r), "gap": sum(map(tier, x)) / len(x) - mean, "var": sum((t - mean) ** 2 for t in ts) / len(ts) / len(x)}
    return out


def doubtful(row: dict) -> bool:
    return bool(any(number(k)(row) for k in NUMBERS) or any(count(z)(row) for z in ZONES) or choice(row) or strange(row)
                or any(over(r) for r in stats([row], printed())))


@functools.cache
def printed() -> dict:
    """Attack and Health of each minion's print."""
    return {i: (c["atk"], c["hp"]) for i, c in card_table().items() if c["kind"] == "minion"}


def table(title: str, rows: list[tuple[dict, str | None]], show: int) -> None:
    """Per action and card, how often something was off (None: not comparable)."""
    n, bad = Counter(), defaultdict(list)
    for r, what in rows:
        if what is None:
            continue
        key = r["act"], r["card"]
        n[key] += 1
        if what:
            bad[key].append((what, r))
    print(f"{title}: {sum(map(len, bad.values()))} of {sum(n.values())} off")
    for key, v in sorted(bad.items(), key=lambda x: -len(x[1]))[:show]:
        what, k = Counter(w for w, _ in v).most_common(1)[0]
        print(f"  {key[0]} {name(key[1]) if key[1] else ''}: {len(v)} of {n[key]}, {len({r['game'] for _, r in v})} games; "
              f"{k} times {what}; first {v[0][1]['game']} turn {v[0][1]['turn']}, decision {v[0][1]['at']}")


def number(key: str):
    def off(r):
        was, real, e = r["was"][key], r["real"][key], {a[key] for a in r["engine"]["after"]}
        if was is None or real is None or r["engine"]["was"][key] != was:
            return None
        return "" if real in e else f"real {real}, engine {'/'.join(map(str, sorted(e)[:3]))}"
    return off


def count(zone: str):
    def off(r):
        if r["card"] in {"the Timewarp", *UNSEEN} or r["act"] == "choose" and r["real"]["choice"] or timed_out(r):
            return None
        real, e = len(r["real"][zone]) - len(r["was"][zone]), {len(a[zone]) - len(r["was"][zone]) for a in r["engine"]["after"]}
        return "" if real in e else f"real {real:+}, engine {'/'.join(f'{x:+}' for x in sorted(e)[:3])}"
    return off


def timed_out(r: dict) -> bool:
    """The turn ended on an open choice: the game picked, and the trace has no such decision."""
    return r["last"] and not r["real"]["choice"] and all(a["choice"] for a in r["engine"]["after"])


def choice(r: dict) -> str | None:
    if timed_out(r) or r["card"] in {"the Timewarp", *UNSEEN} or (r["real"]["choice"] or [""])[0] == "timewarp":
        return None
    def shape(c):
        # A Soul Swap's second click is another use of the power in the game, a choice in the engine.
        return f"{c[0].replace('quest', 'discover')} of {len(c[1])}" if c and c[0] != "Target" else "none"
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
        for card in r["real"]:
            real[card] += 1
            where[card].add(r["game"])
        engine.update(r["engine"])
    print(f"pools, {len(refreshes)} Refreshes of {len({r['game'] for r in refreshes})} games")
    print("  never the engine's: " + ("  ".join(f"{name(c)} {c} {n} times in {len(where[c])} games" for c, n in real.most_common()
                                                if engine[c] < 0.05 * n) or "none"))
    print("  never real, five or more expected: " + ("  ".join(f"{name(c)} {c} {n:.0f}" for c, n in engine.most_common()
                                                               if n >= 5 and not real[c]) or "none"))
    z = {c: (real[c] - n) / n ** 0.5 for c, n in engine.items() if n >= 5}
    print(f"  the other {len(z)} cards: chi-squared {sum(x * x for x in z.values()):.0f} (about their number when right); furthest: "
          + "  ".join(f"{name(c)} {real[c]} for {engine[c]:.0f}" for c in sorted(z, key=lambda c: -abs(z[c]))[:show]))


def timewarps(rows: list[dict], show: int) -> None:
    """The cards of the visits against the engine's offers in the same place, one by one."""
    for major in (False, True):
        real, engine, var = Counter(), Counter(), Counter()
        for r in (r for r in rows if r["major"] == major):
            real.update(r["real"])
            for card, p in r["engine"].items():
                engine[card] += p
                var[card] += p * (1 - p) + p / VISITS
        z = {c: (real[c] - n) / var[c] ** 0.5 for c, n in engine.items() if n >= 1}
        print(f"{'Major' if major else 'Minor'} Timewarps, {sum(r['major'] == major for r in rows)} visits: never the engine's: "
              + ("  ".join(f"{name(c)} {n}" for c, n in real.most_common() if not engine[c]) or "none")
              + f"; the {len(z)} cards with one or more expected: chi-squared {sum(x * x for x in z.values()):.0f}; furthest: "
              + "  ".join(f"{name(c)} {real[c]} for {engine[c]:.1f}" for c in sorted(z, key=lambda c: -abs(z[c]))[:show]))


def discover(r: dict) -> tuple[list, list]:
    """The options of the Discover it opened, and those the engine gave there, seed by seed."""
    x = r["real"]["choice"]
    if not x or x[0] != "discover" or r["card"] in {"the Timewarp", *UNSEEN}:
        return [], []
    return x[1], [a["choice"][1] for a in r["engine"]["after"] if a["choice"] and a["choice"][0] == "discover" and len(a["choice"][1]) == len(x[1])]


def strange(r: dict) -> list[str]:
    """The options no seed of the engine gave."""
    x, e = discover(r)
    return [c for c in x if not any(c in o or c + "_s" in o for o in e)] if e else []  # the engine casts Al'Akir's elements as spells


def discovers(rows: list[dict], show: int) -> None:
    by = defaultdict(list)
    for r in rows:
        if "discover" in r:
            by[r["act"], r["card"]].append({"game": r["game"], **r["discover"]})
    out = [(abs(sum(x["gap"] for x in v)) / max(sum(x["var"] for x in v), 1e-9) ** 0.5, key, v, sum(x["gap"] for x in v) / len(v)) for key, v in by.items()]
    print(f"Discovers: {sum(map(len, by.values()))} from {len(by)} sources")
    never = {key: [c for x in v for c in x["odd"]] for key, v in by.items()}
    print("  never the engine's: " + ("  ".join(f"{act} {name(card)}: {', '.join(map(name, sorted(set(odd))))}" for (act, card), odd in never.items() if odd) or "none"))
    print("  furthest by Tier: " + "  ".join(f"{act} {name(card)} {gap:+.2f} (z {z:.1f}, {len(v)} in {len({x['game'] for x in v})} games)"
                                             for z, (act, card), v, gap in sorted(out, key=lambda o: -o[0])[:show]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--rules", help="only the games of this version")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--seeds", type=int, default=24)
    ap.add_argument("--show", type=int, default=8, help="how many of the worst to print")
    args = ap.parse_args()
    found = [g for g in games.load(args.sources or None, args.rules) if g.rules is not None]
    with ProcessPoolExecutor(args.jobs) as pool:
        rows = [r for part in pool.map(check, found, [args.seeds] * len(found)) for r in part]
    visits = [r for r in rows if r["act"] == "visit"]
    rows = [r for r in rows if r["act"] != "visit"]
    print(f"{len(rows)} decisions of {len(found)} games")
    table("not done", [(r, r.get("drop", "")) for r in rows if "drop" not in r or r["card"] not in UNSEEN], args.show)
    rows = [r for r in rows if "drop" not in r]
    prices = Counter(x for r in rows for x in r["prices"])
    print(f"prices: {sum(prices.values())} of {sum(r['offers'] for r in rows)} off"
          + "".join(f"\n  {name(c)} real {p}, engine {e}: {n} times" for (c, p, e), n in prices.most_common(args.show)))
    for key, title in {**NUMBERS, **{z: f"cards in {z}" for z in ZONES}, "choices": "choices"}.items():
        table(title, [(r, r["off"][key]) for r in rows], args.show)
    table("stats", [({**r, "act": "refreshed", "card": card}, what) for r in rows for card, what in r.get("stats", [])], args.show)
    pools(rows, args.show)
    timewarps(visits, args.show)
    discovers(rows, args.show)


if __name__ == "__main__":
    main()
