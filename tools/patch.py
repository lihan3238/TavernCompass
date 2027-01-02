#!/usr/bin/env python3
"""Follow the game's patches: the card tables, the versions of the rules, and which scripts a patch leaves behind.

  python3 tools/patch.py                     which version the tables are of, what is published, what the games show
  python3 tools/patch.py update [BUILD]      bring the tables to the newest published build (or this one)
  python3 tools/patch.py scripts [ID ...]    after work on scripts: these are written for the present texts; which
                                             numbers every script reads is measured again (examples/probe.rs)
  python3 tools/patch.py auto                update, check, commit: what a timer runs. It ends with what is left

A version of the rules is named after the client build whose cards it has. The data is Blizzard's, published by
HearthstoneJSON (api.hearthstonejson.com) for every build, and by HearthSim/hsdata with the tags HearthstoneJSON leaves
out (which cards the Timewarps offer, and to whom; the types a hero is banned with or needs; which minions take no Dark Gift). What `update` does:

- engine/data/cards.json: each card takes the new name, texts, Tier, stats, costs, types, keywords and pools. A CardId
  is a position in the table and the networks were trained on those: new cards are appended, nothing is moved or
  removed. A card gone from the client leaves the pools.
- engine/data/history.json: what the changed cards had before, so that the engine can still play by every earlier
  version (HSBG_RULES) and a recorded game is replayed under the rules it was played by (ai/tcai/games.py).
- taverncompass/data/bg_cards.json: the overlay's names.
- taverncompass/data/rules.json: every version's printed Attack and Health, by which a game tells its version
  (taverncompass/rules.py).

A script reads its numbers from the text (`Me::num`), so it follows a patch that changes only them. A row says what it
cannot follow: `fixed` lists the numbers of the text the script does not read (measured), and `stale` holds the
text the script was written for when the present one differs in more than the numbers it reads ("": none was). The engine treats a
stale card as one without a script: nothing is said of boards and choices that have it. So a patch costs work
only for the cards with new words, and `auto` names them with the scripts whose words are nearest.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ai")]
TABLE, HISTORY = ROOT / "engine/data/cards.json", ROOT / "engine/data/history.json"
NAMES = ROOT / "taverncompass/data/bg_cards.json"
PRINTS = ROOT / "taverncompass/data/rules.json"
API = "https://api.hearthstonejson.com/v1/"
DEFS = ("https://cdn.jsdelivr.net/gh/HearthSim/hsdata@{}/CardDefs.Bacon.xml", "https://raw.githubusercontent.com/HearthSim/hsdata/{}/CardDefs.Bacon.xml")
CACHE = Path.home() / ".cache/taverncompass/hearthstonejson"
KIND = {"MINION": "minion", "SPELL": "spell", "BATTLEGROUND_SPELL": "tavern_spell", "HERO": "hero",
        "HERO_POWER": "hero_power", "BATTLEGROUND_QUEST_REWARD": "quest_reward"}
RACES = {"BEAST", "DEMON", "DRAGON", "ELEMENTAL", "MECHANICAL", "MURLOC", "PIRATE", "QUILBOAR", "UNDEAD",
         "ABERRATION", "NAGA", "ALL"}
# What a body has: follows the client. The table's other keywords come from tags HearthstoneJSON does not show.
BODY = {"TAUNT", "DIVINE_SHIELD", "REBORN", "WINDFURY", "VENOMOUS", "STEALTH", "RESILIENT", "MAGNETIC", "BATTLECRY",
        "DEATHRATTLE", "AVENGE", "BACON_RALLY"}
SAID = ("name", "name_zh", "tier", "atk", "hp", "armor", "cost", "bg_cost", "races", "keywords", "text", "text_zh", "pools", "golden",
        "normal")
# The Timewarps by the client's tags (`tagged`): in the pool; for any player, whatever the lobby's types; also for
# players who are not in the type; the weight; needs a warband of four, or of three different types.
TW_POOL, TW_FREE, TW_ANY, TW_WEIGHT, TW_FOUR, TW_MIXED = "4408", "4463", "4462", "4479", "4539", "5003"
# The type whose lobbies a hero is out of, and the types by the client's numbers.
BANNED_WITH = "2703"
# Minions no Dark Gift goes on.
GIFTLESS = {"4785", "4955"}
# Tavern spells no effect gives or casts at random, nor teaches to a minion.
NOT_RANDOM = "3391"
NUMBERS = {"11": "UNDEAD", "14": "MURLOC", "15": "DEMON", "17": "MECHANICAL", "18": "ELEMENTAL", "20": "BEAST", "23": "PIRATE",
           "24": "DRAGON", "43": "QUILBOAR", "92": "NAGA", "126": "ABERRATION"}
TAGGED = ("tw_offered", "tw_types", "tw_free", "tw_any", "tw_weight", "tw_min_minions", "tw_mixed", "banned_with", "no_gift", "no_random")
KEYWORDS = r"(?:(?:Divine Shield|Taunt|Reborn|Windfury|Venomous|Stealth|Resilient|Magnetic)\b[,. ]*)+"
PLAIN = ("Divine Shield", "Taunt", "Reborn", "Windfury", "Venomous", "Stealth", "Resilient", "Magnetic", ",", ".", " ")


class Version(NamedTuple):
    rules: str
    rows: dict[str, dict]  # id -> row
    live: dict  # `meta.live` in its time


# ---- texts and scripts

def clean(text: str | None) -> str:
    """A card text without markup. One with a progress counter comes as variants split by "@": the first."""
    t = re.sub(r"<[^>]+>", "", text or "").split("@")[0].replace("[x]", "").replace("\xa0", " ")
    t = t.replace("-\n", "- ").replace("\n", " ")
    t = re.sub(r"\|4 ?\(([^,()]*),([^()]*)\)", lambda m: m[2].strip(), t)  # "2 |4(turn, turns)"
    t = re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", t)  # a line broken inside a Chinese sentence
    return re.sub(r" {2,}", " ", t).strip()


def numbers(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"[0-9]+", text)]


def words(text: str) -> str:
    """The words of a text, without its numbers and without the keywords of the body it begins with: those are data."""
    return re.sub(r"[0-9]+", "#", re.sub("^" + KEYWORDS, "", text)).lower().replace(" ", "")


def plain(text: str) -> bool:
    """Only keywords the engine knows: no script is needed (script::implemented)."""
    for x in PLAIN:
        text = text.replace(x, "")
    return not text


def follows(was: str, now: str, fixed: list[int]) -> bool:
    """Whether a script written for the text `was` does what `now` says."""
    a, b = numbers(was), numbers(now)
    return plain(now) or words(was) == words(now) and all(a[k] == b[k] for k in fixed if k < len(a))


def in_step(was: str, was_golden: str, now: str, now_golden: str) -> bool:
    """Whether the golden numbers are still the same multiples of the normal ones (scripts double them)."""
    a, g, b, h = map(numbers, (was, was_golden, now, now_golden))
    if not len(a) == len(g) == len(b) == len(h):
        return (a, g) == (b, h) or len(a) != len(g) and a == b
    return all(gk * bk == hk * ak for ak, gk, bk, hk in zip(a, g, b, h))


def settle(versions: list[Version]) -> None:
    """Write `stale` and `fixed` anew in every version: the script is one, and written for one text."""
    now = versions[0].rows
    had = {i: r["fixed"] for i, r in now.items() if "fixed" in r}
    for rows in (v.rows for v in versions):
        # Anew once the newest is settled: a script that follows it is as good as written for what the card says now.
        written = {i: r.get("stale", r["text"]) for i, r in now.items()}
        for i, r in rows.items():
            r.pop("fixed", None)  # the script's as well: the same in every version
            if i in had:
                r["fixed"] = had[i]
            fixed = had.get(r["normal"] or i, [])
            ok = follows(written[i], r["text"], fixed)
            if ok and r["normal"] in rows:
                n, said = r["normal"], written[r["normal"]]
                if "stale" not in now[n]:  # the golden one alone is left behind: what the normal one said beside the words it is for
                    said = next((v.rows[n]["text"] for v in versions if v.rows.get(i, {}).get("text") == written[i]), said)
                ok = in_step(said, written[i], rows[n]["text"], r["text"])
            if ok:
                r.pop("stale", None)
            else:
                r["stale"] = written[i]


# ---- the client's cards as rows of the table

def kind_of(c: dict) -> str | None:
    if c["type"] == "BATTLEGROUND_TRINKET":
        return "trinket_greater" if c.get("spellSchool") == "GREATER_TRINKET" else "trinket_lesser"
    return "dark_gift" if c.get("isBattlegroundsDarkGift") else KIND.get(c["type"])


def pools_of(c: dict, kind: str, was: list, never: list) -> list:
    offered = c["id"] not in never and not c.get("isBattlegroundsDuosExclusive")
    say = {"minion": offered and c.get("isBattlegroundsPoolMinion"),
           "spell": offered and c.get("isBattlegroundsPoolSpell"),
           "timewarp": c["id"] not in never and ("tw_offered" in c.get("said", {}) or c.get("battlegroundsTimewarpCard")),
           "hero": offered and kind == "hero" and c.get("battlegroundsHero")}
    # Trinkets and Tier 7 cards in play are the live rules' to say: kept as they are.
    return [p for p in was if p not in say or say[p]] + [p for p, on in say.items() if on and p not in was]


def derive(c: dict, zh: dict, ids: dict, was: dict, never: list) -> dict:
    """What HearthstoneJSON says of a card, in the table's terms. ids: dbf -> id."""
    kind = kind_of(c)
    # Those its text begins with too: Timewarped Hardlight's Divine Shield is in no tag there, and every one in a real game has it.
    begins = re.match(KEYWORDS, clean(c.get("text")) + " ") if kind == "minion" else None
    says = {k.strip().upper().replace(" ", "_") for k in re.split("[,.]", begins[0])} if begins else set()
    has = ({"RESILIENT" if k == "KEYWORD_RESILIENT" else k for k in c.get("mechanics", [])} | says) & BODY
    keep = [k for k in was.get("keywords", []) if k not in BODY or k in has or kind != "minion"]
    own = re.search(r"This costs \((\d+)\)", clean(c.get("text")))
    row = {"id": c["id"], "dbf": c["dbfId"], "kind": was.get("kind", kind), "name": c.get("name", ""),
           "name_zh": zh.get("name", ""), "tier": c.get("techLevel", 0), "atk": c.get("attack", 0),
           "hp": c.get("health", 0), "armor": c.get("armor", 0),
           "cost": was.get("cost", 3) if kind == "minion" else c.get("cost", 0),
           "races": [r for r in c.get("races") or [] if r in RACES] if not was or was["races"] else [],
           "assoc": was.get("assoc", c.get("battlegroundsAssociatedRaces", [])),
           "keywords": keep + sorted(has - set(keep)) if kind == "minion" else keep,
           "golden": ids.get(c.get("battlegroundsPremiumDbfId"), ""), "normal": ids.get(c.get("battlegroundsNormalDbfId"), ""),
           "pools": pools_of(c, kind, was.get("pools", []), never), "text": clean(c.get("text")), "text_zh": clean(zh.get("text"))}
    if kind == "minion" and own:
        row["bg_cost"] = int(own[1])
    if row["kind"] == "hero_power":
        row["no_cost"] = bool(c.get("hideCost"))  # the client shows none: it cannot be pressed
    if kind == "hero":
        row["assoc"] = []
    return row | {k: v for k, v in c.get("said", {}).items() if k != "tw_offered" or c["id"] not in never}


