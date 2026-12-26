"""Hearthstone Power.log reader: entity and tag state from GameState.* lines.

Only GameState lines are used. PowerTaskList lines repeat the same data later, when the
client animates it, and lag behind game boundaries.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LINE_RE = re.compile(r"^D (\d\d):(\d\d):(\d\d)\.\d+ GameState\.(\w+)\(\) - +(.*?)\s*$")
SCREEN_RE = re.compile(r"TAG_CHANGE Entity=GameEntity tag=(TURN|STEP) value=(\w+)")
CLOCK_RE = re.compile(r"^D (\d\d):(\d\d):(\d\d)\.\d+ ")
REF_RE = re.compile(
    r"\[entityName=(?P<name>.*?) id=(?P<id>\d+) zone=\w+ zonePos=\d+ cardId=(?P<card>\S*) player=\d+\]"
)
TAG_RE = re.compile(r"^tag=(\S+) value=(\S+)")
FULL_RE = re.compile(r"^FULL_ENTITY - (?:Creating ID=(\d+)|Updating (.+?)) CardID=(\S*)")
UPDATE_RE = re.compile(r"^(?:SHOW_ENTITY|CHANGE_ENTITY) - Updating Entity=(.+?) CardID=(\S*)")
HIDE_RE = re.compile(r"^HIDE_ENTITY - Entity=(.+?) tag=(\S+) value=(\S+)")
TAG_CHANGE_RE = re.compile(r"^TAG_CHANGE Entity=(.+?) tag=(\S+) value=(\S+)")
BLOCK_RE = re.compile(r"^BLOCK_START BlockType=(\w+) Entity=(.+?) EffectCardId=.*? Target=(.+?) SubOption=")
GAME_ENTITY_RE = re.compile(r"^GameEntity EntityID=(\d+)")
PLAYER_RE = re.compile(r"^Player EntityID=(\d+) PlayerID=(\d+) GameAccountId=\[hi=(\d+) lo=\d+\]")
GAME_INFO_RE = re.compile(r"^(BuildNumber|GameType|FormatType|ScenarioID)=(\S+)")
GAME_PLAYER_RE = re.compile(r"^PlayerID=(\d+), PlayerName=(.*)$")
CHOICES_RE = re.compile(r"^id=(\d+) Player=(.+?) TaskList=\S* ChoiceType=(\w+) CountMin=\d+ CountMax=\d+")
CHOSEN_RE = re.compile(r"^id=(\d+) Player=(.+?) EntitiesCount=\d+")
ITEM_RE = re.compile(r"^Entities\[\d+\]=(.+)$")
SOURCE_RE = re.compile(r"^Source=(.+)$")
# The options the game offers the player and the ones the client sends back (trace.py reads them)
OPTION_METHODS = ("DebugPrintOptions", "SendOption", "SendChoices")


@dataclass
class Entity:
    id: int
    card_id: str = ""
    name: str = ""
    tags: dict = field(default_factory=dict)

    def tag(self, name, default=None):
        return self.tags.get(name, default)



@dataclass
class Choice:
    id: int
    player: str
    choice_type: str
    logged_at: str = ""  # HH:MM:SS of the log line
    source_id: int | None = None
    entity_ids: list = field(default_factory=list)
    chosen_ids: list = field(default_factory=list)


class Game:
    """Entity state of one game (one CREATE_GAME)."""

    def __init__(self):
        self.info: dict = {}
        self.entities: dict[int, Entity] = {}
        self.in_play: dict[int, Entity] = {}  # entities with ZONE=PLAY: boards, players, heroes, enchantments
        self.in_secret: dict[int, Entity] = {}  # ZONE=SECRET: Secrets, quests, each player's hidden Deity
        self.game_entity_id: int | None = None
        self.players: dict[int, dict] = {}  # player_id -> {entity_id, account_hi, name}
        self.names: dict[str, int] = {}  # player name -> player entity id
        self.was: tuple[str | None, set[str]] = (None, set())  # the game before this one: its seed, its `own_names`
        self.card_names: dict[str, str] = {}  # cardId -> localized name, learned from entity refs
        self.choices: dict[int, Choice] = {}

    def entity(self, eid: int) -> Entity:
        e = self.entities.get(eid)
        if e is None:
            e = self.entities[eid] = Entity(eid)
        return e

    @property
    def local_player_id(self) -> int | None:
        for pid, p in self.players.items():
            if p.get("account_hi", 0) != 0:  # the bartender and AI players have no account
                return pid
        return None

    def dummy_entity_id(self) -> int | None:
        """The Battlegrounds combat dummy: the player entity that stands for each combat opponent
        in turn. The log names it by that opponent (BattleTag), never by the name the game listed
        for it, so a player name the game did not list is this entity. None outside Battlegrounds."""
        ids = [p["entity_id"] for p in self.players.values() if "entity_id" in p
               and (e := self.entities.get(p["entity_id"])) is not None and e.tag("BACON_DUMMY_PLAYER") == "1"]
        return ids[0] if len(ids) == 1 else None

    def seed(self) -> str | None:
        """What tells one game from another (the GameEntity's GAME_SEED)."""
        return self.entity(self.game_entity_id).tag("GAME_SEED") if self.game_entity_id else None

    def player_entity(self, pid: int | None) -> Entity | None:
        if pid is None or pid not in self.players or "entity_id" not in self.players[pid]:
            return None
        return self.entities.get(self.players[pid]["entity_id"])

    def own_names(self) -> set[str]:
        """What the log calls the local player. A reconnect may list another name than the lines go on using."""
        listed = self.players.get(self.local_player_id, {}).get("name", "")
        return ({listed} | (self.was[1] if self.was[0] == self.seed() else set())) - {""}


class PowerLog:
    """Feed lines one at a time. Calls listener hooks as state changes:

    on_game_created(game), on_game_info(game, key, value), on_entity(game, entity) after a
    FULL/SHOW/CHANGE_ENTITY block, on_tag(game, entity, tag, old, new), on_choices(game, choice)
    once its option list is complete, on_chosen(game, choice), on_block(game, block_type, entity, target id)
    at each BLOCK_START (e.g. PLAY for a card or button the player used), on_spectating(game, on)
    when the client starts or stops spectating someone else's games, on_screen(game, tag, value)
    when a PowerTaskList line shows the GameEntity's TURN or STEP: what the screen shows now,
    on_option_line(game, method, body) for the option listings and the player's answers
    (OPTION_METHODS), unparsed.
    """

    def __init__(self, listener):
        self.listener = listener
        self.game: Game | None = None
        self.clock = "00:00:00"  # time of day of the last GameState line
        self._block: Entity | None = None  # entity receiving indented tag= lines
        self._block_new = False
        self._listing: Choice | None = None  # choice whose Entities[] lines are being read
        self._listing_kind = ""  # "choices" or "chosen"
        self._listing_sent = -1  # items already reported for the open listing

    # --- entry point -------------------------------------------------------------
    def feed(self, line: str) -> None:
        if " GameState." not in line:  # cheap filter: about half the file is PowerTaskList
            if "Entity=GameEntity tag=" in line and "PowerTaskList." in line:
                m = SCREEN_RE.search(line)
                if m:  # the client animates this now: 12-45 s after GameState for a combat
                    self._call("on_screen", m.group(1), m.group(2))
            elif "Spectat" in line and "() - " not in line:
                self._spectator(line)
            return
        m = LINE_RE.match(line)
        if not m:
            return
        self.clock = f"{m.group(1)}:{m.group(2)}:{m.group(3)}"
        method, body = m.group(4), m.group(5)
        if self._listing is not None and not (
            method in ("DebugPrintEntityChoices", "DebugPrintEntitiesChosen") and (body.startswith("Entities[") or body.startswith("Source="))
        ):
            self._end_listing()
        if method == "DebugPrintPower":
            self._power(body)
        elif method == "DebugPrintGame":
            self._game_info(body)
        elif method == "DebugPrintEntityChoices":
            self._choices(body)
        elif method == "DebugPrintEntitiesChosen":
            self._chosen(body)
        elif method in OPTION_METHODS:
            self._call("on_option_line", method, body)

    def _spectator(self, line: str) -> None:
        """Banner lines such as "D 20:59:42.63 ====== Begin Spectating 1st player ======".
        Switching to the other player of a spectated match says "2nd" and changes nothing;
        spectating lasts until "End Spectator Mode", over any number of games."""
        m = CLOCK_RE.match(line)
        if m:
            self.clock = ":".join(m.groups())
        if "Begin Spectating" in line and "2nd" not in line:
            self._call("on_spectating", True)
        elif "End Spectator" in line:
            self._call("on_spectating", False)

    def flush(self) -> None:
        """Call at the end of each batch of input.

        Reports an open choice listing now (the log can go quiet while the player decides),
        but keeps it open in case more of its lines arrive in the next batch. An open
        entity block stays open: its tag lines may continue.
        """
        self._report_listing()

    def close(self) -> None:
        """End of input for good (a replayed file)."""
        self._end_listing()
        self._end_block()

    # --- helpers -----------------------------------------------------------------------
    def _call(self, hook, *args):
        fn = getattr(self.listener, hook, None)
        if fn is not None:
            fn(self.game, *args)

    def _resolve(self, ref: str) -> int | None:
        g = self.game
        m = REF_RE.search(ref)
        if m:
            e = g.entity(int(m.group("id")))
            name, card = m.group("name"), m.group("card")
            # The reference is the client's, which is behind the log until it has animated this: after a
            # CHANGE_ENTITY it still names the old card, so it only fills in a card not known yet.
            if card and not e.card_id:
                e.card_id = card
            if name and not name.startswith("UNKNOWN"):
                if card in ("", e.card_id):
                    e.name = name
                if card:
                    g.card_names[card] = name
            return e.id
        ref = ref.strip()
        if ref.isdigit():
            return int(ref)
        if ref == "GameEntity":
            return g.game_entity_id
        eid = g.names.get(ref)
        if eid is None:
            me = g.player_entity(g.local_player_id) if ref in g.own_names() else None
            eid = me.id if me is not None else g.dummy_entity_id()
            if eid is not None:
                g.names[ref] = eid
        return eid

    def _set(self, e: Entity, tag: str, value: str, notify: bool) -> None:
        old = e.tags.get(tag)
        if old == value:
            return
        e.tags[tag] = value
        if tag == "ZONE":
            for zone, index in (("PLAY", self.game.in_play), ("SECRET", self.game.in_secret)):
                if value == zone:
                    index[e.id] = e
                else:
                    index.pop(e.id, None)
        if notify:
            self._call("on_tag", e, tag, old, value)

    def _end_block(self):
        if self._block is not None and self._block_new:
            self._call("on_entity", self._block)
        self._block, self._block_new = None, False

    def _report_listing(self):
        c = self._listing
        if c is None:
            return
        n = len(c.entity_ids if self._listing_kind == "choices" else c.chosen_ids)
        if n and n != self._listing_sent:
            self._listing_sent = n
            self._call("on_choices" if self._listing_kind == "choices" else "on_chosen", c)

    def _end_listing(self):
        self._report_listing()
        self._listing, self._listing_sent = None, -1

    # --- GameState.DebugPrintPower -----------------------------------------------------
    def _power(self, body: str):
        if body == "CREATE_GAME":
            self._end_block()
            old, self.game = self.game, Game()
            if old is not None:
                self.game.was = old.seed(), old.own_names()
            self._call("on_game_created")
            return
        g = self.game
        if g is None:
            return
        mt = TAG_RE.match(body)
        if mt:
            if self._block is not None:
                self._set(self._block, mt.group(1), mt.group(2), notify=not self._block_new)
            return
        self._end_block()
        if m := GAME_ENTITY_RE.match(body):
            g.game_entity_id = int(m.group(1))
            self._block = g.entity(g.game_entity_id)
            self._block.name = "GameEntity"
        elif m := PLAYER_RE.match(body):
            eid, pid = int(m.group(1)), int(m.group(2))
            p = g.players.setdefault(pid, {})
            p.update(entity_id=eid, account_hi=int(m.group(3)))
            if "name" in p:
                g.names[p["name"]] = eid
            self._block = g.entity(eid)
        elif m := FULL_RE.match(body):
            eid = int(m.group(1)) if m.group(1) else self._resolve(m.group(2))
            if eid is not None:
                e = g.entity(eid)
                if m.group(3):
                    e.card_id = m.group(3)
                self._block, self._block_new = e, True
        elif m := UPDATE_RE.match(body):
            eid = self._resolve(m.group(1))
            if eid is not None:
                e = g.entity(eid)
                card = m.group(2)
                if card and card != e.card_id:
                    e.card_id = card
                    e.name = g.card_names.get(card, "")
                self._block, self._block_new = e, True
        elif m := TAG_CHANGE_RE.match(body):
            eid = self._resolve(m.group(1))
            if eid is not None:
                self._set(g.entity(eid), m.group(2), m.group(3), notify=True)
        elif m := HIDE_RE.match(body):
            eid = self._resolve(m.group(1))
            if eid is not None:
                self._set(g.entity(eid), m.group(2), m.group(3), notify=True)
        elif m := BLOCK_RE.match(body):
            eid = self._resolve(m.group(2))
            if eid is not None:
                self._call("on_block", m.group(1), g.entity(eid), self._resolve(m.group(3)))

    def _game_info(self, body: str):
        g = self.game
        if g is None:
            return
        if m := GAME_INFO_RE.match(body):
            g.info[m.group(1)] = m.group(2)
            self._call("on_game_info", m.group(1), m.group(2))
        elif m := GAME_PLAYER_RE.match(body):
            pid, name = int(m.group(1)), m.group(2)
            p = g.players.setdefault(pid, {})
            p["name"] = name
            if "entity_id" in p:
                g.names[name] = p["entity_id"]

    # --- choices ---------------------------------------------------------------------------
    def _choices(self, body: str):
        g = self.game
        if g is None:
            return
        if m := CHOICES_RE.match(body):
            c = Choice(int(m.group(1)), m.group(2), m.group(3), logged_at=self.clock)
            g.choices[c.id] = c
            self._listing, self._listing_kind, self._listing_sent = c, "choices", -1
        elif self._listing is not None and self._listing_kind == "choices":
            if m := SOURCE_RE.match(body):
                self._listing.source_id = self._resolve(m.group(1))
            elif m := ITEM_RE.match(body):
                eid = self._resolve(m.group(1))
                if eid is not None:
                    self._listing.entity_ids.append(eid)

    def _chosen(self, body: str):
        g = self.game
        if g is None:
            return
        if m := CHOSEN_RE.match(body):
            cid = int(m.group(1))
            c = g.choices.get(cid) or Choice(cid, m.group(2), "?")
            c.chosen_ids = []
            self._listing, self._listing_kind, self._listing_sent = c, "chosen", -1
        elif self._listing is not None and self._listing_kind == "chosen":
            if m := ITEM_RE.match(body):
                eid = self._resolve(m.group(1))
                if eid is not None:
                    self._listing.chosen_ids.append(eid)
