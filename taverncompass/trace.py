"""One game as training data: the player's recruit decisions, the combats, the result.

`from_log(path_or_lines)` reads the GameState lines of a Power.log (as gamelog keeps them: names
replaced, nothing else needed) through the tracker and gives (lobby, trace) for each complete
game in it. A trace is plain JSON that names no engine or network: ai/tcai/human.py turns traces
into training samples with the engine of its day, so a trace recorded now still trains a later
network. It holds no names, account or entity ids, seeds or times. VERSION goes up whenever the
output changes (a snapshot field included): the overlay then makes its kept logs' traces again. The
version of the rules is not in it: the prints in the Tavern tell it (ai/tcai/games.py), the build does not.

  {"v": VERSION, "build": the client's, "hero": card, "tribes": [5 types], "anomaly": card|null, "place": 1-8,
   "conceded": bool,
   "turns": [[turn, "W"|"L"|"T"|"", damage taken], ...],
   "decisions": [{"s": STATE DELTA, "a": ACTION}, ...],
   "combats": [{"t": turn, "seat", "ghost", "result", "taken", "first", "place": the opponent's
                final place (null: not known), "sides": [ours, theirs] (sim.side_input)}, ...]}

STATE: Tracker.recruit_snapshot (sim/src/recruit.rs Snapshot) just before the decision, without
"tribes" (the trace's own, as the game ended, stand for every state) and without the opponents'
boards: an opponent's board is the "theirs" side of the combat at its "board_turn". Each
decision stores only what changed since the previous one (`delta`; `patch` undoes it), so the
first holds the whole state.

ACTION, indices into the state's lists (board, hand, shop, choice options):
  {"k": "buy", "i"}  {"k": "sell", "i"}  {"k": "refresh"}  {"k": "freeze"}  {"k": "upgrade"}
  {"k": "play", "i", "pos"?, "target"?, "sub"?}  pos: where a minion goes, 0..len(board)
  {"k": "power", "card", "target"?, "sub"?}  {"k": "activate", "i", "target"?}
  {"k": "move", "i", "to"}  {"k": "choose", "i", "auto"?}  {"k": "end"} (the turn ran out)
  auto: the time was up and the game chose
  TARGET: {"z": "board"|"shop"|"hand", "i"}, or {"card"} for anything else.
An action the trace cannot place has "card" instead of "i" (or "k": "other").
"""
from __future__ import annotations

import re
from pathlib import Path

from . import cards
from .events import base_hero_id
from .gamelog import lobby_id, open_log
from .game import DRAG_SELL, FREEZE, REROLL, TECH_UP, Tracker
from .logparse import REF_RE
from .sim import side_input

VERSION = 18
WHOLE = 9  # the first format whose states hold all that bears on a decision (before: no bonus of the Tavern's minions)
OPTION_RE = re.compile(r"^option (\d+) type=\w+ mainEntity=(.*?) error=")
SENT_RE = re.compile(r"^selectedOption=(\d+) selectedSubOption=(-?\d+) selectedTarget=(\d+) selectedPosition=(\d+)")
CHOICE_SENT_RE = re.compile(r"^id=(\d+) ChoiceType=(\w+)")
CHOSEN_SENT_RE = re.compile(r"^m_chosenEntities\[\d+\]=(.+)$")
BUY = ("TB_BaconShop_DragBuy", "TB_BaconShop_DragBuy_Spell")
SELL = DRAG_SELL
GONE = "-"  # the key of a delta that lists the keys dropped
LIST = "~"  # the key of a delta that rebuilds a list of dicts
ELEMENT = "^"  # in such a list, the old element a new one is a delta of
MISSING = object()
DEFAULTS = {"golden": (False,), "kw": ({},), "frozen": (False,), "data": (0, []), "ench_data": ([],), "ench_data2": ([],)}


def _element(old: list, x: dict):
    """An element of a new list: its index in the old one, or what changed in the old element of
    the same card ({"^": index, ...}), or itself."""
    if x in old:
        return old.index(x)
    j = next((j for j, y in enumerate(old) if isinstance(y, dict) and y.get("card") == x.get("card")), None)
    return x if j is None else {ELEMENT: j, **delta(old[j], x)}


def delta(old: dict, new: dict) -> dict:
    """What `patch` needs to make `new` of `old`: the keys that changed, dicts recursively; a
    list of dicts as {"~": [...]} (`_element`)."""
    d = {}
    for k, v in new.items():
        o = old.get(k, MISSING)
        if o == v:
            continue
        if isinstance(v, dict) and isinstance(o, dict):
            d[k] = delta(o, v)
        elif isinstance(v, list) and isinstance(o, list) and v and all(isinstance(x, dict) for x in v):
            d[k] = {LIST: [_element(o, x) for x in v]}
        else:
            d[k] = v
    gone = [k for k in old if k not in new]
    if gone:
        d[GONE] = gone
    return d


