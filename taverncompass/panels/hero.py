"""The hero choice panel."""
from __future__ import annotations

from ..events import Offer, base_hero_id
from .base import Cell, Panel, avg_style, fmt_avg, fmt_pct


def hero_marks(offer: Offer, guided: dict | None) -> list[tuple[int, int, str]]:
    """(option, options, label) over each hero a guide recommends (guided: base cardId -> comps)."""
    out = []
    for i, (card, _name) in enumerate(offer.options):
        comps = (guided or {}).get(base_hero_id(card))
        if comps and card not in offer.locked:
            out.append((i, len(offer.options), "攻略：" + "、".join(comps[:2])))
    return out


def hero_offer(offer: Offer, ext: dict, guided: dict | None = None) -> Panel:
    """Hero choice. ext: cardId -> stats.HeroStat (outside data: the player's own file or the
    community's); guided: base cardId -> names of imported comps that recommend the hero. Your own
    record with each hero is history: it is between games (--stats), not here."""
    rows = []
    for card, name in offer.options:
        e = ext.get(card) or ext.get(base_hero_id(card))
        locked = card in offer.locked
        rows.append((locked, e.avg_place if e else None, [
            Cell(name + (" 锁" if locked else ""), "dim" if locked else "bold"),
            Cell(fmt_avg(e.avg_place if e else None), "dim" if locked else avg_style(e.avg_place if e else None)),
            Cell(fmt_pct(e.top4 if e else None), "dim"),
            Cell(fmt_pct(e.pick_rate if e else None), "dim"),
        ]))
    rows.sort(key=lambda r: (r[0], r[1] is None, r[1] or 9))  # pickable first, then by average place
    header, cells = (["英雄", "均名", "前四", "选取"], [r[2] for r in rows]) if ext else ([], [])
    footer = []
    names = dict(offer.options)
    for card, _ in offer.options:
        comps = (guided or {}).get(base_hero_id(card))
        if comps and card not in offer.locked:
            footer.insert(0, Cell(f"{names[card]}  适合 {'、'.join(comps[:3])}", "gold"))
    if not ext:
        footer.append(Cell("社区战绩还太少，分不出英雄强弱", "dim"))
    return Panel("heroes", "英雄选择", header=header, rows=cells, footer=footer, compact=True)
