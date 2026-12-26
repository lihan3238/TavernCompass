"""Guide ratings and statuses learned from games (docs/comp-rating.md).

Every guide (one comp text) is rated on its own. A player follows a guide from the first landmark
turn whose board holds MIN_SHARE of its core (MIN_CORE cards at least) and holds as many of its
core cards as of any guide's; guides a board fits equally well all get that player, so a copy
takes no games from the original. The player's final place is compared with the players who
follow a guide at that same turn (corrected for the hero), so a comp is not rated by the
survivors who completed it. The mean of those residuals, weighted by age and build and shrunk
towards 0 by PRIOR pseudo-games, is the guide's rating, with a standard deviation that says how
sure it is.

Then each guide gets a status: active, or retired for a reason (`statuses`): a core card left the
shop pool, the games say it is clearly weak, nobody has played it while the data was ample, its
core cards come together no more than chance would put them, or another version of the same comp
takes its place (a revision, an older copy, or a surely better one). Retiring hides nothing from
the commons: the same data later can bring a guide back. tools/guidesim.py measured every rule
and constant here against a simulated community whose truth is known.

Input: game records as taverncompass.share.game_record writes them (uploaded ones from the
commons, the overlay's own games), and comps (taverncompass.guides.Comp or anything with id,
parent and core; optional: tribes, day, likes, lost, extra). Pure functions with every tie broken
by the smaller id and ages counted from the newest day in the data: the overlay and the nodes
compute the same ratings from the same data.
"""
from __future__ import annotations

import gc
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from itertools import combinations
from datetime import date

from . import cards
from .events import base_hero_id

LANDMARKS = (6, 8, 10, 12)  # turns a player is classified at
TURNS = frozenset(t for turn in LANDMARKS for t in (turn - 1, turn))  # board turns that are read
MIN_CORE = 2  # core cards on the board to follow a comp
MIN_SHARE = 0.6  # and this share of its core
PRIOR = 40  # pseudo-games of an average result each guide starts with
HERO_PRIOR = 20
HALF_LIFE = 14  # days
MAX_BEHIND = 2  # builds behind the newest that still count
UNSETTLED = 0.5  # weight of a place read off the leaderboard while that player was still alive
MIN_PRELIM, MIN_FIRM = 15, 50  # effective games for a tentative ("T1?") and a firm tier
FINAL_SHARE = 0.6  # a final board that holds this share of the core "completed" the comp
SUGGEST_SHARE, SUGGEST_LIFT, SUGGEST_GAMES = 0.5, 2.0, 10
# Statuses (docs/comp-rating.md, tools/guidesim.py measured them)
SURE = 2.0  # standard deviations a retirement on the data needs
WEAK = 0.1  # places worse than the players following a guide alongside: clearly weak
COVER = 0.75  # a guide holding this share of another's core is a version of it
IDLE_DAYS = 14  # days a guide is out before nobody playing it retires it
IDLE_DATA = 20000  # players classified at landmarks the data must hold for that
IDLE_SHARE = 0.0005  # fewer of them than this share followed it: nobody plays it
MARGIN = 0.1  # places a version must be better by to take another's place
LIFT = 1.5  # its core held together surely fewer times than this times chance: not a comp (0: off)
LIFT_CHANCE = 5.0  # boards chance alone would give, for that to be judged

REASONS = {"gone": "卡牌已退环境", "weak": "数据显示偏弱", "idle": "最近没人走", "loose": "核心卡很少一起出现",
           "better": "同类有更好的版本"}
SHORT = {"gone": "退环境", "weak": "偏弱", "idle": "没人走", "loose": "不成套", "better": "有更好版本"}


def tier(delta: float) -> str:
    """Tier from the shrunk residual (places; negative is better than the players following a guide
    alongside)."""
    if delta <= -0.5:
        return "T0"
    if delta <= -0.2:
        return "T1"
    if delta < 0.2:
        return "T2"
    if delta < 0.5:
        return "T3"
    return "T4"


