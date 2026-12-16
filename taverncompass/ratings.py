"""Comp ratings learned from games (docs/comp-rating.md).

A player follows a comp from the first landmark turn whose board holds at least MIN_CORE of its
core cards and fits it better than any other comp line. Their final place is compared with the
players alive at that same turn (and corrected for the hero), so a comp is not rated by the
survivors who completed it. The mean of those residuals, shrunk towards 0 by PRIOR pseudo-games
and weighted by age and build, gives a fixed-threshold tier once there is enough data.

Input: game records as taverncompass.share.game_record writes them (uploaded ones from the
commons, the overlay's own games), and comps (taverncompass.guides.Comp or anything with id,
parent and core). Pure functions: the overlay and the nodes compute the same ratings.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from . import cards
from .events import base_hero_id

LANDMARKS = (6, 8, 10, 12)  # turns a player is classified at
MIN_CORE = 2  # core cards on the board to follow a comp
PRIOR = 40  # pseudo-games of an average result each comp starts with
HERO_PRIOR = 20
HALF_LIFE = 14  # days
MAX_BEHIND = 2  # builds behind the newest that still count
UNSETTLED = 0.5  # weight of a place read off the leaderboard while that player was still alive
MIN_PRELIM, MIN_FIRM = 15, 50  # effective games for a tentative ("T1?") and a firm tier
FINAL_SHARE = 0.6  # a final board that holds this share of the core "completed" the comp
SUGGEST_SHARE, SUGGEST_LIFT, SUGGEST_GAMES = 0.5, 2.0, 10


def tier(delta: float) -> str:
    """Tier from the shrunk residual (places; negative is better than the players alive alongside)."""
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
    line: str  # comp id of the line's root (versions linked by "基于" share one rating)
    games: int = 0  # players who followed the comp at a landmark
    n_eff: float = 0.0  # effective games after the age and build weights
    delta: float = 0.0  # shrunk mean residual in places
    final_games: int = 0  # final boards that completed the comp
    final_avg: float | None = None
    final_top4: float | None = None
    suggest: list = field(default_factory=list)  # cards its top-4 completed boards favour, not in the guide

    @property
    def tier(self) -> str | None:
        return tier(self.delta) if self.n_eff >= MIN_PRELIM else None

    @property
    def firm(self) -> bool:
        return self.n_eff >= MIN_FIRM

    def as_dict(self) -> dict:
        return {"line": self.line, "games": self.games, "n_eff": round(self.n_eff, 1), "delta": round(self.delta, 3),
                "tier": self.tier, "firm": self.firm, "final_games": self.final_games,
                "final_avg": None if self.final_avg is None else round(self.final_avg, 2),
                "final_top4": None if self.final_top4 is None else round(self.final_top4, 2), "suggest": self.suggest}


def text(rating: dict | None, author: str = "") -> str:
    """What a panel shows: the learned tier with its games ("T1 37局", "T1? 22局" while tentative),
    else the author's own rating."""
    if rating and rating.get("tier"):
        return f"{rating['tier']}{'' if rating.get('firm') else '?'} {rating['games']}局"
    return author


# --- seats -----------------------------------------------------------------------------------------
def _names(ids) -> frozenset:
    return frozenset(n for n in (cards.name_of(c) for c in ids if isinstance(c, str)) if n)


def _boards(raw) -> dict:
    """{"8": [card ids]} -> {8: names}; malformed parts are skipped (they are not checked on upload)."""
    out = {}
    if isinstance(raw, dict):
        for t, ids in raw.items():
            if str(t).isdigit() and isinstance(ids, list) and 0 < len(ids) <= 7:
                out[int(t)] = _names(ids)
    return out


def rated_part(record: dict) -> dict:
    """The fields of a game record that seats_of reads: what a store keeps in memory for the ratings
    (a record's turn log and picks are most of it)."""
    if not isinstance(record, dict):
        return record
    out = {k: record[k] for k in ("mode", "lobby", "place", "hero", "final_board", "build", "day", "turns",
                                  "my_boards") if k in record}
    lobby = record.get("lobby_heroes")
    out["lobby_heroes"] = [{k: o.get(k) for k in ("place", "hero", "dead_turn", "boards")} if isinstance(o, dict) else o
                           for o in lobby] if isinstance(lobby, list) else lobby
    return out


