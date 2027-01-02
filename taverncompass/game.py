"""Battlegrounds tracker: turns Power.log entity/tag changes into game events."""
from __future__ import annotations

import copy
import re
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta

from . import cards
from . import events as ev
from .events import TRIBES, BgGame, Offer
from .logparse import Choice, Game, PowerLog

IGNORED_RACES = {"INVALID", "ALL", "BLANK", ""}
# BACON_SUBSET_<X> marks a card (minion or hero) that is only in the pool when tribe X is in the
# lobby. A card with one such tag confirms that tribe; with two it only says one of them is there.
SUBSET_PREFIX = "BACON_SUBSET_"
SUBSET_RACE = {"MECH": "MECHANICAL", "QUILLBOAR": "QUILBOAR", "ELEMENTALS": "ELEMENTAL", "MURLOCS": "MURLOC",
               "BEASTS": "BEAST", "DEMONS": "DEMON", "DRAGONS": "DRAGON", "PIRATES": "PIRATE", "NAGAS": "NAGA"}
CATEGORY_BY_SOURCE = {"BG34_BlackMarket": "timewarp", "TB_BaconShop_Triples_01": "triple",
                      "BG30_Trinket_1st": "trinket", "BG30_Trinket_2nd": "trinket",
                      "BG24_QuestsPlayerEnch_t": "quest"}
# Tags of a seat's leaderboard hero shown in the lobby table. The places flap while the client
# re-sorts the leaderboard, so lobby changes are reported once per input batch.
REROLL, FREEZE = "TB_BaconShop_8p_Reroll_Button", "TB_BaconShopLockAll_Button"
REDRAW = 3  # seconds: the places jump about as a shop opens, for up to one. Later in it the leaderboard on screen stays
LOBBY_TAGS = {"PLAYER_TECH_LEVEL", "PLAYER_LEADERBOARD_PLACE", "HEALTH", "DAMAGE", "ARMOR", "PLAYER_TRIPLES"}
GHOST_HEROES = ("KelThuzad", "Deathwhisper")  # TB_BaconShop_HERO_...: stand in for dead players in combat (Duos: for both)
STALE_OPPONENT_TAGS = ("TAVERN_SPELL_ATTACK_INCREASE", "TAVERN_SPELL_HEALTH_INCREASE",
                       "BACON_BLOODGEMBUFFATKVALUE", "BACON_BLOODGEMBUFFHEALTHVALUE")
FOLDER_RE = re.compile(r"Hearthstone_(\d{4})_(\d\d)_(\d\d)_(\d\d)_(\d\d)_(\d\d)")


def _num(entity, tag) -> int:
    v = entity.tag(tag, "0")
    return int(v) if v.lstrip("-").isdigit() else 0


COMBAT_KEYWORDS = ("DIVINE_SHIELD", "TAUNT", "REBORN", "POISONOUS", "VENOMOUS", "WINDFURY", "MEGA_WINDFURY",
                   "STEALTH", "CLEAVE", "DEATHRATTLE", "AVENGE", "BACON_RALLY", "KEYWORD_RESILIENT")
# (CANT_ATTACK is left out: the client sets it on all our minions while combat is set up)
EXTRA_TYPES = ("BATTLEGROUND_TRINKET", "BATTLEGROUND_QUEST_REWARD", "BATTLEGROUND_SPELL", "SPELL")  # held by a side
SPELL_TYPES = ("BATTLEGROUND_SPELL", "SPELL")
FREE_REFRESH = "Bacon_Free_Refresh_Player_Ench"  # holds the free refreshes left, also between turns
TECH_UP = "TB_BaconShopTechUp0"  # the upgrade button, N the tier it goes to; its COST is the price now
DRAG_SELL = "TB_BaconShop_DragSell"
HUM = "BG26_805e"  # Humming Bird's "for the rest of this combat": still on during a visit to the Timewarp, gone after it
RAISED = "3676"  # on an enchantment: how often what is under way raised its numbers (a Magnetic minion's: once for each magnetized, the first too)
DRAG_BUY = "TB_BaconShop_DragBuy"  # one per Tavern card (_Spell for spells): tag 2442 is the card, COST its price


def _play_minions(game: Game) -> list:
    return sorted((e for e in game.in_play.values() if e.tag("CARDTYPE") == "MINION" and e.id != game.sold),
                  key=lambda e: int(e.tag("ZONE_POSITION", "0") or 0))


def _powers(game: Game, held: list, ctrl: str) -> list:
    """A side's Hero Powers, last the one that acts once; of ours also when it has and is gone (56 of 578 games): a
    Maxwell still gives its Buddy, and the engine keeps it."""
    powers = [e for e in held if e.tag("CARDTYPE") == "HERO_POWER"]
    if ctrl == str(game.local_player_id):
        had = {e.card_id for e in powers}  # (given on the way, it is made twice, and one is removed at once)
        powers += {e.card_id: e for e in game.entities.values() if e.card_id in ONCE - had and e.tag("CONTROLLER") == ctrl
                   and e.tag("CARDTYPE") == "HERO_POWER"}.values()
    return sorted(powers, key=lambda e: (e.card_id in ONCE, e.card_id, e.id))


def _power_off(e) -> bool:
    """Whether a power that works once per game has done so. Shark Bait readies one that is used: the uses of
    the game do not say it. Brann's counts Battlecries without that tag: it has begun and has none left."""
    return e.tag("HERO_POWER_DISABLED") == "1" or \
        e.card_id == BRANN_POWER and e.tag("USE_ALTERNATE_CARD_TEXT") == "1" and not _num(e, SCRIPT_DATA[0])


def _card_input(e, enchants: dict) -> dict:
    """A card in hand, in the Tavern or among a choice's as the simulator takes it; `enchants`: entity id -> its enchantments."""
    if e.tag("CARDTYPE") == "MINION":
        return _minion_input(e, enchants.get(str(e.id), ()))
    hero = e.tag("CARDTYPE") == "HERO"  # Friendly Wager's choices: skins are their hero
    marks = [x for x in enchants.get(str(e.id), ()) if x.card_id in HAND_MARKS]
    return {"card": cards.base_hero_id(e.card_id) if hero else e.card_id, "spell": True, "data": _num(e, "TAG_SCRIPT_DATA_NUM_1"),
            **({"ench": [x.card_id for x in marks], "ench_data": [_num(x, "TAG_SCRIPT_DATA_NUM_1") for x in marks]} if marks else {})}


def _hand_input(game: Game, hand: list, enchants: dict) -> list[dict]:
    return [dict(_card_input(e, enchants), **({"locked": 1} if e.tag("LITERALLY_UNPLAYABLE") == "1" else {}),  # chained until next turn
                 **gift) for e, gift in zip(hand, _gifts(game, hand))]


def _side_input(game: Game, hero, minions, ctrl, tier, deity_ent=None, deity_dbf=None, hand=()) -> dict:
    """One side of a combat as the simulator takes it (taverncompass.sim.side_input). `deity_ent`:
    the side's hidden Deity entity (BG_OldGod), `deity_dbf`: the lobby's, when the side has none.
    `hand`: the cards it holds (of the opponent's, those the game shows: minions put there for the combat)."""
    ids = {str(e.id) for e in list(minions) + list(hand)}
    enchants: dict = {}
    for e in game.in_play.values():
        if e.tag("CARDTYPE") == "ENCHANTMENT" and e.tag("ATTACHED") in ids:
            enchants.setdefault(e.tag("ATTACHED"), []).append(e)

    def minion(e):
        return _minion_input(e, enchants.get(str(e.id), ()))

    pe = game.player_entity(int(ctrl)) if ctrl and ctrl.isdigit() else None
    player = _player_counters(game, pe, ctrl == str(game.local_player_id)) if pe is not None else {}
    held, waiting = ([e for e in zone.values() if ctrl is not None and e.tag("CONTROLLER") == ctrl]
                     for zone in (game.in_play, game.in_secret))
    for e in waiting:
        if e.card_id in NEXT_FIGHT:
            player[e.card_id] = player.get(e.card_id, 0) + 1
        elif e.card_id == CARAPACE:
            for name, tag in zip(CARAPACE_STATS, SCRIPT_DATA):
                player[name] = player.get(name, 0) + _num(e, tag)
    powers = _powers(game, held, ctrl)
    # A minion loaded into a hero power, summoned at the start of combat (Tavish's Lock and Load:
    # the power's TAG_SCRIPT_DATA_ENT_1 is the minion, set aside; 0 once it has been fired). An
    # opponent's is never shown: Tracker._fired_load reads the copy the power summons.
    loaded = []
    for hp_ in held:
        m, _ = _loaded_minion(game, hp_)
        if m is not None:
            loaded.append(dict(minion(m), power=hp_.card_id))
    out = {"hero": hero.card_id if hero is not None else "", "tier": tier,
           "health": _num(hero, "HEALTH") - _num(hero, "DAMAGE") if hero is not None else None,
           "armor": _num(hero, "ARMOR") if hero is not None else 0,
           "powers": [e.card_id for e in powers],
           "power_data": {e.card_id: d for e in powers
                          if any(d := [_num(e, POWER_COUNT.get(e.card_id, SCRIPT_DATA[0])),
                                       *(_num(e, f"TAG_SCRIPT_DATA_NUM_{i}") for i in (2, 3, 4))])},
           "extras": sorted(e.card_id for e in held if e.tag("CARDTYPE") in EXTRA_TYPES),
           # how far a Reward or a trinket got: the Tier of a Smelting Chamber, the turns or Gold left
           "extra_data": {e.card_id: d for e in held if e.tag("CARDTYPE") in EXTRA_TYPES[:2]
                          and any(d := [_num(e, f"TAG_SCRIPT_DATA_NUM_{i}") for i in (1, 2, 3)])},
           # Akazamzarak's: the opponent's is put in its Secret zone as the boards are placed
           "secrets": sorted(e.card_id for e in waiting if e.tag("SECRET") == "1"),
           "quests": [{"card": e.card_id, "reward": cards.id_of_dbf(_dbf(e, "QUEST_REWARD_DATABASE_ID")),
                       "progress": _num(e, "QUEST_PROGRESS"), "goal": _num(e, "QUEST_PROGRESS_TOTAL"),
                       **({"types": [TRIBES.get(_num(e, tag), "") for tag in SCRIPT_DATA[:2]]} if e.card_id == UNLIKELY_DUO else {})}
                      for e in waiting if e.tag("QUEST") == "1"],
           "player": player, "minions": [minion(e) for e in minions], "loaded": loaded}
    if hand:
        out["hand"] = _hand_input(game, hand, enchants)
    deity = _deity(pe, deity_ent, deity_dbf)
    if deity:
        out["deity"] = deity
    return out