def extra(c: dict, ids: dict, known: dict) -> dict:
    """The rest of a new card's row."""
    mech = c.get("mechanics", [])
    out = {"pool_tag": int(bool(c.get("isBattlegroundsPoolMinion"))), "reachable": True,
           "keywords": ["RESILIENT" if k == "KEYWORD_RESILIENT" else k for k in mech if k != "TRIGGER_VISUAL"]}
    for key, link in (("hero_power", "heroPowerDbfId"), ("buddy", "battlegroundsBuddyDbfId")):
        if c.get(link) in ids:
            out[key] = ids[c[link]]
    if "BACON_SPELLCRAFT_ID" in mech and c["id"] + "t" in known:
        out["spellcraft"] = c["id"] + "t"
    if "BACON_MISSION" in mech:
        out["mission"] = True
    return out


def update(table: list[dict], en: dict, zh: dict, never: list) -> list[dict]:
    """The table with the client's cards `en` and `zh` (by id)."""
    ids = {c["dbfId"]: i for i, c in en.items()}
    have, last, out = {r["id"] for r in table}, max(r["dbf"] for r in table), []
    for r in table:
        c = en.get(r["id"])
        if c is None:
            out.append(r | {"pools": []})
            continue
        new = {k: v for k, v in r.items() if k not in TAGGED} | derive(c, zh[r["id"]], ids, r, never)
        if "bg_cost" in r and "This costs (" not in new["text"]:
            del new["bg_cost"]
        for k in ("assoc", "races", "keywords", "text", "text_zh"):  # another order, other spaces: no change
            if sorted(new[k]) == sorted(r[k]) if isinstance(new[k], list) else new[k].replace(" ", "") == r[k].replace(" ", ""):
                new[k] = r[k]
        new["reachable"] = r["reachable"] or bool(new["pools"])
        if new["text"] != r["text"] and "stale" not in r:
            new["stale"] = r["text"]  # what the script is for, until `settle` finds that it follows
        out.append(new)
    for i, c in sorted(en.items(), key=lambda x: x[1]["dbfId"]):
        bg = c.get("set") == "BATTLEGROUNDS" or i.startswith(("BG", "TB_Bacon"))
        now = c.get("isBattlegroundsPoolMinion") or c.get("isBattlegroundsPoolSpell") or "tw_offered" in c.get("said", {}) or c.get("battlegroundsTimewarpCard")
        if i in have or not bg or "type" not in c or kind_of(c) is None or c.get("battlegroundsSkinParentId") or not (c["dbfId"] > last or now):
            continue
        r = derive(c, zh.get(i, {}), ids, {}, never) | extra(c, ids, en)
        out.append(r if plain(r["text"]) else r | {"stale": ""})
    return out