def patch(old: dict, d: dict) -> dict:
    new = {k: v for k, v in old.items() if k not in d.get(GONE, ())}
    for k, v in d.items():
        if k in (GONE, ELEMENT):
            continue
        o = old.get(k)
        if isinstance(v, dict) and isinstance(o, list) and LIST in v:
            new[k] = [o[x] if isinstance(x, int) else patch(o[x[ELEMENT]], x) if ELEMENT in x else x for x in v[LIST]]
        else:
            new[k] = patch(o, v) if isinstance(v, dict) and isinstance(o, dict) else v
    return new


def slim(x):
    """A state or combat side without the values the snapshot format assumes when missing
    (recruit.rs, side.rs: not golden, no keywords, at full health, not frozen, no number)."""
    if isinstance(x, list):
        return [slim(v) for v in x]
    if not isinstance(x, dict):
        return x
    if "card" in x:
        return {k: slim(v) for k, v in x.items() if not (k in DEFAULTS and v in DEFAULTS[k] or k == "max_hp" and v == x.get("hp"))}
    return {k: slim(v) for k, v in x.items()}


def states(trace: dict) -> list[dict]:
    """The full state before each decision (recruit.rs Snapshot): the deltas applied, the
    trace's tribes and the opponents' boards put back."""
    boards = {(c["t"], c["seat"]): c["sides"][1]["minions"] for c in trace["combats"]}
    out, s = [], {}
    for d in trace["decisions"]:
        s = patch(s, d["s"])
        full = dict(s, tribes=trace["tribes"])
        full["opponents"] = [dict(o, board=boards.get((o["board_turn"], o["seat"]), [])) for o in s.get("opponents", [])]
        out.append(full)
    return out


def void(trace: dict) -> set[int]:
    """The decisions the game did not carry out (a card dragged and let go, a target it refused): the state after
    them is the one before, to the last card."""
    ds = trace["decisions"]
    return {k for k in range(len(ds) - 1) if not ds[k + 1]["s"] and ds[k]["a"]["k"] not in ("move", "end")}


