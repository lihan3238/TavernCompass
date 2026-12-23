#!/usr/bin/env python3
"""Bring the engine's card table (engine/data/cards.json) up to a new patch, from HearthstoneJSON.

  python3 tools/engine_cards.py enUS.json zhCN.json [--write]

Get both from https://api.hearthstonejson.com/v1/latest/{enUS,zhCN}/cards.json (card data is Blizzard's).
Without --write it only reports. What it does:
  - a card the table has keeps its place and takes the new name, text, tier, stats, races and pools;
  - a card of the Battlegrounds the table lacks is appended. A CardId is a position in the table and the
    networks were trained on those, so nothing is ever moved or removed;
  - numbers the scripts read (`script_data`) follow the numbers of the English text where that is
    unambiguous; the rest is listed, to be done by hand with the scripts of the changed cards.
Then: cd engine && cargo run --release --example content_report (cards without an effect yet), the
engine's tests, tools/enginecheck.py on the new patch's games. Trained networks know the appended cards
only as unseen ones until they are trained again.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

TABLE = Path(__file__).resolve().parent.parent / "engine/data/cards.json"
KIND = {"MINION": "minion", "SPELL": "spell", "BATTLEGROUND_SPELL": "tavern_spell", "HERO": "hero",
        "HERO_POWER": "hero_power", "BATTLEGROUND_QUEST_REWARD": "quest_reward"}
RACES = {"BEAST", "DEMON", "DRAGON", "ELEMENTAL", "MECHANICAL", "MURLOC", "PIRATE", "QUILBOAR", "UNDEAD",
         "ABERRATION", "NAGA", "ALL"}
# In the client's pool lists but not offered in solo games: seen in no log, off in the live rules.
NOT_OFFERED = {"BG35_881", "BG35_911", "BG36_181"}
# Offered, and not in those lists: the forms of the Paradox, one per type of the lobby.
PARADOX = re.compile(r"BG36_360t\d+$")
COMPARED = ("name", "name_zh", "tier", "atk", "hp", "armor", "cost", "races", "text", "text_zh", "pools", "golden", "normal")


def clean(text: str | None) -> str:
    """A card text without markup. One with a progress counter comes as variants split by "@": the first."""
    t = re.sub(r"<[^>]+>", "", text or "").split("@")[0].replace("[x]", "").replace("\xa0", " ")
    t = t.replace("-\n", "- ").replace("\n", " ")
    t = re.sub(r"\|4 ?\(([^,()]*),([^()]*)\)", lambda m: m[2].strip(), t)  # "2 |4(turn, turns)"
    return re.sub(r" {2,}", " ", t).strip()


def kind_of(c: dict) -> str | None:
    if c["type"] == "BATTLEGROUND_TRINKET":
        return "trinket_greater" if c.get("spellSchool") == "GREATER_TRINKET" else "trinket_lesser"
    return "dark_gift" if c.get("isBattlegroundsDarkGift") else KIND.get(c["type"])


def pools_of(c: dict, kind: str, was: list) -> list:
    offered = c["id"] not in NOT_OFFERED and not c.get("isBattlegroundsDuosExclusive")
    say = {"minion": offered and (c.get("isBattlegroundsPoolMinion") or (PARADOX.match(c["id"]) and "minion" in was)),
           "spell": offered and c.get("isBattlegroundsPoolSpell"),
           "timewarp": c.get("battlegroundsTimewarpCard"),
           "hero": offered and kind == "hero" and c.get("battlegroundsHero")}
    # Trinkets and Tier 7 cards in play are the live rules' to say: kept as they are.
    return [p for p in was if p not in say or say[p]] + [p for p, on in say.items() if on and p not in was]


def derive(c: dict, zh: dict, ids: dict, was: dict) -> dict:
    """What HearthstoneJSON says of a card, in the table's terms. ids: dbf -> id."""
    kind = kind_of(c)
    alt = "@" in (c.get("text") or "")  # variants: the table's own reading of them stands
    return {"id": c["id"], "dbf": c["dbfId"], "kind": was.get("kind", kind), "name": c.get("name", ""),
            "name_zh": zh.get("name", ""), "tier": c.get("techLevel", 0), "atk": c.get("attack", 0),
            "hp": c.get("health", 0), "armor": c.get("armor", 0),
            "cost": was.get("cost", 3) if kind == "minion" else c.get("cost", 0),
            "races": [r for r in c.get("races") or [] if r in RACES] if not was or was["races"] else [],
            "assoc": was.get("assoc", c.get("battlegroundsAssociatedRaces", [])),
            "golden": ids.get(c.get("battlegroundsPremiumDbfId"), ""), "normal": ids.get(c.get("battlegroundsNormalDbfId"), ""),
            "pools": pools_of(c, kind, was.get("pools", [])),
            "text": was["text"] if was and alt else clean(c.get("text")),
            "text_zh": was["text_zh"] if was and alt else clean(zh.get("text"))}