def names(en: dict, zh: dict) -> dict:
    """The overlay's table: names (`en` where it is another one), types, Tiers and what is in the shop."""
    out, by_dbf = {}, {c["dbfId"]: i for i, c in zh.items()}
    for i, c in zh.items():
        wanted = (c.get("techLevel") or c.get("battlegroundsHero") or c.get("isBattlegroundsPoolMinion")
                  or i.startswith(("BG", "TB_Bacon"))) and c.get("type") != "ENCHANTMENT"
        if not wanted:
            continue
        row = {"dbf": c["dbfId"], "name": c.get("name", ""), "type": c.get("type", "")}
        if (name := en.get(i, {}).get("name", "")) and name != row["name"]:
            row["en"] = name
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
        line = i.split("_SKIN_")[0]
        if line not in zh and (parent := by_dbf.get(c.get("battlegroundsSkinParentId"))):
            row["hero"] = parent  # a skin whose id is not its hero's: TB_BaconShop_HERO_201_SKIN_D is BG20_HERO_201
        elif line == i and i[-1] == "t" and row["type"] == zh.get(i[:-1], {}).get("type") == "HERO":
            row["hero"] = i[:-1]  # what a hero turns into during the game (Aranna, Azshara)
        out[i] = row
    return out


# ---- the files

