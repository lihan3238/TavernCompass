"""Everything between the log and the windows: feeds log lines to the tracker, records finished
games, and decides what each window shows (as panels.base.Panel data)."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime

from . import cards, sim
from . import events as ev
from .events import base_hero_id
from .game import Tracker
from .guides import GuideBook
from .hdt import HdtResults
from .share import lobby_id
from .panels import base, between, hero, ingame, lobby, tiers
from .store import Store


class Session:
    """Everything except drawing: feeds log lines, records games, decides the panel."""

    RATING_WAIT = 600  # seconds to wait for a game's rating (from memory, or written by HDT)

    SCREEN_WAIT = 90  # seconds a combat's view is held at most (the longest animation seen: 45 s)

    GUIDE_CHECK = 10.0  # seconds between looks at the guides folder (edited by hand, rarely)

    def __init__(self, store: Store, stats, record=True, trace_path=None, problem=None, hdt: HdtResults | None = None,
                 guides: GuideBook | None = None, odds=None, memory=None, advisor=None, planner=None, keeper=None,
                 notice=()):
        self.tracker = Tracker()
        self.keeper = keeper  # gamelog.Keeper, or None: finished games' logs are not kept
        self.memory = memory  # memory.Watcher, or None: not reading the game's memory
        self._memory_games: dict[int, str] = {}  # GameState address -> seed of the game it belongs to
        self._memory_problem = False  # its problem written to error.log
        self.odds = odds  # sim.OddsWorker, or None: no simulator
        self._odds_key = None  # the board pair being simulated for the shop phase
        self._odds_shown = None  # (sim.Odds, turn the opponent's board was seen)
        self._odds_seen = 0
        self.advisor = advisor  # sim.AdviceWorker, or None: no network beside bgsim
        self.advise_on = True  # the player wants the advice (config "advise")
        self._advice_key = None  # the recruit snapshot asked about
        self._advice = None  # (the advisor's answer, fresh): fresh False while a newer one is coming
        self.planner = planner  # sim.PlanWorker, or None: the guides fill the right strip
        self.plan_on = True  # the player wants the plan in the guide's place (config "plan")
        self._plan_key = None  # what the last plan request was made for (see _request_plan)
        self._plan_seen = None  # the recruit snapshot at the last poll, until it is asked about
        self._plans = []  # (key, answer) of the last two plans: a combat on screen shows the one before
        self._plan_taken = None  # the planner's last answer, once handled (it keeps returning it)
        self.guides = guides
        self._guides_checked = 0.0
        if guides is not None:
            guides.refresh()
        self.store = store
        self.stats = stats
        self.record = record
        self.hdt = hdt
        self.problem = problem
        self.notice = list(notice)  # one-time hints on the idle panel, gone when a game starts
        self.live = False  # False while catching up on the existing log at start
        self._pending: dict[str, tuple] = {}  # seed -> (game, give-up time): rating not known yet
        self._shown_end = None  # the game whose end panel is showing
        # While the client animates a combat (GameState is 12-45 s ahead), the panels show the game
        # as it was when the combat started, with odds for that combat.
        self._held = None  # BgGame copy at combat start, or None: the screen is up to date
        self._held_tag = 0  # GameEntity TURN of that combat
        self._held_since = 0.0
        self._fight_key = None  # odds request for the combat being animated
        self._fight_odds = None  # sim.Odds for it, once known
        self._guide_pin: str | None = None  # Comp.key of the comp the player picked this game
        self._guide_list = False  # listing every comp that fits, to pick one
        # Without a pinned comp, with the plan: "free", the network's own way, or "auto", the comp
        # the closest comp that fits, until the plans, added up over the game, find another of the
        # AUTO_CANDIDATES closest better by AUTO_SE standard errors (_auto_pick).
        self.guide_mode = "free"
        self._auto: tuple | None = None  # (game seed, Comp.key) the auto mode follows
        self._auto_seen: tuple | None = None  # (game seed, {Comp.key: [rollouts, sum, sum of squares]})
        self._game_shown: str | None = None  # seed of the past game whose final board is spelled out
        if hdt is not None:
            hdt.refresh()
        self.panel = self._waiting()
        self.dirty = True
        self.lobby_panel: base.Panel | None = None  # the second window: every opponent
        self._seat_shown: int | None = None  # seat whose board the lobby spells out (None: next opponent)
        self.lobby_dirty = False
        # The in-game panels besides the main one (the left strip): the guide (right strip) and the
        # banner at the top centre (combat odds while a combat is animated, a lethal warning in the
        # shop phase). None outside a game.
        self.guide_panel: base.Panel | None = None
        self.guide_dirty = False
        self._guide_traced = None  # (comp line, lit cards) last written to the trace
        self.banner_panel: base.Panel | None = None
        self.banner_dirty = False
        self.odds_strip = True  # the player wants the combat odds in the banner
        # Labels put on the game itself: ("shop", slot, slots, text) on a shop card the guide
        # needs, ("hero", option, options, text) on a hero a guide recommends.
        self.marks: list = []
        self.marks_dirty = False
        self.hover_panel: base.Panel | None = None  # the board of the leaderboard portrait under the mouse
        self.hover_dirty = False
        self.tiers_panel: base.Panel | None = None  # the third window: the shop pool by tier
        self.tiers_dirty = False
        self._tier_shown: int | None = None  # tier picked with a click; None follows the tavern tier
        self.trace = open(trace_path, "a", encoding="utf-8") if trace_path else None
        self._catchup = {"started": time.monotonic(), "lines": 0}

    def set_log_path(self, path):
        """The tail opened a new log: a new client launch (path None until its Power.log exists)."""
        self.tracker.set_log_path(path)
        g = self.tracker.game
        if g is not None and g.interrupted and not g.finished:
            self._held = None  # no animation will come
            self._set_side(None, None)
            self._set_lobby(None, None, "Interrupted")
            self._show(between.interrupted(g), None, "Interrupted")

    def feed(self, lines) -> None:
        if not self.live:
            self._catchup["lines"] += len(lines)
        if self.keeper is not None:
            self.keeper.add(lines)
        mode = self.tracker.other_mode
        for e in self.tracker.feed_lines(lines):
            self._handle(e)
        if self.tracker.other_mode != mode and self.live:
            self._trace({"event": "OtherMode", "mode": self.tracker.other_mode})  # None: back to Battlegrounds
        self._request_advice()
        self._request_plan()

    def close(self) -> None:
        for e in self.tracker.close():
            self._handle(e)

    def tick(self) -> None:
        """Periodic work outside the log: ratings that HDT writes after a game ends, edited guides."""
        now = time.monotonic()
        if self.guides is not None and now - self._guides_checked > self.GUIDE_CHECK:
            self._guides_checked = now
            if self.guides.refresh():
                self.refresh()
        if self._held is not None and now - self._held_since > self.SCREEN_WAIT:
            self._release("ScreenTimeout")  # the animation clock stopped (no PowerTaskList lines?)
        if self.odds is not None:
            done = self.odds.result()
            if done is not None and done[0] == self._odds_key and done[1] is not None \
                    and (self._odds_shown is None or self._odds_shown[0] != done[1]):
                self._odds_shown = (done[1], self._odds_seen)
                self.refresh()
            if done is not None and done[0] == self._fight_key and done[1] is not None and self._fight_odds != done[1]:
                self._fight_odds = o = done[1]
                g = self.tracker.game
                c = g.combats.get(self._held.turn) if g is not None and self._held is not None else None
                if c is not None:  # kept with the combat: the review shows it, the database keeps it
                    c["odds"] = {"win": round(o.win, 3), "tie": round(o.tie, 3), "loss": round(o.loss, 3)}
                self.refresh()
        if self.advisor is not None:
            done = self.advisor.result()
            if done is not None and done[0] == self._advice_key and self._advice != (done[1], True):
                self._advice = (done[1], True)
                self.refresh()
        if self.planner is not None:
            done = self.planner.result()
            if done is not None and done[1] is not None and done is not self._plan_taken:
                self._plan_taken = done
                if "plans" in done[1]:  # the auto mode's comps compared: the one it follows from now on
                    done = (done[0], self._auto_pick(done[0], done[1]["plans"]))
                    self._request_advice()
                self._plans = self._plans[-1:] + [done]
                a = done[1]
                self._trace({"event": "Plan", "seed": done[0][0], "turn": done[0][1], "places": a.get("places"),
                             "top4": a.get("top4"), "core": a.get("core"), "tribes": a.get("tribes"),
                             "complete": a.get("complete"), "ms": a.get("ms")})  # for evaluation, not shown
                self.refresh()
        if self.memory is not None:
            self._read_memory()
        if not self._pending:
            return
        if self.hdt is not None:
            self.hdt.refresh()  # a stat() call unless the file changed
        now = time.time()
        for seed, (g, give_up) in list(self._pending.items()):
            h = self.hdt.find([g.started_at, *g.reconnected_at], g.hero_card) if self.hdt is not None else None
            if h is not None and h.rating is not None and h.rating_after is not None:
                self.store.set_rating(seed, h.rating, h.rating_after)
                del self._pending[seed]
                if self._shown_end is g:
                    self._show_end(g)
            elif now > give_up:
                del self._pending[seed]

    def _read_memory(self):
        """What the game's memory adds to the log: the lobby's five tribes, and a finished game's
        rating. A reading belongs to the game live when its GameState was first seen (a new one each
        game and reconnect); tribes the cards rule out are not taken."""
        if self.memory.problem and not self._memory_problem:
            self._memory_problem = True  # once: the offsets of this Hearthstone build no longer fit
            print("reading game memory: " + self.memory.problem, file=sys.stderr)
        r = self.memory.latest()
        if r is None:
            return
        g = self.tracker.game
        seed = self._memory_games.get(r.game)
        if seed is None:
            if not self.live or g is None or g.finished:
                return
            seed = self._memory_games[r.game] = g.game_seed
        if r.tribes and g is not None and g.game_seed == seed and not g.finished \
                and not set(r.tribes) <= g.confirmed_races and g.confirmed_races <= set(r.tribes):
            g.confirmed_races |= set(r.tribes)
            if self._held is not None:
                self._held.confirmed_races |= set(r.tribes)
            self._trace({"event": "MemoryTribes", "seed": seed, "tribes": list(r.tribes)})
            self.refresh()
            self._update_tiers()
        if r.rating is not None and seed in self._pending:
            self.store.set_rating(seed, *r.rating)
            self._trace({"event": "MemoryRating", "seed": seed, "rating": list(r.rating)})
            g, _ = self._pending.pop(seed)
            if self._shown_end is g:
                self._show_end(g)

    def _waiting(self):
        rating = self.hdt.latest_rating() if self.hdt else None
        if rating is None and self.memory is not None:
            rating = next(iter(self.store.ratings(1)), None)
        return between.waiting(self.stats.status(), self.problem, rating, self.guides,
                               self.store.session(time.time()), self.store.ratings(20), self._game_shown, self.notice)

    def _matches(self, g):
        if self.guides is None:
            return []
        lobby = g.lobby_races
        absent = set(cards.lobby_tribes()) - set(lobby) if len(lobby) >= 5 else ()  # not before all five are in
        return self.guides.matches(lobby, g.owned, limit=None, pinned=self._guide_pin, absent=absent)

    def refresh(self):
        """Odds came in, a click, a setting, an edited guide: rebuild what is on screen now."""
        g = self.tracker.game
        if self._held is not None:
            p = self._fight_panel()
        elif self.panel.kind == "waiting" and (g is None or g.finished):
            p = self._waiting()
        elif self.panel.kind == "ingame" and g is not None:
            p = self._in_game(g)
        elif self.panel.kind == "heroes" and g is not None and g.hero_offer:
            p = self._hero_panel(g)
        elif self.panel.kind == "end" and self._shown_end is not None:
            p = self._end_panel(self._shown_end)
        else:
            return
        if p != self.panel:
            self.panel, self.dirty = p, True
            if self.live:
                self._trace_panel(None, "Redraw")  # odds came in, a click, an edited guide

    def _in_game(self, g):
        """The shop phase: the left strip (returned), the guide (or the plan) and the banner."""
        self._request_odds(g)
        odds = self._odds_shown if self.odds is not None and self._odds_key is not None else None
        guide, marks, follow = self._guide(g)
        self._set_side(guide, ingame.banner(g, odds=odds))
        buy = ingame.advice_marks(g, self._advice)
        taken = {m[0] for m in buy}
        self._set_marks([("shop", *m) for m in buy + [m for m in marks if m[0] not in taken]])
        return ingame.left_block(g, ingame.fresh(g, odds), comp=follow, advice=self._advice)

    def _guide(self, g):
        """The right strip, the shop marks that go with it, and the comp followed: this game's plan
        when the network is there and the player wants it (until it fails), else the closest
        hand-written comp."""
        if self._planning(g):
            plan, follow = self._plan_of(g), self._follow(g)
            mode = self._mode_key() if self._guide_pin is None else "pin"
            return (ingame.plan_block(g, plan, self._matches(g), mode, self._guide_list, follow),
                    ingame.plan_marks(g, plan, follow),
                    follow if follow is not None else ingame.plan_comp(plan) if plan is not None else None)
        matches = self._matches(g)
        top = matches[0] if matches else None
        follow = top.comp if top is not None and (top.have or top.comp.key == self._guide_pin) else None
        return (ingame.guide_block(g, matches, (self._guide_pin, self._guide_list)),
                ingame.shop_marks(g, matches, self._guide_pin), follow)

    def _planning(self, g) -> bool:
        """The plan fills the right strip (until bgsim fails)."""
        return (self.planner is not None and self.plan_on
                and (self._plan_of(g) is not None or not self.planner.error))

    def _mode_key(self) -> str:
        """What the plan is made for: the pinned comp's key, "auto" or "free"."""
        return self._guide_pin if self._guide_pin is not None else self.guide_mode

    def _plan_of(self, g):
        """The latest plan made for this game by its turn and for the mode now: a combat still on
        screen does not show the plan made after it (from the health it left)."""
        mode = self._mode_key()
        return next((answer for key, answer in reversed(self._plans)
                     if key[0] == g.game_seed and key[1] <= g.turn and key[4] == mode), None)

    AUTO_CANDIDATES = 3
    # One plan of 8 rollouts a comp leaves the difference of two comps' mean placements a standard
    # error of about 1.2 places: picked by it, the comp was a different one with each seed (the
    # turn-7 fixture, 8 seeds, 2026-12-22). So the closest comp stays, unless another, by all the
    # rollouts of the game so far, places this many standard errors better.
    AUTO_SE = 2.0

    def _follow(self, g):
        """The comp the advice and the plan follow: the pinned one, the auto mode's pick, or None
        (the network's own way; without the plan, the guides' closest comp shows as before)."""
        if self._guide_pin is not None:
            return next((m.comp for m in self._matches(g) if m.comp.key == self._guide_pin), None)
        if self.guide_mode == "auto" and self._auto is not None and self._auto[0] == g.game_seed:
            return next((m.comp for m in self._matches(g) if m.comp.key == self._auto[1]), None)
        return None

    def _auto_candidates(self, g) -> list:
        """The comps the auto mode compares: the closest that fit this lobby, and the one it follows."""
        ms = self._matches(g)[:self.AUTO_CANDIDATES]
        now = self._follow(g)
        if now is not None and all(m.comp.key != now.key for m in ms):
            ms = ms[:-1] + [m for m in self._matches(g) if m.comp.key == now.key]
        return [m.comp for m in ms]

    def _auto_pick(self, key, plans: list) -> dict:
        """The auto mode's comp from its plans (key[5]: their comps' keys, the closest first): the
        closest, unless another's mean placement over all its rollouts this game is AUTO_SE
        standard errors better. Returns that comp's plan."""
        if self._auto_seen is None or self._auto_seen[0] != key[0]:
            self._auto_seen = (key[0], {})
        seen = self._auto_seen[1]
        keys = key[5]
        for k, p in zip(keys, plans):
            n, places = p.get("n") or 0, p.get("places")
            if n and places:
                s = seen.setdefault(k, [0, 0.0, 0.0])
                s[0] += n
                s[1] += n * sum((i + 1) * x for i, x in enumerate(places))
                s[2] += n * sum((i + 1) ** 2 * x for i, x in enumerate(places))

        def mean_var(k):  # the mean placement and its variance
            n, a, b = seen[k]
            m = a / n
            return m, max(b / n - m * m, 0.0) / n
        pick = keys[0]
        known = [k for k in keys if k in seen]
        if keys[0] in seen:
            best = min(known, key=lambda k: mean_var(k)[0])
            (m0, v0), (m1, v1) = mean_var(keys[0]), mean_var(best)
            if m0 - m1 > self.AUTO_SE * (v0 + v1) ** 0.5:
                pick = best
        self._auto = (key[0], pick)
        self._trace({"event": "AutoComp", "seed": key[0], "turn": key[1], "comps": list(keys),
                     "means": [round(mean_var(k)[0], 2) if k in seen else None for k in keys],
                     "rollouts": [seen[k][0] if k in seen else 0 for k in keys], "chosen": pick})
        return plans[keys.index(pick)]

    def _set_marks(self, marks: list):
        if marks != self.marks:
            self.marks, self.marks_dirty = marks, True

    def _set_side(self, guide, banner):
        if guide != self.guide_panel:
            self.guide_panel, self.guide_dirty = guide, True
            self._trace_guide(guide)
        if banner != self.banner_panel:
            self.banner_panel, self.banner_dirty = banner, True
            g = self.tracker.game
            if self.live and banner is not None and g is not None:
                self._trace({"event": "FightStrip" if banner.kind == "fight" else "Banner", "seed": g.game_seed,
                             "logged_at": self.tracker.parser.clock, "fight": banner.text()})

    def _request_odds(self, g):
        """Shop phase: simulate our board against the next opponent's last seen board (however old:
        the panels decide what an old board's odds may say, see ingame.SIM_MAX_AGE)."""
        if self.odds is None or g.duos:  # the simulation fights one board against one, not two teams
            self._odds_key = self._odds_shown = None
            return
        last = g.opponent_side(g.next_opponent) \
            if (self.live and not g.finished and not g.won_already and g.shop and g.my_side) else None
        if last is None:
            self._odds_key = self._odds_shown = None
            return
        them, seen = last
        o = g.opponents.get(g.next_opponent)
        ghost = bool(o and o.dead_turn is not None)
        key = json.dumps([g.my_side, them, g.damage_cap, ghost], sort_keys=True)
        if key != self._odds_key:
            if self._odds_shown is not None and seen != self._odds_seen:
                self._odds_shown = None  # another opponent: the old odds mean nothing
            self._odds_key, self._odds_seen = key, seen
            self.odds.want(key, g.my_side, them, g.damage_cap, ghost, g.turn)

    def set_advise(self, on: bool):
        self.advise_on = on
        self._request_advice()

    def _request_advice(self):
        """Ask the advisor about the shop phase as it is now (the screen may still show a combat:
        the answer then waits for it, see _fight_panel)."""
        on = self.advisor is not None and self.advise_on and self.live
        snap = self.tracker.recruit_snapshot() if on else None
        if snap is None:
            if self._advice_key is not None:
                self._advice_key = self._advice = None
                self.refresh()
            return
        comp = sim.comp_request(self._follow(self.tracker.game))
        key = json.dumps([snap, comp], sort_keys=True)
        if key != self._advice_key:
            self._advice_key = key
            self.advisor.want(key, (snap, comp))
            if self._advice is not None and self._advice[1]:
                self._advice = (self._advice[0], False)
                self.refresh()

    def set_plan(self, on: bool):
        self.plan_on = on
        self._request_plan()
        self.refresh()

    def _request_plan(self):
        """Ask for this game's plan once a turn, as soon as the log is in its shop phase (12-45 s
        before the screen, which still animates the combat), and again if the hero or the known
        tribes change. The phase begins with a burst of lines a poll can split (Gold, then the
        Tavern card by card, over up to 0.6 s): asked once the Tavern is there and the snapshot is
        the same as at the poll before."""
        g = self.tracker.game
        if (self.planner is None or not self.plan_on or not self.live or g is None or g.finished or g.won_already
                or not g.hero_card):
            return
        mode = self._mode_key()
        comps = self._auto_candidates(g) if self._guide_pin is None and mode == "auto" else None
        if comps == []:  # no comp fits: the network's own way
            comps = None
        key = (g.game_seed, g.turn, g.hero_card, tuple(sorted(g.confirmed_races | g.declared_races)), mode,
               tuple(c.key for c in comps) if comps else ())
        if key == self._plan_key:
            return
        snap = self.tracker.recruit_snapshot()
        seen = json.dumps(snap, sort_keys=True) if snap is not None and snap["shop"] else None
        if seen is not None and seen == self._plan_seen:
            self._plan_key = key
            follow = [sim.comp_request(c) for c in comps] if comps else sim.comp_request(self._follow(g))
            self.planner.want(key, (snap, follow))
        self._plan_seen = seen

    def _fight_panel(self):
        """A combat being animated: the game as it began, its odds in the banner."""
        g = self._held
        pending = self._fight_key is not None and self._fight_odds is None
        self._set_side(self._guide(g)[0],
                       ingame.banner(g, in_fight=True, fight_odds=self._fight_odds, fight_pending=pending,
                                     strip=self.odds_strip and self.odds is not None))
        self._set_marks([])  # no shop in a combat
        return ingame.left_block(g, in_fight=True)

    def _hold(self, g):
        """A combat starts (g: the game at that moment): show it so until the client has animated it."""
        self._held, self._held_tag, self._held_since = g, 2 * g.turn, time.monotonic()  # combat TURN tag
        self._fight_odds = self._fight_key = None
        c = g.combats.get(g.turn)
        if self.odds is not None and c is not None and not g.won_already and not g.duos:
            self._fight_key = json.dumps(["fight", g.game_seed, g.turn])
            self.odds.want(self._fight_key, c["sides"][0], c["sides"][1], c["cap"], c["ghost"], c["turn"])
        self._show(self._fight_panel(), lobby.lobby(self._held, None), "CombatStarted")

    def _release(self, name: str = "ScreenCaughtUp"):
        """The screen has caught up with the log (or we gave up waiting): show the present."""
        self._held = None
        self._set_side(None, None)
        g = self.tracker.game
        if g is None:
            return
        self._seat_shown = None
        if g.finished:
            self._shown_end = g
            self._show(self._end_panel(g), between.review(g), "GameEnded")
        else:
            self._show(self._in_game(g) if g.hero_card else self.panel, lobby.lobby(g, None), name)

    def _show(self, panel, lobby, name: str):
        if panel.kind != "ingame":
            self._set_side(None, None)
            self._set_marks([])
        self._set_lobby(lobby, None, name)
        self._update_tiers()
        if panel != self.panel:
            self.panel, self.dirty = panel, True
            if self.live:
                self._trace_panel(None, name)

    def _end_panel(self, g):
        rating = self.store.rating_of(g.game_seed) if g.completed and not g.spectated else None
        session = [] if g.spectated else self.store.session(time.time())
        return between.game_end(g, rating, session, self._game_shown)

    def _hero_panel(self, g):
        offer = g.hero_offer
        ids = [c for c, _ in offer.options]
        guided = self.guides.for_heroes({base_hero_id(c) for c in ids}) if self.guides is not None else {}
        self._set_marks([("hero", *m) for m in hero.hero_marks(offer, guided)])
        p = hero.hero_offer(offer, self.stats.hero_stats(ids), self.stats.status(), base.races_text(g), guided,
                            base.race_tabs(g, choosing=True))
        p.title = base.watched(p.title, g)
        return p

    def _show_end(self, g):
        self.panel = self._end_panel(g)
        self.dirty = True
        if self.live:
            self._trace_panel(None)

    def away(self) -> bool:
        """The client plays another mode (not Battlegrounds): our windows stay hidden."""
        return self.tracker.other_mode is not None

    def idle(self) -> bool:
        """No game is going on (or the screen still showing one): the overlay may restart."""
        g = self.tracker.game
        return self.live and self._held is None and (g is None or g.finished or g.interrupted)

    def caught_up(self) -> None:
        if self.live:
            return
        self.live = True
        self._trace({"event": "CaughtUp", "lines": self._catchup["lines"],
                     "secs": round(time.monotonic() - self._catchup["started"], 3)})
        self._trace_panel(None)
        self._request_advice()
        self._request_plan()

    # --- events -> panels ---------------------------------------------------------------
    def _handle(self, e: ev.Event):
        g = e.game
        if isinstance(e, ev.ScreenChanged):
            if self._held is not None and not self.tracker.screen_behind(self._held_tag):
                self._release()
            return
        if self._held is not None and isinstance(e, ev.GameStarted):
            self._release()
        if isinstance(e, ev.CombatStarted) and self.live and self.tracker.screen_turn is not None \
                and e.at_start is not None:
            self._hold(e.at_start)
            return
        if self._held is not None:  # the screen still shows the combat: record, show later
            if isinstance(e, ev.GameEnded):
                self._record(g)
            return
        if isinstance(e, ev.GameStarted):
            self.notice = []
            p = base.Panel("waiting", "观战 新对局" if g.spectated else "新对局",
                           rows=[[base.Cell("等待选择英雄…")]] + ([[base.Cell("别人的对局，不记录战绩", "dim")]] if g.spectated else []))
        elif isinstance(e, ev.HeroOffered) or (isinstance(e, ev.RacesChanged) and not g.hero_card and g.hero_offer):
            p = self._hero_panel(g)
        elif isinstance(e, ev.GameEnded):
            self._record(g)
            self._shown_end = g
            p = self._end_panel(g)
        elif g.hero_card:  # picks, choices, turn, tier, tribes: the in-game summary
            p = self._in_game(g)
        else:
            if isinstance(e, ev.GameStarted):
                self._set_lobby(None, e)
            self._update_tiers()
            return
        if not isinstance(e, ev.GameEnded):
            self._shown_end = None
        if isinstance(e, (ev.GameStarted, ev.TurnChanged)):
            self._seat_shown = None  # back to following the next opponent
        if isinstance(e, ev.GameStarted):
            self._guide_pin, self._guide_list, self._auto = None, False, None
        self._set_lobby(lobby.lobby(g, self._seat_shown) or (between.review(g) if g.finished else None), e)
        if isinstance(e, (ev.GameStarted, ev.TierChanged)):
            self._tier_shown = None
        self._update_tiers()
        if p.kind != "ingame":  # hero choice, waiting, the end: no guide or banner
            self._set_side(None, None)
            if p.kind != "heroes":
                self._set_marks([])
        if p == self.panel:  # e.g. a choice picked: nothing on screen changes, so don't redraw
            return
        self.panel, self.dirty = p, True
        if self.live:
            self._trace_panel(e)

    def _record(self, g):
        if self.record and g.completed and not g.spectated:
            self.store.record(g)
            if self.keeper is not None:
                self.keeper.keep(g.game_seed, lobby_id(g.game_seed))
            if (self.hdt is not None or self.memory is not None) and self.store.rating_of(g.game_seed) == (None, None):
                self._pending[g.game_seed] = (g, time.time() + self.RATING_WAIT)

    def action(self, name: str) -> None:
        """A click on a panel cell (Cell.action)."""
        if name.startswith("seat:") and name[5:].isdigit():
            g = self._shown_game()
            seat = int(name[5:])
            current = self._seat_shown if self._seat_shown is not None else (g.next_opponent if g else None)
            self._seat_shown = 0 if seat == current else seat
            if g is not None:
                self._set_lobby(lobby.lobby(g, self._seat_shown) or (between.review(g) if g.finished else None), None)
        elif name.startswith("race:"):  # a tribe clicked in (or out) from the hero choice screen
            g = self.tracker.game
            r = name[5:]
            if g is None or g.finished or r in g.confirmed_races:
                return
            g.declared_races ^= {r}
            if self._held is not None:
                self._held.declared_races ^= {r}
            self.refresh()
            self._update_tiers()
        elif name == "guide:list":
            self._guide_list = not self._guide_list
            self.refresh()
        elif name.startswith("guide:pick:") or name in ("guide:auto", "guide:free"):
            key = name[11:] if name.startswith("guide:pick:") else None
            self._guide_pin = None if key == self._guide_pin else key
            if key is None:
                self.guide_mode = name[6:]
            self._guide_list = False
            self._request_plan()
            self._request_advice()
            self.refresh()
        elif name.startswith("game:"):  # a game of the session: its final board, or fold it
            self._game_shown = None if self._game_shown == name[5:] else name[5:]
            self.refresh()
        elif name.startswith("tier:") and name[5:].isdigit():
            g = self.tracker.game
            t = int(name[5:])
            self._tier_shown = None if g is not None and t == g.tier else t
            self._update_tiers()

    def _shown_game(self):
        """The game as the screen shows it: the copy held while a combat animates, else the tracker's."""
        return self._held if self._held is not None else self.tracker.game

    def hover(self, slot: int | None) -> None:
        """The mouse is over a leaderboard portrait (slot 0 is first place), or over none."""
        g = self._shown_game()
        seat = lobby.seat_at(g, slot) if g is not None and slot is not None and self.live and not g.interrupted \
            and not g.duos else None  # duos draw teams
        p = lobby.seat_card(g, seat) if seat is not None else None
        if p != self.hover_panel:
            self.hover_panel, self.hover_dirty = p, True

    def _update_tiers(self):
        g = self._shown_game()
        p = None
        if g is not None and g.hero_card and not g.finished and not g.interrupted:
            p = tiers.tier_table(g, self._tier_shown or g.tier)
        if p != self.tiers_panel:
            self.tiers_panel, self.tiers_dirty = p, True

    def _set_lobby(self, p, e, name: str = "Click"):
        if p == self.lobby_panel:
            return
        self.lobby_panel, self.lobby_dirty = p, True
        if self.live:
            g = e.game if e is not None else self.tracker.game
            self._trace({"event": type(e).__name__ if e is not None else name, "seed": g.game_seed if g else "",
                         "logged_at": self.tracker.parser.clock,
                         "lobby": p.text() if p else None})  # text only: it changes every combat

    def _trace(self, obj: dict):
        if self.trace:
            now = datetime.now()
            obj = {"t": now.strftime("%H:%M:%S.%f")[:-3], "live": self.live, **obj}
            self.trace.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.trace.flush()

    def _trace_guide(self, p):
        """What of the guide the player acts on: the comp line and the cards lit in its lists, by
        style (hot: a core card in the shop, gold: a support card there). Written when that changes,
        not on every redraw."""
        g = self.tracker.game
        if not self.live or g is None:
            return
        comp = " ".join(c.text for c in p.rows[0]) if p is not None and p.rows else ""
        lit: dict = {}
        for row in p.rows if p is not None else []:
            for c in row:
                for part in c.parts:
                    if part.style != c.style:
                        lit.setdefault(part.style, []).append(part.text)
        if (comp, lit) != self._guide_traced:
            self._guide_traced = (comp, lit)
            self._trace({"event": "Guide", "seed": g.game_seed, "logged_at": self.tracker.parser.clock,
                         "guide": comp, "lit": lit})

    def _trace_panel(self, e, name: str = "Current"):
        g = getattr(e, "game", None) or self.tracker.game  # an earlier game's end can come with the next one
        self._trace({"event": type(e).__name__ if e else name, "seed": g.game_seed if g else "",
                     "logged_at": getattr(getattr(e, "offer", None), "logged_at", "") or self.tracker.parser.clock,
                     "panel": self.panel.to_dict()})