@dataclass
class Seat:
    """One player of one lobby."""
    lobby: str
    hero: str  # base hero card id
    place: int
    dead: int | None  # turn eliminated; None: alive at the end (or when the uploader left)
    settled: bool = True  # False: the place is the leaderboard's when the uploader left, not final
    build: str = ""
    day: str = ""
    boards: dict = field(default_factory=dict)  # turn -> frozenset of card names at that combat
    final: frozenset | None = None  # the final board, for the uploader's own seat

    def alive_at(self, turn: int) -> bool:
        return self.dead is None or self.dead >= turn


@dataclass
class Rating:
    line: str  # comp id of the root of its "基于" chain (the versions a page lists together)
    games: int = 0  # players who followed it at a landmark
    n_eff: float = 0.0  # effective games after the age and build weights
    delta: float = 0.0  # shrunk mean residual in places
    sd: float = 0.0  # how sure: the standard deviation of delta
    full: int = 0  # followers whose board held FINAL_SHARE of its core at a landmark
    final_games: int = 0  # final boards that completed the comp
    final_avg: float | None = None
    final_top4: float | None = None
    suggest: list = field(default_factory=list)  # cards its top-4 completed boards favour, not in the guide
    status: str = "active"  # or "retired"
    reason: str = ""  # why retired: a key of REASONS
    by: str = ""  # reason "better": the guide that takes its place
    gone: list = field(default_factory=list)  # core cards no longer in the shop pool
    turns: dict = field(default_factory=dict)  # landmark -> [games, Σw, Σw², Σw·residual]
    places: list = field(default_factory=lambda: [0] * 8)  # its followers by final place
    holders: int = 0  # landmark boards holding MIN_SHARE of its core
    chance: float = 0.0  # ... expected if the cards on boards fell independently
    final_places: list = field(default_factory=lambda: [0] * 8)  # its completed final boards by place

    @property
    def tier(self) -> str | None:
        return tier(self.delta) if self.n_eff >= MIN_PRELIM else None

    @property
    def firm(self) -> bool:
        return self.n_eff >= MIN_FIRM

    def as_dict(self) -> dict:
        return {"line": self.line, "games": self.games, "n_eff": round(self.n_eff, 1), "delta": round(self.delta, 3),
                "sd": round(self.sd, 3), "tier": self.tier, "firm": self.firm, "full": self.full,
                "final_games": self.final_games,
                "final_avg": None if self.final_avg is None else round(self.final_avg, 2),
                "final_top4": None if self.final_top4 is None else round(self.final_top4, 2), "suggest": self.suggest,
                "status": self.status, "reason": self.reason, "by": self.by, "gone": self.gone}


def text(rating: dict | None, author: str = "") -> str:
    """What a panel shows: why a guide was retired ("偏弱"), else the learned tier once it is firm,
    else the author's own when it is a tier too ("待验证" and the like say nothing to a player).
    The games behind a tier are in --stats."""
    if rating and rating.get("status") == "retired":
        return SHORT.get(rating.get("reason"), "淘汰")
    if rating and rating.get("tier") and rating.get("firm"):
        return rating["tier"]
    return author if re.fullmatch(r"[Tt]\d", author or "") else ""


# --- seats -----------------------------------------------------------------------------------------
_NAMES: dict = {}  # card id -> name, filled as boards are read


def _names(ids) -> frozenset:
    out = []
    for c in ids:
        n = _NAMES.get(c)
        if n is None:
            n = _NAMES[c] = cards.name_of(c) if isinstance(c, str) else ""
        if n:
            out.append(n)
    return frozenset(out)


def _boards(raw) -> dict:
    """{"8": [card ids]} -> {8: names}, the turns the ratings read; malformed parts are skipped
    (they are not checked on upload)."""
    out = {}
    if isinstance(raw, dict):
        for t, ids in raw.items():
            if str(t).isdigit() and int(t) in TURNS and isinstance(ids, list) and 0 < len(ids) <= 7:
                out[int(t)] = _names(ids)
    return out


def _turns(raw):
    """The turns of a boards dict the ratings read, each card id kept once in memory."""
    if not isinstance(raw, dict):
        return raw
    return {t: [sys.intern(c) if type(c) is str else c for c in ids] if isinstance(ids, list) else ids
            for t, ids in raw.items() if str(t).isdigit() and int(t) in TURNS}


