"""The JSON behind the node's pages (/api/web/...): plain dicts built from the same ItemStore
and ratings code the overlay uses. Only what a page shows goes out; keys are cut to their short
form (items.short_key), as on every page.
"""
from __future__ import annotations

from taverncompass import cards, ratings
from taverncompass.commons import items as it
from taverncompass.commons import sync
from taverncompass.english import TEXTS
from taverncompass.events import RACE_ZH
from taverncompass.guides import SHORT, key_of, named, parse, review, translated, translations
from taverncompass.guides import split as split_guides
from taverncompass.i18n import t

from . import insight
from .db import Db

AUTHORS = {"匿名": "Anonymous", "Claude（模拟推演）": "Claude (simulated)"}  # who signs our own guides
LICENSES = ("CC0 1.0", "CC BY 4.0", "CC BY-SA 4.0")


def tribe(key: str) -> dict:
    return {"key": key, "zh": RACE_ZH.get(key, key)}


def card(name: str) -> list:
    """[name, tavern tier] (tier 0: not in the shop pool)."""
    return [name, cards.tier_by_name().get(name, 0)]


def by_tier(names) -> list[list]:
    return [card(n) for n in sorted(names, key=lambda n: (cards.tier_by_name().get(n, 9), n))]


def _rating(g: dict) -> dict:
    return {k: g[k] for k in ("tier", "games", "n_eff", "delta", "status", "reason", "gone")}


def summary(g: dict) -> dict:
    """A guide as a list shows it."""
    return {"id": g["id"], "name": g["name"], "author": g["author"], "key": it.short_key(g["key"]), "day": g["day"],
            "season": g["season"], "tribes": [tribe(t) for t in g["tribes"]], "core": by_tier(g["core"]),
            "likes": g["likes"], "versions": g["versions"], **_rating(g),
            "why": ratings.REASONS.get(g["reason"], ""), "places": g["places"]}


def peers(db: Db) -> list[dict]:
    """The nodes at public addresses this one copies from (an owner's own ones inside a private network stay
    off the pages)."""
    return [{k: p[k] for k in ("url", "checked", "error")} for p in db.peers() if sync.public_url(p["url"]) == p["url"]]


def site(name: str) -> dict:
    return {"name": name, "licenses": list(LICENSES)}


def heroes(db: Db) -> dict:
    s = db.stats_file()
    rows = []
    for hero, h in s["heroes"].items():
        if not h["games"]:
            continue  # only ever offered: no place to show
        rows.append({"id": hero, "name": cards.name_of(hero) or hero, "games": h["games"], "avg_place": h["avg_place"],
                     "interval": insight.interval(h["avg_place"], h["games"]), "top4": h["top4"], "first": h["first"],
                     "pick_rate": h.get("pick_rate"), "offered": h.get("offered", 0),
                     "places": h["places"]})
    rows.sort(key=lambda r: (r["avg_place"], -r["games"]))
    return {"builds": s["builds"], "games": s["games"], "heroes": rows}


def guides(db: Db) -> dict:
    """Every guide, the best first; the page filters and sorts them itself (`seq`: the order they came in;
    `extra`: cards to search)."""
    return {"guides": [{**summary(g), "seq": g["seq"], "extra": list(map(card, g["extra"] + g["others"]))} for g in db.guides()]}


def find(db: Db, gid: str) -> dict | None:
    """A guide, by its id or the beginning of it (guides.named), with its `text`. The list may be some minutes old
    (ItemStore._cached): one hidden or taken back since has none."""
    guides = {g["id"]: g for g in db.guides()}
    g = guides.get(named(gid, sorted(guides)))
    text = db.guide_text(g["id"]) if g else None
    return {**g, "text": text} if text else None


def names_of(heroes) -> list[str]:
    """Each once: some have several ids of one name."""
    return list(dict.fromkeys(cards.name_of(h) or h for h in heroes))


def places(c) -> list[dict]:
    """The final board of a guide, place by place: the card each waits for and how many, whether it is core, what holds the
    place until then, and the time-warped cards that are better still. A guide that names none: the places it has several cards for."""
    out = []
    for name, times in (c.board or dict.fromkeys(c.ranks, 1)).items():
        line = c.line(name)
        at = line.index(name)
        out.append({"card": card(name), "times": times, "core": name in c.core,
                    "until": [card(n) for n in line[at + 1:]], "luck": [card(n) for n in line[:at]]})
    return out


def lists(c) -> dict:
    """The cards of a guide (`extra`: the support cards that are neither on the final board nor early ones), and its heroes."""
    return {"core": by_tier(c.core), "extra": by_tier(n for n in c.extra if n not in c.board and n not in c.early), "early": by_tier(c.early),
            "board": places(c), "aside": c.aside, "picks": list(filter(None, map(cards.name_of, c.picks))), "heroes": names_of(c.heroes)}