def seats_of(record: dict) -> list[Seat]:
    """The players of one solo game record: the uploader and the lobby around them. Empty when the
    record is not plausible (two players on one settled place, more than 7 minions on a board)."""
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
                  _boards(record.get("my_boards")), _names(final))]
    for o in record.get("lobby_heroes") or []:
        if not isinstance(o, dict):
            return []
        p, h, d = o.get("place"), o.get("hero"), o.get("dead_turn")
        if not isinstance(p, int) or not 1 <= p <= 8 or not isinstance(h, str) or not h:
            continue  # not known: this seat says nothing
        dead = d if isinstance(d, int) else None
        seats.append(Seat(lobby, base_hero_id(h), p, dead, place == 1 or dead is not None, build, day,
                          _boards(o.get("boards"))))
    settled = [s.place for s in seats if s.settled]  # a living player's place is the leaderboard's, maybe stale
    if len(set(settled)) != len(settled) or len({s.hero for s in seats}) != len(seats):
        return []
    return seats


def merge(records) -> list[Seat]:
    """Every player of every lobby once. Records of one lobby (several uploaders, the overlay's own
    copy) are merged; when two settled places disagree the whole lobby is left out."""
    by_lobby: dict[str, list] = defaultdict(list)
    for r in records:
        seats = seats_of(r)
        if seats:
            by_lobby[seats[0].lobby].append(seats)
    out = []
    for groups in by_lobby.values():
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


def weights(seats: list[Seat]) -> list[float]:
    """0.5 per HALF_LIFE days before the newest game, 0.5 per build behind the newest, none beyond
    MAX_BEHIND; half for an unsettled place. Ages count from the data, not today's date, so every
    copy of the same data gets the same numbers."""
    def day(s):
        try:
            return date.fromisoformat(s.day)
        except ValueError:
            return None
    days = [d for d in map(day, seats) if d]
    newest = max(days) if days else None
    builds = sorted({s.build for s in seats if s.build.isdigit()}, key=int, reverse=True)
    behind = {b: i for i, b in enumerate(builds)}
    out = []
    for s in seats:
        b = behind.get(s.build, 0)
        d = day(s)
        age = (newest - d).days if newest and d else 0
        w = 0.0 if b > MAX_BEHIND else 0.5 ** (age / HALF_LIFE) * 0.5 ** b
        out.append(w * (1 if s.settled else UNSETTLED))
    return out


# --- comps -----------------------------------------------------------------------------------------
class Lines:
    """Comp versions grouped into lines (a "基于" chain is one line), with IDF weights for core
    cards: a card many lines use says little about which one a board follows."""

    def __init__(self, comps):
        self.comps = [c for c in comps if c.core]
        ids = {c.id for c in self.comps}
        parent = {c.id: c.parent for c in self.comps}
        self.root = {}
        for c in self.comps:
            r, hops = c.id, 0
            while parent.get(r) in ids and hops < 50:
                r, hops = parent[r], hops + 1
            self.root[c.id] = r
        cores: dict[str, set] = defaultdict(set)
        for c in self.comps:
            cores[self.root[c.id]] |= set(c.core)
        n = len(cores)
        df = defaultdict(int)
        for core in cores.values():
            for name in core:
                df[name] += 1
        self.idf = {name: min(2.0, max(0.1, math.log(n / k))) if n > 1 else 1.0 for name, k in df.items()}

    def best(self, board: frozenset, min_share: float = 0.0):
        """(line, version) the board fits best, or None (fewer than MIN_CORE core cards, below
        min_share of a version's weighted core, or two lines tie)."""
        by_line: dict[str, tuple] = {}
        for c in self.comps:
            hit = [n for n in c.core if n in board]
            if len(hit) < MIN_CORE:
                continue
            share = sum(self.idf[n] for n in hit) / sum(self.idf[n] for n in c.core)
            if share < min_share:
                continue
            line = self.root[c.id]
            if line not in by_line or share > by_line[line][0]:
                by_line[line] = (share, c.id)
        if not by_line:
            return None
        ranked = sorted(by_line.items(), key=lambda kv: -kv[1][0])
        if len(ranked) > 1 and ranked[0][1][0] == ranked[1][1][0]:
            return None
        line, (_, version) = ranked[0]
        return line, version


