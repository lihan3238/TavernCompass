"""How likely a refresh shows a given minion: the shared pool, as far as the log lets us see it.

Every player draws from one pool. Each minion has a number of copies set by its tavern tier
(hearthstone.wiki.gg, from a designer's 2024 post: 15/15/13/11/9/7/5 for tiers 1-7; a golden
minion holds 3); a refresh shows SHOP_MINIONS[tier] minions drawn from the copies left at or
below your tier, of the lobby's tribes and neutral ones. We see the copies we hold (board, hand)
and each opponent's board from our last fight with them, so the copies left are an upper bound
and the odds an estimate: the panels say "约".
"""
from __future__ import annotations

from math import comb

from . import cards
from .events import BgGame

COPIES = {1: 15, 2: 15, 3: 13, 4: 11, 5: 9, 6: 7, 7: 5}
SHOP_MINIONS = {1: 3, 2: 4, 3: 4, 4: 5, 5: 5, 6: 6, 7: 6}  # plus one Tavern spell, not drawn from this pool


def offered(game: BgGame) -> dict[str, tuple[int, int]]:
    """name -> (tier, copies in the pool before anyone took one) of the minions a refresh can show."""
    lobby = set(game.lobby_races)
    duos = game.game_type.startswith("GT_BATTLEGROUNDS_DUO")
    out: dict[str, tuple[int, int]] = {}
    for _cid, name, kind, tier, races, duos_only in cards.pool():
        if kind != "MINION" or not tier or tier > game.tier or (duos_only and not duos):
            continue
        if races and "ALL" not in races and lobby and not (set(races) & lobby):
            continue  # a tribe that is not in this lobby
        out.setdefault(name, (tier, COPIES.get(tier, 5)))
    return out


def taken(game: BgGame) -> dict[str, int]:
    """Copies of each minion we know are out of the pool: ours, and the opponents' last boards."""
    out: dict[str, int] = {}
    for name in game.owned:
        out[name] = out.get(name, 0) + 1
    for o in game.opponents.values():
        if o.dead_turn is not None:  # a dead player's minions went back
            continue
        for m in o.board:
            out[m.name] = out.get(m.name, 0) + (3 if m.golden else 1)
    return out


def _left(game: BgGame) -> dict[str, int]:
    """name -> copies that may still be in the pool, of the minions a refresh can show now."""
    gone = taken(game)
    return {n: max(0, copies - gone.get(n, 0)) for n, (_tier, copies) in offered(game).items()}


def _none_shown(left: dict[str, int], names, slots: int) -> float:
    """Chance a shop of `slots` minions, drawn without replacement, shows none of `names`."""
    total = sum(left.values())
    want = sum(left.get(n, 0) for n in set(names))
    slots = min(total, slots)
    return comb(total - want, slots) / comb(total, slots) if total else 1.0


def refresh_odds(game: BgGame, names) -> dict[str, float]:
    """Chance that one refresh shows at least one copy of each named minion (0 for one above your
    tier or not in this lobby)."""
    left = _left(game)
    slots = SHOP_MINIONS.get(game.tier, 6)
    return {n: 1 - _none_shown(left, [n], slots) for n in names}


def refresh_any(game: BgGame, names) -> float:
    """Chance that one refresh shows at least one of the named minions."""
    return 1 - _none_shown(_left(game), names, SHOP_MINIONS.get(game.tier, 6))
