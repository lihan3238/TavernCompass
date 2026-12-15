"""Independent reference for dev checks: summarize Battlegrounds games in a Power.log with HearthSim hslog.

Run with a venv that has `hslog` and `hearthstone`: python oracle_hslog.py POWER_LOG > out.json
"""
import json, sys
from hslog import LogParser, packets
from hslog.export import EntityTreeExporter
from hearthstone.enums import GameTag, CardType, Race, GameType, State, ChoiceType

def tagname(t):
    try: return GameTag(t).name
    except Exception: return str(t)

def summarize(tree):
    ex = EntityTreeExporter(tree); ex.export(); g = ex.game
    create = next(tree.recursive_iter(packets.CreateGame))
    local = None
    for p in create.players:
        if p.hi: local = p
    local_eid = local.entity
    out = {"choices": [], "tiers": [], "placements": []}
    # game type from parser metadata
    out["game_type"] = GameType(tree.game_type).name if getattr(tree, "game_type", None) else None
    hero_eid = dict(local.tags).get(GameTag.HERO_ENTITY)  # set up front after a reconnect
    turn = 0
    races = {}
    for pk in tree.recursive_iter():
        if isinstance(pk, packets.TagChange):
            if pk.entity == g.id and pk.tag == GameTag.TURN:
                turn = (pk.value + 1) // 2
            if pk.entity == local_eid and pk.tag == GameTag.HERO_ENTITY:
                hero_eid = pk.value
            if hero_eid is not None and pk.entity == hero_eid:
                if pk.tag == GameTag.PLAYER_TECH_LEVEL:
                    out["tiers"].append((turn, pk.value))
                elif pk.tag == GameTag.PLAYER_LEADERBOARD_PLACE:
                    out["placements"].append((turn, pk.value))
        elif isinstance(pk, packets.FullEntity):
            tags = dict(pk.tags)
            if tags.get(GameTag.CARDTYPE) == CardType.MINION and tags.get(GameTag.TECH_LEVEL) and tags.get(GameTag.CARDRACE):
                r = Race(tags[GameTag.CARDRACE]).name
                if r not in ("INVALID", "ALL", "BLANK"):
                    # distinct cards, not entities: one dual-tribe card (CARDRACE is its first tribe) can be
                    # made dozens of times in shops and combats and outnumber a real tribe
                    races.setdefault(r, set()).add(pk.card_id)
        elif isinstance(pk, packets.Choices):
            if pk.player is not None:
                pass
            ent = lambda e: g.find_entity_by_id(e)
            out["choices"].append({
                "id": pk.id, "type": ChoiceType(pk.type).name if pk.type is not None else None,
                "source": ent(pk.source).card_id if pk.source and ent(pk.source) and pk.source != g.id else "",
                "options": [ent(e).card_id for e in pk.choices],
                "player": str(pk.player),
            })
        elif isinstance(pk, packets.ChosenEntities):
            for c in out["choices"]:
                if c["id"] == pk.id:
                    c["picked"] = [g.find_entity_by_id(e).card_id for e in pk.choices]
    # initial hero entity from create-game player tags
    hero = g.find_entity_by_id(hero_eid) if hero_eid else None
    out["hero_card"] = hero.card_id if hero else None
    out["turn"] = turn
    out["final_tier"] = out["tiers"][-1][1] if out["tiers"] else None
    out["final_place"] = out["placements"][-1][1] if out["placements"] else None
    out["race_counts"] = {r: len(ids) for r, ids in races.items()}
    out["races_top5"] = sorted(r for r, _ in sorted(out["race_counts"].items(), key=lambda kv: -kv[1])[:5])
    out["state"] = State(g.tags.get(GameTag.STATE, 0)).name
    out["seed"] = g.tags.get(GameTag.GAME_SEED)
    out["local_name"] = local.name
    return out

# hslog keeps player identity across games in one file and rejects the PlayerID change
# between consecutive Battlegrounds games, so each game is parsed on its own.
segments, cur = [], None
with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
    for line in f:
        if "GameState.DebugPrintPower() - CREATE_GAME" in line:
            cur = []
            segments.append(cur)
        if cur is not None:
            cur.append(line)
res = []
for seg in segments:
    parser = LogParser()
    parser.read(iter(seg))
    parser.flush()
    for t in parser.games:
        s = summarize(t)
        prev = res[-1] if res else None
        if prev is not None and s["seed"] is not None and s["seed"] == prev["seed"]:
            # a reconnect re-sends the game: the segment after it lacks what came before
            known = {c["id"] for c in prev["choices"]}
            prev["choices"] += [c for c in s["choices"] if c["id"] not in known]
            prev["tiers"] += [x for x in s["tiers"] if x not in prev["tiers"]]
            prev["placements"] += s["placements"]
            for k in ("turn", "final_place", "state"):
                prev[k] = s[k]
            prev["final_tier"] = prev["tiers"][-1][1] if prev["tiers"] else s["final_tier"]
            prev["hero_card"] = prev["hero_card"] or s["hero_card"]
            for r, n in s["race_counts"].items():
                prev["race_counts"][r] = prev["race_counts"].get(r, 0) + n
            prev["races_top5"] = sorted(r for r, _ in sorted(prev["race_counts"].items(), key=lambda kv: -kv[1])[:5])
            prev["reconnects"] = prev.get("reconnects", 0) + 1
            continue
        res.append(s)
json.dump(res, sys.stdout, ensure_ascii=False, default=str)
