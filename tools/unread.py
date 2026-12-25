"""What the log says in the shop phase and the trace leaves out: python3 tools/unread.py [LOG...] [--all]

The checks of the rules (enginecheck.py, offercheck.py) find a fact we miss only once a game turns on it. This finds
it before: each kept log is played through the recorder of the traces, and at every decision of the player it looks at
the tags of all that is ours or lies before us. A tag says something when the same card had two values of it in one
game: then the card's name does not tell it. Those that `recruit_snapshot` never asked for are printed, by how many
games they moved in, with the cards that had them. Run it after a patch, and look at what is new.

What was looked at and says nothing is in KNOWN, with the reason. --all prints those too.

A card that was never played in the kept logs shows nothing there. For those the client's own card list is asked: what
a card in play puts on the player is an enchantment "<card>pe" (or named "Player Ench"). The ones that nothing here
names are listed last.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "ai"), str(ROOT / "tools")]
import patch  # noqa: E402
from tcai import games as kept  # noqa: E402
from taverncompass import cards, logparse, trace  # noqa: E402
from taverncompass.gamelog import open_log  # noqa: E402

# reason -> tags (2026-12-26)
SILENT = {
    "which entity it is, came from or aims at": "ENTITY_ID CREATOR CREATOR_DBID COPIED_FROM_ENTITY_ID LAST_AFFECTED_BY DISPLAYED_CREATOR "
        "CARD_TARGET LINKED_ENTITY DARK_GIFT_ENTITY HERO_POWER_ENTITY HERO_POWER PLAYER_ID MODULAR_ENTITY_PART_1 MODULAR_ENTITY_PART_2 "
        "1715 3225 3226 3536 2753",
    "the clock of the game, which the turn says": "TURN STEP NEXT_STEP NUM_TURNS_IN_PLAY NUM_TURNS_IN_HAND TIMEOUT MISSION_EVENT "
        "SPAWN_TIME_COUNT BACON_TURNS_UNTIL_ALT_TAVERN BACON_TIMES_VISITED_ALT_TAVERN BACON_IN_COMBAT_PHASE BACON_COMBAT_DAMAGE_CAP "
        "BACON_COMBAT_DAMAGE_CAP_ENABLED MAXHANDSIZE 4741 1882 1323 4419 4526 1466 2181 2374 2263 1196 1037",
    "what the client draws": "TRIGGER_VISUAL LOCK_VISUAL USE_ALTERNATE_CARD_TEXT SUPPRESS_ALL_SUMMON_VO UNPLAYABLE_VISUALS GOLDSPARKLES_HINT "
        "HEALING_DOES_DAMAGE_HINT POWERED_UP COMBO_ACTIVE HAS_DRAG_TO_BUY BACON_DUO_PASSABLE BACON_DUO_NOTPASSABLE BACON_DUOS_PUNISH_LEAVERS "
        "BACON_COIN_ON_ENEMY_MINIONS BACON_CHOSEN_BOARD_SKIN_ID BACON_PAIR_CANDIDATE BACON_TRIPLE_CANDIDATE BACON_TRIGGER_UPBEAT "
        "BACON_TAVERN_SPELL_TOOLTIP BACON_FODDER_TOOLTIP BACON_SHOW_OVERRIDEN_MINION_COST CUSTOM_KEYWORD_EFFECT CANT_DISCARD ADDITIONAL_PLAY_REQS_1",
    "read elsewhere: from the hero, the leaderboard, a button or the enchantment that gives it": "PLAYER_LEADERBOARD_PLACE PLAYER_TECH_LEVEL "
        "NEXT_OPPONENT_PLAYER_ID BACON_WON_LAST_COMBAT BACON_ODD_PLAYER_OUT HEROPOWER_ACTIVATIONS_THIS_TURN NUM_TIMES_HERO_POWER_USED_THIS_GAME "
        "BACON_HERO_POWER_ACTIVATED EXTRA_BATTLECRIES_BASE EXTRA_DEATHRATTLES_ADDITIONAL BACON_REDUCE_BUY_COST ARMOR RESOURCES EXHAUSTED "
        "QUEST_PROGRESS PLAYER_TRIPLES DAMAGE_DEALT_TO_HERO_LAST_TURN 464 3143 2843 4349 4348 479 3085 4472 4997 4235 4236 4270 4271 3557",
    "says again what is read (the same number in 93-100% of 9000 decisions, 2026-12-26)": "3491 4640 4836 4986 1739",
    "counts no card in play asks for": "NUM_OPTIONS_PLAYED_THIS_TURN NUM_CARDS_PLAYED_THIS_TURN NUM_RESOURCES_SPENT_THIS_GAME "
        "NUM_MINIONS_PLAYER_KILLED_THIS_TURN NUM_MINIONS_KILLED_THIS_TURN NUM_FRIENDLY_MINIONS_THAT_DIED_THIS_TURN "
        "NUM_FRIENDLY_MINIONS_THAT_DIED_THIS_GAME CORPSES 2245 2793 3050 3673 4112 4212 4809",
}
KNOWN = {tag: why for why, tags in SILENT.items() for tag in tags.split()}
LISTS = ("board", "hand", "shop", "choice")  # many cards, one reading for all
VALUES = 4  # of each kept as examples


class Watched(logparse.Entity):
    reads: set | None = None  # (entity id, tag) while a snapshot is made

    def tag(self, name, default=None):
        if Watched.reads is not None:
            Watched.reads.add((self.id, name))
        return self.tags.get(name, default)


class Watcher(trace.Recorder):
    def __init__(self):
        super().__init__()
        self.games: list = []
        self._begin()

    def _begin(self):
        self.seen = defaultdict(lambda: defaultdict(set))  # (kind, tag) -> card -> values
        self.read = set()  # (kind, card or "*", tag)

    def on_game_info(self, game, key, value):
        before = self.game
        super().on_game_info(game, key, value)
        if self.game is not before:
            self._begin()

    def _finish(self, game_over):
        n = len(self.traces)
        super()._finish(game_over)
        if len(self.traces) > n:
            self.games.append(({k: dict(v) for k, v in self.seen.items()}, self.read))

    def _kinds(self, game) -> dict:
        """entity id -> what it is to us."""
        pid = str(game.local_player_id)
        pe = game.player_entity(game.local_player_id)
        out = {game.game_entity_id: "game"}
        if pe is not None:
            out[pe.id] = "player"
        for e in game.entities.values():
            zone, kind = e.tags.get("ZONE"), e.tags.get("CARDTYPE")
            ours = e.tags.get("CONTROLLER") == pid
            if e.id in out or zone not in ("PLAY", "HAND", "SECRET") or kind == "ENCHANTMENT":
                continue
            if ours and zone == "HAND":
                out[e.id] = "hand"
            elif zone == "PLAY" and kind == "MINION":
                out[e.id] = "board" if ours else "shop"
            elif zone == "PLAY" and not ours and kind in ("BATTLEGROUND_SPELL", "SPELL"):
                out[e.id] = "shop"
            elif ours and kind == "HERO":
                out[e.id] = "hero"
            elif ours and kind == "HERO_POWER":
                out[e.id] = "power"
            elif ours:
                out[e.id] = "held"
        if self.game.offers and not self.game.offers[-1].picked:
            out.update(dict.fromkeys(self.game.offers[-1].entity_ids, "choice"))
        for e in game.in_play.values():
            if e.tags.get("CARDTYPE") == "ENCHANTMENT" and (on := e.tags.get("ATTACHED", "")).isdigit() and int(on) in out:
                out[e.id] = "on " + out[int(on)].removeprefix("on ")
        return out

    def _now(self):
        Watched.reads = set()
        try:
            snap, ids = super()._now()
        finally:
            reads, Watched.reads = Watched.reads, None
        game = self.parser.game
        if snap is None:
            return snap, ids
        kinds = self._kinds(game)
        for eid, kind in kinds.items():
            e = game.entities[eid]
            for tag, v in e.tags.items():
                self.seen[kind, tag][e.card_id].add(v)
        for eid, tag in reads:
            if (kind := kinds.get(eid)) is not None:
                self.read.add((kind, "*" if kind in LISTS else game.entities[eid].card_id, tag))
        return snap, ids


def look(path: Path) -> list:
    logparse.Entity = Watched
    w = Watcher()
    with open_log(path) as f:
        w.feed_lines(f)
    w.close()
    out = []
    for seen, read in w.games:
        left = {}
        for (kind, tag), by_card in seen.items():
            told = {c: sorted(v)[:VALUES] for c, v in by_card.items()
                    if len(v) > 1 and (kind, "*" if kind in LISTS else c, tag) not in read}
            if told:
                left[kind, tag] = told
        out.append(left)
    return out


def unnamed() -> list[tuple[str, str, str]]:
    """The player enchantments of the cards in play that no code of ours names: (id, name, text)."""
    rows = {c["id"]: c for c in json.loads(kept.TABLE.read_text(encoding="utf-8"))["cards"]}
    code = "".join((ROOT / f).read_text(encoding="utf-8") for f in ("taverncompass/game.py", "sim/src/side.rs", "sim/src/recruit.rs"))
    out = []
    for i, c in patch.client(int(kept.current()))[0].items():
        of = rows.get(re.sub(r"(_G)?_?p?e\d*$", "", i))
        if c.get("type") == "ENCHANTMENT" and "Player Ench" in c.get("name", "") and f'"{i}"' not in code and of and of["reachable"]:
            out.append((i, c["name"], " ".join(c.get("text", "").split())[:100]))
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("logs", nargs="*", type=Path)
    ap.add_argument("--all", action="store_true", help="those in KNOWN too")
    a = ap.parse_args()
    logs = a.logs or kept.logs()
    games = Counter()
    cards_of = defaultdict(Counter)
    values: dict = {}
    n = 0
    with ProcessPoolExecutor(8) as pool:
        for found in pool.map(look, logs):
            for left in found:
                n += 1
                for key, told in left.items():
                    games[key] += 1
                    for c, v in told.items():
                        cards_of[key][c] += 1
                        values.setdefault((key, c), v)
    print(f"{n} games")
    hidden = 0
    for key, k in sorted(games.items(), key=lambda x: (x[0][0], -x[1])):
        kind, tag = key
        if tag in KNOWN and not a.all:
            hidden += 1
            continue
        top = "  ".join(f"{cards.name_of(c) or c or '-'} {c} {'/'.join(values[key, c])}" for c, _ in cards_of[key].most_common(3))
        print(f"{kind:<10} {tag:<44} {k:>3} games {len(cards_of[key]):>4} cards  {top[:200]}")
    print(f"{hidden} known to say nothing")
    print("on the player by the client's card list, named nowhere here:")
    for i, name, text in unnamed():
        print(f"  {i:<24} {name:<44} {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
