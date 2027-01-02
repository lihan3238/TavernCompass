"""Battlegrounds card table, built by tools/patch.py from HearthstoneJSON.

Names come from here by card id, in the language this program speaks (i18n.language), not from the log, which has
them in the client's. It also covers what the log leaves out (second tribes of dual-tribe minions).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from . import i18n

PATH = Path(__file__).parent / "data" / "bg_cards.json"


@lru_cache(maxsize=1)
def _table() -> tuple[dict, dict]:
    try:
        by_id = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        by_id = {}
    for row in by_id.values():  # "names": in both languages, Chinese first; "name": in ours
        row["names"] = (row["name"], row.pop("en", row["name"]))
        row["name"] = row["names"][i18n.language() == i18n.EN]
    return by_id, {row["dbf"]: (cid, row) for cid, row in by_id.items()}


def name_of_dbf(dbf: int | None) -> str:
    if not dbf:
        return ""
    hit = _table()[1].get(dbf)
    return hit[1]["name"] if hit else ""


def id_of_dbf(dbf: int | None) -> str:
    return _table()[1].get(dbf, ("",))[0]


def name_of(card_id: str) -> str:
    row = _table()[0].get(card_id)
    return row["name"] if row else ""


def short(name: str) -> str:
    """As players say it, for the narrow windows: "Goldrinn, the Great Wolf" is Goldrinn."""
    return name.split(", ")[0]


def names_of(card_id: str) -> tuple[str, str]:
    """(Chinese, English)."""
    row = _table()[0].get(card_id)
    return row["names"] if row else ("", "")


@lru_cache(maxsize=1)
def _english() -> dict[str, str]:
    return {r["names"][0]: r["names"][1] for r in _table()[0].values()}


def shown(names) -> list[str]:
    """Card names as the reader's texts name them: on a node, whose names are Chinese, the reader may be English."""
    return [_english().get(n, n) for n in names] if i18n.english() else list(names)


def called(card_id: str, logged: str = "") -> str:
    """What a card in the game is called: as the log does a hero's skin goes by the hero's own name; `logged` (the
    log's) for what the table does not have."""
    return name_of(base_hero_id(card_id)) or logged


@lru_cache(maxsize=None)
def hero_known_as(card_id: str) -> str:
    """The part of a hero's name players say: 伊莉斯·逐星 is 伊莉斯; in English, where titles come first (Captain Eudora,
    The Curator), the words most of the hero's skins share, of a long name the last of them; without skins the last one
    before "the" and "of"."""
    base = base_hero_id(card_id)
    name = short(name_of(base))
    if not i18n.english():
        return name.split("·")[0]
    words = [w for w in name.split() if w.lower() not in ("the", "of")]
    skins = [r["name"].replace(",", " ").split() for cid, r in _table()[0].items() if "_SKIN_" in cid and base_hero_id(cid) == base]
    if not skins or not words:
        return re.split(" the | of ", name)[0].split(" ")[-1]
    n = {w: sum(w in s for s in skins) for w in words}
    shared = [w for w in words if n[w] >= 0.5 * max(n.values())]
    known = " ".join(shared)
    return known if len(known) <= 10 else shared[-1]


@lru_cache(maxsize=1)
def _hero_of() -> dict[str, str]:
    """The heroes that ids do not tell, by the id without its skin (games are recorded with that one too)."""
    return {cid.split("_SKIN_")[0]: row["hero"] for cid, row in _table()[0].items() if "hero" in row}


def base_hero_id(card_id: str) -> str:
    """The hero that a skin, or what a hero turned into, is: TB_BaconShop_HERO_62_SKIN_A -> TB_BaconShop_HERO_62."""
    line = card_id.split("_SKIN_")[0]
    return _hero_of().get(line, line)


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
def tier_by_name() -> dict[str, int]:
    """Shop pool name -> tavern tier (the lowest, if two cards share a name)."""
    out: dict[str, int] = {}
    for _cid, name, _kind, tier, _races, _duos in pool():
        if tier and (name not in out or tier < out[name]):
            out[name] = tier
    return out


@lru_cache(maxsize=1)
def timewarps() -> dict[str, str]:
    """What the Timewarp offers: the card id -> its name."""
    return {cid: r["name"] for cid, r in _table()[0].items()
            if r.get("name") and not r.get("pool") and (r["names"][0].startswith("时空扭曲") or "_HeroPowerSpell_" in cid)}


@lru_cache(maxsize=1)
def races_by_name() -> dict[str, tuple]:
    """Shop pool name -> its tribes (none for a neutral card)."""
    out: dict[str, tuple] = {}
    for _cid, name, _kind, _tier, races, _duos in pool():
        out[name] = tuple(dict.fromkeys(out.get(name, ()) + races))
    return out


@lru_cache(maxsize=1)
def minions() -> dict[str, tuple[int, tuple]]:
    """What a player can buy to stand on the board: a minion of the shop pool or the Timewarp -> its tier and tribes."""
    tiers, races = tier_by_name(), races_by_name()
    out = {name: (tiers[name], races[name]) for _cid, name, kind, *_ in pool() if kind == "MINION" and name in tiers}
    for cid, name in timewarps().items():
        if (row := _table()[0][cid]).get("type") == "MINION":
            out.setdefault(name, (row.get("tier", 0), tuple(row.get("races", ()))))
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
