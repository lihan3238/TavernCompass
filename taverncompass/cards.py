"""Battlegrounds card table (zhCN), built by tools/make_cards.py from HearthstoneJSON.

The log names most entities itself; this table covers what it gives only as ids (the
anomaly and deity dbfIds) and what it leaves out (second tribes of dual-tribe minions).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).parent / "data" / "bg_cards.json"


@lru_cache(maxsize=1)
def _table() -> tuple[dict, dict]:
    try:
        by_id = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        by_id = {}
    return by_id, {row["dbf"]: (cid, row) for cid, row in by_id.items()}


def name_of_dbf(dbf: int | None) -> str:
    if not dbf:
        return ""
    hit = _table()[1].get(dbf)
    return hit[1]["name"] if hit else ""


def name_of(card_id: str) -> str:
    row = _table()[0].get(card_id)
    return row["name"] if row else ""


def is_magnetic(card_id: str) -> bool:
    """A Magnetic minion: played next to a Mech it merges into it, as an enchantment "<id>e"."""
    return bool(_table()[0].get(card_id, {}).get("magnetic"))


def tier_of(card_id: str) -> int:
    row = _table()[0].get(card_id)
    return int(row.get("tier", 0)) if row else 0


def races_of(card_id: str) -> list[str]:
    row = _table()[0].get(card_id)
    return list(row.get("races", [])) if row else []


@lru_cache(maxsize=1)
def pool() -> list[tuple]:
    """Shop pool cards: (card_id, name, type, tier, races, duos_only), by tier then name."""
    rows = [(cid, r["name"], r.get("type", ""), r.get("tier", 0), tuple(r.get("races", ())), bool(r.get("duos")))
            for cid, r in _table()[0].items() if r.get("pool")]
    return sorted(rows, key=lambda r: (r[3], r[1]))


@lru_cache(maxsize=1)
def ids_by_name() -> dict[str, str]:
    """Shop pool card name -> its card id."""
    out = {}
    for cid, name, *_ in pool():
        out.setdefault(name, cid)
    return out


@lru_cache(maxsize=1)
def trinket_ids_by_name() -> dict[str, list[str]]:
    """Trinket name -> its card ids."""
    out: dict[str, list[str]] = {}
    for cid, row in _table()[0].items():
        if row.get("type") == "BATTLEGROUND_TRINKET" and row.get("name"):
            out.setdefault(row["name"], []).append(cid)
    return out


@lru_cache(maxsize=1)
def tier_by_name() -> dict[str, int]:
    """Shop pool name -> tavern tier (the lowest, if two cards share a name)."""
    out: dict[str, int] = {}
    for _cid, name, _kind, tier, _races, _duos in pool():
        if tier and (name not in out or tier < out[name]):
            out[name] = tier
    return out


@lru_cache(maxsize=1)
def races_by_name() -> dict[str, tuple]:
    """Shop pool name -> its tribes (none for a neutral card)."""
    out: dict[str, tuple] = {}
    for _cid, name, _kind, _tier, races, _duos in pool():
        out[name] = tuple(dict.fromkeys(out.get(name, ()) + races))
    return out


def can_appear(name: str, absent) -> bool:
    """Whether a pool card can turn up in a lobby without the tribes `absent`: neutral and all-tribe
    cards always can, a dual-tribe one when either of its tribes is there."""
    races = races_by_name().get(name, ())
    return not races or "ALL" in races or not set(races) <= set(absent)


@lru_cache(maxsize=1)
def lobby_tribes() -> list[str]:
    """Tribes a lobby can draw: those with a minion set of their own in the pool. A tribe seen
    only on a few dual-tribe minions (Naga in 2026) is not one of the five."""
    from collections import Counter
    n = Counter(r for _cid, _name, kind, _t, races, _d in pool() if kind == "MINION" for r in races if r != "ALL")
    return sorted(r for r, k in n.items() if k >= 10)