def rated_part(record: dict) -> dict:
    """The fields of a game record that the ratings and statistics read: what a store keeps in memory
    (a record's turn log, picks and the boards of other turns are most of it)."""
    if not isinstance(record, dict):
        return record
    out = {k: record[k] for k in ("mode", "lobby", "place", "hero", "final_board", "build", "day", "turns",
                                  "hero_options", "hero_locked") if k in record}
    if "my_boards" in record:
        out["my_boards"] = _turns(record["my_boards"])
    lobby = record.get("lobby_heroes")
    out["lobby_heroes"] = [{k: _turns(o.get(k)) if k == "boards" else o.get(k) for k in ("place", "hero", "dead_turn",
                                                                                        "boards")}
                           if isinstance(o, dict) else o for o in lobby] if isinstance(lobby, list) else lobby
    return out


def seats_of(record: dict, boards: bool = True) -> list[Seat]:
    """The players of one solo game record: the uploader and the lobby around them. Empty when the
    record is not plausible (two players on one settled place, more than 7 minions on a board).
    `boards` False: without what stood on their boards."""
    if not isinstance(record, dict) or record.get("mode") != "solo":
        return []
    lobby, place, hero = record.get("lobby"), record.get("place"), record.get("hero")
    if not isinstance(lobby, str) or not isinstance(hero, str) or not isinstance(place, int) or not 1 <= place <= 8:
        return []
    final = [m[0] for m in record.get("final_board") or [] if isinstance(m, list) and m and isinstance(m[0], str)]
    if len(final) > 7:
        return []
    build, day = str(record.get("build", "")), str(record.get("day", ""))
    turns = record.get("turns") if isinstance(record.get("turns"), int) else None
    seats = [Seat(lobby, base_hero_id(hero), place, None if place == 1 else turns, True, build, day,
                  _boards(record.get("my_boards")) if boards else {}, _names(final) if boards else None)]
    for o in record.get("lobby_heroes") or []:
        if not isinstance(o, dict):
            return []
        p, h, d = o.get("place"), o.get("hero"), o.get("dead_turn")
        if not isinstance(p, int) or not 1 <= p <= 8 or not isinstance(h, str) or not h:
            continue  # not known: this seat says nothing
        dead = d if isinstance(d, int) else None
        seats.append(Seat(lobby, base_hero_id(h), p, dead, place == 1 or dead is not None, build, day,
                          _boards(o.get("boards")) if boards else {}))
    settled = [s.place for s in seats if s.settled]  # a living player's place is the leaderboard's, maybe stale
    if len(set(settled)) != len(settled) or len({s.hero for s in seats}) != len(seats):
        return []
    return seats


def merge(records, boards: bool = True) -> list[Seat]:
    """Every player of every lobby once. Records of one lobby (several uploaders, the overlay's own
    copy) are merged; when two settled places disagree the whole lobby is left out."""
    by_lobby: dict[str, list] = defaultdict(list)
    for r in records:
        seats = seats_of(r, boards)
        if seats:
            by_lobby[seats[0].lobby].append(seats)
    out = []
    for groups in by_lobby.values():
        if len(groups) == 1:
            out += groups[0]
            continue
        seen: dict[str, Seat] = {}
        ok = True
        for group in groups:
            for s in group:
                old = seen.get(s.hero)
                if old is None:
                    seen[s.hero] = s
                    continue
                if old.settled and s.settled and old.place != s.place:
                    ok = False
                if s.settled and not old.settled:
                    old.place, old.settled, old.dead = s.place, True, s.dead
                old.boards = {**s.boards, **old.boards}
                old.final = old.final if old.final is not None else s.final
        settled = [s.place for s in seen.values() if s.settled]
        if ok and len(set(settled)) == len(settled):
            out += seen.values()
    return out


