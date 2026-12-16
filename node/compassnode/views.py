"""The JSON behind the node's pages (/api/v2/web/...): plain dicts built from the same ItemStore
and ratings code the overlay uses. Only what a page shows goes out; keys are cut to their short
form (items.short_key), as on every page.
"""
from __future__ import annotations

from taverncompass import cards
from taverncompass.commons import items as it
from taverncompass.events import RACE_ZH
from taverncompass.guides import parse
from taverncompass.guides import split as split_guides

from . import insight
from .db import Db

SORTS = ("rank", "new", "likes", "games")
LICENSES = ("CC0 1.0", "CC BY 4.0", "CC BY-SA 4.0")


def tribe(key: str) -> dict:
    return {"key": key, "zh": RACE_ZH.get(key, key)}


def card(name: str) -> list:
    """[name, tavern tier] (tier 0: not in the shop pool)."""
    return [name, cards.tier_by_name().get(name, 0)]


def by_tier(names) -> list[list]:
    return [card(n) for n in sorted(names, key=lambda n: (cards.tier_by_name().get(n, 9), n))]


def _rating(g: dict) -> dict:
    return {k: g[k] for k in ("tier", "firm", "games", "n_eff", "delta", "final_games", "final_avg", "final_top4")}


def summary(g: dict, details: dict) -> dict:
    """A guide as a list shows it."""
    d = details.get(g["root"])
    return {"id": g["id"], "name": g["name"], "author": g["author"], "key": it.short_key(g["key"]), "day": g["day"],
            "season": g["season"], "tribes": [tribe(t) for t in g["tribes"]], "core": by_tier(g["core"]),
            "extra": len(g["extra"]), "likes": g["likes"], "versions": g["versions"], "root": g["root"],
            "parent": g["parent"], "author_rating": g["rating"], "expired": g["expired"], **_rating(g),
            "places": d["places"] if d else [0] * 8}


def site(db: Db, name: str) -> dict:
    s = db.stats_file()
    return {"name": name, "totals": db.totals(), "builds": s["builds"], "licenses": list(LICENSES)}


def heroes(db: Db) -> dict:
    s = db.stats_file()
    places = db.hero_places(s["builds"])
    rows = []
    for hero, h in s["heroes"].items():
        if not h.get("games"):
            continue  # only ever offered: no place to show
        rows.append({"id": hero, "name": cards.name_of(hero) or hero, "games": h["games"], "avg_place": h["avg_place"],
                     "interval": insight.interval(h["avg_place"], h["games"]), "top4": h["top4"], "first": h["first"],
                     "pick_rate": h.get("pick_rate"), "offered": h.get("offered", 0),
                     "places": places.get(hero, [0] * 8)})
    rows.sort(key=lambda r: (r["avg_place"], -r["games"]))
    return {"source": s["source"], "builds": s["builds"], "games": sum(r["games"] for r in rows), "heroes": rows}


def guides(db: Db, tribe_key: str = "", sort: str = "rank", q: str = "", all_versions: bool = False) -> dict:
    """The list page: best version per line (or every version), filtered and sorted as asked."""
    gs = db.guides() if all_versions else db.best_versions()
    tribes = sorted({t for g in gs for t in g["tribes"]})
    if tribe_key == "NONE":
        gs = [g for g in gs if not g["tribes"]]
    elif tribe_key:
        gs = [g for g in gs if tribe_key in g["tribes"]]
    q = q.strip()
    if q:
        gs = [g for g in gs if q in g["name"] or q in g["author"] or any(q in n for n in g["core"] + g["extra"])]
    if sort == "new":
        gs = sorted(gs, key=lambda g: -g["seq"])
    elif sort == "likes":
        gs = sorted(gs, key=lambda g: (-g["likes"], -g["seq"]))
    elif sort == "games":
        gs = sorted(gs, key=lambda g: (-g["games"], -g["seq"]))
    details = db.line_details()
    return {"guides": [summary(g, details) for g in gs], "tribes": [tribe(t) for t in tribes]}


def find(db: Db, gid: str) -> dict | None:
    return next((g for g in db.guides() if g["id"] == gid), None) if it.is_hex(gid, 12) else None


