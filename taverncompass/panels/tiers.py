"""The shop pool by tavern tier (the third window)."""
from __future__ import annotations

from .. import cards
from ..events import BgGame, RACE_ZH
from .base import Cell, Panel, pack


TIERS = range(1, 8)


LINE_CHARS = 11  # characters of names a line: the window sits in the strip right of the play area


def tier_table(game: BgGame, tier: int) -> Panel:
    """The shop pool of one tavern tier for this lobby: its tribes' minions, neutral ones and
    tavern spells. A dual-tribe minion is listed under each of its tribes in the lobby."""
    lobby = set(game.lobby_races)
    duos = game.game_type.startswith("GT_BATTLEGROUNDS_DUO")
    groups: dict[str, list] = {}
    for _cid, name, kind, t, races, duos_only in cards.pool():
        if t != tier or (duos_only and not duos):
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
            groups.setdefault(k, []).append(name)
    label = {**RACE_ZH, "NEUTRAL": "中立", "ALL": "全种族", "SPELL": "法术"}
    order = sorted((k for k in groups if k not in ("NEUTRAL", "ALL", "SPELL")), key=lambda k: label.get(k, k))
    rows = []
    for k in order + [k for k in ("ALL", "NEUTRAL", "SPELL") if k in groups]:
        names = groups[k]
        for i, line in enumerate(pack(names, LINE_CHARS)):
            rows.append([Cell(label.get(k, k) if i == 0 else "", "dim"), Cell(line, "dim" if k == "SPELL" else "")])
    tabs = [Cell(str(t), "gold" if t == tier else "" if t <= game.tier + 1 else "dim", action=f"tier:{t}") for t in TIERS]
    inferred = set(game.lobby_races) - game.confirmed_races - game.declared_races
    footer = [Cell("种族未全部确认，按推断显示", "dim")] if inferred else []
    return Panel("tiers", f"随从表 · 酒馆 {tier} 级", rows=rows, footer=footer, tabs=tabs, compact=True)