def back(new: dict, old: dict) -> dict:
    """What a row had before: the keys to put back, null for one it did not have."""
    return {k: old.get(k) for k in {**old, **new} if new.get(k) != old.get(k)}


def load() -> tuple[dict, list[Version]]:
    """(the table's meta, every version, newest first)."""
    db = json.loads(TABLE.read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in db["cards"]}
    versions = [Version(db["meta"]["rules"], rows, db["meta"]["live"])]
    for older in json.loads(HISTORY.read_text(encoding="utf-8")):
        rows = {i: {k: v for k, v in (r | older["cards"].get(i, {})).items() if v is not None} for i, r in rows.items()}
        versions.append(Version(older["rules"], rows, older["live"]))
    return db["meta"], versions


def prints(versions: list[Version]) -> list:
    """[version, {minion: [Attack, Health]}], newest first; of an older one, what differs from the one before it (null: it
    did not have the minion)."""
    out, last = [], {}
    for rules, rows, _ in versions:
        now = {i: None if r.get("absent") else [r["atk"], r["hp"]] for i, r in rows.items() if r["kind"] == "minion"}
        out.append([rules, {i: x for i, x in now.items() if i not in last or last[i] != x}])
        last = now
    return out


def without(r: dict) -> dict:
    """A card in the versions before it came: nothing offers it."""
    return {k: v for k, v in r.items() if k != "tw_offered"} | {"pools": [], "absent": True}


