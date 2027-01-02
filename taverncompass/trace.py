"""One game as training data: the player's recruit decisions, the combats, the result.

`from_log(path_or_lines)` reads the GameState lines of a Power.log (as gamelog keeps them: names
replaced, nothing else needed) through the tracker and gives (lobby, trace) for each complete
game in it. A trace is plain JSON that names no engine or network: ai/tcai/human.py turns traces
into training samples with the engine of its day, so a trace recorded now still trains a later
network. It holds no names, account or entity ids, seeds or times. The version of the rules is not in
it: the prints in the Tavern tell it (ai/tcai/games.py), the build does not.

What a trace is good for it says itself ("lacks"): nothing learns from one that is not whole; the engine is
checked against all. A game followed from its middle on gives none: all that had been counted is unknown.

VERSION goes up whenever the output changes (a snapshot field included). The nodes keep traces as they were
sent, so whoever trains reads older ones too: ai/tcai/oldtraces.py then gets a step that makes them alike. Only
when that step cannot restore all does REREAD go up as well: the overlays then read their kept logs, and send the
traces, again.

  {"v": VERSION, "build": the client's, "hero": card, "tribes": [5 types], "anomaly": card|null, "place": 1-8,
   "conceded": bool, "lacks": [what is missing in it: "turns", "fights", "tribes", "plays" (the log does not tell
   all the player did), and what ai/tcai/oldtraces.py could not make up for in an older one],
   "turns": [[turn, "W"|"L"|"T"|"" (not known), damage taken], ...],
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
from .cards import base_hero_id
from .gamelog import lobby_id, open_log
from .game import DRAG_SELL, ECHO, FREEZE, REROLL, TECH_UP, Tracker
from .logparse import REF_RE
from .sim import side_input

VERSION = 24
REREAD = 22  # a log read with an older format than this is read again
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
PLAYED = ("NUM_MINIONS_PLAYED_THIS_TURN", "430")  # minions and spells, by the game's count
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


def packed(steps) -> list[dict]:
    """(state, action) after (state, action) as a trace keeps them: of each state what changed since the one before."""
    out, prev = [], {}
    for s, a in steps:
        out.append({"s": delta(prev, s), "a": a})
        prev = s
    return out


def kept(trace: dict):
    """The states as the trace keeps them, one after another."""
    s = {}
    for d in trace["decisions"]:
        s = patch(s, d["s"])
        yield s


def states(trace: dict) -> list[dict]:
    """The full state before each decision (recruit.rs Snapshot): the deltas applied, the
    trace's tribes and the opponents' boards put back."""
    boards = {(c["t"], c["seat"]): c["sides"][1]["minions"] for c in trace["combats"]}
    out = []
    for s in kept(trace):
        full = dict(s, tribes=trace["tribes"])
        full["opponents"] = [dict(o, board=boards.get((o["board_turn"], o["seat"]), [])) for o in s["opponents"]]
        out.append(full)
    return out


def void(trace: dict) -> set[int]:
    """The decisions the game did not carry out (a card dragged and let go, a target it refused): the player's
    state after them is the one before, to the last card."""
    ds = trace["decisions"]
    maybe = [k for k in range(len(ds) - 1) if ds[k]["a"]["k"] not in ("move", "end") and _idle(ds[k + 1]["s"])]
    st = states(trace) if any(ds[k + 1]["s"] for k in maybe) else None  # as many minions as before?
    return {k for k in maybe if not ds[k + 1]["s"] or len(st[k]["me"]["minions"]) == len(st[k + 1]["me"]["minions"])}


def _idle(s: dict) -> bool:
    """A state's delta with nothing new of the player's own but how the game counts enchantments."""
    own = {k: v for k, v in s.items() if k != "opponents"}
    if not own:
        return True
    board = own["me"].get("minions") if set(own) == {"me"} and set(own["me"]) == {"minions"} else None
    return isinstance(board, dict) and all(
        x == i or isinstance(x, dict) and x.get(ELEMENT) == i and set(x) <= {ELEMENT, GONE, "ench_n"}
        and set(x.get(GONE, ())) <= {"ench_n"} for i, x in enumerate(board[LIST]))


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
                self._decisions.append((snap, a))
            # Else a click on what is not offered (a card at the Timewarp that is too dear): nothing happens.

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
        def state(snap):
            s = slim({k: v for k, v in snap.items() if k != "tribes"})
            return {**s, "opponents": [{k: v for k, v in o.items() if k != "board"} for o in s["opponents"]]}

        def place(seat):
            o = bg.opponents.get(seat)
            return o.place if o is not None and o.place and (o.dead_turn is not None or bg.placement == 1) else None

        anomaly = cards._table()[1].get(bg.anomaly_dbf) if bg.anomaly_dbf else None
        return marked(late(magnets({
            "v": VERSION, "build": bg.build, "hero": base_hero_id(bg.hero_card), "tribes": bg.lobby_races,
            "anomaly": anomaly[0] if anomaly else None, "place": bg.placement, "conceded": bg.conceded,
            "turns": [[t, r.result, r.taken] for t, r in sorted(bg.turns.items())],
            "decisions": packed((state(snap), a) for snap, a in self._decisions),
            "combats": [{"t": t, "seat": c["seat"], "ghost": c["ghost"], "result": c["result"], "taken": c["taken"],
                         "first": c["first"], "place": place(c["seat"]), "sides": slim([side_input(x) for x in c["sides"]])}
                        for t, c in sorted(bg.combats.items())]})))


def marked(t: dict) -> dict | None:
    """A trace with what it lacks; None when it does not begin with the game."""
    turns = [x[0] for x in t["turns"]]
    if turns[:1] != [1]:
        return None
    fought = {c["t"] for c in t["combats"]} | ({turns[-1]} if t["conceded"] else set())
    told = all(result for _, result, _ in t["turns"][:-1])
    gaps = {"fights": not told or not fought.issuperset(turns), "turns": turns != list(range(1, len(turns) + 1)), "tribes": len(t["tribes"]) != 5,
            "plays": _unseen(t)}
    return {**t, "lacks": sorted({*t.get("lacks", ()), *(k for k, v in gaps.items() if v)})}


MOST_REFRESH = 2  # Millhouse's


def _unseen(t: dict) -> bool:
    """At the end of some turn the game had counted more minions or spells played than the trace has; or a Refresh took
    more Gold than any costs (something was bought after it)."""
    refused, turn, seen, left = void(t), 0, [0, 0], 0
    for k, (s, d) in enumerate(zip(states(t), t["decisions"])):
        if s["turn"] != turn:
            turn, seen, left = s["turn"], [0, 0], 0
        if s["gold"] < left and not s.get("choice"):
            return True
        a = d["a"]
        left = s["gold"] - MOST_REFRESH if a["k"] == "refresh" else 0
        if a["k"] == "play" and k not in refused:
            seen[bool(s["hand"][a["i"]].get("spell"))] += 1
        elif a["k"] == "end" and any(s["me"]["player"].get(tag, 0) > n for tag, n in zip(PLAYED, seen)):
            return True
    return False


def magnets(t: dict) -> dict:
    """How many Magnetic minions each enchantment stands for, where the count was lost (a game joined
    again), and which ones a Polarizing Beatboxer took over, where the log was not read for it."""
    def normal(card):
        return card.removesuffix("_G")

    def follow(minions, had, magnet, same_turn):
        """These minions with the counts, and their Magnetic enchantments: (id, numbers, count in the log, count, which
        ones, minion). `had`: those before; `magnet`: what was played in between."""
        now, out = [], []
        for m in minions:
            ench = m.get("ench", ())
            zeros = [0] * len(ench)
            counts, echo = list(m.get("ench_n", zeros)), []
            for i, (e, raw, *nums) in enumerate(zip(ench, list(counts), m.get("ench_data") or zeros, m.get("ench_data2") or zeros)):
                base = e.rstrip("0123456789")[:-1]
                if not base.startswith(ECHO) and not cards.is_magnetic(base):
                    continue
                before = [x for x in had if x[0] == e]
                was = max((x for x in before if x[1] == nums and (raw in (0, x[2]) or not same_turn)),
                          key=lambda x: (x[2] == raw, x[5] == m["card"]), default=None)
                if was:
                    n, took = was[3:5]
                else:  # one more (a golden Beatboxer takes two) on the one that had the most of those with fewer
                    was = max((x for x in before if x[1][0] < nums[0] and (not raw or raw - x[2] in (1, 2))),
                              key=lambda x: x[1], default=(e, [0, 0], 0, 0, [], ""))
                    fits = magnet and (base.startswith(ECHO) or normal(magnet) == normal(base))
                    # Not counted in the log: one where it was played now, or none is known (the simulator guesses)
                    more = raw - was[2] if raw else int(bool(fits and (was[3] or not was[5])))
                    n, took = was[3] + more if more else 0, was[4] + [magnet] * (more if fits else 0)
                took = m.get("echo", took) if base.startswith(ECHO) else []
                counts[i] = n
                now.append((e, nums, raw, n, took, m["card"]))
                echo += took
            out.append({**m, **({"ench_n": counts} if any(counts) else {}), **({"echo": echo} if echo else {})})
        # A minion made Golden is in hand for a while
        return out, now + [x for x in had if not any(x[0] == y[0] and x[1][0] <= y[1][0] for y in now)]

    steps, had, turn, magnet = [], [], None, ""
    combats = {c["t"]: c for c in t["combats"]}
    for s, d in zip(kept(t), t["decisions"]):
        minions, had = follow(s["me"]["minions"], had, magnet, s["turn"] == turn)
        s, a, turn = {**s, "me": {**s["me"], "minions": minions}}, d["a"], s["turn"]
        steps.append((s, a))
        where = s["hand"] if a["k"] == "play" else s.get("choice", {}).get("options", []) if a["k"] == "choose" else []
        magnet = where[a["i"]]["card"] if a.get("i") is not None and a["i"] < len(where) else ""
        magnet = magnet if cards.is_magnetic(magnet) else ""
        if a["k"] == "end" and (c := combats.get(turn)):
            ours, theirs = c["sides"]
            combats[turn] = {**c, "sides": [{**ours, "minions": follow(ours["minions"], had, "", True)[0]}, theirs]}
    return {**t, "decisions": packed(steps), "combats": list(combats.values())}


def results(t: dict, tags: bool = False) -> dict:
    """A fight told as a tie for want of the tags (a reconnect) was won when the opponent's life fell, lost when ours
    did. Nobody knows it against a ghost, nor when the opponent lost little: that may be what it paid as the next turn
    began, before our first decision. `tags`: they were there, and only what we lost speaks against them."""
    ss, turns, fights, known = list(kept(t)), {x[0]: x for x in t["turns"]}, {}, {}
    for s in ss:
        known.setdefault(s["turn"], s)
    life = lambda x: (x["health"] or 0) + (x.get("armor") or 0)  # noqa: E731
    for c in t["combats"]:
        after = known.get(c["t"] + 1)
        if c["result"] == "T" and after:
            ours, theirs = c["sides"]
            left = next((life(o) for o in after["opponents"] if o["seat"] == c["seat"]), None)
            dealt = 0 if left is None or c["ghost"] else life(theirs) - left
            taken = life(ours) - life(after["me"])
            result = "L" if taken > 0 and (tags or dealt <= 4) else "T" if tags else \
                "W" if dealt > 4 else "" if c["ghost"] or dealt > 0 else "T"
            fights[c["t"]] = result, taken if result == "L" else 0, dealt if result == "W" else 0
    steps = []
    for s, d in zip(ss, t["decisions"]):
        if s["turn"] - 1 in fights:
            result, taken, dealt = fights[s["turn"] - 1]
            s = {**s, "result": result, "damage": dealt - taken}
        steps.append((s, d["a"]))
    return {**t, "decisions": packed(steps),
            "turns": [[x, *fights[x][:2]] if x in fights else row for x, row in turns.items()],
            "combats": [{**c, **dict(zip(("result", "taken"), fights[c["t"]]))} if c["t"] in fights else c for c in t["combats"]]}


def late(t: dict) -> dict:
    """A tie that cost us life was a loss, whose tags came too late to be read (3 of 9000 fights): then no other tie of
    that game is certain either. What the opponent lost says nothing while the tags are there: it may have paid it."""
    return results(t) if results(t, True)["turns"] != t["turns"] else t


def from_log(source) -> list[tuple[str, dict]]:
    """(lobby, trace) for each complete game in a log: a path (gamelog.open_log) or its lines."""
    if isinstance(source, (str, Path)):
        with open_log(source) as f:
            source = f.readlines()
    r = Recorder()
    r.feed_lines(source)
    r.close()
    return r.traces
