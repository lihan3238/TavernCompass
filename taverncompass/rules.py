"""Which version of the rules a game is played by, told by the game itself.

A version is named after the client build whose cards it has (tools/patch.py). Neither the build number in the log nor
the server says which one is played: balance patches reach the client from the server under an unchanged build number,
and the Chinese servers and the others change over at different hours. But every minion in the Tavern that nothing has
touched shows the Attack and Health printed on it. The overlay asks its simulator by that version (Session), and
training replays each recorded game by its own (ai/tcai/games.py).
"""
from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).parent / "data/rules.json"  # written by tools/patch.py


@lru_cache(1)
def prints() -> dict[str, dict[str, tuple[int, int]]]:
    """version of the rules, newest first -> minion -> its printed Attack and Health."""
    out, now = {}, {}
    for version, cards in json.loads(DATA.read_text(encoding="utf-8")):  # of an older one, what differs from the one before it
        now = now | {i: x and tuple(x) for i, x in cards.items()}  # null: a card that came later
        out[version] = now
    return out


def current() -> str:
    """The newest version: the one the engine plays by when nothing else is asked for."""
    return next(iter(prints()))


def shown(states: list[dict]) -> Counter:
    """(card, Attack, Health) of the Tavern's minions that have nothing on them, and how often. `states`:
    Tracker.recruit_snapshot."""
    return Counter((m["card"], m["atk"], m["hp"]) for s in states for m in s.get("shop", ())
                   if "atk" in m and not m.get("ench") and not m.get("golden"))


def odd(seen, rules: str) -> list[tuple]:
    """What of `seen` (shown) this version does not print: (card, Attack, Health)."""
    table = prints()[rules]
    return [(c, a, h) for c, a, h in seen if table.get(c) != (a, h)]


def fits(seen) -> list[str]:
    """The versions that print all of it, newest first."""
    return [r for r in prints() if not odd(seen, r)]


def rules_of(states: list[dict]) -> str | None:
    """The newest version that prints everything the game showed; None: none does, a patch nobody has followed yet."""
    return next(iter(fits(shown(states))), None)


class Teller:
    """The version of the games being played, as they go: it stays what the last game showed until a minion says otherwise."""

    def __init__(self):
        self.rules = current()
        self.seen: set = set()  # (card, Attack, Health) this game has shown
        self.unknown: list = []  # no version prints all of it: what of it this one does not

    def new_game(self) -> None:
        self.seen, self.unknown = set(), []

    def look(self, state: dict) -> bool:
        """Takes in one shop; whether the version is another now: the one that prints the most of what this game has shown,
        so that neither a patch nobody has followed nor one minion read wrong decides it."""
        new = set(shown([state])) - self.seen
        if not new:
            return False
        self.seen |= new
        off, was = {r: odd(self.seen, r) for r in prints()}, self.rules
        least = min(map(len, off.values()))
        if len(off[was]) > least:
            self.rules = next(r for r in off if len(off[r]) == least)
        self.unknown = sorted(off[self.rules])
        return self.rules != was