def save(meta: dict, versions: list[Version]) -> None:
    for new, old in zip(versions, versions[1:]):
        old.rows.update({i: without(r) for i, r in new.rows.items() if i not in old.rows})
    settle(versions)
    line = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    meta["rules"], meta["live"] = versions[0].rules, versions[0].live
    TABLE.write_text(f'{{"meta":{json.dumps(meta, ensure_ascii=False)},"cards":[\n' + ",\n".join(map(line, versions[0].rows.values()))
                     + "\n]}\n", encoding="utf-8")
    older = []
    for new, old in zip(versions, versions[1:]):
        gone = {i: back(r, old.rows[i]) for i, r in new.rows.items()}
        older.append(f'{{"rules":"{old.rules}","live":{json.dumps(old.live)},"cards":{{\n' + ",\n".join(f"{line(i)}:{line(x)}" for i, x in gone.items() if x) + "\n}}")
    HISTORY.write_text("[" + ",\n".join(older) + "]\n", encoding="utf-8")
    PRINTS.write_text("[" + ",\n".join(json.dumps(x, separators=(",", ":")) for x in prints(versions)) + "]\n", encoding="utf-8")


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=120) as r:
        return r.read()


def published() -> list[int]:
    return sorted({int(x) for x in re.findall(r"/v1/(\d+)/", fetch(API).decode())})


def tagged(xml: Path) -> dict[str, dict]:
    """What the client's tags say of each card the Timewarps offer, of the types a hero needs in the lobby or is banned
    with, and of the minions without Dark Gifts, in the table's terms."""
    out = {}
    for _, e in ET.iterparse(xml):
        if e.tag != "Entity":
            continue
        tags = {t.get("enumID"): t for t in e.iterfind("Tag")}
        named = (re.fullmatch("BACON_SUBSET_([A-Z]+?)S?", t.get("name") or "") for t in tags.values())
        types = sorted({"MECH": "MECHANICAL", "QUILLBOAR": "QUILBOAR"}.get(m[1], m[1]) for m in named if m)
        row = {}
        if TW_POOL in tags:
            weight = int(tags[TW_WEIGHT].get("value")) if TW_WEIGHT in tags else 100  # in percent
            row = {"tw_offered": True, "tw_types": types, "tw_free": TW_FREE in tags, "tw_any": TW_ANY in tags, "tw_weight": weight if weight != 100 else 0,
                   "tw_min_minions": 4 * (TW_FOUR in tags), "tw_mixed": TW_MIXED in tags}
        elif "HERO_POWER" in {t.get("name") for t in tags.values()} and (types or BANNED_WITH in tags):
            row = {"assoc": types, "banned_with": [NUMBERS[tags[BANNED_WITH].get("value")]] if BANNED_WITH in tags else []}
        row["no_gift"] = not GIFTLESS.isdisjoint(tags)
        row["no_random"] = NOT_RANDOM in tags and tags["202"].get("value") == "42"  # a Tavern spell
        if any(row.values()):
            out[e.get("CardID")] = {k: v for k, v in row.items() if v}
        e.clear()
    return out


