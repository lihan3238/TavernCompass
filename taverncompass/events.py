"""Battlegrounds game model and the events the tracker emits."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

RACE_ZH = {"MIXED": "混合", "ALL": "全部",
    "BEAST": "野兽", "DEMON": "恶魔", "DRAGON": "龙", "ELEMENTAL": "元素", "MECHANICAL": "机械",
    "MURLOC": "鱼人", "NAGA": "娜迦", "PIRATE": "海盗", "QUILBOAR": "野猪人", "UNDEAD": "亡灵",
    "ABERRATION": "畸变怪",  # 2026 tribe; the zhCN name is from card text ("召唤一个畸变怪")
}


def base_hero_id(card_id: str) -> str:
    """Skins share stats with the base hero: TB_BaconShop_HERO_62_SKIN_A -> TB_BaconShop_HERO_62."""
    i = card_id.find("_SKIN_")
    return card_id[:i] if i > 0 else card_id


@dataclass
class Offer:
    """One decision: the cards offered and, later, the one(s) picked."""
    kind: str  # "hero" or "choice"
    choice_id: int
    options: list  # [(card_id, name)]
    entity_ids: list = field(default_factory=list)
    picked: list = field(default_factory=list)  # [(card_id, name)]
    locked: set = field(default_factory=set)  # hero cards shown but not pickable (no season pass)
    source_card: str = ""
    category: str = ""  # hero | timewarp | triple | trinket | quest | hero_power | discover
    spent: int = 0  # coins the timewarp pick cost
    turn: int = 0
    logged_at: str = ""  # HH:MM:SS of the log line


KEYWORD_ZH = {"DIVINE_SHIELD": "圣盾", "TAUNT": "嘲讽", "REBORN": "复生", "POISONOUS": "剧毒", "VENOMOUS": "烈毒",
              "WINDFURY": "风怒", "STEALTH": "潜行"}


@dataclass
class Minion:
    card_id: str
    name: str
    atk: int
    health: int
    races: tuple = ()  # all its tribes (the log gives only the first)
    tier: int = 0  # tavern tier (star level): what it adds to combat damage when it survives
    golden: bool = False
    keywords: tuple = ()  # KEYWORD_ZH keys it has right now


@dataclass
class Opponent:
    player_id: int  # Battlegrounds seat (the PLAYER_ID tag), not the game's PlayerID
    hero_card: str = ""
    hero_name: str = ""
    tier: int = 1
    place: int | None = None
    board: list = field(default_factory=list)  # [Minion] when combat last started against them
    board_turn: int = 0
    health: int | None = None  # HEALTH + ARMOR - DAMAGE of the seat's leaderboard hero
    armor: int = 0  # part of `health`; the game shows it apart
    triples: int = 0
    dead_turn: int | None = None  # turn at which health first reached 0
    tier_turns: dict = field(default_factory=dict)  # tavern tier -> turn the seat reached it
    triples_by_tier: dict = field(default_factory=dict)  # tavern tier -> triples made at it (HDT's split)

    @property
    def lobby_key(self) -> tuple:
        return self.hero_card, self.tier, self.place, self.health, self.triples, self.dead_turn


def board_comp(board) -> str:
    """Main tribe of a board: the tribe of at least 3 of its minions, else "MIXED"."""
    races = Counter(r for m in board for r in m.races if r != "ALL")
    amalgams = sum(1 for m in board if "ALL" in m.races)  # count for every tribe
    if races:
        race, n = races.most_common(1)[0]
        if n + amalgams >= 3:
            return race
    return "MIXED" if board else ""


@dataclass
class TurnRecord:
    """One turn: the shop phase (gold, buttons) and the combat after it."""
    turn: int
    tier: int = 1
    gold: int = 0  # gold of the turn (RESOURCES)
    unspent: int = 0  # gold left when the combat started
    rerolls: int = 0
    freezes: int = 0
    hero_powers: int = 0
    opponent: int | None = None  # seat (PLAYER_ID) fought
    result: str = ""  # "W", "L", "T"; "" until the combat is resolved
    taken: int = 0  # damage to our hero
    dealt: int | None = None  # damage to the opponent's hero, when we won
    health: int | None = None  # ours after the combat (health + armor)


@dataclass
class BgGame:
    game_seed: str = ""
    game_type: str = ""
    build: str = ""
    started_at: float = 0.0
    reconnected_at: list = field(default_factory=list)  # times the client reconnected to this game
    ended_at: float = 0.0
    hero_offer: Offer | None = None
    hero_card: str = ""
    hero_name: str = ""
    turn: int = 0
    tier: int = 1
    races: Counter = field(default_factory=Counter)  # CARDRACE of pool minions seen
    confirmed_races: set = field(default_factory=set)  # from cards that need exactly one lobby tribe
    declared_races: set = field(default_factory=set)  # clicked in by the player from the hero choice screen
    offers: list = field(default_factory=list)
    placement: int | None = None
    finished: bool = False
    completed: bool = False  # reached a real game over, so the placement is final
    conceded: bool = False
    spectated: bool = False  # someone else's game, watched: never recorded
    interrupted: bool = False  # the client stopped (crash, quit) mid-game; a reconnect resumes it
    anomaly_dbf: int | None = None
    deity_dbf: int | None = None  # lobby-wide deity; only in play when Aberrations are in the lobby
    final_board: list = field(default_factory=list)  # [Minion] in board order when the result was decided
    opponents: dict = field(default_factory=dict)  # PLAYER_ID -> Opponent
    next_opponent: int | None = None  # PLAYER_ID of the next (during combat: current) opponent
    tier_turns: dict = field(default_factory=dict)  # tier -> turn reached
    tavern_types: dict = field(default_factory=dict)  # enchantment -> (minion types, [Attack, Health]) of the Tavern's minions, this game
    owned: list = field(default_factory=list)  # names of our minions in play and hand, and Magnetic ones merged in
    golden: list = field(default_factory=list)  # those of them that are golden (tripled)
    merged: list = field(default_factory=list)  # the Magnetic ones of owned: merged into a minion, so back in the pool
    shop: list = field(default_factory=list)  # names of the minions in the shop (empty in combat)
    shop_slots: list = field(default_factory=list)  # the shop row left to right: minions and Tavern spells
    turns: dict = field(default_factory=dict)  # turn -> TurnRecord
    my_board: list = field(default_factory=list)  # [Minion] ours in play (shop phase; frozen at combat)
    health: int | None = None  # our hero's health + armor
    armor: int = 0  # part of `health`; the game shows it apart
    combats: dict = field(default_factory=dict)  # turn -> combat input and outcome, see Tracker._snapshot_combat
    my_side: dict = field(default_factory=dict)  # our side as a simulator takes it, during the shop phase
    counters: dict = field(default_factory=dict)  # "this game" numbers the game does not show, see Tracker._counters

    @property
    def duos(self) -> bool:
        """Battlegrounds Duos: teams of two, one health per team, a combat fought by both in turn."""
        return self.game_type.startswith("GT_BATTLEGROUNDS_DUO")

    def opponent_side(self, seat: int | None) -> tuple[dict, int] | None:
        """The seat's warband from our last combat against it, with its current tier and health,
        and the turn it was seen; None if we have not fought it yet."""
        for turn in sorted(self.combats, reverse=True):
            c = self.combats[turn]
            if c["seat"] == seat:
                o = self.opponents.get(seat)
                side = dict(c["sides"][1])
                if o is not None:
                    side["tier"] = o.tier
                    if o.health is not None:
                        side["health"], side["armor"] = o.health, 0  # leaderboard health has the armor in it
                return side, turn
        return None
    damage_cap: int | None = None  # most damage a combat can deal now; None: no cap

    @property
    def won_already(self) -> bool:
        """Every opponent is out (the last one can leave in the shop phase): we are first, and the
        fight still played against an old board cannot change that."""
        return bool(self.opponents) and all(o.dead_turn is not None for o in self.opponents.values())

    def results(self) -> list[str]:
        return [r.result for r in self.turns.values() if r.result]

    @property
    def comp(self) -> str:
        return board_comp(self.final_board)

    @property
    def lobby_races(self) -> list[str]:
        """The lobby's five tribes: confirmed ones, those the player clicked in, then the most
        seen among pool minions. A card's proof beats a click: past five, the clicked tribes
        least seen among pool minions are dropped (see `wrong_clicks`)."""
        out = set(self.confirmed_races)
        for r in sorted(self.declared_races - out, key=lambda r: (-self.races[r], r)):
            if len(out) < 5:
                out.add(r)
        for r, _ in self.races.most_common():
            if len(out) >= 5:
                break
            out.add(r)
        return sorted(out)

    @property
    def races_certain(self) -> bool:
        """All five lobby tribes come from cards or the player's clicks, none from shop counts."""
        return len(self.confirmed_races | (self.declared_races & set(self.lobby_races))) >= 5

    @property
    def wrong_clicks(self) -> set:
        """Tribes the player clicked in that the cards rule out (the lobby has five)."""
        return self.declared_races - set(self.lobby_races)