def guide(db: Db, g: dict, liked: bool) -> dict:
    """The detail page: the guide's text and fields, its line's rating by landmark turn, where its
    followers finished, and every version of the line."""
    text = db.guide_text(g["id"])
    c = parse(text)[0]
    details = db.line_details()
    d = details.get(g["root"])
    everyone = db.guides()
    line = sorted((x for x in everyone if x["root"] == g["root"]), key=lambda x: x["seq"])
    parent = next((x for x in everyone if x["id"] == g["parent"]), None)
    return {**summary(g, details), "core": by_tier(c.core), "extra": by_tier(c.extra), "trinkets": c.trinkets,
            "heroes": [cards.name_of(h) or h for h in c.heroes], "timing": c.timing, "tips": c.tips,
            "source": c.source, "license": g["license"], "text": text, "gone": g["gone"],
            "suggest": by_tier(g["suggest"]), "liked": liked, "turns": insight.turn_rows(d),
            "final_places": d["final_places"] if d else [0] * 8,
            "parent": {"id": parent["id"], "name": parent["name"], "author": parent["author"]} if parent else None,
            "line": [{"id": x["id"], "name": x["name"], "author": x["author"], "key": it.short_key(x["key"]),
                      "day": x["day"], "likes": x["likes"], "parent": x["parent"], "expired": x["expired"]}
                     for x in line],
            "best": next(x["id"] for x in everyone if x["root"] == g["root"])}


def draft(db: Db, g: dict) -> str:
    """A guide to improve: its text minus its author and license lines (the reviser writes their
    own), with "基于：" naming it."""
    keep = [line for line in split_guides(db.guide_text(g["id"]))[0].splitlines()
            if not line.lstrip().startswith(("作者", "许可", "基于", "来源"))]
    return "\n".join(keep) + f"\n基于：{g['id']}\n"


def check(text: str, author: str, license: str) -> dict:
    """The publish form's live check: what the text parses to, what is wrong, how complete it is
    (the completeness only guides the author; nothing requires it)."""
    full = it.with_header(text, author, license)
    error = ""
    try:
        it.check_guide(full)
    except it.Rejected as e:
        error = str(e)
    comps = parse(full)
    if not comps:
        return {"error": error or "还没有“流派：”开头的一行", "completeness": 0, "hints": ["先写“流派：名称”"]}
    c = comps[0]
    tiers = cards.tier_by_name()
    parts = [(len(c.core) >= 3, 30, "核心卡写 3 张以上"), (len(c.tips) >= 40, 25, "要点写写怎么运营（40 字以上）"),
             (bool(c.timing), 15, "写成型时机，比如“6 本，第 9 回合前后”"), (bool(c.heroes), 15, "写适合的英雄"),
             (bool(c.extra), 15, "写辅助卡（过渡或加分的）")]
    return {"error": error, "name": c.name, "tribes": [RACE_ZH.get(t, t) for t in c.tribes],
            "core": [(n, tiers.get(n, 0)) for n in c.core], "extra": [(n, tiers.get(n, 0)) for n in c.extra],
            "heroes": [cards.name_of(h) for h in c.heroes], "unknown": c.unknown,
            "completeness": sum(w for ok, w, _ in parts if ok), "hints": [h for ok, _, h in parts if not ok]}


def card_list(db: Db, tier: int = 0) -> dict:
    rows, boards, builds = db.card_usage()
    places = db.card_places()
    races = cards.races_by_name()
    out = [{**r, "interval": insight.interval(r["avg_place"], r["boards"]), "places": places.get(r["name"], [0] * 8),
            "tribes": [tribe(t) for t in races.get(r["name"], ()) if t != "ALL"]}
           for r in rows if not tier or r["tier"] == tier]
    return {"boards": boards, "builds": builds, "cards": out}


def card_page(db: Db, name: str) -> dict:
    rows, boards, builds = db.card_usage()
    u = next((r for r in rows if r["name"] == name), None)
    details = db.line_details()
    uses = []
    for g in db.best_versions():
        role = "core" if name in g["core"] else "extra" if name in g["extra"] else ""
        if role:
            uses.append({**summary(g, details), "role": role})
    return {"name": name, "tier": cards.tier_by_name()[name],
            "tribes": [tribe(t) for t in cards.races_by_name().get(name, ()) if t != "ALL"],
            "boards": boards, "builds": builds,
            "usage": {**u, "interval": insight.interval(u["avg_place"], u["boards"])} if u else None,
            "places": db.card_places().get(name, [0] * 8),
            "together": [[n, cards.tier_by_name().get(n, 0), round(share, 3)] for n, share in db.card_together(name)],
            "guides": uses}


def pool() -> dict:
    """Names the publish form offers: shop pool cards (with tier and tribes), heroes, trinkets."""
    table = cards._table()[0]
    heroes = sorted({r["name"] for cid, r in table.items() if r.get("type") == "HERO" and "_SKIN_" not in cid
                     and r.get("name")})
    trinkets = sorted({r["name"] for r in table.values() if r.get("type") == "BATTLEGROUND_TRINKET" and r.get("name")})
    races = cards.races_by_name()
    return {"cards": [[n, t, [RACE_ZH.get(r, r) for r in races.get(n, ()) if r != "ALL"]]
                      for n, t in sorted(cards.tier_by_name().items(), key=lambda kv: (kv[1], kv[0]))],
            "heroes": heroes, "trinkets": trinkets}