def heroes(records) -> dict[str, dict]:
    """Per base hero, over every player of the solo games: games, average place, top-4 and first rates,
    games by place, and of the uploaders how many of those offered it (and allowed it) picked it.
    Who was still playing when the uploader left has one of the places left over: a share of each, so
    every lobby adds up to one player on each place."""
    lobbies: dict[str, list] = defaultdict(list)
    for s in merge(records, boards=False):
        lobbies[s.lobby].append(s)
    places: dict[str, list] = defaultdict(lambda: [0.0] * 8)
    for seats in lobbies.values():
        left = set(range(1, 9)) - {s.place for s in seats if s.settled}
        for s in seats:
            for p in (s.place,) if s.settled else left:
                places[s.hero][p - 1] += 1 if s.settled else 1 / len(left)
    offers = {}  # one choice of a lobby, whatever copies of it there are
    for r in records:
        if r.get("mode") == "solo" and r.get("hero_options"):
            offers[r["lobby"], base_hero_id(r["hero"])] = r
    offered, picked = Counter(), Counter()
    for (_, hero), r in offers.items():
        for o in {base_hero_id(o) for o in set(r["hero_options"]) - set(r.get("hero_locked") or ())}:
            offered[o] += 1
            picked[o] += o == hero
    out = {}
    for hero in sorted({*places, *offered}):
        row = out[hero] = {"games": 0}
        if hero in places:
            by = places[hero]
            n = sum(by)
            row |= {"games": round(n), "avg_place": round(sum(p * k for p, k in enumerate(by, 1)) / n, 3),
                    "top4": round(sum(by[:4]) / n, 3), "first": round(by[0] / n, 3), "places": [round(k, 1) for k in by]}
        if offered[hero]:
            row |= {"offered": offered[hero], "pick_rate": round(picked[hero] / offered[hero], 3)}
    return out


def boards(records) -> list[tuple[frozenset, int]]:
    """(card names, place) of the uploaders' final boards in the solo games, one of each lobby and hero."""
    out = {}
    for r in records:
        if r.get("mode") == "solo":
            out[r["lobby"], base_hero_id(r["hero"])] = (_names(m[0] for m in r.get("final_board") or []
                                                               if isinstance(m, list) and m), r["place"])
    return list(out.values())


def _day(s: str):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def weights(seats: list[Seat]) -> list[float]:
    """0.5 per HALF_LIFE days before the newest game, 0.5 per build behind the newest, none beyond
    MAX_BEHIND; half for an unsettled place. Ages count from the data, not today's date, so every
    copy of the same data gets the same numbers."""
    days = {d: _day(d) for d in {s.day for s in seats}}
    newest = max((d for d in days.values() if d), default=None)
    builds = sorted({s.build for s in seats if s.build.isdigit()}, key=int, reverse=True)
    behind = {b: i for i, b in enumerate(builds)}
    out = []
    for s in seats:
        b = behind.get(s.build, 0)
        d = days[s.day]
        age = (newest - d).days if newest and d else 0
        w = 0.0 if b > MAX_BEHIND else 0.5 ** (age / HALF_LIFE) * 0.5 ** b
        out.append(w * (1 if s.settled else UNSETTLED))
    return out


# --- guides ----------------------------------------------------------------------------------------
class Guides:
    """The guides rated together: the core cards of each that left the shop pool; the distinct
    cores of the others ("shapes": copies of one core are matched once) with an index from the
    combinations of 2 or 3 of their cards a fitting board must hold; and the "基于" chains (lines)
    with each guide's root and depth."""

    def __init__(self, comps, pool=None):
        pool = {n for _cid, n, *_ in cards.pool()} if pool is None else set(pool)
        self.comps = {}
        for c in sorted((c for c in comps if c.core), key=lambda c: c.id):
            self.comps.setdefault(c.id, c)
        self.gone = {cid: sorted({n for n in c.core if n not in pool} | set(c.lost))
                     for cid, c in self.comps.items()}
        self.root, self.depth = {}, {}
        for cid, c in self.comps.items():
            r, hops = cid, 0
            while self.comps.get(r) is not None and self.comps[r].parent in self.comps and hops < 50:
                r, hops = self.comps[r].parent, hops + 1
            self.root[cid], self.depth[cid] = r, hops
        shapes: dict[frozenset, int] = {}
        self.shape: dict[str, int] = {}  # comp id -> its shape (live guides with MIN_CORE cards)
        for cid, c in self.comps.items():
            core = frozenset(c.core)
            if not self.gone[cid] and len(core) >= MIN_CORE:
                self.shape[cid] = shapes.setdefault(core, len(shapes))
        self.cores = list(shapes)
        self.cards = set().union(*self.cores) if self.cores else set()
        self.combos: dict[tuple, list] = defaultdict(list)  # 2 or 3 cards -> shapes holding them
        low = min(MIN_SHARE, FINAL_SHARE)
        for i, core in enumerate(self.cores):
            names = sorted(core)
            k = min(3, max(MIN_CORE, math.ceil(low * len(names) - 1e-9)))  # a board that fits holds k of them
            for combo in combinations(names, k):
                self.combos[combo].append(i)
        self.sizes = sorted({len(k) for k in self.combos})

    def fit(self, board: frozenset, min_share: float = MIN_SHARE, held_by: list | None = None) -> list:
        """[(shape, core cards held)] the board fits best, all of them on a tie: the most core
        cards held, then the largest share of the core; each with MIN_CORE core cards and
        min_share of the core at least. [] when none. `held_by` gets every shape the board holds
        that much of. (Weighting the cards many shapes share less, IDF, did not rate better.)"""
        names = sorted(n for n in board if n in self.cards)
        found = set()
        for k in self.sizes:
            for combo in combinations(names, k):
                got = self.combos.get(combo)
                if got:
                    found.update(got)
        best, out = (0, 0.0), []
        for i in found:
            core = self.cores[i]
            k = len(core & board)
            if k < MIN_CORE or k < min_share * len(core) - 1e-9:
                continue
            if held_by is not None:
                held_by.append(i)
            score = (k, k / len(core))
            if score > best:
                best, out = score, [(i, k)]
            elif score == best:
                out.append((i, k))
        return sorted(out)