class Recorder(Tracker):
    """The tracker, also noting the player's decisions; `traces` gets (lobby, trace) as each
    game ends."""

    def __init__(self):
        super().__init__()
        self.traces: list = []
        self._options: dict = {}  # option index -> main entity id, of the latest listing
        self._decisions: list = []  # (snapshot, action)
        self._choice = None  # (snapshot, ids) when the client sent a choice, until its pick
        self._sent = None  # the id of the last choice the client sent

    def _ref(self, ref: str) -> int | None:
        m = REF_RE.search(ref)
        return int(m.group("id")) if m else None

    def _now(self) -> tuple:
        """The state now and the entity ids behind its lists. A block of tags still open is
        complete: the player answers only once the game has said everything."""
        self.parser._end_block()
        ids: dict = {}
        return self.recruit_snapshot(ids), ids

    def on_option_line(self, game, method, body):
        if method == "DebugPrintOptions":
            if body.startswith("id="):
                self._options = {}
            elif m := OPTION_RE.match(body):
                self._options[int(m.group(1))] = self._ref(m.group(2))
        elif method == "SendOption":
            m = SENT_RE.match(body)
            if m is None:
                return
            snap, ids = self._now()
            if snap is not None:
                opt, sub, target, pos = map(int, m.groups())
                a = self._action(game, self._options.get(opt), sub, target, pos, ids)
                if a is not None:
                    self._decisions.append((snap, a))
        elif m := CHOICE_SENT_RE.match(body):
            self._sent = int(m.group(1))
            snap, ids = self._now()
            self._choice = (snap, ids) if snap is not None and m.group(2) != "MULLIGAN" else None
        elif (m := CHOSEN_SENT_RE.match(body)) and self._choice is not None:
            (snap, ids), self._choice = self._choice, None
            eid = self._ref(m.group(1))
            if eid in ids["choice"]:
                a = {"k": "choose", "i": ids["choice"].index(eid)}
            else:  # an offer the state does not show
                a = {"k": "choose", "card": game.entity(eid).card_id if eid else ""}
            self._decisions.append((snap, a))

    def on_chosen(self, game, c):
        ids: dict = {}
        if c.id != self._sent and self.game is not None and any(o.choice_id == c.id for o in self.game.offers):
            snap = self.recruit_snapshot(ids)
            if snap is not None and c.chosen_ids and c.chosen_ids[0] in ids["choice"]:
                self._decisions.append((snap, {"k": "choose", "i": ids["choice"].index(c.chosen_ids[0]), "auto": True}))
        super().on_chosen(game, c)

    @staticmethod
    def _target(game, eid: int, ids: dict) -> dict:
        for z in ("board", "shop", "hand"):
            if eid in ids[z]:
                return {"z": z, "i": ids[z].index(eid)}
        return {"card": game.entity(eid).card_id}

    def _action(self, game, main, sub: int, target: int, pos: int, ids: dict) -> dict | None:
        e = game.entities.get(main) if main else None
        if e is None:
            return None
        card = e.card_id
        t = self._target(game, target, ids) if target else None
        if card.startswith(REROLL):
            return {"k": "refresh"}
        if card.startswith(FREEZE):
            return {"k": "freeze"}
        if card.startswith(TECH_UP):
            return {"k": "upgrade"}
        if card in BUY or card == SELL:
            k, z = ("buy", "shop") if card in BUY else ("sell", "board")
            return {"k": k, "i": t["i"]} if t and t.get("z") == z else {"k": k, "card": t.get("card", "") if t else ""}
        if e.tag("CARDTYPE") == "HERO_POWER":
            a = {"k": "power", "card": card}
        elif main in ids["hand"]:
            a = {"k": "play", "i": ids["hand"].index(main)}
            if e.tag("CARDTYPE") == "MINION":
                a["pos"] = min(max(pos - 1, 0), len(ids["board"]))
        elif main in ids["board"]:
            if pos and not target:
                return {"k": "move", "i": ids["board"].index(main), "to": pos - 1}
            a = {"k": "activate", "i": ids["board"].index(main)}
        elif main in ids["shop"]:
            return None  # a Tavern card dragged and let go: nothing happens
        else:
            return {"k": "other", "card": card}
        if t is not None:
            a["target"] = t
        if sub >= 0:
            a["sub"] = sub
        return a

    def on_tag(self, game, e, tag, old, new):
        # The shop phase ends (STEP=MAIN_END, before end-of-turn effects): what was left is the
        # player's choice to stop there.
        if tag == "STEP" and new == "MAIN_END" and e.id == game.game_entity_id:
            snap = self._now()[0]
            if snap is not None:
                self._decisions.append((snap, {"k": "end"}))
        super().on_tag(game, e, tag, old, new)

    def on_game_info(self, game, key, value):
        before = self.game
        super().on_game_info(game, key, value)
        if self.game is not before:
            self._decisions, self._choice = [], None

    def _finish(self, game_over: bool):
        bg = self.game
        live = bg is not None and not bg.finished
        super()._finish(game_over)
        if live and bg.finished:
            t = self._trace(bg)
            if t is not None:
                self.traces.append((lobby_id(bg.game_seed), t))
        self._decisions, self._choice = [], None

    def _trace(self, bg) -> dict | None:
        if not (bg.completed and bg.placement and self._decisions) or bg.interrupted or bg.spectated \
                or "DUO" in bg.game_type:
            return None
        decisions, prev = [], {}
        for snap, a in self._decisions:
            s = slim({k: v for k, v in snap.items() if k != "tribes"})
            s["opponents"] = [{k: v for k, v in o.items() if k != "board"} for o in s["opponents"]]
            decisions.append({"s": delta(prev, s), "a": a})
            prev = s

        def place(seat):
            o = bg.opponents.get(seat)
            return o.place if o is not None and o.place and (o.dead_turn is not None or bg.placement == 1) else None

        anomaly = cards._table()[1].get(bg.anomaly_dbf) if bg.anomaly_dbf else None
        return {"v": VERSION, "build": bg.build, "hero": base_hero_id(bg.hero_card), "tribes": bg.lobby_races,
                "anomaly": anomaly[0] if anomaly else None, "place": bg.placement, "conceded": bg.conceded,
                "turns": [[t, r.result, r.taken] for t, r in sorted(bg.turns.items())],
                "decisions": decisions,
                "combats": [{"t": t, "seat": c["seat"], "ghost": c["ghost"], "result": c["result"], "taken": c["taken"],
                             "first": c["first"], "place": place(c["seat"]), "sides": slim([side_input(x) for x in c["sides"]])}
                            for t, c in sorted(bg.combats.items())]}


def from_log(source) -> list[tuple[str, dict]]:
    """(lobby, trace) for each complete game in a log: a path (gamelog.open_log) or its lines."""
    if isinstance(source, (str, Path)):
        with open_log(source) as f:
            source = f.readlines()
    r = Recorder()
    r.feed_lines(source)
    r.close()
    return r.traces