def _name(e) -> str:
    return cards.called(e.card_id, e.name)


def _named(e) -> tuple[str, str]:
    return e.card_id, _name(e)


def _merged(e) -> str:
    """The Magnetic minion merged into another that this enchantment is ("" for any other): the game
    marks it MAGNETIC, with the minion's dbf id in tag 1489. Not every one is "<card>e", and "<card>e3"
    can be what the minion itself does."""
    return cards.name_of_dbf(_dbf(e, "1489")) if e.tag("MAGNETIC") == "1" else ""


def _own_effect(e) -> bool:
    """An enchantment a Magnetic minion's own effect made, which the simulator would take for a copy merged in."""
    base = e.card_id.rstrip("0123456789")
    return base.endswith("e") and cards.is_magnetic(base[:-1]) and e.tag("MAGNETIC") != "1"


def _minion_input(e, ench=()) -> dict:
    """A minion as the simulator takes it; `ench`: its enchantment entities."""
    hum = sum(_num(x, "TAG_SCRIPT_DATA_NUM_1") for x in ench if x.card_id == HUM)
    ench = [x for x in ench if x.card_id != HUM and not _own_effect(x)]
    m = {"card": e.card_id, "atk": _num(e, "ATK") - hum, "hp": _num(e, "HEALTH") - _num(e, "DAMAGE"),
         "max_hp": _num(e, "HEALTH"), "golden": _golden(e), "tier": _num(e, "TECH_LEVEL"),
         "kw": {k: int(v) for k in COMBAT_KEYWORDS if (v := e.tag(k, "0")).isdigit() and v != "0"}}
    data = [_num(e, f"TAG_SCRIPT_DATA_NUM_{i}") for i in (1, 2, 3, 4)]
    # A number that went down to 0 is still shown (Malchezaar's "0 left")
    if any(e.tag(f"TAG_SCRIPT_DATA_NUM_{i}") is not None for i in (1, 2, 3, 4)):
        m["data"] = data
    # Putricide's Creation is logged as the card of its base; these name its two cards.
    parts = [_dbf(e, f"MODULAR_ENTITY_PART_{i}") for i in (1, 2)]
    if all(parts):
        m["parts"] = parts
    if ench:
        m["ench"] = [x.card_id for x in ench]
        nums = [_num(x, "TAG_SCRIPT_DATA_NUM_1") for x in ench]
        if any(nums):  # an enchantment's number (a Battlecruiser Upgrade's: its damage or buff)
            m["ench_data"] = nums
        nums2 = [_num(x, "TAG_SCRIPT_DATA_NUM_2") for x in ench]
        if any(nums2):  # with the first: the stats of a Magnetic minion, of all its copies merged
            m["ench_data2"] = nums2
        if any(x.merged for x in ench):  # how many Magnetic minions each stands for, 0: none, or not seen to come
            m["ench_n"] = [x.merged for x in ench]
        if any(x.echo for x in ench):
            m["echo"] = [c for x in ench for c in x.echo]
    return m


def _gifts(game: Game, hand) -> list[dict]:
    """For each card in hand, if playing some of those it was given with discards the rest: which they are (`linked`, the same
    number for all) and how many can be played (`plays`, if more than one)."""
    of = {e.tag("ATTACHED"): (e.tag(SCRIPT_DATA[1]), _num(e, SCRIPT_DATA[0])) for e in game.in_play.values() if e.card_id in GIFTS}
    gifts = [of.get(str(e.id)) if e.tag(LINKED, "0") != "0" else None for e in hand]
    return [{"linked": gifts.index(g) + 1, **({"plays": g[1]} if g[1] > 1 else {})} if g else {} for g in gifts]


def _loaded_minion(game: Game, power) -> tuple:
    """(minion entity or None, loaded): what a hero power holds to summon at the start of combat.
    Loaded but None: an opponent's, which the log does not show (see Tracker._fired_load)."""
    ent = _num(power, "TAG_SCRIPT_DATA_ENT_1") if power.tag("CARDTYPE") == "HERO_POWER" else 0
    if not ent or power.card_id in AIMED_POWERS:
        return None, False
    m = game.entities.get(ent)
    return (m if m is not None and m.tag("CARDTYPE") == "MINION" else None), True


def _deity(pe, ent, lobby_dbf) -> list | None:
    """[card, attack, health] of a side's Deity as combat starts, or None. Each player has their own
    (its hidden BG_OldGod entity names it); its size is on the player entity, set for the combat
    before the boards are placed (the opponent's on the combat dummy player, 0 again after)."""
    atk = _num(pe, "BACON_OLD_GOD_ATTACK") if pe is not None else 0
    hp = _num(pe, "BACON_OLD_GOD_HEALTH") if pe is not None else 0
    if ent is not None and not (atk or hp):
        atk, hp = _num(ent, "BACON_EVOLUTION_CARD_OVERWRITE_ATK"), _num(ent, "BACON_EVOLUTION_CARD_OVERWRITE_HEALTH")
    dbf = _dbf(ent, "BACON_EVOLUTION_CARD_ID") or lobby_dbf
    hit = cards._table()[1].get(dbf) if dbf else None
    return [hit[0], atk, hp] if hit and hp > 0 else None


# "This game" counters the simulator uses (tag names as the log gives them; numbers are tags
# without a name in the client yet): spells cast, Tavern spells cast, Battlecries and Deathrattles
# triggered, Elementals played, golden minions played, cards discarded, magnetizations, Volumizer
# stats, Tavern spell and Blood Gem bonuses.
# 1853: damage our hero took this game (51 of 51 times what a Misery Collector in the Tavern had).
COUNTER_TAGS = ("NUM_SPELLS_PLAYED_THIS_GAME", "1853", "3088", "3873", "4639", "2878", "4799", "4768", "3670", "4468", "4469",
                "TAVERN_SPELL_ATTACK_INCREASE", "TAVERN_SPELL_HEALTH_INCREASE",
                "BACON_BLOODGEMBUFFATKVALUE", "BACON_BLOODGEMBUFFHEALTHVALUE")
# Enchantments on the player or its hero whose script data is a counter: card -> names for data 1 and 2.
# The newest of each card counts; those of ADDED add up, over cards too.
PLAYER_ENCHANTS = {"BG_TTN_401pe": ("AUTOMATONS", None), "BG25_011pe": ("UNDEAD_ATK", "UNDEAD_HP"),
                   "BG34_Giant_362pe": ("BEAST_ATK", "BEAST_HP"),  # Goldrinn's Blessing, whatever cast it
                   "BG_ShopBuff": ("TAVERN_ATK", "TAVERN_HP"),  # minions in the Tavern, this game
                   "BG35_152pe": ("TAVERN3_ATK", "TAVERN3_HP"),  # those of Tier 3 or lower
                   "BG_ShopBuff_Elemental": ("ELEMENTAL_ATK", "ELEMENTAL_HP"),
                   "BG34_854pe": ("REFRESH_ATK", "REFRESH_HP"),  # a random minion of each Refresh
                   "BG31_873pe2": ("TURN_TAVERN", None),  # minions in the Tavern, this turn: +n/+n
                   "BG31_816pe": ("BALLERS", None), "BG36_305pe": ("OOZES", None),
                   # What the next Tavern spell and the next Battlecry minion bought cost less
                   "BG31_330e": ("SPELL_OFF", None), "BG31_HERO_006pe": ("SPELL_OFF", None),
                   "BG37_009e": ("BATTLECRY_OFF", None),
                   "BG31_881te2": ("TIME_ATK", "TIME_HP"),  # Time Management, due next turn: one for all that were cast
                   "BG35_150pe": ("FODDER", "FODDER2", "FODDER3"),  # Fodders each of the next three Refreshes brings
                   "BG34_Treasure_606pe": ("WINNER_TURNS", None),  # turns until a Timewarped Big Winner! asks again
                   # From the client's own names for them, in no kept log yet (2026-12-26): what Beetles have,
                   # and how often Eternal Knights got their bonus (their own deaths, the Greater Eternal Portrait's)
                   "BG31_808pe": ("BEETLE_ATK", "BEETLE_HP"), "BG25_008pe": ("KNIGHTS", None),
                   "BG36_MagicItem_216pe": ("KNIGHT_BONUS", None)}
ADDED = {"SPELL_OFF", "BATTLECRY_OFF"}
# Eonar's Favor, "+3/+3 to minions of its type in the Tavern this game": the player's own enchantment says
# neither type nor numbers, so each cast is added up. What a Tavern minion of the type carries has the sum.
TYPE_SPELL, TYPE_BUFF = "BG35_912", "BG_ShopBuff_MultiRace_Ench"
TYPE_STATS, SCRIPT_DATA = ("TAVERN_ATK", "TAVERN_HP"), ("TAG_SCRIPT_DATA_NUM_1", "TAG_SCRIPT_DATA_NUM_2", "TAG_SCRIPT_DATA_NUM_3")
# Powers whose progress has a tag of its own, in place of the first number: Kael'thas's minions bought,
# Silas's tickets, and whether Y'Shaarj's was used, which shows in the next fight only.
RAGE = "TB_BaconShop_HP_103"
POWER_COUNT = {"TB_BaconShop_HP_066": "BACON_VERDANTSPHERES", "TB_BaconShop_HP_101": "BACON_COMEONECOMEALL",
               RAGE: "BACON_HERO_POWER_ACTIVATED"}