def _baselines(seats, ws):
    """Shrunk hero effects (places vs 4.5) and, per landmark, the mean place of players alive then."""
    hs, hw = defaultdict(float), defaultdict(float)
    for s, w in zip(seats, ws):
        hs[s.hero] += w * (s.place - 4.5)
        hw[s.hero] += w
    hero = {h: hs[h] / (hw[h] + HERO_PRIOR) for h in hs}
    alive = {}
    for turn in LANDMARKS:
        pw = [(s.place, w) for s, w in zip(seats, ws) if w and s.alive_at(turn)]
        total = sum(w for _, w in pw)
        alive[turn] = sum(p * w for p, w in pw) / total if total else 4.5
    return hero, alive


def rate(records, comps) -> dict[str, Rating]:
    """Comp id (every version) -> the rating of its line."""
    lines = Lines(comps)
    seats = merge(records)
    ws = weights(seats)
    hero, alive = _baselines(seats, ws)
    acc: dict[str, list] = defaultdict(lambda: [0, 0.0, 0.0, 0.0])  # games, Σw, Σw², Σw·r
    finals: dict[str, list] = defaultdict(list)  # line -> [(place, board)]
    top4_boards = []
    for s, w in zip(seats, ws):
        if not w:
            continue
        followed = set()
        for turn in LANDMARKS:
            if not s.alive_at(turn):
                break
            board = s.boards.get(turn) or s.boards.get(turn - 1)  # an opponent's board: seen at or just before
            hit = lines.best(board) if board else None
            if hit is None or hit[0] in followed:
                continue
            followed.add(hit[0])
            b = alive[turn]
            r = s.place - (b + hero.get(s.hero, 0.0) * (b - 1) / 3.5)
            a = acc[hit[0]]
            a[0] += 1
            a[1] += w
            a[2] += w * w
            a[3] += w * r
        if s.final is not None and s.settled:
            if s.place <= 4:
                top4_boards.append(s.final)
            hit = lines.best(s.final, FINAL_SHARE)
            if hit is not None:
                finals[hit[0]].append((s.place, s.final))
    out: dict[str, Rating] = {}
    for line in set(lines.root.values()):
        n, sw, sw2, swr = acc.get(line, (0, 0.0, 0.0, 0.0))
        r = Rating(line, n, sw * sw / sw2 if sw2 else 0.0, swr / (sw + PRIOR))
        fin = finals.get(line, [])
        if fin:
            r.final_games = len(fin)
            r.final_avg = sum(p for p, _ in fin) / len(fin)
            r.final_top4 = sum(p <= 4 for p, _ in fin) / len(fin)
        r.suggest = _suggest(lines, line, [b for p, b in fin if p <= 4], top4_boards)
        out[line] = r
    return {cid: out[root] for cid, root in lines.root.items()}


def _suggest(lines: Lines, line: str, mine: list, everyone: list) -> list[str]:
    """Pool cards on at least half of this comp's top-4 completed boards and at least twice as
    common there as on top-4 boards overall (the lift): what its winners add, not what every
    board has."""
    if len(mine) < SUGGEST_GAMES or not everyone:
        return []
    known = set().union(*(set(c.core) | set(getattr(c, "extra", [])) for c in lines.comps if lines.root[c.id] == line))
    pool = {name for _cid, name, *_ in cards.pool()}
    out = []
    for name in sorted({n for b in mine for n in b} - known):
        if name not in pool:
            continue
        f = sum(name in b for b in mine) / len(mine)
        base = sum(name in b for b in everyone) / len(everyone)
        if f >= SUGGEST_SHARE and f >= SUGGEST_LIFT * base:
            out.append((f, name))
    return [n for _, n in sorted(out, reverse=True)[:5]]