def tags_file(build: int) -> Path:
    return CACHE / f"{build}.tags-{zlib.crc32(' '.join(TAGGED).encode()):08x}.json"  # read anew once other tags are asked for


def client(build: int) -> tuple[dict, dict]:
    """The English and the Chinese cards of a client build, by id; the English with what `tagged` says."""
    def tags() -> dict:
        p = tags_file(build)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            xml = CACHE / f"{build}.xml"
            for k, url in enumerate(DEFS * 3):
                try:
                    xml.write_bytes(fetch(url.format(build)))
                    break
                except OSError:
                    if k + 1 == len(DEFS) * 3:
                        raise
                    time.sleep(5)
            p.write_text(json.dumps(tagged(xml)))
            xml.unlink()
        return json.loads(p.read_text())

    def one(lang: str) -> dict:
        p = CACHE / f"{build}.{lang}.json"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            data = fetch(f"{API}{build}/{lang}/cards.json")
            json.loads(data)
            p.write_bytes(data)
        return {c["id"]: c for c in json.loads(p.read_text(encoding="utf-8"))}
    with ThreadPoolExecutor() as pool:
        said, en, zh = pool.submit(tags), *pool.map(one, ("enUS", "zhCN"))
    for i, row in said.result().items():
        if i in en:
            en[i]["said"] = row
    return en, zh


# ---- what a patch did

def played(row: dict, rows: dict[str, dict]) -> bool:
    """Whether the card can turn up in a game: from a pool, or as such a card's golden form or Hero Power."""
    of = [row, rows.get(row["normal"], {})]
    return any(r.get("pools") for r in of) or any(row["id"] == h.get("hero_power") for h in rows.values() if "hero" in h["pools"])


def report(new: dict[str, dict], old: dict[str, dict]) -> tuple[list[str], list[str]]:
    """(what changed, the cards in play that need their script)."""
    said, need = [], []
    for i, r in new.items():
        had = None if old.get(i, {}).get("absent") else old.get(i)
        if had is None:
            said.append(f"new: {i} {r['name_zh']}（{r['kind']}，{r['tier']} 级）{r['text_zh']}")
        else:
            said += [f"{i} {r['name_zh']} {k}: {had.get(k)!r} -> {r.get(k)!r}" for k in SAID if had.get(k) != r.get(k)]
        if "stale" in r and played(r, new) and "stale" not in new.get(r["normal"], {}):
            need.append(i)
    return said, need


def nearest(text: str, rows: dict[str, dict], n: int = 3) -> list[str]:
    """The cards whose words are nearest, among those the scripts have."""
    src = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "engine/src/content").rglob("*.rs"))
    known = [r for i, r in rows.items() if not r["normal"] and "stale" not in r and f'"{i}"' in src]
    near = difflib.SequenceMatcher(b=words(text))
    def like(r: dict) -> float:
        near.set_seq1(words(r["text"]))
        return near.ratio() if near.real_quick_ratio() > 0.5 and near.quick_ratio() > 0.5 else 0
    best = sorted(known, key=like, reverse=True)[:n]
    return [f"{r['id']} {r['text']}" for r in best]


def left(rows: dict[str, dict], need: list[str]) -> str:
    out = [f"{len(need)} cards in play wait for their script (nothing is said of boards that have them):"]
    for i in need:
        r = rows[i]
        out += [f"- {i} {r['name_zh']} | {r['text']}"] + ([f"    script written for: {r['stale']}"] if r.get("stale") else [])
        out += [f"    near: {x}" for x in nearest(r["text"], rows)]
    return "\n".join(out)