BRANN_POWER = "TB_BaconShop_HP_048"  # after 4 Battlecry minions bought, get a Brann, once per game
# Powers that remember cards the log does not list: Kurtrus's minions bought this turn, Cookie's pot,
# Galewing's last flightpath, which is not offered again.
BUYS, POT, FLIGHT = "BG20_HERO_280p5", "BG21_HERO_020p", "BG20_HERO_283p"
# What waits in the Secret zone besides Secrets and the hidden Deity: "Start of Combat: ..." Tavern spells, and
# Haunted Carapace ("until next turn", so what the fight summons has it too; its numbers are the sum of the casts).
NEXT_FIGHT, CARAPACE = ("BG28_573", "BG31_889", "BG34_889"), "BG33_112t"
UNLIKELY_DUO = "BG24_Quest_151"  # "Buy 6 Elementals or Aberrations": its two numbers are the tribes
CARAPACE_STATS = ("CARAPACE_ATK", "CARAPACE_HP")
WISDOMBALL = "BG37_Giant_887"  # "Your Refreshes this turn will occasionally be helpful": nothing in the log says it is on
ONCE = {"BG30_HERO_304p", "BG32_HERO_002p", "BG24_HERO_100p"}  # "On Turn 5, choose a Lesser Trinket to buy", a Greater one, a Quest
ECHO = "BG26_149"  # Polarizing Beatboxer: "Whenever you Magnetize to a different minion, also Magnetize to this"
DEVOUR = "BG20_HERO_301p"  # "Remove a friendly minion, spit its stats onto another"
KNOCKOFF, KNOCKOFF_TIMES = "BG30_802", 2  # "Your next 2 Refreshes are helpful": nor how many are left
DOUBLE = "BG28_Reward_506"  # "The first time you buy a card each turn, get an extra copy": nor that it was
# Those that are there or not, by the card that gave them: something each turn or at each Refresh, this turn
# (Big Brann Play), or due
# at the start of the next turn (Overconfidence), or on the next minion bought (Stone Age Slab).
# The Darkmoon Prizes', BG34_689e2, BG34_Treasure_620e and BG34_950pe are in no kept log yet.
PLAYER_EFFECTS = {"BG34_Treasure_609pe": "BG34_Treasure_609", "BG34_Treasure_900e": "BG34_Treasure_900",
                  "BG34_Treasure_917e": "BG34_Treasure_917", "BG34_Treasure_608pe": "BG34_Treasure_608",
                  "BG28_884e": "BG28_884", "BGS_Treasures_030e": "BGS_Treasures_030",
                  "BG34_689e2": "BG34_689", "BG34_Treasure_620e": "BG34_Treasure_620", "BG34_950pe": "BG34_950",
                  "BG34_Treasure_606pe": "BG34_Treasure_606", "BG24_Reward_363e": "BG24_Reward_363",
                  "BGS_Treasures_022pe": "BGS_Treasures_022", "BGS_Treasures_023pe": "BGS_Treasures_023",
                  "BGS_Treasures_029e": "BGS_Treasures_029", "BGS_Treasures_033e": "BGS_Treasures_033"}
# Ours alone: minions played, spells cast, Tavern spells cast and Battlecries triggered this turn, extra Chronum at the
# next Timewarp, our minions that died this game.
# LAST_SPELL is the last Tavern spell cast (its dbf id), set once the spell is done, a choice it opens included.
OWN_TAGS = ("NUM_MINIONS_PLAYED_THIS_TURN", "430", "5088", "3236", "BACON_BLACK_MARKET_EXTRA_CHRONUM",
            "NUM_FRIENDLY_MINIONS_THAT_DIED_THIS_GAME")
LAST_SPELL, ELEMENTALS = "3927", "2878"
# Cards of which playing some discards the rest (Wandering Willbreaker, Faceless One) have the tag LINKED while others
# they go with are in hand, and an enchantment (of the spells, of the minions) with how many can be played and whose
# gift they are.
LINKED, GIFTS = "BACON_LINKED_CARD_IN_HAND_ID", ("BG36_307e", "BG36_308e")
HAND_MARKS = ("TB_BaconShop_HP_068e3", "BG34_Treasure_610e")  # locked for some turns; was a Timewarped Scroll and goes on changing (sim/src/side.rs)
COUNTER_ENCHANTS = ("BG25_011pe",)  # read by Tracker._counters
DEITY = "BG_OldGod"  # each player's hidden Deity: BACON_EVOLUTION_CARD_ID names it
# Powers aimed at a minion on the board: TAG_SCRIPT_DATA_ENT_1 is a set-aside copy of it (Teron
# Gorefiend's, to resummon), not a loaded minion. The target carries the power's enchantment.
AIMED_POWERS = {"BG25_HERO_103p"}
LEFT = "3479"  # 1 on us when we conceded from the menu; the client then leaves the game (never on an opponent)
TAG_TRANSFER = "Bacon_TagTransferPlayerE"  # the opponent's counters, attached to its player entity each combat


def _player_counters(game: Game, pe, ours: bool) -> dict:
    """A player's counters for the simulator. The opponent's player entity stands for every
    combat opponent in turn: its own tags can be the last opponent's, so the counters the game
    attaches for this combat (Bacon_TagTransferPlayerE, HDT and Firestone read it too) win. Ours
    stay from the last combat while the player's own tags go on: there these win (16 of a spell
    bonus of 20 was read, 2026-12-23)."""
    on = {str(pe.id), pe.tag("HERO_ENTITY")}
    attached = sorted((e for e in game.in_play.values() if e.tag("ATTACHED") in on), key=lambda e: e.id)
    sources = [pe] + [e for e in attached if e.card_id == TAG_TRANSFER][-1:]
    out = {}
    for src in reversed(sources) if ours else sources:
        for k in COUNTER_TAGS:
            v = src.tag(k)
            if v is not None and v.lstrip("-").isdigit():
                out[k] = int(v)
    for e in attached:  # the newest of each card counts
        names = PLAYER_ENCHANTS.get(e.card_id)
        if names:
            for name, tag in zip(names, SCRIPT_DATA):
                if name:
                    out[name] = _num(e, tag) + (out.get(name, 0) if name in ADDED else 0)
        effect = PLAYER_EFFECTS.get(e.card_id)
        if effect:
            out[effect] = out.get(effect, 0) + 1
    return {k: v for k, v in out.items() if v}


def _golden(e) -> bool:
    return e.tag("PREMIUM") == "1" or e.card_id.endswith("_G") or e.card_id.startswith("TB_BaconUps")


def _dbf(entity, tag) -> int | None:
    v = entity.tag(tag) if entity else None
    return int(v) if v and v.isdigit() and v != "0" else None


