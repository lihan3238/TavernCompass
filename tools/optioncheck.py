#!/usr/bin/env python3
"""Check what engine/ lets the player do against what the game itself listed: which buttons, cards, Hero Powers and
Activates can be used, and on what. The advice is only as possible as this.

  python3 tools/optioncheck.py [LOG(.gz|.xz) ...]     (default: the kept logs; a game still being played will do)
Before every decision the client logs all options, with the reason for each it refuses. The engine gives its own
from the same state; per card, how often they differ, and the first place. Whether an Activate without a target can
be used is not told apart from moving the minion in the log, so only those with targets are compared.
Needs sim/ built (cargo build --release).
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "ai")]
from enginecheck import name  # noqa: E402
from taverncompass import trace  # noqa: E402
from taverncompass.gamelog import open_log  # noqa: E402
from taverncompass.share import lobby_id  # noqa: E402
from taverncompass.sim import Simulator  # noqa: E402
from tcai import games  # noqa: E402

BATCH = 40
LINE = re.compile(r"^(option|target|subOption) (\d+) (?:type=\w+ mainEntity|entity)=(.*?) error=(\w+)")


class Listings(trace.Recorder):
    """The recorder, keeping with every decision what the game had listed before it."""

    def __init__(self):
        super().__init__()
        self.listed: list = []  # [entity, reason, [[target, reason], ...], has modes] of the latest listing
        self.rows: list = []  # (lobby, state, ids, the entities' cards, listing)

    def on_option_line(self, game, method, body):
        if method == "DebugPrintOptions":
            if body.startswith("id="):
                self.listed = []
            elif m := LINE.match(body):
                what, _, ref, error = m.groups()
                if what == "option":
                    self.listed.append([self._ref(ref), error, [], False])
                elif what == "target":
                    self.listed[-1][2].append((self._ref(ref), error))
                else:
                    self.listed[-1][3] = True
        elif method == "SendOption" and self.listed:
            state, ids = self._now()
            if state is not None:
                known = {e: (game.entity(e).card_id, game.entity(e).tag("CARDTYPE")) for e, *_ in self.listed if e}
                self.rows.append((lobby_id(self.game.game_seed), state, ids, known, self.listed))
            self.listed = []
        super().on_option_line(game, method, body)


def told(ids: dict, known: dict, listed: list) -> tuple[dict, dict]:
    """The listing in the terms of bgsim's `legal`, and why the game refuses what it refuses."""
    out: dict = {"refresh": False, "freeze": False, "upgrade": False, "buy": [], "hand": {}, "board": {}, "powers": {}}
    why: dict = {}

    def place(e):
        return next(([z, ids[z].index(e)] for z in ("board", "shop", "hand") if e in ids[z]), None)

    # A minion that costs (0) stands there twice when the board is full, first as if it could be played.
    capped = {e for e, error, *_ in listed if error == "REQ_MINION_CAP"}
    for e, error, targets, modes in listed:
        card, kind = known.get(e, ("", None))
        error = "REQ_MINION_CAP" if e in capped else error
        ok = error == "NONE"
        for t, r in targets:
            why[e, str(place(t))] = r
        aimed = sorted(p for t, r in targets if r == "NONE" and (p := place(t)))
        use = ("a mode" if modes else aimed if targets else True) if ok else None
        if card.startswith(trace.REROLL):
            out["refresh"] |= ok
        elif card.startswith(trace.FREEZE):
            out["freeze"] |= ok
        elif card.startswith(trace.TECH_UP):
            out["upgrade"] |= ok
        elif card in trace.BUY:
            out["buy"] += [i for z, i in aimed if ok and z == "shop"]
        elif kind == "HERO_POWER":
            if out["powers"].get(card) is None:  # of two alike the one that can still be used
                out["powers"][card] = use
                why[card] = error
        elif e in ids["hand"] and str(ids["hand"].index(e)) not in out["hand"]:
            out["hand"][str(ids["hand"].index(e))] = use
            why["hand", ids["hand"].index(e)] = error
        elif e in ids["board"] and targets:
            out["board"][str(ids["board"].index(e))] = use
    out["buy"].sort()
    return out, why