def measure(rows: dict[str, dict], only: list[str]) -> None:
    """Write `fixed` anew: the numbers of each text that its script does not read (examples/probe.rs)."""
    env = os.environ | {"HSBG_RULES": ""}
    out = subprocess.run(["cargo", "run", "--release", "--features", "watch", "--example", "probe", "--", "40", *only], cwd=ROOT / "engine",
                         env=env, check=True, capture_output=True, text=True).stdout
    for x in out.splitlines():
        i, *ks = x.split()
        fixed = [int(k[:-1]) for k in ks if k.endswith("-")]
        rows[i].pop("fixed", None)
        if fixed:
            rows[i]["fixed"] = fixed


# ---- commands

def status() -> tuple[str, int]:
    from tcai import games
    meta, versions = load()
    new = published()[-1]
    print(f"tables: {meta['rules']}; tests written for {meta['tested']}; the engine also plays by {', '.join(v.rules for v in versions[1:]) or 'no other'}")
    print(f"newest build with cards published: {new}")
    found = games.load()
    odd = [g for g in found if g.rules is None]
    for g in odd[:3]:
        from taverncompass import rules, trace
        off = rules.odd(rules.shown(trace.states(g.trace)), meta["rules"])
        print(f"  {g.lobby[:8]} (client {g.trace.get('build', '?')}) shows what the table does not print: "
              + ", ".join(f"{versions[0].rows.get(c, {}).get('name_zh', c)} {a}/{h}" for c, a, h in off[:6]))
    if odd:
        print(f"{len(odd)} games were played after a patch the tables do not have")
    return meta["rules"], new


def bring(build: int | None) -> tuple[list[str], list[str], dict] | None:
    meta, versions = load()
    build = build or published()[-1]
    if build <= int(meta["rules"]):
        print(f"the tables are of {meta['rules']}: nothing newer")
        return None
    en, zh = client(build)
    old = versions[0].rows
    new = {r["id"]: r for r in update(list(old.values()), en, zh, meta["not_offered"])}
    if new == old:
        print(f"{build} has the cards of {meta['rules']}: the version keeps its name")
        return None
    versions.insert(0, Version(str(build), new, dict(meta["live"])))
    save(meta, versions)
    NAMES.write_text(json.dumps(names(en, zh), ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    new = load()[1][0].rows
    said, need = report(new, old)
    print("\n".join(said))
    print(f"\n{len(said)} changes from {versions[1].rules} to {build}\n" + left(new, need))
    return said, need, new


def scripts(done: list[str]) -> None:
    meta, versions = load()
    rows = versions[0].rows
    for i in done:
        for x in (i, rows[i]["golden"]):
            rows.get(x, {}).pop("stale", None)
    measure(rows, [])
    save(meta, versions)
    rows = load()[1][0].rows
    print(f"{sum('fixed' in r for r in rows.values())} scripts have numbers of their own; stale: "
          + (", ".join(i for i, r in rows.items() if "stale" in r and played(r, rows)) or "none in play"))


def auto() -> int:
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    if git("status", "--porcelain"):
        print("the working tree has changes: commit or put them aside first")
        return 2
    got = bring(None)
    if got is None:
        return 0
    said, need, rows = got
    if subprocess.run(["tools/check.sh"], cwd=ROOT).returncode:  # the code's own tests keep the version they were written for
        print("left uncommitted: a check failed")
        return 1
    git("add", *(str(x) for x in (TABLE, HISTORY, NAMES, PRINTS)))  # nothing else that may have changed meanwhile
    git("commit", "-m", f"Rules {json.loads(TABLE.read_text())['meta']['rules']}: {len(said)} changes followed from the card data, {len(need)} cards wait for a script\n\n"
        + "\n".join(f"{i} {rows[i]['name']}" for i in need))
    print("committed; publish it (docs/release.md): the overlay plays a server that has not changed over by the version before")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("do", nargs="?", choices=("update", "scripts", "auto"))
    ap.add_argument("what", nargs="*")
    args = ap.parse_args()
    if args.do == "update":
        bring(int(args.what[0]) if args.what else None)
    elif args.do == "scripts":
        scripts(args.what)
    elif args.do == "auto":
        return auto()
    else:
        status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