def _hero_effects(seats, ws) -> dict:
    """Shrunk hero effects: places vs 4.5."""
    hs, hw = defaultdict(float), defaultdict(float)
    for s, w in zip(seats, ws):
        hs[s.hero] += w * (s.place - 4.5)
        hw[s.hero] += w
    return {h: hs[h] / (hw[h] + HERO_PRIOR) for h in hs}


def _mean(pairs) -> float:
    total = sum(w for _, w in pairs)
    return sum(p * w for p, w in pairs) / total if total else 4.5


def rate(records, comps, pool=None) -> dict[str, Rating]:
    """Comp id -> its rating and status. `pool`: names of the shop pool cards (default: the card
    table's). What it costs grows with the records: ItemStore.records gives a bounded share."""
    return with_status(*rate_all(records, comps, pool))


def with_status(out: dict[str, Rating], g: Guides, newest: date | None, data: int) -> dict[str, Rating]:
    """rate_all's ratings with their statuses, which also follow the likes: the ratings given stay as
    they are, for the next time."""
    out = {cid: replace(r, status="active", reason="", by="") for cid, r in out.items()}
    statuses(g, out, newest, data)
    return out


def rate_all(records, comps, pool=None) -> tuple[dict[str, Rating], Guides, date | None, int]:
    """(comp id -> rating without a status yet, the Guides, the newest day, players classified at
    landmarks): what with_status takes. Nearly all the time goes here."""
    collecting = gc.isenabled()
    gc.disable()  # a full collection walks every record in memory, again and again: 4 times slower
    try:
        return _rate_all(records, comps, pool)
    finally:
        if collecting:
            gc.enable()


