"""Build taverncompass/data/bg_cards.json from HearthstoneJSON's zhCN cards.json.

Usage: python3 tools/make_cards.py CARDS_JSON
Get CARDS_JSON from https://api.hearthstonejson.com/v1/latest/zhCN/cards.json (card data is
Blizzard's, published by HearthstoneJSON). Rebuild after a patch that adds cards.
"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "taverncompass" / "data" / "bg_cards.json"


def wanted(c):
    cid = str(c.get("id", ""))
    return (c.get("techLevel") or c.get("battlegroundsHero") or c.get("isBattlegroundsPoolMinion")
            or cid.startswith(("BG", "TB_Bacon"))) and c.get("type") != "ENCHANTMENT"


cards = json.load(open(sys.argv[1], encoding="utf-8"))
out = {}
for c in cards:
    if not wanted(c):
        continue
    row = {"dbf": c["dbfId"], "name": c.get("name", ""), "type": c.get("type", "")}
    if c.get("races"):
        row["races"] = c["races"]
    if c.get("techLevel"):
        row["tier"] = c["techLevel"]
    if c.get("isBattlegroundsPoolMinion") or c.get("isBattlegroundsPoolSpell"):
        row["pool"] = 1  # in the shop pool this season (tokens, golden copies and time-warp cards are not)
    if "MAGNETIC" in (c.get("mechanics") or []):
        row["magnetic"] = 1  # merged into a Mech when played next to one: then an enchantment on it
    if c.get("isBattlegroundsDuosExclusive"):
        row["duos"] = 1  # only in Duos
    out[c["id"]] = row
OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")
print(f"{len(out)} cards -> {OUT} ({OUT.stat().st_size // 1024} KiB)")