def differ(state: dict, real: dict, why: dict, got: dict, ids: dict) -> list[tuple[str, str]]:
    """(what, how they differ or "") of each thing both tell of."""
    cards = {"board": state["me"]["minions"], "shop": state["shop"], "hand": state["hand"]}
    label = lambda p: name(cards[p[0]][p[1]].get("card", "")) + ("" if p[0] == "board" else f" ({p[0]})")  # noqa: E731
    out = [(k, "" if real[k] == got[k] else f"the game {'allows' if real[k] else 'refuses'} it") for k in ("refresh", "freeze", "upgrade")]
    for i in range(len(state["shop"])):
        a, b = i in real["buy"], i in got["buy"]
        out.append((f"buy {name(state['shop'][i].get('card', ''))}", "" if a == b else f"the game {'allows' if a else 'refuses'} it"))
    for z in ("hand", "board", "powers"):
        for k, a in real[z].items():
            if k not in got[z]:
                continue
            b = got[z][k]
            card = k if z == "powers" else cards[z][int(k)].get("card", "")
            e = None if z == "powers" else ids[z][int(k)]
            head = {"hand": "play", "board": "activate", "powers": "power"}[z] + f" {name(card)} [{card}]"
            say = ""
            if (a is None or a == []) != (b is None or b == []):
                say = "the game allows it" if a else f"the game refuses it: {why.get(k) or why.get((z, int(k) if z != 'powers' else k), 'no target')}"
            elif isinstance(a, list) and isinstance(b, list):
                more, less = [p for p in b if p not in a], [p for p in a if p not in b]
                say = "; ".join(filter(None, [
                    more and "the game refuses " + ", ".join(f"{label(p)} {why.get((e, str(p)), '')}" for p in more[:2]),
                    less and "the game allows " + ", ".join(label(p) for p in less[:2])]))
            elif isinstance(b, list) or isinstance(a, list):
                say = f"the game asks {'for a target' if isinstance(a, list) else 'for no target'}, the engine does{' not' if isinstance(a, list) else ''}"
            out.append((head, say))
    return out


def check(job: tuple[Path, dict]) -> tuple[list, Counter]:
    path, rules = job
    with open_log(path) as f:
        r = Listings()
        r.feed_lines(f.readlines())
        r.close()
    rows, dropped, by = [], Counter(), defaultdict(list)
    for x in r.rows:
        by[x[0]].append(x)
    for lobby, xs in by.items():
        if rules.get(lobby, "") is None:  # a version the engine does not know
            continue
        sim = Simulator(ROOT / "sim/target/release/bgsim", rules.get(lobby, ""))
        for i in range(0, len(xs), BATCH):
            part = xs[i:i + BATCH]
            answers = sim.ask({"replay": [{"state": s} for _, s, *_ in part], "legal": True})
            for (_, s, ids, known, listed), got in zip(part, answers):
                if "drop" in got:
                    dropped[got["drop"]] += 1
                    continue
                real, why = told(ids, known, listed)
                rows += [(what, say, f"{lobby[:8]} turn {s['turn']}") for what, say in differ(s, real, why, got, ids)]
        sim.close()
    return rows, dropped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="*", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--show", type=int, default=40, help="how many cards to print")
    args = ap.parse_args()
    rules = {g.lobby: g.rules for g in games.load()}
    with ProcessPoolExecutor(args.jobs) as pool:
        parts = list(pool.map(check, [(p, rules) for p in args.sources or games.logs()]))
    n, off, dropped = Counter(), defaultdict(list), Counter()
    for rows, d in parts:
        dropped += d
        for what, say, where in rows:
            n[what] += 1
            if say:
                off[what].append((say, where))
    print(f"{sum(n.values())} things of {len(n)} kinds, {sum(map(len, off.values()))} off; states left out: {dict(dropped)}")
    for what, xs in sorted(off.items(), key=lambda x: -len(x[1]))[:args.show]:
        say, k = Counter(x[0] for x in xs).most_common(1)[0]
        print(f"  {what}: {len(xs)} of {n[what]}; {k} times {say}; first {xs[0][1]}")


if __name__ == "__main__":
    main()