def _rate_all(records, comps, pool):
    g = Guides(comps, pool)
    seats = merge(records)
    ws = weights(seats)
    hero = _hero_effects(seats, ws)
    classified: dict[int, list] = defaultdict(list)  # landmark -> [(place, weight)] of those following a guide then
    follows = []  # (shape, landmark, seat, weight, core cards held)
    seen, counts, holders = Counter(), defaultdict(Counter), Counter()  # boards at each landmark, of each card; per shape
    finals = defaultdict(list)  # shape -> [(place, final board)]
    top4_boards = []
    for s, w in zip(seats, ws):
        if not w:
            continue
        followed = set()
        for turn in LANDMARKS:
            if not s.alive_at(turn):
                break
            board = s.boards.get(turn) or s.boards.get(turn - 1)  # an opponent's board: seen at or just before
            held_by = []
            hits = g.fit(board, MIN_SHARE, held_by) if board else []
            if board:
                seen[turn] += 1
                cnt = counts[turn]
                for n in board:
                    cnt[n] += 1
                for i in held_by:
                    holders[i] += 1
            if hits:
                classified[turn].append((s.place, w))
            for i, k in hits:
                if i not in followed:
                    followed.add(i)
                    follows.append((i, turn, s, w, k))
        if s.final is not None and s.settled:
            if s.place <= 4:
                top4_boards.append(s.final)
            for i, _k in g.fit(s.final, FINAL_SHARE):
                finals[i].append((s.place, s.final))
    # Against the players following a guide at that turn, not all alive: those with no plan do
    # worse and would flatter every comp (fewer weak comps were found against them)
    base = {t: _mean(classified[t]) for t in LANDMARKS}
    sums = defaultdict(lambda: {t: [0, 0.0, 0.0, 0.0] for t in LANDMARKS})
    full = defaultdict(int)
    places = defaultdict(lambda: [0] * 8)
    sq, sw_all = 0.0, 0.0
    for i, turn, s, w, k in follows:
        b = base[turn]
        r = s.place - (b + hero.get(s.hero, 0.0) * (b - 1) / 3.5)
        a = sums[i][turn]
        a[0] += 1
        a[1] += w
        a[2] += w * w
        a[3] += w * r
        sq += w * r * r
        sw_all += w
        places[i][s.place - 1] += 1
        if k >= FINAL_SHARE * len(g.cores[i]):
            full[i] += 1
    var = sq / sw_all if sw_all else 4.0  # one residual's variance
    chance = {}  # shape -> landmark boards that would hold its share of it if cards fell independently
    for i, core in enumerate(g.cores):
        need = max(MIN_CORE, math.ceil(MIN_SHARE * len(core) - 1e-9))
        e = 0.0
        for t, n in seen.items():
            dist = [1.0] + [0.0] * len(core)  # dist[j]: chance of holding j of the cards so far
            for name in core:
                p = counts[t][name] / n
                for j in range(len(dist) - 1, 0, -1):
                    dist[j] = dist[j] * (1 - p) + dist[j - 1] * p
                dist[0] *= 1 - p
            e += n * sum(dist[need:])
        chance[i] = e
    top4 = Counter(n for b in top4_boards for n in b)
    out: dict[str, Rating] = {}
    for cid, c in g.comps.items():
        r = Rating(g.root[cid], gone=g.gone[cid])
        i = g.shape.get(cid)
        if i is not None:
            t = sums[i] if i in sums else {turn: [0, 0.0, 0.0, 0.0] for turn in LANDMARKS}
            n, sw, sw2, swr = (sum(v[j] for v in t.values()) for j in range(4))
            r.games, r.n_eff = n, sw * sw / sw2 if sw2 else 0.0
            r.delta, r.sd = swr / (sw + PRIOR), math.sqrt(var * (sw2 + PRIOR)) / (sw + PRIOR)
            r.turns, r.places, r.full = t, list(places[i]), full[i]
            r.holders, r.chance = holders[i], chance[i]
            fin = finals.get(i, [])
            if fin:
                r.final_games = len(fin)
                r.final_avg = sum(p for p, _ in fin) / len(fin)
                r.final_top4 = sum(p <= 4 for p, _ in fin) / len(fin)
                for p, _ in fin:
                    r.final_places[p - 1] += 1
            known = set(c.core) | set(c.extra)
            r.suggest = _suggest(known, [b for p, b in fin if p <= 4], top4, len(top4_boards))
        else:
            r.sd = math.sqrt(var / PRIOR)
        out[cid] = r
    newest = max((d for d in map(_day, {s.day for s in seats}) if d), default=None)
    return out, g, newest, sum(len(v) for v in classified.values())


def _suggest(known: set, mine: list, everyone: Counter, boards: int) -> list[str]:
    """Pool cards on at least half of this comp's top-4 completed boards and at least twice as
    common there as on top-4 boards overall (`everyone`: boards per card, of `boards`; the lift):
    what its winners add, not what every board has."""
    if len(mine) < SUGGEST_GAMES or not boards:
        return []
    pool = cards.tier_by_name()
    out = []
    for name, k in Counter(n for b in mine for n in b).items():
        f = k / len(mine)
        if name in pool and name not in known and f >= SUGGEST_SHARE and f >= SUGGEST_LIFT * everyone[name] / boards:
            out.append((f, name))
    return [n for _, n in sorted(out, reverse=True)[:5]]