def extra(c: dict, ids: dict, known: dict) -> dict:
    """The rest of a new card's row."""
    mech = c.get("mechanics", [])
    out = {"keywords": [k for k in mech if k != "TRIGGER_VISUAL"], "pool_tag": int(bool(c.get("isBattlegroundsPoolMinion"))),
           "reachable": True}
    for key, link in (("hero_power", "heroPowerDbfId"), ("buddy", "battlegroundsBuddyDbfId")):
        if c.get(link) in ids:
            out[key] = ids[c[link]]
    if "BACON_SPELLCRAFT_ID" in mech and c["id"] + "t" in known:
        out["spellcraft"] = c["id"] + "t"
    if "BACON_MISSION" in mech:
        out["mission"] = True
    return out


def follow(data: list, old: str, new: str) -> tuple[list, bool]:
    """script_data with the numbers that changed in the text, and whether nothing is left to look at."""
    a, b = (re.findall(r"\d+", re.sub(r"\(\d+ (?:left|turns left)!?\)", "", t)) for t in (old, new))
    if a == b:
        return data, True
    swap = {int(x): int(y) for x, y in zip(a, b)}
    if len(a) != len(b) or any(swap[int(x)] != int(y) for x, y in zip(a, b)):
        return data, False
    return [swap.get(n, n) if n else n for n in data], True


def update(table: list[dict], en: dict, zh: dict) -> tuple[list[dict], list[str], list[str]]:
    """The new table, what changed, and the cards to look at by hand."""
    ids = {c["dbfId"]: i for i, c in en.items()}
    have = {r["id"] for r in table}
    out, said, hand = [], [], []
    for r in table:
        c = en.get(r["id"])
        if c is None:
            said.append(f"gone from the client, kept: {r['id']} {r['name_zh']}")
            out.append(r)
            continue
        new = {**r, **derive(c, zh[r["id"]], ids, r)}
        for k in ("races", "text", "text_zh"):  # another order, other spaces: no change
            if sorted(new[k]) == sorted(r[k]) if k == "races" else new[k].replace(" ", "") == r[k].replace(" ", ""):
                new[k] = r[k]
        if new["pools"] != r["pools"]:
            new["reachable"] = r["reachable"] or bool(new["pools"])
        diff = [k for k in COMPARED if new[k] != r[k]]
        if "text" in diff:
            new["script_data"], ok = follow(r.get("script_data") or [], r["text"], new["text"])
            hand.append(f"{r['id']} {new['name_zh']}: {r['text']}  ->  {new['text']}" + ("" if ok else "  [script_data by hand]"))
            if not new["script_data"]:
                del new["script_data"]
        said += [f"{r['id']} {new['name_zh']} {k}: {r[k]!r} -> {new[k]!r}" for k in diff]
        out.append(new)
    last = max(r["dbf"] for r in table)
    for i, c in sorted(en.items(), key=lambda x: x[1]["dbfId"]):
        bg = c.get("set") == "BATTLEGROUNDS" or i.startswith(("BG", "TB_Bacon"))
        now = c.get("isBattlegroundsPoolMinion") or c.get("isBattlegroundsPoolSpell") or c.get("battlegroundsTimewarpCard")
        if i in have or not bg or kind_of(c) is None or c.get("battlegroundsSkinParentId") or not (c["dbfId"] > last or now):
            continue
        out.append({**derive(c, zh.get(i, {}), ids, {}), **extra(c, ids, en)})
        said.append(f"new: {i} {out[-1]['name_zh']} ({out[-1]['kind']}, tier {out[-1]['tier']}) {out[-1]['text']}")
        hand.append(f"{i} {out[-1]['name_zh']}: new")
    return out, said, hand


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("en", type=Path)
    ap.add_argument("zh", type=Path)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    en, zh = ({c["id"]: c for c in json.loads(p.read_text(encoding="utf-8"))} for p in (args.en, args.zh))
    db = json.loads(TABLE.read_text(encoding="utf-8"))
    table, said, hand = update(db["cards"], en, zh)
    print("\n".join(said) or "nothing changed")
    if hand:
        print("\nscripts to look at:\n  " + "\n  ".join(hand))
    if args.write and said:
        db["meta"]["count"] = len(table)
        rows = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in table)
        TABLE.write_text(f'{{"meta":{json.dumps(db["meta"], ensure_ascii=False)},"cards":[\n{rows}\n]}}\n', encoding="utf-8")
        print(f"\n{len(table)} cards -> {TABLE}")


if __name__ == "__main__":
    main()