@dataclass
class Event:
    game: BgGame  # the live game object: it keeps changing after the event
    state: tuple = field(default=(), compare=False)  # snapshot at emission, see Tracker._emit


class GameStarted(Event): pass
class HeroPicked(Event): pass
class TurnChanged(Event): pass
class TierChanged(Event): pass
class RacesChanged(Event): pass
class GameEnded(Event): pass
class OpponentChanged(Event): pass  # next opponent, or a board seen at combat start
class GameResumed(Event): pass  # reconnected to the interrupted game (same GAME_SEED)
class ScreenChanged(Event): pass  # the client's animation reached another turn, or the game over (Tracker.screen_*)
class LobbyChanged(Event): pass  # an opponent's place, health, tier or triples; once per input batch
class BoardChanged(Event): pass  # our minions or the shop's (BgGame.owned, .shop); once per input batch


@dataclass
class CombatStarted(OpponentChanged):
    """Both warbands are set up (BgGame.combats[turn] holds them). Events are handled after a whole
    input batch, when the live game may have taken the damage or ended: `at_start` is a copy of the
    game as the combat began, what the screen shows while the client animates it."""
    at_start: BgGame | None = None


@dataclass
class OfferEvent(Event):
    offer: Offer | None = None


class HeroOffered(OfferEvent): pass
class ChoiceOffered(OfferEvent): pass
class ChoicePicked(OfferEvent): pass