def guide(db: Db, g: dict, liked: bool, mine: bool) -> dict:
    """The detail page: the guide's text and fields, its rating by landmark turn, where its
    followers finished, its status (and the guide that takes its place), and every version of its
    line."""
    text = g["text"]
    c = parse(text)[0]
    everyone = {x["id"]: x for x in db.guides()}
    line = sorted((x for x in everyone.values() if x["root"] == g["root"]), key=lambda x: x["seq"])

    def ref(x):
        return {"id": x["id"], "name": x["name"], "author": x["author"]} if x else None

    return {**summary(g), **lists(c), "timing": c.timing, "tips": c.tips,
            "en": {"timing": en.timing, "tips": en.tips, "aside": en.aside} if (en := translations().get(g["id"][:SHORT])) else None,
            "source": c.source, "license": g["license"], "text": text,
            "suggest": by_tier(g["suggest"]), "liked": liked, "mine": mine, "turns": insight.turn_rows(g["turns"]),
            "parent": ref(everyone.get(g["parent"])), "by": ref(everyone.get(g["by"])),
            "line": [{"id": x["id"], "name": x["name"], "author": x["author"], "day": x["day"], "likes": x["likes"],
                      "parent": x["parent"], "status": x["status"], "why": ratings.REASONS.get(x["reason"], "")}
                     for x in line]}


def draft(g: dict) -> dict:
    """A guide to improve: its text minus its author and license lines (the reviser writes their own), with "基于："
    naming it. In both languages, as caches answer everyone alike; a guide with no English of ours stays as written."""
    text = split_guides(g["text"])[0]

    def form(text: str, parent: str) -> str:
        keep = [line for line in text.splitlines() if key_of(line)[0] not in ("author", "license", "parent", "source")]
        return "\n".join([*keep, f"{parent}{g['id']}", ""])
    return {"text": form(text, "基于："), "en": form(translated().get(g["id"][:SHORT], text), "Based on: ")}


def check(text: str, author: str, license: str) -> dict:
    """The publish form's live check: what the text parses to, what is wrong, what it could say more."""
    full = it.with_header(text, author, license)
    error = ""
    try:
        it.check_guide(full)
    except it.Rejected as e:
        error = str(e)
    comps = parse(full)
    if not comps:
        return {"error": error or t("还没有“流派：”开头的一行"), "hints": [t("先写“流派：名称”")]}
    c = comps[0]
    more = [(len(c.core) >= 3, t("核心卡写 3 张以上")), (len(c.tips) >= 40, t("要点写写怎么运营（40 字以上）")),
            (all(c.shape), t("成型写几本、第几回合，比如“6 本，第 9 回合前后”")), (bool(c.heroes), t("写适合的英雄")),
            (bool(c.board), t("写成型阵容，比如“成型阵容：甲×2、乙>丙”：乙没来之前先用丙")), (bool(c.extra), t("写辅助卡或过渡卡"))]
    return {"error": error, "name": c.name, "tribes": [RACE_ZH.get(t, t) for t in c.tribes],
            **lists(c), "unknown": c.unknown,
            "hints": review(c)[1] + [h for ok, h in more if not ok]}


def has_card(name: str) -> bool:
    return name in cards.minions() or name in cards.tier_by_name()


def _tribes(name: str) -> list[dict]:
    races = cards.minions()[name][1] if name in cards.minions() else cards.races_by_name()[name]
    return [tribe(r) for r in races if r != "ALL"]


def card_list(db: Db) -> dict:
    s, rows = db.stats_file(), db.card_usage()
    return {"games": s["games"], "builds": s["builds"],
            "cards": [{**r, "interval": insight.interval(r["avg_place"], r["games"]), "tribes": _tribes(r["name"])} for r in rows]}


def card_page(db: Db, name: str) -> dict:
    """A card's page (`has_card`). `spell`: it never stands on a board, so nothing is counted of it."""
    minions = cards.minions()
    spell = name not in minions
    u = next((r for r in db.card_usage() if r["name"] == name), None)
    uses = []
    for g in db.active_guides():
        role = ("core" if name in g["core"] else "early" if name in g["early"] or name in g["others"]
                else "extra" if name in g["extra"] else "")
        if role:
            uses.append({**summary(g), "role": role})
    return {"name": name, "tier": cards.tier_by_name()[name] if spell else minions[name][0], "tribes": _tribes(name), "spell": spell,
            "usage": {**u, "interval": insight.interval(u["avg_place"], u["games"])} if u else None,
            "together": [[n, minions[n][0], round(share, 3)] for n, share in db.card_together(name)],
            "guides": uses}


def pool() -> dict:
    """Names the publish form offers: shop pool cards (with tier and tribes), heroes, time-warp cards."""
    table = cards._table()[0]
    heroes = sorted({r["name"] for cid, r in table.items() if r.get("type") == "HERO" and cards.base_hero_id(cid) == cid
                     and r.get("name")})
    races = cards.races_by_name()
    return {"cards": [[n, t, [RACE_ZH.get(r, r) for r in races.get(n, ()) if r != "ALL"]]
                      for n, t in sorted(cards.tier_by_name().items(), key=lambda kv: (kv[1], kv[0]))],
            "heroes": heroes, "picks": sorted(set(cards.timewarps().values()))}


def names() -> dict:
    """What the English pages show for the names in every other answer, which stay Chinese: cards, heroes and
    tribes by name; our own guides by the first digits of their ids, and who signs them."""
    table = cards._table()[0].values()
    out = {r["names"][0]: r["names"][1] for r in sorted(table, key=lambda r: bool(r.get("pool"))) if r["names"][0] != r["names"][1]}
    return {"cards": {**out, **{zh: TEXTS[zh] for zh in RACE_ZH.values()}},
            "guides": {i: c.name for i, c in translations().items()}, "authors": AUTHORS}
