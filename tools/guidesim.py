#!/usr/bin/env python3
"""A simulated community with a known truth, to choose and check how guides are rated and retired
(taverncompass/ratings.py, docs/comp-rating.md). Nothing here runs in the overlay or on a node.

The world: comps (archetypes) built from real shop pool cards (mostly of tiers 4-6, as real guides
list), each with a strength, a turn it comes together, a popularity and the tribes its cards need,
and variants of some of them that swap a card; boards hold only cards up to the tier a player has
reached by then. Players with a skill (stronger players pick stronger comps a little more often),
heroes with an effect, 40% of the players without a plan (they do worse). A lobby has 5 tribes and
8 players; places come from skill + hero + comp + noise, and players go out in order of place.
Uploaders (one per lobby, more when the community is large) see their own board every turn and an
opponent's board when they fight it; the overlay keeps its sample of the records (the last 28 days,
commons.store.OverlayStore's rule) and rates what ItemStore.records gives (`rated`). How often a
landmark board holds 60% of a guide's core is calibrated on the real uploads (FORM_SHIFT, below). Patches: on BALANCE_DAY the strongest
popular comps are nerfed and weak ones buffed; on ROTATION_DAY cards leave the pool (a comp that
loses more than half its core dies) and new cards bring new comps.

Guides: genuine ones (the full core, part of it, or one wrong card), copies of other guides,
revisions (to a better or worse variant, or the same core), generic ones (2-3 common neutral
cards), random junk, and on SPAM_DAY a flood (copies and near copies of popular guides, claimed
revisions, two of a popular guide's core cards, junk).

Truth: by Monte Carlo with full sight and comps assigned without regard to skill, each comp's mean
residual at the landmark its followers take it up (the quantity the ratings estimate), relative
to the mean over all followers. WEAK_TRUE places above that is a weak comp.

Measures every EVAL_EVERY days: rank correlation of the estimates with the truth, coverage (live
comps that are not weak and have a guide, with an active guide), clutter (active guides per
covered comp), junk left active, weak comps retired, good guides retired as weak or idle, which
version of a revised guide is active, status changes while the truth stood still, days to retire
a nerfed comp, and the time one rating takes.

  python3 tools/guidesim.py --players 500 [--days 70] [--seed 1] [--method new|legacy] [--json out.json]

`--method legacy` is the method before 2026-12-17 (legacy_rate below): one rating per "基于"
line, a board that fits two lines equally well given to neither, no retirement but a core card
leaving the pool, and a revision always in its parent's place.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taverncompass import cards, ratings  # noqa: E402
from taverncompass.commons import store as st  # noqa: E402

START = date(2027, 1, 1)
LANDMARKS = ratings.LANDMARKS
NO_PLAN, NO_PLAN_COST = 0.4, 0.3  # share of players without a plan, and what it costs them
SKILL, NOISE, HERO_SD, COMP_SD = 0.6, 1.0, 0.25, 0.2  # performance = skill + hero + comp + noise
# Calibrated on the real uploads (2026-12-17): the share of boards seen at turns 6/8/10/12 that hold
# 60% of some guide's core was 1/5/25/40%; the simulation gives 2/9/25/48%.
FORM_SHIFT, RAMP = 2, 6  # a comp's core cards come from its form turn + FORM_SHIFT - 4 on, all of them RAMP turns later
TIER_AT = {1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 4, 9: 5, 10: 5, 11: 5, 12: 6}  # a board's highest tier by turn
CORE_TIERS = {1: 0.01, 2: 0.05, 3: 0.2, 4: 0.6, 5: 2.0, 6: 1.5, 7: 0.3}  # how often a tier's cards are core cards
KAPPA = 0.5  # stronger players pick stronger comps: weight × exp(KAPPA·skill·strength)
PIVOT = 0.15  # share of followers who switch comps on turns 7-9
GAMES_PER_PLAYER = 3  # a day
WORLD_PLAYERS = 300_000  # everyone playing: the share of a lobby that uploads is players / this
SAMPLE_DAYS, SAMPLE_GAMES = st.SAMPLE_DAYS, st.SAMPLE_GAMES  # commons.store.OverlayStore
BALANCE_DAY, SPAM_DAY, ROTATION_DAY = 28, 40, 49
EVAL_EVERY, WARMUP = 3, 14
WEAK_TRUE = 0.25  # places worse than the average follower: a weak comp
VARIANTS = {"base": {}, "sure1.5": {"SURE": 1.5}, "sure2.5": {"SURE": 2.5}, "weak0": {"WEAK": 0.0},
            "weak0.2": {"WEAK": 0.2}, "margin0": {"MARGIN": 0.0}, "margin0.2": {"MARGIN": 0.2},
            "idle2": {"IDLE_SHARE": 0.0002}, "idle10": {"IDLE_SHARE": 0.001}, "cover0.6": {"COVER": 0.6},
            "cover0.9": {"COVER": 0.9}, "lift0": {"LIFT": 0.0}, "lift1.25": {"LIFT": 1.25}, "lift2": {"LIFT": 2.0}}
# (status constants to compare: --variants)
KINDS = {"genuine": 0.3, "copy": 0.15, "revision": 0.2, "generic": 0.15, "junk": 0.2}  # new guides a day


@dataclass
class Arch:
    aid: int
    tribe: str  # "" for a neutral comp
    core: list  # card ids
    form: int  # landmark turn it usually comes together
    q: float  # strength in performance units (higher is better)
    pop: float
    base: int | None = None  # the comp it is a variant of
    alive: bool = True


@dataclass
class Guide:
    id: str
    core: list  # names
    tribes: list
    day: str
    kind: str
    arch: int | None  # the comp it describes; None for generic and junk
    parent: str = ""
    likes: int = 0
    extra: list = field(default_factory=list)
    lost: list = field(default_factory=list)


class World:
    def __init__(self, rng: random.Random, n_base_per_tribe=3, n_neutral=4):
        self.rng = rng
        self.tribes = cards.lobby_tribes()
        names = Counter(n for _c, n, kind, *_ in cards.pool() if kind == "MINION")
        self.name, self.tribes_of, self.tier = {}, {}, {}
        for cid, name, kind, tier, races, duos in cards.pool():
            if kind != "MINION" or duos or names[name] > 1 or not tier:
                continue
            self.name[cid] = name
            self.tribes_of[cid] = frozenset(() if "ALL" in races else (r for r in races if r in self.tribes))
            self.tier[cid] = tier
        every = sorted(self.name)
        rng.shuffle(every)
        cut = len(every) // 8
        self.reserve = set(every[:cut])  # come in with the rotation
        self.pool = set(every[cut:])
        self.archs: list[Arch] = []
        for t in self.tribes:
            for _ in range(n_base_per_tribe):
                self.new_arch(t)
        for _ in range(n_neutral):
            self.new_arch("")
        for a in list(self.archs):
            if rng.random() < 0.5:
                for _ in range(rng.choice([1, 1, 2])):
                    self.variant(a)
        self.heroes = [(f"SIM_HERO_{i:02d}", rng.gauss(0, HERO_SD)) for i in range(60)]
        self.build = 300001

    def cards_of(self, tribe: str) -> list:
        return sorted(c for c in self.pool if (tribe in self.tribes_of[c] if tribe else not self.tribes_of[c]))

    def new_arch(self, tribe: str, cards_from=None) -> Arch:
        rng = self.rng
        own = sorted(cards_from) if cards_from else self.cards_of(tribe)
        k = rng.choice([4, 5, 5, 6])
        core = []
        while len(core) < min(k, len(own)):  # mostly cards of tiers 4-6, as real guides list
            c = rng.choices(own, [CORE_TIERS[self.tier[c]] for c in own])[0]
            if c not in core:
                core.append(c)
        if tribe and rng.random() < 0.4:
            core[-1] = rng.choice(self.cards_of(""))
        a = Arch(len(self.archs), tribe, list(dict.fromkeys(core)), rng.choice([6, 8, 8, 10, 10, 12]),
                 rng.gauss(0, COMP_SD), math.exp(rng.gauss(0, 0.8)))
        self.archs.append(a)
        return a

    def variant(self, a: Arch) -> Arch:
        rng = self.rng
        swap = [c for c in self.cards_of(a.tribe) if c not in a.core]
        core = list(a.core)
        core[rng.randrange(len(core))] = rng.choice(swap)
        v = Arch(len(self.archs), a.tribe, list(dict.fromkeys(core)), a.form, a.q + rng.gauss(0, 0.25),
                 a.pop * rng.uniform(0.2, 0.6), base=a.aid)
        self.archs.append(v)
        return v

    def available(self, a: Arch, lobby: set) -> bool:
        return a.alive and all(not self.tribes_of[c] or self.tribes_of[c] & lobby for c in a.core)

    # --- patches -------------------------------------------------------------------------------
    def balance(self, truth: dict) -> list:
        """Nerf the two most popular strong comps (to clearly weak), buff the two weakest a lot."""
        live = [a for a in self.archs if a.alive]
        strong = sorted((a for a in live if truth.get(a.aid, 0) < -0.15), key=lambda a: -a.pop)[:2]
        weak = sorted(live, key=lambda a: -truth.get(a.aid, 0))[:2]
        for a in live:
            a.q += self.rng.gauss(0, 0.05)
        for a in strong:
            a.q -= 1.0
        for a in weak:
            a.q += 0.7
        self.build += 1
        return [a.aid for a in strong]

    def rotate(self) -> list:
        """An eighth of the pool leaves and the reserve comes in; comps that lose more than half
        their core die, the others lose those cards and some strength; new comps from new cards."""
        rng = self.rng
        out = set(rng.sample(sorted(self.pool), len(self.pool) // 8))
        self.pool = (self.pool - out) | self.reserve
        new = sorted(self.reserve)
        self.reserve = set()
        for a in self.archs:
            if not a.alive:
                continue
            lost = [c for c in a.core if c in out]
            if len(lost) * 2 > len(a.core) or len(a.core) - len(lost) < 2:
                a.alive = False
            elif lost:
                a.core = [c for c in a.core if c not in out]
                a.q -= 0.15 * len(lost)
        born = []
        for t in rng.sample(self.tribes, 6):
            mine = [c for c in new if t in self.tribes_of[c]]
            if len(mine) >= 2:
                a = self.new_arch(t, set(mine) | set(rng.sample(self.cards_of(t), 3)))
                born.append(a.aid)
        self.build += 1
        return born

    # --- lobbies -------------------------------------------------------------------------------
    def lobby(self, day: date, uploaders: int, select=True, sight=True):
        """One game: (players, records of the uploaders). Each player: (arch ids by turn, place,
        dead turn, first landmark and arch of each follow); with sight, the records."""
        rng = self.rng
        lobby = set(rng.sample(self.tribes, 5))
        archs = [a for a in self.archs if self.available(a, lobby)]
        fill = sorted(c for c in self.pool if not self.tribes_of[c] or self.tribes_of[c] & lobby)
        by_tribe = {t: [c for c in fill if t in self.tribes_of[c]] for t in lobby}
        heroes = rng.sample(self.heroes, 8)
        players = []
        for i in range(8):
            skill = rng.gauss(0, 1)
            plan = []
            if archs and rng.random() >= NO_PLAN:
                ws = [a.pop * (math.exp(KAPPA * skill * a.q / COMP_SD) if select else 1) for a in archs]
                a = rng.choices(archs, ws)[0]
                plan.append((1, a))
                if select and rng.random() < PIVOT:
                    b = rng.choices(archs, ws)[0]
                    if b is not a:
                        plan.append((rng.choice([7, 8, 9]), b))
            q = plan[-1][1].q if plan else -NO_PLAN_COST
            perf = SKILL * skill + heroes[i][1] + q + rng.gauss(0, NOISE)
            players.append({"plan": plan, "perf": perf, "hero": heroes[i][0], "cap": rng.uniform(0.6, 1.0),
                            "off": rng.choice([-1, 0, 1]), "fav": rng.choice(sorted(lobby)),
                            "perm": {}, "boards": {}})
        order = sorted(range(8), key=lambda i: -players[i]["perf"])
        deaths = sorted(max(4, round(b + rng.gauss(0, 1.2))) for b in (8, 9, 10, 11, 12, 13, 14))
        for place, i in enumerate(order, 1):
            players[i]["place"] = place
            players[i]["dead"] = None if place == 1 else deaths[8 - place]
        end = deaths[-1]
        for p in players:
            p["last"] = end if p["dead"] is None else p["dead"]
        if not sight:
            return players, []
        n = len(players)
        records = []
        lobby_id = "%016x" % rng.getrandbits(64)
        for u in rng.sample(range(n), uploaders):
            me = players[u]
            seen = defaultdict(dict)
            for t in range(1, me["last"] + 1):
                alive = [j for j in range(n) if j != u and players[j]["last"] >= t]
                if alive:
                    j = rng.choice(alive)
                    seen[j][str(t)] = self.board(players[j], t, fill, by_tribe)
            my = {str(t): self.board(me, t, fill, by_tribe) for t in range(1, me["last"] + 1)}
            others = []
            for j in range(n):
                if j == u:
                    continue
                o = players[j]
                gone = o["dead"] is not None and o["dead"] <= me["last"] and (me["place"] == 1 or o["place"] > me["place"])
                place = o["place"]
                if not gone and me["place"] != 1 and rng.random() < 0.3:  # the leaderboard when we left
                    place = max(1, min(me["place"] - 1, place + rng.choice([-1, 1])))
                others.append({"hero": o["hero"], "place": place, "tier": 3, "triples": 0,
                               "dead_turn": o["dead"] if gone or me["place"] == 1 else None, "boards": dict(seen[j])})
            records.append({"v": 1, "mode": "solo", "lobby": lobby_id, "hero": me["hero"], "place": me["place"],
                            "day": day.isoformat(), "build": str(self.build), "turns": me["last"],
                            "final_board": [[c, 1, 1] for c in my[str(me["last"])]], "my_boards": my,
                            "lobby_heroes": others})
        return players, records

    def segment(self, p, t):
        """(arch, turn it was taken up) followed at turn t, or (None, 0)."""
        cur = (None, 0)
        for start, a in p["plan"]:
            if t >= start:
                cur = (a, start)
        return cur

    def top(self, p, t) -> int:
        return max(1, min(7, TIER_AT.get(t, 6) + p["off"]))

    def core_held(self, p, a: Arch, start: int, t: int) -> list:
        perm = p["perm"].get(a.aid)
        if perm is None:
            perm = p["perm"][a.aid] = self.rng.sample(a.core, len(a.core))
        begin = max(start, a.form + FORM_SHIFT - 4 + p["off"])
        share = min(1.0, max(0.0, (t - begin) / RAMP))
        top = self.top(p, t)
        return [c for c in perm if self.tier[c] <= top][:min(7, int(share * p["cap"] * len(a.core) + 0.5))]

    def board(self, p, t, fill, by_tribe) -> list:
        got = p["boards"].get(t)
        if got is not None:
            return got
        rng = self.rng
        size = min(7, t)
        a, start = self.segment(p, t)
        out = []
        if a is not None:
            out = [c for c in self.core_held(p, a, start, t) if c in self.pool]
            if start > 1:  # what is left of the comp before the switch
                b, s0 = self.segment(p, start - 1)
                if b is not None:
                    old = self.core_held(p, b, s0, start - 1)
                    out += [c for c in old[:max(0, len(old) - 2 * (t - start + 1))] if c not in out]
        out = out[:size]
        tribe = a.tribe if a is not None and a.tribe in by_tribe else p["fav"]
        top = self.top(p, t)
        fill = [c for c in fill if top - 2 <= self.tier[c] <= top] or fill  # the tiers a shop offers then
        mine = [c for c in by_tribe.get(tribe, ()) if top - 2 <= self.tier[c] <= top]
        while len(out) < size:
            src = mine if rng.random() < 0.55 and mine else fill
            c = rng.choice(src)
            if c not in out:
                out.append(c)
        p["boards"][t] = out
        return out

    def follows(self, p):
        """(arch id, first landmark) of each comp a player shows MIN_CORE cards of while alive."""
        out = []
        for turn in LANDMARKS:
            if p["dead"] is not None and p["dead"] < turn:
                break
            a, start = self.segment(p, turn)
            if a is not None and a.aid not in {x for x, _ in out} and \
                    len(self.core_held(p, a, start, turn)) >= ratings.MIN_CORE:
                out.append((a.aid, turn))
        return out


def truth(world: World, lobbies=20000) -> dict:
    """Arch id -> mean residual of its followers against the players alive at the landmark they
    took it up, minus the mean over all followers (comps assigned by popularity only)."""
    state = world.rng.getstate()
    world.rng = random.Random(12345)
    sums = defaultdict(lambda: [0.0, 0])
    for _ in range(lobbies):
        players, _r = world.lobby(START, 0, select=False, sight=False)
        base = {}
        for turn in LANDMARKS:
            alive = [p["place"] for p in players if p["dead"] is None or p["dead"] >= turn]
            base[turn] = sum(alive) / len(alive)
        for p in players:
            for aid, turn in world.follows(p):
                s = sums[aid]
                s[0] += p["place"] - base[turn]
                s[1] += 1
    world.rng = random.Random()
    world.rng.setstate(state)
    total = sum(s[0] for s in sums.values()) / max(1, sum(s[1] for s in sums.values()))
    return {aid: s[0] / s[1] - total for aid, s in sums.items() if s[1] >= 30}


# --- guides ----------------------------------------------------------------------------------------
class Library:
    def __init__(self, world: World, rng: random.Random):
        self.world, self.rng = world, rng
        self.guides: list[Guide] = []

    def gid(self) -> str:
        return "%012x" % self.rng.getrandbits(48)

    def names(self, ids) -> list:
        return [self.world.name[c] for c in ids]

    def add(self, **kw) -> Guide:
        g = Guide(self.gid(), **kw)
        self.guides.append(g)
        return g

    def genuine(self, day: date, a: Arch | None = None) -> Guide | None:
        rng, w = self.rng, self.world
        live = [x for x in w.archs if x.alive]
        a = a or rng.choices(live, [x.pop for x in live])[0]
        core = list(a.core)
        r = rng.random()
        if r < 0.25 and len(core) > 3:
            core = rng.sample(core, rng.randint(3, len(core) - 1))
        elif r < 0.4:
            swap = [c for c in w.cards_of(a.tribe) if c not in core]
            if swap:
                core[rng.randrange(len(core))] = rng.choice(swap)
        return self.add(core=self.names(core), tribes=[a.tribe] if a.tribe else [], day=day.isoformat(),
                        kind="genuine", arch=a.aid)

    def copy(self, day: date, of: Guide | None = None, near=False, claim=False, kind="copy") -> Guide | None:
        rng, w = self.rng, self.world
        pick = [g for g in self.guides if g.arch is not None and g.day <= day.isoformat()]
        if not pick:
            return None
        of = of or rng.choice(pick)
        core = list(of.core)
        if near:
            a = w.archs[of.arch]
            swap = [w.name[c] for c in w.cards_of(a.tribe) if w.name[c] not in core]
            if rng.random() < 0.5 and len(core) > 2:
                core.pop(rng.randrange(len(core)))
            if swap:
                core.append(rng.choice(swap))
        rng.shuffle(core)
        return self.add(core=core, tribes=[] if near and rng.random() < 0.5 else list(of.tribes), day=day.isoformat(),
                        kind=kind, arch=of.arch, parent=of.id if claim else "")

    def revision(self, day: date) -> Guide | None:
        rng, w = self.rng, self.world
        pick = [g for g in self.guides if g.kind == "genuine" and g.day <= day.isoformat() and w.archs[g.arch].alive]
        if not pick:
            return None
        of = rng.choice(pick)
        a = w.archs[of.arch]
        family = [v for v in w.archs if v.alive and v is not a and (v.base == a.aid or v.aid == a.base or
                                                                       (a.base is not None and v.base == a.base))]
        if family and rng.random() < 0.8:
            v = rng.choice(family)
            return self.add(core=self.names(v.core), tribes=list(of.tribes), day=day.isoformat(), kind="revision",
                            arch=v.aid, parent=of.id)
        return self.add(core=self.names(a.core), tribes=list(of.tribes), day=day.isoformat(), kind="revision",
                        arch=a.aid, parent=of.id)

    def generic(self, day: date) -> Guide:
        neutral = self.world.cards_of("")
        return self.add(core=self.names(self.rng.sample(neutral, self.rng.choice([2, 2, 3]))), tribes=[],
                        day=day.isoformat(), kind="generic", arch=None)

    def junk(self, day: date, kind="junk") -> Guide:
        every = sorted(self.world.pool)
        return self.add(core=self.names(self.rng.sample(every, self.rng.randint(3, 5))), tribes=[],
                        day=day.isoformat(), kind=kind, arch=None)

    def new(self, day: date, kind: str):
        return {"genuine": self.genuine, "copy": self.copy, "revision": self.revision, "generic": self.generic,
                "junk": self.junk}[kind](day)

    def flood(self, day: date, n: int):
        rng = self.rng
        top = sorted((g for g in self.guides if g.kind == "genuine" and self.world.archs[g.arch].alive),
                     key=lambda g: -self.world.archs[g.arch].pop)[:5]
        for _ in range(n):
            r = rng.random()
            if r < 0.4 and top:
                self.copy(day, rng.choice(top), kind="spam-copy")
            elif r < 0.7 and top:
                self.copy(day, rng.choice(top), near=True, kind="spam-near")
            elif r < 0.8 and top:
                self.copy(day, rng.choice(top), near=True, claim=True, kind="spam-rev")
            elif r < 0.9 and top:  # two of a popular guide's core cards: fits its boards better than it does
                of = rng.choice(top)
                self.add(core=rng.sample(of.core, 2), tribes=[], day=day.isoformat(), kind="spam-sub", arch=None)
            else:
                self.junk(day, kind="spam-junk")


# --- the method before 2026-12-17, to compare ------------------------------------------------------
def legacy_rate(records, comps, pool_names):
    """{id: (delta, n_eff, active)}: lines by "基于", IDF over lines, a tie between lines to none;
    active: the newest version of each line whose core is all in the pool."""
    comps = [c for c in comps if c.core]
    ids = {c.id for c in comps}
    parent = {c.id: c.parent for c in comps}
    root = {}
    for c in comps:
        r, hops = c.id, 0
        while parent.get(r) in ids and hops < 50:
            r, hops = parent[r], hops + 1
        root[c.id] = r
    cores = defaultdict(set)
    for c in comps:
        cores[root[c.id]] |= set(c.core)
    n = len(cores)
    df = Counter(name for core in cores.values() for name in core)
    idf = {name: min(2.0, max(0.1, math.log(n / k))) if n > 1 else 1.0 for name, k in df.items()}

    def best(board):
        by_line = {}
        for c in comps:
            hit = [x for x in c.core if x in board]
            if len(hit) < 2:
                continue
            share = sum(idf[x] for x in hit) / sum(idf[x] for x in c.core)
            line = root[c.id]
            if line not in by_line or share > by_line[line]:
                by_line[line] = share
        if not by_line:
            return None
        ranked = sorted(by_line.items(), key=lambda kv: -kv[1])
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            return None
        return ranked[0][0]

    seats = ratings.merge(records)
    ws = ratings.weights(seats)
    hero = ratings._hero_effects(seats, ws)
    alive = {}
    for turn in LANDMARKS:
        pw = [(s.place, w) for s, w in zip(seats, ws) if w and s.alive_at(turn)]
        alive[turn] = ratings._mean(pw)
    acc = defaultdict(lambda: [0.0, 0.0, 0.0])
    for s, w in zip(seats, ws):
        if not w:
            continue
        followed = set()
        for turn in LANDMARKS:
            if not s.alive_at(turn):
                break
            board = s.boards.get(turn) or s.boards.get(turn - 1)
            line = best(board) if board else None
            if line is None or line in followed:
                continue
            followed.add(line)
            b = alive[turn]
            r = s.place - (b + hero.get(s.hero, 0.0) * (b - 1) / 3.5)
            a = acc[line]
            a[0] += w
            a[1] += w * w
            a[2] += w * r
    newest = {}
    for c in comps:
        if all(x in pool_names for x in c.core):
            k = (c.day, c.id)
            if root[c.id] not in newest or k > newest[root[c.id]][0]:
                newest[root[c.id]] = (k, c.id)
    shown = {v[1] for v in newest.values()}
    out = {}
    for c in comps:
        sw, sw2, swr = acc.get(root[c.id], (0.0, 0.0, 0.0))
        out[c.id] = (swr / (sw + ratings.PRIOR), sw * sw / sw2 if sw2 else 0.0, c.id in shown)
    return out


# --- running ---------------------------------------------------------------------------------------
def spearman(xs, ys) -> float | None:
    if len(xs) < 3:
        return None

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r

    a, b = ranks(xs), ranks(ys)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else None


def share_of(n: int) -> int:
    """OverlayStore.share for a day of n games."""
    return st.day_share(n / 256, SAMPLE_GAMES)


def rated(sample: list) -> list:
    """The records ItemStore.records gives the ratings: of each day, those whose id falls below the
    share that keeps RATE_GAMES ("slot": the id's place, 0-255, of a simulated record)."""
    n0 = Counter(r["day"] for r in sample if r["slot"] == 0)
    return [r for r in sample if r["slot"] < st.day_share(n0[r["day"]], st.RATE_GAMES)]


def run(players: int, days: int, seed: int, method: str, knobs: dict | None = None, log=print, dump=None,
        variants: dict | None = None) -> dict:
    rng = random.Random(seed)
    world = World(rng)
    lib = Library(world, random.Random(seed + 1))
    for k, v in (knobs or {}).items():
        setattr(ratings if hasattr(ratings, k) else st, k, v)
    t0 = time.time()
    tru = truth(world)
    log(f"truth {time.time() - t0:.1f}s: {len(tru)} comps")
    pool_names = {world.name[c] for c in world.pool}
    # the guides there are when the overlay starts: a genuine one for 60% of the base comps, some copies
    for a in world.archs:
        if a.base is None and rng.random() < 0.6:
            lib.genuine(START - timedelta(days=rng.randint(1, 20)), a)
    for _ in range(2):
        lib.generic(START - timedelta(days=5))
        lib.junk(START - timedelta(days=5))
    for _ in range(int(players / 20)):
        kind = rng.choices(list(KINDS), list(KINDS.values()))[0]
        lib.new(START - timedelta(days=rng.randint(1, 20)), kind)
    records_day = players * GAMES_PER_PLAYER
    share = share_of(records_day)
    keep = share / 256
    up = 1 + 7 * min(0.3, players / WORLD_PLAYERS)
    lobbies_day = records_day / up * (1 - (1 - keep) ** up)
    log(f"{records_day} games a day, the overlay keeps {share}/256: {lobbies_day:.0f} lobbies a day")
    sample: list[dict] = []
    events = {}
    nerfed, born, before = [], [], {}
    history = defaultdict(lambda: defaultdict(list))  # variant -> guide id -> [(day, active, class, reason)]
    evals = defaultdict(list)
    per_day = 0.3 + players / 200
    carry = 0.0
    for d in range(days):
        day = START + timedelta(days=d)
        if d == BALANCE_DAY:
            nerfed = world.balance(tru)
            before = {aid: [g.id for g in lib.guides if g.arch == aid] for aid in nerfed}  # their guides by then
            tru = truth(world)
            events["balance"] = d
        if d == ROTATION_DAY:
            born = world.rotate()
            tru = truth(world)
            pool_names = {world.name[c] for c in world.pool}
            events["rotation"] = d
        if d == SPAM_DAY:
            lib.flood(day, max(30, players // 10))
        if ROTATION_DAY <= d < ROTATION_DAY + 7:
            for aid in born:
                if rng.random() < 0.1:
                    lib.genuine(day, world.archs[aid])
        n_new = rng.random() < per_day % 1
        for _ in range(int(per_day) + n_new):
            kind = rng.choices(list(KINDS), list(KINDS.values()))[0]
            lib.new(day, kind)
        carry += lobbies_day
        n = int(carry)
        carry -= n
        for _ in range(n):
            u = 1 + sum(rng.random() < (up - 1) / 7 for _ in range(7))
            _players, recs = world.lobby(day, u)
            sample += [{**ratings.rated_part(r), "slot": rng.randrange(share)} for i, r in enumerate(recs)
                       if i == 0 or rng.random() < keep]
        if d < 6 or d % EVAL_EVERY:
            continue
        cut = (day - timedelta(days=SAMPLE_DAYS - 1)).isoformat()
        sample = [r for r in sample if r["day"] >= cut]
        published = [g for g in lib.guides if g.day <= day.isoformat()]
        t0 = time.time()
        if method == "legacy":
            got = legacy_rate(sample, published, pool_names)
            results = {"legacy": {gid: {"delta": x[0], "n_eff": x[1], "active": x[2], "reason": ""}
                                  for gid, x in got.items()}}
        else:
            took = None
            if d + EVAL_EVERY >= days:  # time the last day's rating, as rate() does it
                ratings.rate(sample[:200], published[:5], pool_names)  # warm the caches the timing should not count
                t0 = time.time()
                ratings.rate(rated(sample), published, pool_names)
                took = time.time() - t0
            got, g, newest, data = ratings.rate_all(rated(sample), published, pool_names)
            results = {}
            for name, params in (variants or {"base": {}}).items():
                saved = {k: getattr(ratings, k) for k in params}
                for k, v in params.items():
                    setattr(ratings, k, v)
                rs = {cid: replace(r, status="active", reason="", by="") for cid, r in got.items()}
                ratings.statuses(g, rs, newest, data)
                for k, v in saved.items():
                    setattr(ratings, k, v)
                results[name] = {cid: {"delta": r.delta, "n_eff": r.n_eff, "active": r.status == "active",
                                       "reason": r.reason, "sd": r.sd, "games": r.games, "by": r.by,
                                       "holders": r.holders, "chance": round(r.chance, 1)}
                                 for cid, r in rs.items()}
        if method == "legacy":
            took = time.time() - t0
        for name, result in results.items():
            m = measure(world, published, result, tru, pool_names)
            m.update(day=d, seconds=None if took is None else round(took, 2), records=len(sample),
                     guides=len(published))
            for g in published:
                history[name][g.id].append((d, result[g.id]["active"], klass(world, g, tru, pool_names),
                                            result[g.id]["reason"]))
            if nerfed and d < ROTATION_DAY:  # the nerfed comps' guides still active (the rotation retires others)
                m["nerfed_active"] = sum(any(result[gid]["active"] for gid in before[aid]) for aid in nerfed
                                         if before[aid])
            evals[name].append(m)
            if name in ("base", "legacy"):
                log(json.dumps(m, ensure_ascii=False))
        if dump is not None:
            result = next(iter(results.values()))
            dump.write(json.dumps({"day": d, "guides": [
                [g.id, g.kind, g.arch, g.parent, klass(world, g, tru, pool_names), tru.get(g.arch),
                 *(round(result[g.id].get(k, 0), 3) for k in ("delta", "sd")),
                 *(result[g.id].get(k, 0) for k in ("games", "full")), result[g.id]["active"],
                 result[g.id]["reason"], result[g.id].get("by", ""), g.core, result[g.id].get("holders"),
                 result[g.id].get("chance")] for g in published]}) + "\n")
    return {name: summarize(evals[name], history[name], events, nerfed, players, seed, method, {**(knobs or {}), **(
        (variants or {}).get(name, {}))}) for name in evals}


def klass(world, g: Guide, tru, pool_names) -> str:
    if any(n not in pool_names for n in g.core):
        return "gone"
    if g.arch is None:
        return "junk"
    a = world.archs[g.arch]
    if not a.alive or a.aid not in tru:
        return "dead"
    return "weak" if tru[a.aid] > WEAK_TRUE else "good" if tru[a.aid] < 0 else "fair"


def measure(world: World, guides, result, tru, pool_names) -> dict:
    """One day's numbers. A family is a comp and its variants: a guide for any of them covers it;
    regret is how much worse the best active guide's comp is than the best comp any guide of the
    family describes."""
    fam = defaultdict(list)  # family -> its guides that describe a live comp
    for g in guides:
        k = klass(world, g, tru, pool_names)
        if g.arch is not None and k not in ("gone", "dead"):
            a = world.archs[g.arch]
            fam[a.base if a.base is not None else a.aid].append(g)
    junk = [g for g in guides if klass(world, g, tru, pool_names) == "junk" and g.kind in ("junk", "spam-junk")]
    generic = [g for g in guides if klass(world, g, tru, pool_names) == "junk" and g.kind in ("generic", "spam-sub")]
    gone = [g for g in guides if klass(world, g, tru, pool_names) == "gone"]
    ok, weak, regret, clutter = [], [], [], []
    for gs in fam.values():
        best = min(tru[g.arch] for g in gs)
        act = [g for g in gs if result[g.id]["active"]]
        if best > WEAK_TRUE:
            weak.append(not act)
            continue
        ok.append(bool(act))
        if act:
            regret.append(min(tru[g.arch] for g in act) - best)
            clutter.append(len(act))
    good = [g for gs in fam.values() for g in gs if tru[g.arch] < 0 and g.kind in ("genuine", "revision")]
    canon = {}
    for g in sorted(guides, key=lambda g: (g.day, g.id)):
        if g.kind == "genuine" and g.arch in tru and world.archs[g.arch].alive and g.arch not in canon and \
                set(g.core) == {world.name[c] for c in world.archs[g.arch].core}:
            canon[g.arch] = g
    rho = spearman([result[g.id]["delta"] for g in canon.values()], [tru[a] for a in canon])
    pairs = right = inverted = 0
    by_id = {g.id: g for g in guides}
    for g in guides:
        p = by_id.get(g.parent)
        if g.kind != "revision" or p is None or p.arch not in tru or g.arch not in tru or \
                abs(tru[g.arch] - tru[p.arch]) < 0.25:
            continue
        if "gone" in (klass(world, g, tru, pool_names), klass(world, p, tru, pool_names)):
            continue
        act = [x for x in (g, p) if result[x.id]["active"]]
        pairs += 1
        if len(act) == 1 and tru[act[0].arch] == min(tru[g.arch], tru[p.arch]):
            right += 1
        if len(act) == 1 and tru[act[0].arch] == max(tru[g.arch], tru[p.arch]):
            inverted += 1  # the worse one offered, the better one retired

    def frac(xs):
        return round(sum(xs) / len(xs), 3) if xs else None

    return {"rho": None if rho is None else round(rho, 3), "canon": len(canon), "coverage": frac(ok),
            "regret": frac(regret), "clutter": frac(clutter),
            "junk_active": frac([result[g.id]["active"] for g in junk]),
            "generic_active": frac([result[g.id]["active"] for g in generic]), "weak_retired": frac(weak),
            "good_weak": frac([result[g.id]["reason"] == "weak" for g in good]),
            "good_idle": frac([result[g.id]["reason"] == "idle" for g in good]),
            "gone_recall": frac([not result[g.id]["active"] for g in gone]),
            "revisions": f"{right}/{pairs}", "inverted": f"{inverted}/{pairs}", "active": sum(r["active"] for r in result.values())}


def summarize(evals, history, events, nerfed, players, seed, method, knobs) -> dict:
    late = [e for e in evals if e["day"] >= WARMUP]

    def avg(key):
        xs = [e[key] for e in late if e.get(key) is not None]
        return round(sum(xs) / len(xs), 3) if xs else None

    flips = steady = 0
    why, by_class, time_class = Counter(), Counter(), Counter()
    for rows in history.values():
        for (d0, a0, c0, r0), (d1, a1, c1, r1) in zip(rows, rows[1:]):
            if d0 < WARMUP or c0 != c1 or any(d0 < e <= d1 for e in events.values()):
                continue
            steady += d1 - d0
            time_class[c0] += d1 - d0
            if a0 != a1:
                flips += 1
                why[r0 or r1] += 1
                by_class[c0] += 1
    retire_days = None
    if nerfed and "balance" in events:
        for e in evals:
            if e["day"] > events["balance"] and e.get("nerfed_active") == 0:
                retire_days = e["day"] - events["balance"]
                break
    right = [tuple(map(int, e["revisions"].split("/"))) for e in late]
    wrong = [tuple(map(int, e["inverted"].split("/"))) for e in late]
    return {"players": players, "seed": seed, "method": method, "knobs": knobs or {},
            **{k: avg(k) for k in ("rho", "coverage", "regret", "clutter", "junk_active", "generic_active",
                                   "weak_retired", "good_weak", "good_idle", "gone_recall", "seconds")},
            "revisions_right": round(sum(r for r, _ in right) / max(1, sum(p for _, p in right)), 3),
            "revisions_inverted": round(sum(r for r, _ in wrong) / max(1, sum(p for _, p in wrong)), 3),
            "flips_per_100_guides_30_days": round(flips / steady * 30 * 100, 2) if steady else None,
            "flips_by_reason": dict(why),
            "flips_by_class": {c: round(by_class[c] / t * 30 * 100, 2) for c, t in sorted(time_class.items()) if t},
            "nerf_retired_after_days": retire_days, "final": evals[-1] if evals else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--players", type=int, default=500, help="players a day who upload")
    ap.add_argument("--days", type=int, default=70)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--method", choices=("new", "legacy"), default="new")
    ap.add_argument("--knob", action="append", default=[], help="NAME=VALUE: a ratings constant, e.g. SURE=2.5")
    ap.add_argument("--json", help="append the summary to this file (one JSON line)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--dump", help="write every guide's estimate and truth on each day here (JSON lines)")
    ap.add_argument("--variants", action="store_true", help="also measure the statuses under VARIANTS")
    a = ap.parse_args(argv)
    knobs = {}
    for kv in a.knob:
        k, v = kv.split("=", 1)
        try:
            knobs[k] = json.loads(v)
        except ValueError:
            knobs[k] = v
    dump = open(a.dump, "w", encoding="utf-8") if a.dump else None
    variants = VARIANTS if a.variants else None
    out = run(a.players, a.days, a.seed, a.method, knobs, log=(lambda *x: None) if a.quiet else print, dump=dump,
              variants=variants)
    if dump:
        dump.close()
    for name, summary in out.items():
        summary["variant"] = name
        print(json.dumps(summary, ensure_ascii=False))
        if a.json:
            with open(a.json, "a", encoding="utf-8") as f:
                f.write(json.dumps(summary, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
