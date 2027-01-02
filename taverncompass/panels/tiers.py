"""The shop pool by tavern tier (the third window)."""
from __future__ import annotations

from .. import cards
from ..events import BgGame, RACE_ZH
from ..i18n import t
from .base import Cell, Panel, chars, pack
from .ingame import tribes_note


TIERS = range(1, 8)


LINE_CHARS = 11  # characters of names a line: the window sits in the strip right of the play area


def tier_table(game: BgGame, tier: int) -> Panel:
    """The shop pool of one tavern tier for this lobby: its tribes' minions, neutral ones and
    tavern spells. A dual-tribe minion is listed under each of its tribes in the lobby."""
    lobby = set(game.lobby_races)
    duos = game.game_type.startswith("GT_BATTLEGROUNDS_DUO")
    groups: dict[str, list] = {}
    for _cid, name, kind, at, races, duos_only in cards.pool():
        if at != tier or (duos_only and not duos):
            continue
        if kind != "MINION":
            keys = ["SPELL"]
        elif not races:
            keys = ["NEUTRAL"]
        elif "ALL" in races:
            keys = ["ALL"]
        else:
            keys = [r for r in races if r in lobby] if lobby else list(races)
        for k in keys:
            groups.setdefault(k, []).append(cards.short(name))
    label = {k: t(v) for k, v in {**RACE_ZH, "NEUTRAL": "中立", "ALL": "全种族", "SPELL": "法术"}.items()}
    order = sorted((k for k in groups if k not in ("NEUTRAL", "ALL", "SPELL")), key=lambda k: label.get(k, k))
    rows = []
    for k in order + [k for k in ("ALL", "NEUTRAL", "SPELL") if k in groups]:
        names = groups[k]
        for i, line in enumerate(pack(names, chars(LINE_CHARS))):
            rows.append([Cell(label.get(k, k) if i == 0 else "", "dim"), Cell(line, "dim" if k == "SPELL" else "")])
    tabs = [Cell(str(n), "gold" if n == tier else "" if n <= game.tier + 1 else "dim", action=f"tier:{n}") for n in TIERS]
    return Panel("tiers", t("{n} 本随从", n=tier), rows=rows, footer=tribes_note(game), tabs=tabs, compact=True)