class Tracker:
    """feed(line) / feed_lines(lines) return the events caused by that input."""

    def __init__(self):
        self.parser = PowerLog(self)
        self.lenient, self._faults = False, set()
        self.game: BgGame | None = None
        # The GameType of a game in another mode (Hearthstone's own, Duos included) from its start to
        # the next Battlegrounds game or client launch: the overlay stays out of the way meanwhile.
        self.other_mode: str | None = None
        self._out: list[ev.Event] = []
        self._magnet = ""  # the Magnetic minion merged last
        self._used: tuple = (0, "", 0, "", 0)  # our last card, button or power: turn, kind, entity, card, target (_opened_by)
        self._used_offers = 0  # how many choices there had been before it
        self._redrawn = 0  # the log's clock when the game last drew the leaderboard anew: a shop opened, a reconnect
        self._elementals = 0  # Elementals played this game when the turn began
        self._frozen: list = []  # cards the last turn left frozen, not back in the Tavern yet
        self._kept: set = set()  # Tavern cards (entity ids) a Freeze kept from the turn before
        self._came: set = set()  # cards (entity ids) that came to our hand in the last combat
        self._power_uses: Counter = Counter()  # Hero Power (entity id) -> uses this game
        self._log_day: datetime | None = None  # date of the log folder; lines only carry a time
        self._last_secs: int | None = None
        self._days = 0
        self._lobby_changed = False
        self._minions: dict = {}  # entity id -> minion in PLAY or HAND, Tavern spell for sale, spell in hand
        self._deities: dict = {}  # entity id -> hidden Deity (BG_OldGod): one per player, one more per combat
        self._opp_hp: int | None = None  # the current combat opponent's health when it started
        self._our_hp: int | None = None
        self._reconnects = 0  # how many there had been
        self._own_hero: int | None = None  # entity id of our hero, see _local_hero
        # Hero powers holding a minion the log does not show (hero power id -> combat side), and the
        # combat inputs the copies they summon at Start of Combat complete (see _fired_load)
        self._unseen_loads: dict = {}
        self._load_into: list = []
        self._leg_turn, self._leg_seats = None, set()  # Duos: the combat under way, the opponents seen in it (_later_leg)
        self._board_changed = False
        self._counters_changed = False  # a tag of our player entity or of a counter enchantment changed
        # After PLAYSTATE=LOST the place is settled at STATE=COMPLETE (see _conclude): the place we
        # had at the loss, and one written to our hero after it.
        self._place_at_loss: int | None = None
        self._left = False  # we left the game: the place the game gives us next is final (tests ConcedeTest)
        self._place_after_loss: int | None = None
        self.spectating = False  # between "Begin Spectating" and "End Spectator Mode"
        # GameState runs a combat in about a second; the client then animates it for 12-45 s.
        self.turn_tag = 0  # GameEntity TURN in GameState (odd: shop phase, even: combat)
        self.screen_turn: int | None = None  # the same tag as the client has animated it (PowerTaskList)
        self.screen_over = False  # the client has shown the game over

    # --- input ---------------------------------------------------------------------------
    def set_log_path(self, path) -> None:
        """A new client launch (path None until it writes Power.log), or its Power.log appeared."""
        if self._left:
            self._conclude()  # we had left the game: its place stands
        if self.game is not None and not self.game.finished and self.game.hero_card:
            self.game.interrupted = True  # the old client's log ended mid-game
        self.other_mode = None
        if path is None:
            return
        m = FOLDER_RE.search(str(path))
        self._log_day = datetime(*map(int, m.groups()[:3])) if m else None
        h, mi, s = map(int, m.groups()[3:]) if m else (0, 0, 0)
        self._last_secs, self._days = h * 3600 + mi * 60 + s, 0  # the first line may come after midnight
        self.spectating = False  # a new client session; a restart mid-spectate writes no end line

    def feed(self, line: str) -> list[ev.Event]:
        self.parser.feed(line)
        return self._take()

    def feed_lines(self, lines) -> list[ev.Event]:
        """A batch as read from the file: open choice listings are reported at its end."""
        for line in lines:
            try:
                self.parser.feed(line)
            except Exception:
                self.fault()
        self.parser.flush()
        return self._take()

    def fault(self):
        """What to do with an exception: raised, unless an overlay goes on past the line that caused it (`lenient`)."""
        if not self.lenient:
            raise
        kind, _, tb = sys.exc_info()
        while tb.tb_next is not None:
            tb = tb.tb_next
        at = kind, tb.tb_frame.f_code.co_filename, tb.tb_lineno
        if at not in self._faults:  # each once: a line like it may come every turn
            self._faults.add(at)
            traceback.print_exc()

    def close(self) -> list[ev.Event]:
        self.parser.close()
        if self._place_at_loss is not None or self._left:
            self._conclude()
        return self._take()

    def _take(self):
        if self._lobby_changed:
            self._lobby_changed = False
            if self.game is not None and not self.game.finished:
                self._emit(ev.LobbyChanged)
        if self._board_changed:
            self._board_changed = False
            if self.game is not None and not self.game.finished and self.parser.game is not None \
                    and self._shop_phase(self.parser.game):
                self._scan_board(self.parser.game)
        if self._counters_changed and self.game is not None and not self.game.finished and self.parser.game is not None:
            self._counters_changed = False
            counters = self._counters(self.parser.game)
            if counters != self.game.counters:
                self.game.counters = counters
                self._emit(ev.BoardChanged)
        out, self._out = self._out, []
        return out

    def _emit(self, cls, offer=None):
        g = self.game
        state = (g.turn, g.tier, g.placement, g.hero_card, tuple(g.lobby_races))
        if offer is not None:
            state += (offer.choice_id, tuple(c for c, _ in offer.options), tuple(c for c, _ in offer.picked))
            self._out.append(cls(g, state, offer))
        else:
            self._out.append(cls(g, state))

    def _clock(self) -> int:
        h, m, s = map(int, self.parser.clock.split(":"))
        return h * 3600 + m * 60 + s

    def now(self) -> float:
        """Wall time of the line being processed (the real clock without a dated log folder)."""
        if self._log_day is None:
            return time.time()
        secs = self._clock()
        if self._last_secs is not None and secs + 12 * 3600 < self._last_secs:
            self._days += 1  # crossed midnight
        self._last_secs = secs
        return (self._log_day + timedelta(days=self._days, seconds=secs)).timestamp()

    # --- PowerLog hooks ---------------------------------------------------------------------
    def on_block(self, game: Game, kind: str, e, target: int | None):
        bg = self.game
        if bg is not None and kind == "POWER" and e.card_id == TYPE_SPELL and e.tag("CONTROLLER") == str(game.local_player_id):
            for race in cards.races_of(game.entity(target).card_id) if target else ():
                bg.tavern_types[race] = [n + _num(e, tag) for n, tag in zip(bg.tavern_types.get(race, (0, 0)), SCRIPT_DATA)]
        if bg is not None and not bg.finished and kind == "ATTACK":
            c = bg.combats.get(bg.turn)
            if c is not None and c["first"] is None:  # who attacked first (the simulator's coin flip)
                c["first"] = 0 if e.tag("CONTROLLER") == str(game.local_player_id) else 1
            return
        if bg is None or bg.finished or kind != "PLAY" or e.tag("CONTROLLER") != str(game.local_player_id):
            return
        if not self._shop_phase(game):
            return
        if not e.card_id.startswith(FREEZE):  # what a choice that opens now comes from
            kind = "play" if e.tag("ZONE") == "HAND" else "power" if e.tag("CARDTYPE") == "HERO_POWER" else \
                "buy" if e.card_id.startswith(DRAG_BUY) else "sell" if e.card_id == DRAG_SELL else \
                "refresh" if e.card_id.startswith(REROLL) else "upgrade" if e.card_id.startswith(TECH_UP) else "activate"
            self._used, self._used_offers = (bg.turn, kind, e.id, e.card_id, target or 0), len(bg.offers)
            if kind == "sell":
                game.sold = target or 0
            if kind == "power":
                self._power_uses[e.id] += 1
            elif kind == "refresh":
                self._frozen = []
                bg.helpful = max(bg.helpful - 1, 0)
            elif kind == "buy":
                bg.buying = bg.turn
            if target and kind == "buy" and game.entity(target).tag("CARDTYPE") == "MINION":
                bg.bought = (bg.turn, [*(bg.bought[1] if bg.bought[0] == bg.turn else []), game.entity(target).card_id])
            elif e.card_id == WISDOMBALL:
                bg.wisdom = bg.turn
            elif e.card_id == KNOCKOFF:
                bg.helpful += KNOCKOFF_TIMES
            elif target and e.card_id == POT:
                bg.pot.append(game.entity(target).card_id)
        rec = bg.turns.get(bg.turn)
        if rec is None:
            return
        if e.card_id.startswith(REROLL):
            rec.rerolls += 1
        elif e.card_id.startswith(FREEZE):
            rec.freezes += 1

    def on_screen(self, game: Game, tag: str, value: str):
        if self.game is None:
            return
        if tag == "TURN" and value.isdigit():
            self.screen_turn = int(value)
        elif tag == "STEP" and value == "FINAL_GAMEOVER":
            self.screen_over = True
        else:
            return
        self._emit(ev.ScreenChanged)

    def screen_behind(self, turn_tag: int) -> bool:
        """The client still animates GameEntity TURN `turn_tag` (a combat) or an earlier one."""
        return not self.screen_over and self.screen_turn is not None and self.screen_turn <= turn_tag

    def on_spectating(self, game: Game, on: bool):
        self.spectating = on
        if not on and self.game is not None and self.game.spectated:
            self._finish(game_over=False)  # left mid-game: no game over will come

    def on_game_created(self, game: Game):
        self._minions = {}  # a reconnect re-sends every entity
        self._deities = {}
        self._own_hero = self._leg_turn = None

    def on_game_info(self, game: Game, key: str, value: str):
        if key != "GameType":
            return
        ge = game.entities.get(game.game_entity_id)
        seed = ge.tag("GAME_SEED", "") if ge else ""
        prev = self.game
        if prev is not None and not prev.finished:
            if seed and seed == prev.game_seed:
                # Reconnect: the server resends the whole game. Keep what we learned so far.
                prev.game_type = value
                prev.reconnected_at.append(self.now())
                self._redrawn = self._clock()
                if prev.interrupted:
                    prev.interrupted = False
                    self._emit(ev.GameResumed)
                self._under_way(game, ge)
                return
            if self._place_at_loss is not None or self._left:
                self._conclude()  # the log ended between our loss (or leaving) and the game's end
            elif prev.hero_card:
                self._finish(game_over=False)  # the log ended mid-game (client restart)
        if not value.startswith("GT_BATTLEGROUNDS"):
            self.game, self.other_mode = None, value
            return
        self.other_mode = None
        self.turn_tag, self.screen_turn, self.screen_over = 0, None, False
        self._used_offers = 0
        self._elementals, self._frozen, self._kept, self._came, self._power_uses = 0, [], set(), set(), Counter()
        self.game = BgGame(game_seed=seed, game_type=value, build=game.info.get("BuildNumber", ""),
                           started_at=self.now(), anomaly_dbf=_dbf(ge, "BACON_GLOBAL_ANOMALY_DBID"),
                           deity_dbf=_dbf(ge, "BACON_GLOBAL_OLD_GOD_DBID"), spectated=self.spectating)
        # The first opponent is set in the CREATE_GAME player block, before this line
        pe = game.player_entity(game.local_player_id)
        nxt = pe.tag("NEXT_OPPONENT_PLAYER_ID", "") if pe else ""
        self.game.next_opponent = int(nxt) if nxt.isdigit() and int(nxt) else None
        self._lobby_changed = False
        if ge is not None:
            self._damage_cap(ge)
        self._emit(ev.GameStarted)
        if _num(ge, "TURN") if ge is not None else 0:  # the overlay was started in the middle of it
            self._redrawn = self._clock()
            for e in list(game.entities.values()):  # all came before this line, when there was no game to tell of them
                self.on_entity(game, e)
            self._under_way(game, ge)

    def _under_way(self, game: Game, ge):
        """The client, connected again, was sent the game as it is now: no change of the turn follows, and the screen shows it."""
        bg, tag = self.game, _num(ge, "TURN") if ge is not None else 0
        if not tag:
            return
        self.turn_tag = tag
        if self.screen_turn is not None or not bg.turn:
            self.screen_turn = tag
            self._emit(ev.ScreenChanged)
        if (turn := (tag + 1) // 2) != bg.turn:
            bg.turn = turn
            bg.turns.setdefault(turn, ev.TurnRecord(turn))
            self._sync_hero(game)
            self._emit(ev.TurnChanged)

    def on_choices(self, game: Game, c: Choice):
        bg = self.game
        if bg is None or bg.finished or (own := game.own_names()) and c.player not in own:
            return
        opts = [_named(game.entity(e)) for e in c.entity_ids]
        src = game.entities.get(c.source_id) if c.source_id is not None else None
        is_hero = c.choice_type == "MULLIGAN" and all(game.entity(e).tag("CARDTYPE") in (None, "HERO") for e in c.entity_ids)
        existing = next((o for o in ([bg.hero_offer] if bg.hero_offer else []) + bg.offers if o.choice_id == c.id), None)
        if existing is not None:  # the listing continued in a later batch
            existing.options, existing.entity_ids = opts, list(c.entity_ids)
            offer = existing
        else:
            offer = Offer("hero" if is_hero else "choice", c.id, opts, entity_ids=list(c.entity_ids),
                          source_card=src.card_id if src and src.id != game.game_entity_id else "",
                          turn=bg.turn, logged_at=c.logged_at)
            offer.category = "hero" if is_hero else self._category(game, src, c.entity_ids)
            if is_hero:
                bg.hero_offer = offer
            else:
                bg.offers.append(offer)
        if is_hero:
            offer.locked = self._locked(game, offer)
        self._emit(ev.HeroOffered if is_hero else ev.ChoiceOffered, offer)

    def on_chosen(self, game: Game, c: Choice):
        bg = self.game
        if bg is None or bg.finished:  # a new game's header arrives before its GameType line
            return
        picked = [_named(game.entity(e)) for e in c.chosen_ids]
        if bg.hero_offer and c.id == bg.hero_offer.choice_id:
            bg.hero_offer.picked = picked
            if picked:
                bg.hero_card, bg.hero_name = picked[0]
            self._emit(ev.HeroPicked)
            return
        for o in bg.offers:
            if o.choice_id == c.id:
                o.picked = picked
                if o.category == "timewarp":  # its COST now: later the card may be merged or repriced
                    o.spent = sum(_num(game.entity(e), "COST") for e in c.chosen_ids)
                self._emit(ev.ChoicePicked, o)

    def on_entity(self, game: Game, e):
        bg = self.game
        if bg is None or bg.finished:  # a new game's header arrives before its GameType line
            return
        if e.card_id in COUNTER_ENCHANTS:  # created with its values, no tag change follows
            self._counters_changed = True
        self._track_minion(e)
        self._track_deity(e)
        self._ours_changed(game, e)
        ho = bg.hero_offer
        if ho is not None and not ho.picked and e.id in ho.entity_ids:
            # a reroll replaces the card of an offered hero entity in place
            opts = [_named(game.entity(i)) for i in ho.entity_ids]
            if opts != ho.options:
                ho.options, ho.locked = opts, self._locked(game, ho)
                self._emit(ev.HeroOffered, ho)
        before = bg.lobby_races, len(bg.confirmed_races)
        if e.tag("CARDTYPE") == "HERO" and e.tag("PLAYER_ID"):
            self._update_opponent(game, e)
            self._combat_hero(game, e)
        race = e.tag("CARDRACE")
        if race in cards.lobby_tribes() and e.tag("CARDTYPE") == "MINION" and e.tag("TECH_LEVEL"):
            bg.races[race] += 1
        subsets = [k[len(SUBSET_PREFIX):] for k, v in e.tags.items() if k.startswith(SUBSET_PREFIX) and v != "0"]
        # Not a sixth: "Discover a minion from your warband last game" brings cards of another lobby, to us and to opponents.
        if len(subsets) == 1 and len(bg.confirmed_races) < 5:
            bg.confirmed_races.add(SUBSET_RACE.get(subsets[0], subsets[0]))
        if (bg.lobby_races, len(bg.confirmed_races)) != before:
            self._emit(ev.RacesChanged)

    def on_tag(self, game: Game, e, tag: str, old, new: str):
        if e.card_id in COUNTER_ENCHANTS or (e.tag("CARDTYPE") == "PLAYER" and e.tag("CONTROLLER") == str(game.local_player_id)):
            self._counters_changed = True
        bg = self.game
        if bg is None or bg.finished:  # a new game's header arrives before its GameType line
            return
        if tag == "COPIED_FROM_ENTITY_ID" and new != "0":  # 0: the copies are cleared after combat
            if self._load_into:
                self._fired_load(game, e)
            if (was := game.entities.get(int(new))) is not None and was.merged:  # last turn's, or a part's of a triple
                e.merged, e.echo = was.merged, list(was.echo)
        elif tag == RAISED and new != "0" and e.tag("MAGNETIC") == "1" and e.tag("CARDTYPE") == "ENCHANTMENT" \
                and e.tag("CONTROLLER") == str(game.local_player_id):
            e.merged += 1
            if not e.card_id.startswith(ECHO):
                self._magnet = cards.id_of_dbf(_dbf(e, "1489"))
            elif self._magnet:  # one enchantment for all: which they were only the host's tells, just before
                e.echo.append(self._magnet)
        if e.id == game.game_entity_id:
            # They come back next turn as new cards. Some effects freeze when the turn ends.
            if tag == "STEP" and new == "MAIN_CLEANUP" and self._shop_phase(game):
                self._frozen, self._kept = [x.card_id for x in self._shop(game) if x.tag("FROZEN") == "1"], set()
            if tag == "TURN" and new.isdigit():
                self.turn_tag = int(new)
                if int(new) % 2 == 0:  # combat: the board we built this turn, before any fighting
                    self._scan_board(game)
                    self._combat_starts(game, int(new) // 2)
                else:
                    self._board_changed = True
                    self._combat_ends(game, (int(new) - 1) // 2)
                    bg.turns.setdefault((int(new) + 1) // 2, ev.TurnRecord((int(new) + 1) // 2))
                    self._redrawn = self._clock()
                    gone = min((o.place for o in bg.opponents.values() if o.dead_turn is not None and o.place), default=9)
                    for o in bg.opponents.values():
                        o.drawn = o.place
                        if (o.place or 0) > gone and o.dead_turn is None:  # left the game: behind the dead, with Health
                            o.dead_turn = bg.turn
                t = (int(new) + 1) // 2
                if t != bg.turn:
                    bg.turn = t
                    pe = game.player_entity(game.local_player_id)
                    self._elementals = _num(pe, ELEMENTALS) if pe is not None else 0
                    self._sync_hero(game)
                    self._emit(ev.TurnChanged)
            elif tag == "BACON_GLOBAL_ANOMALY_DBID" and new.isdigit():
                bg.anomaly_dbf = int(new) or None
            elif tag == "BACON_GLOBAL_OLD_GOD_DBID" and new.isdigit():
                bg.deity_dbf = int(new) or None
            elif tag in ("BACON_COMBAT_DAMAGE_CAP", "BACON_COMBAT_DAMAGE_CAP_ENABLED"):
                self._damage_cap(e)
            elif tag == "STATE" and new == "COMPLETE":
                self._conclude()
            elif tag == "3533" and old == "1" and new == "0" and bg.next_opponent:
                # GameEntity tag 3533 (no name in the client yet) drops to 0 when combat setup is
                # done: the minions in play that are not ours are this opponent's board
                if bg.duos and self._later_leg(game):
                    return
                o = bg.opponents.setdefault(bg.next_opponent, ev.Opponent(bg.next_opponent))
                o.board, o.board_turn = self._board(game, mine=False), bg.turn
                # Not in Duos: a fight of two teams is no input for the simulator.
                fresh = not bg.duos and (bg.turn not in bg.combats or bg.combats[bg.turn]["result"] is None)
                if fresh:
                    bg.combats[bg.turn] = self._snapshot_combat(game)
                self._emit(ev.CombatStarted)
                self._out[-1].at_start = copy.deepcopy(bg)
                self._load_into = [bg.combats[bg.turn], self._out[-1].at_start.combats[bg.turn]] if fresh else []
            return
        self._ours_changed(game, e)
        if tag in ("ZONE", "CONTROLLER", "CARDTYPE"):
            self._track_minion(e)
            self._track_deity(e)
        elif tag == "ZONE_POSITION" and e.id in self._minions:
            # A refreshed shop's cards are created first and placed after, one TAG_CHANGE each: the
            # row's order (where its cards are marked) changes with no card coming or going.
            self._board_changed = True
        pe = game.player_entity(game.local_player_id)
        ours = pe is not None and e.id == pe.id
        hero = self._local_hero(game)
        tier = _num(hero, "PLAYER_TECH_LEVEL") if hero is not None else 0
        if tier > bg.tier:  # looked at on every change: a client started again brings it with the hero
            if tier == bg.tier + 1:
                bg.tier_turns.setdefault(tier, bg.turn)
            bg.tier = tier
            self._emit(ev.TierChanged)
        if tag in LOBBY_TAGS and e.tag("PLAYER_ID") and e.tag("CARDTYPE") == "HERO":
            self._update_opponent(game, e)
        if ours and tag == "NEXT_OPPONENT_PLAYER_ID" and new.isdigit() and int(new):
            bg.next_opponent = int(new)
            # The player entity that stands for each combat opponent gets only that opponent's non-zero
            # buffs written: the previous opponent's would leak into the next fight (HDT clears them too).
            for pid in game.players:
                p = game.player_entity(pid)
                if p is not None and p.id != pe.id:
                    for t in STALE_OPPONENT_TAGS:
                        if t in p.tags:
                            p.tags[t] = "0"
            self._emit(ev.OpponentChanged)

        if tag == "PLAYER_LEADERBOARD_PLACE" and new.isdigit() and not bg.finished and self._is_own_hero(game, e, hero):
            if self._place_at_loss is None:
                bg.placement = int(new)
            else:
                self._place_after_loss = int(new)
            if self._left:
                self._conclude()
                return
        if ours and tag == LEFT and new == "1" and not bg.finished:
            # No PLAYSTATE or STATE=COMPLETE follows: our place comes right after, then the next game.
            bg.conceded, self._left = True, True
            bg.final_board = list(bg.my_board) if bg.duos else self._board(game)
        if ours and tag == "PLAYSTATE" and new == "CONCEDED":
            bg.conceded = True  # the final place is still to come, with the LOST that follows
        if ours and tag == "PLAYSTATE" and new in ("LOST", "WON") \
                and self._place_at_loss is None:
            last = max(bg.turns) if bg.turns else None
            if last is not None:
                self._combat_ends(game, last, final=new)
            bg.final_board = list(bg.my_board) if bg.duos else self._board(game)  # Duos: whoever fought last is in play
            if new == "WON":  # the WON place (1) arrives just after PLAYSTATE
                bg.placement = 1
                for o in bg.opponents.values():  # the last one dies now; its place tag stays 1
                    if o.place == 1:
                        o.place = o.drawn = 2
                self._finish(game_over=True)
            else:
                self._place_at_loss = bg.placement or (4 if bg.duos else 8)

    # --- helpers ---------------------------------------------------------------------------------
    @staticmethod
    def _counters(game: Game) -> dict:
        """Numbers HDT shows as counters, from our player entity and its bookkeeping enchantments:
        Blood Gem, Elemental and Tavern spell bonuses, the Undead bonus, gold next turn, free
        refreshes, the gold cap and the deity's size. Zero ones are left out."""
        pe = game.player_entity(game.local_player_id)
        if pe is None:
            return {}
        n = lambda tag: _num(pe, tag)  # noqa: E731
        out = {}
        if pe.tag("BACON_BLOODGEMBUFFATKVALUE") is not None or pe.tag("BACON_BLOODGEMBUFFHEALTHVALUE") is not None:
            out["gem"] = (n("BACON_BLOODGEMBUFFATKVALUE") + 1, n("BACON_BLOODGEMBUFFHEALTHVALUE") + 1)
        for key, a, h in (("elemental", "BACON_ELEMENTAL_BUFFATKVALUE", "BACON_ELEMENTAL_BUFFHEALTHVALUE"),
                          ("spell", "TAVERN_SPELL_ATTACK_INCREASE", "TAVERN_SPELL_HEALTH_INCREASE"),
                          ("deity", "BACON_OLD_GOD_ATTACK", "BACON_OLD_GOD_HEALTH")):
            if n(a) or n(h):
                out[key] = (n(a), n(h))
        undead = [e for e in game.in_play.values() if e.card_id == "BG25_011pe" and e.tag("ATTACHED") == str(pe.id)]
        if undead:
            e = max(undead, key=lambda e: e.id)
            if _num(e, "TAG_SCRIPT_DATA_NUM_1") or _num(e, "TAG_SCRIPT_DATA_NUM_2"):
                out["undead"] = (_num(e, "TAG_SCRIPT_DATA_NUM_1"), _num(e, "TAG_SCRIPT_DATA_NUM_2"))
        for key, tag in (("gold_next", "BACON_PLAYER_EXTRA_GOLD_NEXT_TURN"), ("free_refresh", "BACON_FREE_REFRESH_COUNT")):
            if n(tag) > 0:
                out[key] = n(tag)
        if n("3148") > 10 and n("3148") > n("RESOURCES"):  # the gold cap, once something raised it
            out["max_gold"] = n("3148")
        return out

    def _hp(self, e) -> int | None:
        return None if e is None or _num(e, "HEALTH") <= 0 else _num(e, "HEALTH") + _num(e, "ARMOR") - _num(e, "DAMAGE")

    def _snapshot_combat(self, game: Game) -> dict:
        """Both warbands as combat starts (before Start of Combat effects): the input a combat
        simulator needs, saved with the outcome to measure one against real fights."""
        bg = self.game
        pid = str(game.local_player_id)
        minions = _play_minions(game)
        theirs = [e for e in minions if e.tag("CONTROLLER") != pid]
        opp_hero = next((e for e in game.in_play.values() if e.tag("CARDTYPE") == "HERO" and e.tag("CONTROLLER") != pid),
                        None)
        # The opponent's hero tells its side also when its board is empty (its minions may come from hand)
        ctrl = opp_hero.tag("CONTROLLER") if opp_hero is not None else theirs[0].tag("CONTROLLER") if theirs else None
        o = bg.opponents.get(bg.next_opponent)
        self._unseen_loads = {str(p.id): side for side, ctl in enumerate((pid, ctrl)) for p in game.in_play.values()
                              if ctl is not None and p.tag("CONTROLLER") == ctl and _loaded_minion(game, p) == (None, True)}
        return {"turn": bg.turn, "seat": bg.next_opponent, "ghost": bool(o and o.dead_turn is not None),
                "cap": bg.damage_cap, "anomaly": bg.anomaly_dbf, "first": None,
                "sides": [self._my_side(game), _side_input(game, opp_hero, theirs, ctrl, o.tier if o else 1,
                                                           self._deity_of(ctrl), bg.deity_dbf, self._hand(ctrl))],
                "result": None, "taken": 0, "dealt": None}

    def _fired_load(self, game: Game, e):
        """At Start of Combat a hero power summons a copy of the minion loaded into it (Tavish's
        Lock and Load). The opponent's loaded minion is not in the log before that: the copy
        completes the combat's input. The overlay's request at CombatStarted has it when the copy
        comes in the same read as the boards (the server runs the whole combat within a second)."""
        side = self._unseen_loads.get(e.tag("CREATOR"))
        if side is None or e.tag("CARDTYPE") != "MINION" or self._load_into[0]["result"] is not None:
            return
        m = dict(_minion_input(e), power=game.entities[int(e.tag("CREATOR"))].card_id)
        for c in self._load_into:
            c["sides"][side]["loaded"].append(dict(m))

    def _my_side(self, game: Game) -> dict:
        pid = str(game.local_player_id)
        return _side_input(game, self._local_hero(game), [e for e in _play_minions(game) if e.tag("CONTROLLER") == pid],
                           pid, self.game.tier, self._deity_of(pid), self.game.deity_dbf, self._hand(pid))

    def _shop(self, game: Game) -> list:
        """The Tavern's cards, left to right."""
        return sorted((e for e in self._minions.values() if e.tag("ZONE") == "PLAY" and e.tag("CONTROLLER") != str(game.local_player_id)),
                      key=lambda e: int(e.tag("ZONE_POSITION", "0") or 0))

    def _hand(self, ctrl) -> list:
        """The cards `ctrl` holds that the log names, left to right."""
        return sorted((e for e in self._minions.values() if e.tag("ZONE") == "HAND" and e.card_id
                       and ctrl is not None and e.tag("CONTROLLER") == ctrl),
                      key=lambda e: int(e.tag("ZONE_POSITION", "0") or 0))

    def recruit_snapshot(self, ids: dict | None = None) -> dict | None:
        """Our shop phase as the advisor's engine takes it (sim/src/recruit.rs Snapshot), or None
        outside one and in Duos. Only what the game shows us: the others' boards are those we last fought.
        `ids`, if given, gets the entity ids behind the board, hand, shop and choice lists (trace.py
        maps the player's actions onto them)."""
        game, bg = self.parser.game, self.game
        if game is None or bg is None or bg.finished or bg.duos or not bg.hero_card or not self._shop_phase(game):
            return None  # Duos: the engine and the network know the solo rules
        pid = str(game.local_player_id)
        pe, ge = game.player_entity(game.local_player_id), game.entities.get(game.game_entity_id)
        if pe is None or ge is None:
            return None
        me = self._my_side(game)
        me.pop("hand", None)
        me["hero"] = cards.base_hero_id(me["hero"])  # skins are their hero
        for m, e in zip(me["minions"], (e for e in _play_minions(game) if e.tag("CONTROLLER") == pid)):
            if e.tag("INTERACTABLE_OBJECT") == "0":  # its Activate is used up until next turn
                m["used"] = 1
        enchants: dict = {}
        for e in game.in_play.values():
            if e.tag("CARDTYPE") == "ENCHANTMENT":
                enchants.setdefault(e.tag("ATTACHED"), []).append(e)

        def card(e):
            return _card_input(e, enchants)

        hand = self._hand(pid)
        shop = self._shop(game)
        if ids is not None:
            ids.update(board=[e.id for e in _play_minions(game) if e.tag("CONTROLLER") == pid],
                       hand=[e.id for e in hand], shop=[e.id for e in shop], choice=[])
        for e in shop:
            races = cards.races_of(e.card_id)
            for x in enchants.get(str(e.id), ()):
                if x.card_id == TYPE_BUFF and len(races) == 1 and races != ["ALL"]:  # casts before the overlay ran
                    own, all_ = (bg.tavern_types.get(r, (0, 0)) for r in (races[0], "ALL"))
                    both = [max(n, _num(x, tag) - every) for tag, n, every in zip(SCRIPT_DATA, own, all_)]
                    if any(both):
                        bg.tavern_types[races[0]] = both
        for race, both in bg.tavern_types.items():
            me["player"].update({f"{race}_{stat}": n for stat, n in zip(TYPE_STATS, both)})
        if bg.wisdom == bg.turn:
            me["player"][WISDOMBALL] = 1
        if bg.helpful:
            me["player"][KNOCKOFF] = bg.helpful
        if bg.buying == bg.turn and DOUBLE in me["extras"]:
            me["extra_data"][DOUBLE] = [1]
        held = [e for e in game.in_play.values() if e.tag("CONTROLLER") == pid]
        powers = _powers(game, held, pid)
        bg.flown = next((e.card_id for e in powers if e.card_id.startswith(FLIGHT + "_t")), bg.flown)
        # The last ones, as many as the power says it has of the 3; the path that is over
        gathered = {BUYS: bg.bought[1] if bg.bought[0] == bg.turn else [], POT: bg.pot, FLIGHT: [bg.flown] if bg.flown else []}
        memory = {e.card_id: got for e in powers if e.card_id in gathered
                  and (n := 1 if e.card_id == FLIGHT else 3 - _num(e, SCRIPT_DATA[0])) in (1, 2) and (got := gathered[e.card_id][-n:])}
        if memory:
            me["power_memory"] = memory
        up = next((e for e in held if e.card_id.startswith(TECH_UP)), None)
        reroll = next((e for e in held if e.card_id.startswith(REROLL)), None)
        # What each Tavern card costs now: the COST of the drag-to-buy helper whose tag 2442 names it
        price = {e.tag("2442"): _num(e, "COST") for e in held if e.card_id.startswith(DRAG_BUY)}
        opponents = []
        for seat, o in sorted(bg.opponents.items()):
            seen = bg.opponent_side(seat)
            opponents.append({"seat": seat, "hero": cards.base_hero_id(o.hero_card), "tier": o.tier, "armor": o.armor,
                              "health": o.health - o.armor if o.health is not None else None,
                              "dead": o.dead_turn is not None, "place": o.place or 0, "triples": o.triples,
                              "lost": max(0, o.before - o.health) if None not in (o.before, o.health) else 0,
                              "board": seen[0]["minions"] if seen else [], "board_turn": seen[1] if seen else 0})
        last = bg.turns.get(bg.turn - 1)
        n = lambda tag: _num(pe, tag)  # noqa: E731
        me["player"].update({tag: n(tag) for tag in OWN_TAGS if n(tag)})
        if n(ELEMENTALS) > self._elementals:
            me["player"]["ELEMENTALS_TURN"] = n(ELEMENTALS) - self._elementals
        if self._came:
            me["player"]["COMBAT_CARDS"] = len(self._came)
        spell = cards._table()[1].get(_dbf(pe, LAST_SPELL))
        snap = {"turn": bg.turn, "tribes": bg.lobby_races, "me": me,
                "hand": _hand_input(game, hand, enchants),
                "shop": [dict(card(e), frozen=e.tag("FROZEN") == "1", **({"cost": price[str(e.id)]} if str(e.id) in price else {}),
                              **({"ticket": 1} if e.tag("DARKMOON_TICKET") == "1" else {}),
                              **({"kept": True} if e.id in self._kept else {}))
                         for e in shop],
                "gold": max(0, n("RESOURCES") + n("TEMP_RESOURCES") - n("RESOURCES_USED")),
                "upgrade": _num(up, "COST") if up is not None else None,
                # counted on us, on the Refresh button or on an enchantment (the only one of them that
                # still says it in the Timewarped Tavern, before the turn's button has its count)
                "free_refreshes": max(_num(e, "BACON_FREE_REFRESH_COUNT") for e in [pe, *(e for e in held if e is reroll or e.card_id == FREE_REFRESH)]),
                "gold_next": n("BACON_PLAYER_EXTRA_GOLD_NEXT_TURN"),
                "max_gold": n("3148"),
                # of two that are the same card (Zerek's), the one used less
                "power_uses": dict(sorted(((e.card_id, max(_num(e, "HEROPOWER_ACTIVATIONS_THIS_TURN"), _num(e, "EXHAUSTED")))
                                           for e in powers), key=lambda x: -x[1])),
                "power_cost": {e.card_id: _num(e, "COST") for e in powers if e.tag("COST") is not None},
                "power_games": [self._power_uses[e.id] for e in powers],
                "power_off": [i for i, e in enumerate(powers) if _power_off(e)],  # places in me's powers
                "opponents": opponents, "next": bg.next_opponent,
                "last": last.opponent if last else None, "result": last.result if last else "",
                "damage": (last.dealt or 0) - last.taken if last else 0,
                **({"beaten": True} if last and last.result == "T" and bg.beaten() else {}),
                **({"last_spell": spell[0]} if spell else {})}
        if bg.deity_dbf and "ABERRATION" in bg.lobby_races:
            hit = cards._table()[1].get(bg.deity_dbf)
            if hit:
                snap["deity"] = hit[0]
        o = bg.offers[-1] if bg.offers else None
        timewarp = ge.tag("BACON_ALT_TAVERN_IN_PROGRESS") == "1"
        if o is not None and not o.picked and o.turn == bg.turn and o.category != "hero":
            opts = [game.entity(i) for i in o.entity_ids]
            by = self._opened_by(game, pid, shop)
            if o.category in ("trinket", "quest"):
                snap["choice"] = {"kind": o.category, "source": o.source_card, "options": [{"card": e.card_id} for e in opts]}
                if o.category == "trinket":
                    snap["choice"]["costs"] = [_num(e, "COST") for e in opts]
                else:  # the Reward each Quest comes with
                    snap["choice"]["rewards"] = [game.entity(_num(e, "TAG_SCRIPT_DATA_ENT_1")).card_id for e in opts]
            elif o.category != "timewarp":
                snap["choice"] = {"kind": "discover", "source": o.source_card, "options": [card(e) for e in opts]}
                before = [x for x in bg.offers[self._used_offers:-1] if x.turn == bg.turn and x.source_card == o.source_card]
                if before:
                    snap["choice"] |= {"nth": len(before), **({"picked": before[-1].picked[0][0]} if before[-1].picked else {})}
            elif timewarp:
                # The tag counts the coins of all visits so far, spent or not.
                spent = sum(x.spent for x in bg.offers)
                snap["choice"] = {"kind": "timewarp", "options": [card(e) for e in opts],
                                  "costs": [_num(e, "COST") for e in opts]}
                snap["chronum"] = max(0, n("BACON_ALT_TAVERN_COIN") - spent)
            if by and o.category != "timewarp":
                snap["choice"]["by"] = by
            if ids is not None and "choice" in snap:
                ids["choice"] = list(o.entity_ids)
        return snap

    def _opened_by(self, game, pid: str, shop: list) -> dict | None:
        """The player's last action this turn, which opened the choice now open: {"k": "play" | "buy" | "sell" |
        "activate" | "power" | "refresh" | "upgrade", "card", "i": where the minion is on the board, "target":
        {"z": "board" | "shop", "i"}, "sold": [Attack, Health] of a minion sold}. None: the turn's start did."""
        turn, kind, eid, card, target = self._used
        if turn != self.game.turn:
            return None
        if kind in ("refresh", "upgrade"):
            return {"k": kind, "card": ""}
        stats = lambda: [_num(game.entity(target), tag) for tag in ("ATK", "HEALTH")]  # noqa: E731
        board = [e.id for e in _play_minions(game) if e.tag("CONTROLLER") == pid]
        if kind in ("buy", "sell"):  # the button; the card is what was dragged onto it
            return {"k": kind, "card": game.entity(target).card_id, **({"sold": stats()} if kind == "sell" else {})} if target else None
        out = {"k": kind, "card": card, **({"sold": stats()} if card == DEVOUR and target else {})}
        if eid in board:
            out["i"] = board.index(eid)
        for zone, ids in (("board", board), ("shop", [e.id for e in shop])):
            if target in ids:
                out["target"] = {"z": zone, "i": ids.index(target)}
        return out

    def _damage_cap(self, ge):
        cap = ge.tag("BACON_COMBAT_DAMAGE_CAP", "")
        on = ge.tag("BACON_COMBAT_DAMAGE_CAP_ENABLED", "1") != "0"
        cap = int(cap) if on and cap.isdigit() and int(cap) > 0 else None
        if cap != self.game.damage_cap:
            self.game.damage_cap = cap
            self._emit(ev.BoardChanged)

    def _later_leg(self, game: Game) -> bool:
        """Duos: one of each team fights, and the loser's teammate goes on against what is left (GameEntity tag 3533
        drops once more each time). Whether this is not a combat's first leg; the board of an opponent who came in
        with it is kept as seen (one who stays has only its survivors)."""
        bg = self.game
        pid = str(game.local_player_id)
        seat = next((h.tag("PLAYER_ID", "") for h in game.in_play.values()
                     if h.tag("CARDTYPE") == "HERO" and h.tag("CONTROLLER") != pid), "")
        if self._leg_turn != bg.turn:
            self._leg_turn, self._leg_seats = bg.turn, {seat}
            if seat.isdigit() and int(seat):
                self._fighting(int(seat))
            return False
        if seat.isdigit() and int(seat) and seat not in self._leg_seats:
            self._leg_seats.add(seat)
            o = bg.opponents.setdefault(int(seat), ev.Opponent(int(seat)))
            o.board, o.board_turn = self._board(game, mine=False), bg.turn
            self._emit(ev.OpponentChanged)
        return True

    def _combat_hero(self, game: Game, e):
        """The opponent's hero copy put in play for a combat (Kel'Thuzad for a dead seat's board)
        names the seat we fight. In Duos two come in turn: _later_leg takes the first."""
        pid = e.tag("PLAYER_ID")
        if e.tag("ZONE") == "PLAY" and e.tag("CONTROLLER") != str(game.local_player_id) and pid.isdigit() \
                and not self.game.duos and not self._shop_phase(game) and pid != str(game.local_player_id):
            self._fighting(int(pid))

    def _fighting(self, seat: int):
        """This turn's fight is against `seat`, whatever NEXT_OPPONENT_PLAYER_ID said (in Duos of a dead team the
        other one can come first)."""
        bg = self.game
        rec = bg.turns.get(bg.turn)
        if rec is not None and not rec.result:
            if rec.opponent != seat:
                o = bg.opponents.get(seat)
                self._opp_hp = o.health if o else None
            rec.opponent = seat
        if bg.next_opponent != seat:
            bg.next_opponent = seat
            self._emit(ev.OpponentChanged)

    def _combat_starts(self, game: Game, turn: int):
        """The shop phase of `turn` is over: its gold, and whom we fight."""
        bg = self.game
        rec = bg.turns.setdefault(turn, ev.TurnRecord(turn))
        if rec.opponent is not None:  # a reconnect re-sends the TURN tag
            return
        pe = game.player_entity(game.local_player_id)
        if pe is not None:
            rec.gold = _num(pe, "RESOURCES")
            rec.unspent = max(0, rec.gold + _num(pe, "TEMP_RESOURCES") - _num(pe, "RESOURCES_USED"))
        self._came.clear()
        for o in bg.opponents.values():
            o.before = o.health
        rec.tier = bg.tier
        rec.opponent = bg.next_opponent
        o = bg.opponents.get(bg.next_opponent)
        self._opp_hp = o.health if o else None
        self._our_hp, self._reconnects = self._hp(self._local_hero(game)), len(bg.reconnected_at)

    def _combat_ends(self, game: Game, turn: int, final: str | None = None):
        """The server resolves a combat when it starts; read the outcome when the next turn begins
        (or the game ends: final is the PLAYSTATE)."""
        bg = self.game
        rec = bg.turns.get(turn)
        if rec is None or rec.result or rec.opponent is None:
            return
        pe = game.player_entity(game.local_player_id)
        won = pe is not None and pe.tag("BACON_WON_LAST_COMBAT") == "1"
        taken = _num(pe, "DAMAGE_DEALT_TO_HERO_LAST_TURN") if pe is not None else 0
        now = self._hp(self._local_hero(game))
        if bg.duos and taken and bg.health is not None and now is not None:
            taken = bg.health - now  # the tag counts some of the damage twice, once for each hero of the team
        o = bg.opponents.get(rec.opponent)
        fell = self._opp_hp - o.health if o is not None and o.health is not None and self._opp_hp is not None else None
        c = bg.combats.get(turn)
        rec.result = "W" if won or final == "WON" else "L" if taken > 0 or final == "LOST" else "T"
        if rec.result == "T":  # after a reconnect the tags can be missing
            taken = max(0, self._our_hp - now) if self._our_hp is not None and now is not None else 0
            again = len(bg.reconnected_at) > self._reconnects and c is not None and c["ghost"]
            rec.result = "W" if (fell or 0) > 0 else "L" if taken else "" if again else "T"
        rec.taken = taken if rec.result == "L" else 0
        if rec.result == "W":
            rec.dealt = fell
        rec.health = bg.health = now
        bg.armor = _num(self._local_hero(game), "ARMOR") if self._local_hero(game) is not None else 0
        if c is not None:
            c["result"], c["taken"], c["dealt"] = rec.result, rec.taken, rec.dealt

    def _track_deity(self, e):
        if e.card_id == DEITY:
            self._deities[e.id] = e

    def _deity_of(self, ctrl):
        """A side's hidden Deity: the opponent's for this combat is created under our controller
        and handed over before the boards are placed, so the newest one it controls now."""
        return max((e for e in self._deities.values() if e.tag("CONTROLLER") == ctrl), key=lambda e: e.id, default=None)

    def _ours_changed(self, game, e):
        """Anything of ours can change what is shown or simulated: stats, keywords, a card turned
        golden, health, an enchantment that comes in a later batch than the Magnetic minion it was."""
        if e.tag("CONTROLLER") == str(game.local_player_id):
            self._board_changed = True

    def _track_minion(self, e):
        """Minions in play or hand, the Tavern spells in the shop (they take a shop slot too) and
        the spells in hand."""
        kind, zone = e.tag("CARDTYPE"), e.tag("ZONE")
        if (kind == "MINION" and zone in ("PLAY", "HAND")) or (kind == "BATTLEGROUND_SPELL" and zone == "PLAY") \
                or (kind in SPELL_TYPES and zone == "HAND"):
            if self._frozen and e.id not in self._minions and zone == "PLAY" and e.card_id in self._frozen \
                    and self._shop_phase(self.parser.game) and e.tag("CONTROLLER") != str(self.parser.game.local_player_id):
                self._frozen.remove(e.card_id)
                self._kept.add(e.id)
            if zone == "HAND" and e.id not in self._minions and not self._shop_phase(self.parser.game) \
                    and e.tag("CONTROLLER") == str(self.parser.game.local_player_id):
                self._came.add(e.id)
            self._minions[e.id] = e
        elif self._minions.pop(e.id, None) is None:
            return
        self._board_changed = True

    @staticmethod
    def _shop_phase(game: Game) -> bool:
        ge = game.entities.get(game.game_entity_id)
        t = ge.tag("TURN", "") if ge else ""
        return t.isdigit() and int(t) % 2 == 1

    def _scan_board(self, game: Game):
        """Names of our minions (play and hand, and the Magnetic ones merged into them) and, in the
        shop phase, of the shop's minions."""
        bg = self.game
        pid, shop_phase = str(game.local_player_id), self._shop_phase(game)
        owned, golden, shop, board, slots, ours = [], [], [], [], [], set()
        for e in sorted(self._minions.values(), key=lambda e: (e.tag("ZONE"), int(e.tag("ZONE_POSITION", "0") or 0))):
            name = _name(e)
            if e.tag("CARDTYPE") != "MINION":  # a Tavern spell for sale
                if shop_phase and e.tag("CONTROLLER") != pid:
                    slots.append(name)
            elif e.tag("CONTROLLER") == pid:
                owned.append(name)
                if _golden(e):
                    golden.append(name)
                if e.tag("ZONE") == "PLAY":
                    board.append(self._minion(game, e))
                    ours.add(str(e.id))
            elif shop_phase and e.tag("ZONE") == "PLAY":
                shop.append(name)
                slots.append(name)
        merged = [n for e in game.in_play.values() if e.tag("ATTACHED") in ours and (n := _merged(e))]
        owned += merged
        hero = self._local_hero(game)
        health, armor = self._hp(hero), (_num(hero, "ARMOR") if hero is not None else 0)
        # slots: the shop row left to right, spells included (where a card is marked). It changes alone
        # when a Tavern spell comes after the minions: the marks must follow, or they slide off.
        now = (owned, golden, merged, shop, slots, board, health, armor)
        side = self._my_side(game) if shop_phase else bg.my_side  # what a combat simulator takes, see sim.py
        if side != bg.my_side or now != (bg.owned, bg.golden, bg.merged, bg.shop, bg.shop_slots, bg.my_board, bg.health, bg.armor):
            bg.owned, bg.golden, bg.merged, bg.shop, bg.shop_slots, bg.my_board, bg.health, bg.armor = now
            bg.my_side = side
            self._emit(ev.BoardChanged)

    @staticmethod
    def _category(game: Game, src, option_ids) -> str:
        if src is not None and src.card_id in CATEGORY_BY_SOURCE:
            return CATEGORY_BY_SOURCE[src.card_id]
        if option_ids and all(game.entity(i).tag("CARDTYPE") == "BATTLEGROUND_TRINKET" for i in option_ids):
            return "trinket"
        if src is not None and src.tag("CARDTYPE") == "HERO_POWER":
            # Hero Powers do nothing during a visit: one that asks then has opened it (a visit of its
            # own, before the lobby's two).
            ge = game.entities.get(game.game_entity_id)
            return "timewarp" if ge is not None and ge.tag("BACON_ALT_TAVERN_IN_PROGRESS") == "1" else "hero_power"
        return "discover"

    @staticmethod
    def _locked(game: Game, offer: Offer) -> set:
        return {game.entity(i).card_id for i in offer.entity_ids
                if game.entity(i).tag("BACON_LOCKED_MULLIGAN_HERO") == "1"}

    def _local_hero(self, game: Game):
        """Our hero. In Duos the game makes the teammate's hero the player's while it fights for the team: then
        ours as it was before."""
        pe = game.player_entity(game.local_player_id)
        hid = pe.tag("HERO_ENTITY") if pe else None
        hero = game.entities.get(int(hid)) if hid and hid.isdigit() else None
        if hero is None or hero.tag("PLAYER_ID") not in (None, str(game.local_player_id)):
            return game.entities.get(self._own_hero) if hero is not None else None
        self._own_hero = hero.id
        return hero

    def _update_opponent(self, game: Game, e):
        bg = self.game
        pid = e.tag("PLAYER_ID")
        if not pid.isdigit() or pid == "0" or e.tag("BACON_BOB_SKIN") == "1" or "BaconShopBob" in e.card_id:
            return
        pe = game.player_entity(game.local_player_id)
        if pid == str(game.local_player_id) or pe is not None and pid == pe.tag("BACON_DUO_TEAMMATE_PLAYER_ID"):
            return  # us, or our teammate in Duos
        o = bg.opponents.setdefault(int(pid), ev.Opponent(int(pid)))
        o.team = o.team or _num(e, "BACON_DUO_TEAM_ID")
        before = o.lobby_key
        # Each seat has one persistent leaderboard hero, SETASIDE and not ours; the copies made
        # for each combat are in PLAY, or SETASIDE under our control, and are removed after it.
        # A fight against a dead seat's last board shows Kel'Thuzad with that seat's PLAYER_ID.
        leaderboard = e.tag("ZONE") == "SETASIDE" and e.tag("CONTROLLER") != str(game.local_player_id)
        if e.card_id and "HERO" in e.card_id and not any(x in e.card_id for x in GHOST_HEROES) and (leaderboard or not o.hero_card):
            o.hero_card = e.card_id
            o.hero_name = _name(e)
        t, place = e.tag("PLAYER_TECH_LEVEL"), e.tag("PLAYER_LEADERBOARD_PLACE")
        if t and t.isdigit() and int(t) > o.tier:  # copies made earlier can carry an older tier
            o.tier = int(t)
            o.tier_turns.setdefault(o.tier, bg.turn)
        if leaderboard:
            if place and place.isdigit():
                o.place = int(place)
                if not bg.turn or (self._clock() - self._redrawn) % 86400 <= REDRAW:
                    o.drawn = o.place
            if _num(e, "HEALTH") > 0:
                o.health = _num(e, "HEALTH") + _num(e, "ARMOR") - _num(e, "DAMAGE")
                o.armor = _num(e, "ARMOR")
                if o.health <= o.armor and o.dead_turn is None:  # who concedes keeps the Armor
                    o.dead_turn = bg.turn
            triples = _num(e, "PLAYER_TRIPLES")
            if triples > o.triples:  # made at the tier the seat has now
                o.triples_by_tier[o.tier] = o.triples_by_tier.get(o.tier, 0) + triples - o.triples
            o.triples = triples
        if o.lobby_key != before:
            self._lobby_changed = True

    @staticmethod
    def _board(game: Game, mine: bool = True) -> list:
        """Minions in play: ours, or (mine=False) the combat opponent's. At PLAYSTATE ours is the
        board HDT records as final."""
        pid = str(game.local_player_id)
        return [Tracker._minion(game, e) for e in _play_minions(game) if (e.tag("CONTROLLER") == pid) == mine]

    @staticmethod
    def _minion(game: Game, e) -> ev.Minion:
        first = e.tag("CARDRACE", "")  # the card table knows second tribes; the log gives only the first
        races = tuple(cards.races_of(e.card_id)) or ((first,) if first not in IGNORED_RACES - {"ALL"} else ())
        return ev.Minion(e.card_id, _name(e),
                         _num(e, "ATK"), _num(e, "HEALTH") - _num(e, "DAMAGE"), races,
                         cards.tier_of(e.card_id) or _num(e, "TECH_LEVEL"), _golden(e),
                         tuple(k for k in ev.KEYWORD_ZH if e.tag(k) not in (None, "0")))

    def _sync_hero(self, game: Game):
        """After a reconnect there is no pick event: take the hero from the player's hero entity."""
        bg = self.game
        hero = self._local_hero(game)
        if not bg.hero_card and hero is not None and "HERO" in hero.card_id and hero.tag("CARDTYPE") == "HERO":
            bg.hero_card, bg.hero_name = hero.card_id, _name(hero)

    def _is_own_hero(self, game: Game, e, hero) -> bool:
        """The local hero, or a copy of it: at death the place is written to a SETASIDE copy."""
        if hero is not None and e.id == hero.id:
            return True
        return (e.tag("CARDTYPE") == "HERO" and str(e.tag("CONTROLLER")) == str(game.local_player_id)
                and bool(self.game.hero_card) and e.card_id == self.game.hero_card)

    def _conclude(self):
        """The game is over. After a loss the place is one of two values: the one our hero (or the
        copy of it set aside at our death) had at PLAYSTATE=LOST, or one written to our hero after
        it. Either can be wrong: after a lone death the later one is a stale value another player
        holds; when two die in the same round the earlier one is provisional, and the game moves
        us and the other player after it. Take the one no opponent ends with (HDT reads the place
        at STATE=COMPLETE)."""
        bg = self.game
        if bg is not None and not bg.finished and self._place_at_loss is not None:
            taken = {o.place for o in bg.opponents.values() if o.place}
            late = self._place_after_loss
            bg.placement = late if self._place_at_loss in taken and late and late not in taken else self._place_at_loss
        self._place_at_loss = self._place_after_loss = None
        self._left = False
        self._finish(game_over=True)

    def _finish(self, game_over: bool):
        bg = self.game
        if bg is None or bg.finished:
            return
        if game_over and self.parser.game is not None:  # otherwise the parser is already on the next game
            self._sync_hero(self.parser.game)
        bg.finished, bg.completed, bg.ended_at = True, game_over, self.now()
        self._emit(ev.GameEnded)