# --- statuses --------------------------------------------------------------------------------------
def better(a: Rating, b: Rating) -> bool:
    """a is surely better than b: by MARGIN places, SURE standard deviations of the difference sure."""
    return b.delta - a.delta - SURE * math.hypot(a.sd, b.sd) > MARGIN


def _retire(r: Rating, reason: str, by: str = "") -> None:
    r.status, r.reason, r.by = "retired", reason, by


def statuses(g: Guides, out: dict[str, Rating], newest: date | None, data: int) -> None:
    """Retire, with a reason, the guides that should not be offered (docs/comp-rating.md):
      - gone: a core card left the shop pool;
      - weak: the games say it is worse than the players following a guide alongside by WEAK
        places, SURE standard deviations sure;
      - idle: out IDLE_DAYS before the newest game, the data holds IDLE_DATA players following a
        guide at a landmark, and fewer than IDLE_SHARE of them followed this one;
      - loose: landmark boards held its core together (MIN_SHARE of it) surely fewer than LIFT
        times as often as they would if their cards fell independently (at each landmark's card
        frequencies), when that alone would give LIFT_CHANCE boards: random or generic cards,
        not a comp;
      - better: another version of it takes its place. Versions are the guides of one "基于" chain
        and a guide whose core another one holds COVER of. Going through the guides from the
        oldest line (its root's day; a guide without a day, the player's own, first), and in a
        line from the latest revision, a guide stays only when it is surely better (by MARGIN)
        than every version kept before it, and then retires the kept versions it is surely
        better than. A version of a weak guide that is not surely better than it is weak too:
        near copies with fewer games do not take a weak comp's place.
    The order only decides what the data cannot: a copy never takes the original's place, a
    revision takes its parent's place unless the games say it is worse."""
    for cid, r in out.items():
        c = g.comps[cid]
        day = _day(c.day)
        if r.gone:
            _retire(r, "gone")
        elif r.delta - SURE * r.sd > WEAK:
            _retire(r, "weak")
        elif day and newest and (newest - day).days >= IDLE_DAYS and data >= IDLE_DATA and r.games < IDLE_SHARE * data:
            _retire(r, "idle")
        elif LIFT and r.chance >= LIFT_CHANCE and r.holders + SURE * math.sqrt(r.holders + 1) < LIFT * r.chance:
            _retire(r, "loose")

    def key(cid):
        c, root = g.comps[cid], g.comps[g.root[cid]]
        return root.day, root.id, -g.depth[cid], -c.likes, c.day, cid

    def need(cid):
        return math.ceil(COVER * len(set(g.comps[cid].core)) - 1e-9)

    pos: dict[str, int] = {}  # kept or weak guide -> its place in the order
    by_card: dict[str, list] = defaultdict(list)  # card -> those guides holding it
    by_root: dict[str, list] = defaultdict(list)
    for cid in sorted((cid for cid, r in out.items() if r.status == "active" or r.reason == "weak"), key=key):
        core, r = set(g.comps[cid].core), out[cid]
        if r.status == "active":
            shared: dict[str, int] = defaultdict(int)
            for name in core:
                for h in by_card[name]:
                    shared[h] += 1
            mine, line = need(cid), set(by_root[g.root[cid]])
            stop = next((h for h in sorted(line | {h for h, k in shared.items() if k >= mine}, key=pos.get)
                         if (out[h].status == "active" or out[h].reason == "weak") and not better(r, out[h])), None)
            if stop is not None:  # a version before it is as good: kept, or weak (then so is this one)
                if out[stop].status == "active":
                    _retire(r, "better", stop)
                else:
                    _retire(r, "weak")
                continue
            for h in sorted(line | {h for h, k in shared.items() if k >= mine or k >= need(h)}, key=pos.get):
                if out[h].status == "active" and better(r, out[h]):  # the kept versions it is surely better than
                    _retire(out[h], "better", cid)
        pos[cid] = len(pos)
        by_root[g.root[cid]].append(cid)
        for name in core:
            by_card[name].append(cid)
    for r in out.values():  # point at the version that is kept, past the ones retired since
        hops = 0
        while r.by and out[r.by].status == "retired" and out[r.by].reason == "better" and hops < 50:
            r.by, hops = out[r.by].by, hops + 1
