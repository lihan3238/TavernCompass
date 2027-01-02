"""Combat odds: the bgsim answer -> rates, the panel rows, the session's request flow."""
import contextlib
import copy
import io
import os
import tempfile
import unittest
from pathlib import Path

from taverncompass import events as ev
from taverncompass.panels import ingame
from taverncompass.sim import Odds, Simulator, odds, side_input, spread
from taverncompass.store import Store

from .helpers import BATTLECRUISER, BATTLECRUISER_FOLDER, HAND_SCOUT, HAND_SCOUT_FOLDER, TAVISH, TAVISH_FOLDER, replay

US = {"hero": "TB_BaconShop_HERO_42_SKIN_B", "tier": 4, "health": 5, "armor": 2,
      "minions": [{"card": "BG32_891", "atk": 6, "hp": 4, "max_hp": 4, "golden": False, "kw": {"TAUNT": 1},
                   "ench": ["X"], "data": [1, 0, 0, 0]}]}
THEM = {"hero": "BG21_HERO_020", "tier": 5, "health": 12, "armor": 0, "minions": []}


class OddsTest(unittest.TestCase):
    def test_side_input(self):
        s = side_input(US)
        self.assertEqual(s["hero"], "TB_BaconShop_HERO_42")  # skins become their hero
        self.assertEqual(s["minions"][0], {"card": "BG32_891", "atk": 6, "hp": 4, "max_hp": 4, "golden": False,
                                           "kw": {"TAUNT": 1}, "data": [1, 0, 0, 0], "ench": ["X"]})
        self.assertEqual(side_input(dict(US, player={"BACON_BLOODGEMBUFFATKVALUE": 2, "OTHER": 1}))["player"],
                         {"BACON_BLOODGEMBUFFATKVALUE": 2})

    def test_rates_and_lethal(self):
        ans = {"n": 10, "win": 5, "tie": 1, "loss": 4, "dmg_win": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 3],
               "dmg_loss": [0, 0, 0, 0, 0, 0, 1, 1, 2], "unknown": []}
        o = odds(ans, US, THEM, cap=None)
        self.assertEqual((o.win, o.tie, o.loss), (0.5, 0.1, 0.4))
        self.assertEqual(o.lethal_us, 0.3)  # 5 health + 2 armor: damage 7 (once) and 8 (twice) kill, 6 does not
        self.assertEqual(o.lethal_them, 0.5)  # 12 health: 12 and 13
        capped = odds(ans, US, THEM, cap=5)
        self.assertEqual((capped.lethal_us, capped.lethal_them), (0.0, 0.0))
        self.assertEqual(odds(ans, US, THEM, cap=None, ghost=True).lethal_them, 0.0)  # a ghost cannot die
        self.assertEqual((o.dealt, o.taken), ((12, 13), (6, 8)))
        rare = [0] * 13 + [20, 40, 9939, 1]  # of 10000 fights: the 14 of 2027-01-02, where "15" stood alone
        self.assertEqual((spread(rare, 15), spread(rare, None)), ((13, 15), (13, 15)))
        self.assertEqual((capped.dealt, capped.taken), ((5, 5), (5, 5)))
        self.assertEqual((ingame.odds_text(o), ingame.damage_text(o)), ("胜 50%  平 10%  负 40%", "赢了打 12–13  输了掉 6–8"))

    def test_rows(self):
        rows = [[c.text for c in r] for r in ingame.odds_rows((Odds(1000, .6, .1, .3, .05, 0, []), 5))]
        self.assertEqual(rows, [["模拟", "胜 60%  平 10%  负 30%"]])  # the lethal lines are in the banner
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .6, .1, .3, .05, 0, []))]
        self.assertEqual(rows, [["输了 17% 会死"]])  # 5% of all fights, a sixth of the losses
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .07, .08, .85, .85, .02, []))]
        self.assertEqual(rows, [["输了 100% 会死"], ["赢了 29% 斩杀"]])
        self.assertEqual(ingame.odds_rows(None), [])


class FakeWorker:
    def __init__(self):
        self.asked = []
        self.done = None

    def want(self, key, us, them, cap, ghost, turn=0, tribes=(), slot="next"):
        self.asked.append((key, us, them, cap, ghost))

    def result(self, slot="next"):
        return self.done


class SessionOddsTest(unittest.TestCase):
    def test_shop_phase_request_and_redraw(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            w = FakeWorker()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), odds=w)
            s.live = True
            g = ev.BgGame(hero_card="H", hero_name="我", turn=6, next_opponent=3, shop=["x"], my_side=US)
            g.opponents = {3: ev.Opponent(3, "A", "阿", tier=6, health=9)}
            g.combats = {4: {"seat": 3, "sides": [US, dict(THEM, tier=5, health=30)]}}
            s.tracker.game = g
            s.panel = s._in_game(g)
            self.assertEqual(len(w.asked), 1)
            _, us, them, cap, ghost = w.asked[0]
            self.assertEqual((them["tier"], them["health"], them["armor"], ghost), (6, 9, 0, False))  # current values
            self.assertNotIn("模拟", s.panel.text())  # nothing until the simulation is back
            w.done = (w.asked[0][0], Odds(1000, .7, .1, .2, 0, .3, []))
            s.tick()
            self.assertIn("胜 70%  平 10%  负 20%", s.panel.text())
            self.assertIn("赢了 43% 斩杀", s.banner_panel.text())  # 30% of fights, of 70% won
            s._in_game(g)
            self.assertEqual(len(w.asked), 1)  # same boards: not asked again
            g.shop = []  # combat: no odds
            self.assertNotIn("模拟", s._in_game(g).text())
            g.shop, g.turn = ["x"], 7  # the board is 3 turns old now: no win rate from it
            self.assertNotIn("模拟", s._in_game(g).text())
            self.assertEqual(len(w.asked), 1)  # nor a kill share while the bound says no kill: nothing to ask
            self.assertIsNone(s.banner_panel)
            g.tier, g.my_board = 4, [ev.Minion("X", "甲", 5, 5, tier=3), ev.Minion("Y", "乙", 5, 5, tier=3)]
            s._in_game(g)
            self.assertEqual(len(w.asked), 2)
            w.done = (w.asked[-1][0], Odds(1000, .7, .1, .2, 0, .3, []))
            s.tick()  # 4 + 3 + 3 >= 9 health: a win can kill; the old board says how often
            self.assertEqual(s.banner_panel.text(), "[下一场] 赢了 43% 斩杀 按第 4 回合阵容")
            w.done = (w.asked[-1][0], Odds(1000, .7, .1, .2, 0, 0, []))
            s.tick()  # the simulation finds no kill: the bound stays
            self.assertIn("赢了可能斩杀 你满伤 10  它 9 血", s.banner_panel.text())
            store.close()


class FightStripTest(unittest.TestCase):
    def test_a_fight_that_cannot_be_simulated(self):
        """A board with a card the engine lacks has no odds: the strip says so. It said "模拟中…"
        until the game was over (2026-12-23)."""
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            w = FakeWorker()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), odds=w)
            s.live = True
            g = ev.BgGame(hero_card="H", turn=6, next_opponent=3, my_side=US)
            g.opponents = {3: ev.Opponent(3, "A", "阿", tier=6, health=9)}
            g.combats = {6: {"seat": 3, "sides": [US, THEM], "cap": None, "ghost": False, "turn": 6}}
            s.tracker.game = g
            s._hold(g)
            self.assertIn("模拟中…", s.banner_panel.text())
            w.done = (w.asked[-1][0], None)
            s.tick()
            self.assertIn("算不出", s.banner_panel.text())
            self.assertNotIn("odds", g.combats[6])
            s._hold(g)
            w.done = (w.asked[-1][0], Odds(1000, .7, .1, .2, 0, 0, []))
            s.tick()
            self.assertIn("胜 70%", s.banner_panel.text())
            self.assertEqual(g.combats[6]["odds"]["win"], .7)
            store.close()


class ScreenClockTest(unittest.TestCase):
    """GameState runs a combat in a second; the client animates it for 12-45 s more. Until a
    PowerTaskList line shows the next turn, the panels show the game as the combat began."""

    @staticmethod
    def ptl(value, tag="TURN"):
        return f"D 12:00:00.0000000 PowerTaskList.DebugPrintPower() -     TAG_CHANGE Entity=GameEntity tag={tag} value={value} \n"

    def test_combat_view_held_until_the_animation_is_done(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from .helpers import fixture_bytes
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        combat = next(i for i in range(g2, len(lines)) if "tag=TURN value=12" in lines[i])  # turn 6 combat
        setup = next(i for i in range(combat, len(lines)) if "GameEntity tag=3533 value=0" in lines[i])
        shop7 = next(i for i in range(setup, len(lines)) if "tag=TURN value=13" in lines[i])
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            w = FakeWorker()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), odds=w)
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:combat] + [self.ptl(11)])
            s.caught_up()
            s.feed(lines[combat:setup + 1] + [self.ptl(12)])
            g = s.tracker.game
            seat = g.next_opponent
            before = g.opponents[seat].health
            self.assertIsNotNone(s._held)
            key, us, them, _, _ = w.asked[-1]
            self.assertEqual((us, them), tuple(g.combats[6]["sides"]))  # the real warbands of this combat
            s.feed(lines[setup + 1:shop7 + 200])  # GameState is in turn 7 now; the client still animates 6
            self.assertEqual(g.turn, 7)
            self.assertIn(f"对手 {g.opponents[seat].hero_name}", s.panel.text())  # this combat's, not the next
            self.assertNotIn("上次交手", s.panel.text())  # its board is on the screen
            self.assertEqual(s._shown_game().opponents[seat].health, before)  # health before the combat
            self.assertEqual(s.banner_panel.rows[0][0].text, "模拟中…")  # the strip at the top of the game
            self.assertTrue(s.banner_panel.title.startswith("对 "))
            w.done = (key, Odds(1000, .55, .15, .3, 0, 0, []))
            s.tick()
            self.assertNotIn("胜 55%", s.panel.text())  # in the banner only
            self.assertEqual(s.banner_panel.rows[0][0].text, "胜 55%  平 15%  负 30%")
            ghost = copy.deepcopy(s._held)
            ghost.opponents[seat].dead_turn = 2  # a dead player's last board: it takes no damage
            strip = ingame.fight_strip(ghost, Odds(1000, .6, .1, .3, 0, 0, [], [], (9, 12), (4, 6)), False)
            self.assertTrue(strip.title.endswith(" 旧阵容"))
            self.assertEqual(strip.rows[1][0].text, "输了掉 4–6")  # no "赢了打"
            strip = ingame.fight_strip(s._held, Odds(1000, .2, .1, .7, .35, .05, []), False)
            self.assertEqual([r[0].text for r in strip.rows[1:]], ["输了 50% 会死", "赢了 25% 斩杀"])
            s.odds_strip = False  # the player turned the strip off
            s.refresh()
            self.assertIsNone(s.banner_panel)
            s.odds_strip = True
            s.refresh()
            self.assertEqual(g.combats[6]["odds"], {"win": 0.55, "tie": 0.15, "loss": 0.3})
            s.feed([self.ptl(13)])  # the animation is done
            self.assertIsNone(s._held)
            self.assertEqual(s.banner_panel.kind, "banner")  # the combat odds are gone: the shop phase's warning
            self.assertEqual(s._shown_game().opponents[seat].health, g.opponents[seat].health)
            store.close()

    def test_a_reconnect_ends_the_combat_on_screen(self):
        """The connection drops while a combat is animated, and the client comes back in the shop: no line tells of the turn
        between, only the game as it is now."""
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from .helpers import RECONNECT, RECONNECT_FOLDER, fixture_bytes
        lines = fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)

        def find(what, since=0):
            return next(i for i in range(since, len(lines)) if what in lines[i])
        back = find("CREATE_GAME", find("CREATE_GAME") + 1)
        fight, shop = find("GameEntity tag=TURN value=8"), find("GameEntity tag=TURN value=9")
        now = [x.replace("    tag=TURN value=11", "    tag=TURN value=9") for x in lines[back:find("GameEntity tag=TURN value=12", back)]]
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"), odds=FakeWorker())
            s.set_log_path(RECONNECT_FOLDER)
            s.feed(lines[:fight] + [self.ptl(7)])
            s.caught_up()
            s.feed(lines[fight:shop + 600] + [self.ptl(8)])
            self.assertIsNotNone(s._held)
            s.feed(now)
            self.assertIsNone(s._held)
            self.assertEqual((s.tracker.screen_turn, s.tracker.game.turn), (9, 5))
            store.close()

    def test_game_end_waits_for_the_last_combat(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from .helpers import fixture_bytes
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        last = max(i for i in range(g2, len(lines)) if "GameEntity tag=3533 value=0" in lines[i])
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:last] + [self.ptl(25)])
            s.caught_up()
            s.feed(lines[last:] + [self.ptl(26)])
            self.assertTrue(s.tracker.game.finished)
            self.assertEqual(store.placements(), [8, 1])  # recorded at once
            self.assertNotEqual(s.panel.kind, "end")  # but the place is not shown before the fight is
            s.feed([self.ptl("FINAL_GAMEOVER", "STEP")])
            self.assertEqual(s.panel.kind, "end")
            self.assertIn("第 1 名", s.panel.text())
            store.close()

    def test_no_animation_clock_no_hold(self):
        """A log without PowerTaskList lines (the fixtures, a replay): panels follow GameState."""
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from .helpers import fixture_bytes
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.live = True
            s.feed(lines[:len(lines) // 2])
            self.assertIsNone(s._held)
            store.close()


class WorkerTest(unittest.TestCase):
    def test_latest_request_only_and_errors(self):
        import threading
        import time
        from taverncompass.sim import OddsWorker
        gate, seen = threading.Event(), []

        class Sim:
            def run(self, us, them, n, seed=1, ghost=False, turn=0, tribes=()):
                seen.append(us["tier"])
                gate.wait(5)
                if us["tier"] == 9:
                    raise RuntimeError("bgsim died")
                return {"n": 10, "win": 10, "tie": 0, "loss": 0, "dmg_win": [], "dmg_loss": []}

        w = OddsWorker(Sim(), n=10)
        w.want("a", dict(US, tier=1), THEM, None, False)
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(w.pending())  # "a" running
        w.want("b", dict(US, tier=2), THEM, None, False)  # replaced before it starts
        w.want("c", dict(US, tier=3), THEM, None, False)
        gate.set()
        while (w.result() or ("",))[0] != "c" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(seen, [1, 3])
        self.assertFalse(w.pending())
        self.assertEqual(w.result()[1].win, 1.0)
        w.want("d", dict(US, tier=9), THEM, None, False)
        while (w.result() or ("",))[0] != "d" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((w.result()[1], w.error), (None, "bgsim died"))

    @unittest.skipIf(os.name == "nt", "the helper is a shell script")
    def test_an_answer_that_never_comes_is_given_up(self):
        with tempfile.TemporaryDirectory() as d:
            exe, asked = Path(d) / "bgsim", Path(d) / "asked"
            exe.write_text(f'#!/bin/sh\nwhile read -r q; do echo >> {asked}; case "$q" in *stuck*) exec sleep 60;; esac; echo "{{}}"; done\n')
            exe.chmod(0o755)
            sim = Simulator(exe)
            self.addCleanup(sim.close)
            self.assertEqual(sim.ask({"q": "fine"}), {})
            sim.WAIT = 0.3
            with self.assertRaisesRegex(RuntimeError, "took over"):
                sim.ask({"q": "stuck"})
            self.assertEqual(asked.read_text().count("\n"), 2)  # not asked again
            sim.WAIT = 60
            self.assertEqual(sim.ask({"q": "fine"}), {})  # the next one has a bgsim of its own

    def test_the_next_fight_never_takes_this_ones_place(self):
        """The log goes from a combat to the shop phase after it within a second: the combat's
        request and its answer both stay."""
        import threading
        import time
        from taverncompass.sim import OddsWorker
        gate, seen = threading.Event(), []

        class Sim:
            def run(self, us, them, n, seed=1, ghost=False, turn=0, tribes=()):
                seen.append(us["tier"])
                gate.wait(5)
                return {"n": 10, "win": us["tier"], "tie": 0, "loss": 0, "dmg_win": [], "dmg_loss": []}

        w = OddsWorker(Sim(), n=10)
        w.want("a", dict(US, tier=1), THEM, None, False)
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.01)
        w.want("fight", dict(US, tier=2), THEM, None, False, slot="fight")
        w.want("b", dict(US, tier=3), THEM, None, False)
        gate.set()
        while (w.result() or ("",))[0] != "b" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(seen, [1, 2, 3])
        self.assertEqual((w.result("fight")[0], w.result("fight")[1].win), ("fight", 0.2))


class PoolTest(unittest.TestCase):
    def test_refresh_chance(self):
        from taverncompass import pool
        from taverncompass.events import Minion, Opponent
        g = ev.BgGame(hero_card="H", tier=2)
        g.confirmed_races.update(["BEAST", "DEMON", "MECHANICAL", "PIRATE", "UNDEAD"])
        offered = pool.offered(g)
        self.assertTrue(offered)
        self.assertTrue(all(t <= 2 for t, _ in offered.values()))  # nothing above your tier
        name = next(n for n, (t, _) in offered.items() if t == 1)
        g.owned = [name]
        g.opponents = {2: Opponent(player_id=2, board=[Minion("X", name, 1, 1, golden=True)])}
        self.assertEqual(pool.taken(g)[name], 4)  # ours, and a golden one (3 copies)
        before = pool.refresh_any(ev.BgGame(hero_card="H", tier=2, confirmed_races=g.confirmed_races), [name])
        after = pool.refresh_any(g, [name])
        self.assertTrue(0 < after < before < 1)  # fewer copies left: less likely
        self.assertEqual(pool.refresh_any(g, ["没有这张卡"]), 0.0)
        # drawn without replacement: 2 wanted copies among 4, a shop of 2 -> 1 - C(2,2)/C(4,2) = 5/6
        self.assertAlmostEqual(pool._none_shown({"a": 1, "b": 1, "c": 2}, ["a", "b"], 2), 1 / 6)
        both = pool.refresh_any(g, [name, next(n for n in offered if n != name)])
        self.assertTrue(after < both < 1)


BGSIM = Path(__file__).resolve().parent.parent / "sim" / "target" / "release" / "bgsim"


@unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
class BgsimTest(unittest.TestCase):
    def test_a_number_beyond_the_most_is_told_once(self):
        """The engine takes less of it than there is: error.log says so, and the fight is simulated."""
        hats = lambda n: {"hero": "TB_BaconShop_HERO_56", "tier": 1, "health": 30, "armor": 0, "minions": [  # noqa: E731
            {"card": "BGS_004", "atk": 5, "hp": 10, "max_hp": 10, "kw": {}, "ench": ["TB_BaconShop_HP_042e"], "ench_data": [n], "ench_data2": [n]}]}
        sim, err = Simulator(BGSIM), io.StringIO()
        self.addCleanup(sim.close)
        with contextlib.redirect_stderr(err):
            self.assertEqual(sim.run(hats(4096), hats(1), 10)["n"], 10)
            self.assertEqual(err.getvalue(), "")
            for n in (5000, 6000):
                self.assertEqual(sim.run(hats(n), hats(1), 10)["n"], 10)
        self.assertEqual(err.getvalue(), "bgsim: more than 4096: TB_BaconShop_HP_042e 5000\n")

    def test_resilient_by_the_logs_name(self):
        """Attacked, a Resilient minion takes half: 5/10 against 10/5 lives when the other strikes first."""
        from taverncompass.sim import Simulator
        side = lambda atk, hp, kw: {"hero": "TB_BaconShop_HERO_56", "tier": 1, "health": 30, "armor": 0,  # noqa: E731
                                    "minions": [{"card": "BGS_004", "atk": atk, "hp": hp, "max_hp": hp, "kw": kw}]}
        sim = Simulator(BGSIM)
        try:
            plain, tough = (sim.run(side(5, 10, kw), side(10, 5, {}), 200, 1, False, 3) for kw in ({}, {"KEYWORD_RESILIENT": 1}))
        finally:
            sim.close()
        self.assertEqual((plain["win"], plain["tie"]), (0, 200))
        self.assertGreater(tough["win"], 60)
        self.assertEqual(tough["win"] + tough["tie"], 200)

    def test_turn_and_deity_reach_the_engine(self):
        """A turn-7 fight simulated as a sure win and lost: Vanndar's power copies a minion from
        turn 7 on, and the opponent's N'Zoth (13/10, grown by its Aberrations) wakes up."""
        from taverncompass.sim import Simulator
        us = {"hero": "TB_BaconShop_HERO_56", "powers": ["TB_BaconShop_HP_024", "TB_BaconShop_HP_064"], "tier": 6,
              "health": 30, "armor": 4, "player": {"NUM_SPELLS_PLAYED_THIS_GAME": 6, "3088": 6, "3873": 4},
              "minions": [{"card": "BG28_595", "atk": 11, "hp": 9, "max_hp": 9, "kw": {"REBORN": 1},
                           "ench": ["BG34_637e", "TB_BaconShop_HP_024e2"]},
                          {"card": "BG37_012", "atk": 10, "hp": 14, "max_hp": 14, "ench": ["BG36_624e", "BG34_637e"]}],
              "deity": ["BGFYM_009", 3, 2]}
        them = {"hero": "BG22_HERO_003", "powers": ["BG22_HERO_003p", "BG34_HERO_000p"], "tier": 4, "health": 23,
                "player": {"3088": 10, "3873": 2, "4639": 3, "2878": 1, "4768": 3},
                "minions": [{"card": "BG36_113", "atk": 2, "hp": 1, "max_hp": 1,
                             "kw": {"TAUNT": 1, "REBORN": 1, "DEATHRATTLE": 1}, "data": [2, 1, 0, 0]},
                            {"card": "BG36_106", "atk": 8, "hp": 8, "max_hp": 8, "data": [4, 4, 0, 0],
                             "ench": ["BG36_106e"]},
                            {"card": "BG36_099", "atk": 3, "hp": 4, "max_hp": 4, "data": [2, 2, 0, 0]}],
                "deity": ["BGFYM_009", 13, 10]}
        sim = Simulator(BGSIM)
        try:
            def rates(a, b, turn):
                ans = sim.run(a, b, 500, 1, False, turn)
                hits.update({turn: ans["dmg_loss"]})
                return ans["win"] / ans["n"], ans["loss"] / ans["n"]
            hits = {}
            no_deity = [{k: v for k, v in s.items() if k != "deity"} for s in (us, them)]
            self.assertEqual(rates(*no_deity, 7), (1.0, 0.0))  # without their Deities
            self.assertEqual(rates(us, them, 7), (0.0, 1.0))
            # 10 was lost: N'Zoth wakes where the third Aberration died and strikes before the Brain Rotter
            self.assertGreater(hits[7][10], 150)
            self.assertLess(rates(us, them, 6)[1], 0.7)  # before turn 7 Vanndar copies nothing
        finally:
            sim.close()

    def test_hand_and_aimed_power(self):
        """The opponent's only minion is a Flighty Scout in hand (it summons a copy of itself at
        Start of Combat): a sure loss, not the sure win of an empty board. Teron's power destroys
        the minion carrying its enchantment at Start of Combat (its Deathrattle fires), then brings
        it back: a win, not the tie of two shields."""
        from taverncompass.sim import Simulator
        t, _ = replay(path=HAND_SCOUT, folder=HAND_SCOUT_FOLDER)
        c = t.game.combats[4]
        us, them = c["sides"]
        self.assertEqual((them["minions"], [m["card"] for m in them["hand"]], them["powers"]),
                         ([], ["BG20_GEM", "BG20_GEM", "BG32_330_G"], ["TB_BaconShop_HP_041c"]))
        self.assertEqual(c["result"], "L")
        teron = {"hero": "BG25_HERO_103", "tier": 1, "health": 30, "armor": 14, "powers": ["BG25_HERO_103p"],
                 "minions": [{"card": "BG29_611", "atk": 1, "hp": 1, "max_hp": 1, "tier": 1,
                              "kw": {"DIVINE_SHIELD": 1, "DEATHRATTLE": 1}, "ench": ["BG25_HERO_103pe"]}]}
        golden_shield = {"hero": "TB_BaconShop_HERO_55", "tier": 2, "health": 30, "powers": ["TB_BaconShop_HP_056"],
                         "minions": [{"card": "BG32_236", "atk": 2, "hp": 2, "max_hp": 2, "golden": True, "tier": 1,
                                      "kw": {"DIVINE_SHIELD": 1}}]}
        sim = Simulator(BGSIM)
        try:
            ans = sim.run(us, them, 300, 1, False, 4)
            self.assertEqual(ans["loss"], ans["n"])
            unaimed = dict(teron, minions=[dict(teron["minions"][0], ench=[])])
            self.assertEqual(sim.run(unaimed, golden_shield, 300, 1, False, 2)["tie"], 300)
            self.assertEqual(sim.run(teron, golden_shield, 300, 1, False, 2)["win"], 300)
        finally:
            sim.close()

    def test_loaded_minion(self):
        """Tavish's loaded 3/3 fires first and kills our 2/3: a sure loss, not the tie of our 2/3
        against the 2/1 with Divine Shield and Windfury."""
        from taverncompass.sim import Simulator
        t, _ = replay(path=TAVISH, folder=TAVISH_FOLDER)
        c = t.game.combats[1]
        unloaded = dict(c, sides=[c["sides"][0], dict(c["sides"][1], loaded=[])])
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.combat(unloaded, n=300).tie, 1.0)
            self.assertEqual(sim.combat(c, n=300).loss, 1.0)
        finally:
            sim.close()

    def test_battlecruiser_upgrades(self):
        """The Yamato Cannon's enchantment carries its damage: 3 kills the 2/1 at Start of Combat, a
        sure win, not the tie of a 6/2 trading with a 2/1."""
        from taverncompass.sim import Simulator
        t, _ = replay(path=BATTLECRUISER, folder=BATTLECRUISER_FOLDER)
        c = t.game.combats[1]
        bc = c["sides"][0]["minions"][0]
        self.assertEqual((bc["card"], bc["atk"], bc["hp"], bc["ench"][0], bc["ench_data"][0]),
                         ("BG31_HERO_801pt", 6, 2, "BG31_HERO_801ptce", 3))
        self.assertEqual(c["result"], "W")
        no_data = dict(c, sides=[dict(c["sides"][0], minions=[{k: v for k, v in bc.items() if k != "ench_data"}]),
                                 c["sides"][1]])
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.combat(no_data, n=300).tie, 1.0)
            self.assertEqual(sim.combat(c, n=300).win, 1.0)
        finally:
            sim.close()

    def test_brukan_element(self):
        """Bru'kan's power shows the Element chosen ("_t4": Lightning, 1 damage to 5 random enemy
        minions at Start of Combat). Our three big minions tied with seven small ones: a tie only
        once the Lightning has hit them, not the sure win of a power that does nothing."""
        from taverncompass.sim import Simulator

        def m(card, atk, hp, tier, **kw):
            return {"card": card, "atk": atk, "hp": hp, "max_hp": hp, "tier": tier, "kw": kw}
        us = {"hero": "BG22_HERO_201", "powers": ["BG22_HERO_201p"], "tier": 6, "health": 27,
              "minions": [m("BG37_016", 10, 10, 4, DEATHRATTLE=1), m("BG37_888", 17, 17, 6, WINDFURY=1),
                          m("BG37_Giant_911", 11, 12, 3)]}
        them = {"hero": "BG22_HERO_001", "powers": ["BG22_HERO_001p_t4"], "tier": 4, "health": 30,
                "minions": [m("BG37_400", 4, 4, 1), m("BGS_004", 9, 10, 1), m("BG26_174", 6, 9, 2),
                            m("BG27_556", 4, 5, 3), m("BG34_Giant_584", 6, 8, 3, TAUNT=1, DEATHRATTLE=1),
                            m("BGS_004", 3, 4, 1), m("BG31_149", 4, 3, 1, REBORN=1)]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us, dict(them, powers=[]), 1000, 1, False, 7)["win"], 1000)
            ans = sim.run(us, them, 1000, 1, False, 7)
            self.assertEqual(ans["loss"], 0)
            self.assertGreater(ans["tie"], 100)
        finally:
            sim.close()

    def test_secret(self):
        """Akazamzarak's Pack Tactics summons a 3/3 copy of the minion we attack: 2/3 against 2/3
        is a tie without it and a loss with it (as in the game)."""
        from taverncompass.sim import Simulator
        m = {"card": "BG37_400", "atk": 2, "hp": 3, "max_hp": 3, "tier": 1}
        us = {"hero": "TB_BaconShop_HERO_62", "tier": 1, "health": 30, "minions": [m]}

        def them(secrets):
            return {"hero": "TB_BaconShop_HERO_21", "tier": 1, "health": 30, "minions": [m], "secrets": secrets}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us, them([]), 300, 1, False, 2)["tie"], 300)
            self.assertEqual(sim.run(us, them(["TB_Bacon_Secrets_15"]), 300, 1, False, 2)["loss"], 300)
        finally:
            sim.close()

    def test_first_attacker_is_a_coin_flip(self):
        """Equal minion counts: the game flips a coin for who attacks first, whatever the Tavern
        Tiers (upstream's engine let the higher tier go first; our fork flips). 2/3 Tusked Camper (Rally: +1/+1 from a
        Blood Gem) against a 3/3: it wins if it attacks first, dies if attacked. The winner's
        damage still counts its own tier."""
        from taverncompass.sim import Simulator
        us = {"hero": "BG34_HERO_002", "tier": 2, "health": 30,
              "minions": [{"card": "BG33_886", "atk": 2, "hp": 3, "max_hp": 3, "tier": 1, "kw": {"BACON_RALLY": 1}}]}
        them = {"hero": "BG34_HERO_004", "tier": 1, "health": 30,
                "minions": [{"card": "BG35_814", "atk": 3, "hp": 3, "max_hp": 3, "tier": 1}]}
        sim = Simulator(BGSIM)
        try:
            ans = sim.run(us, them, 1000, 1, False, 2)
        finally:
            sim.close()
        self.assertEqual(ans["tie"], 0)
        self.assertGreater(ans["win"], 400)
        self.assertGreater(ans["loss"], 400)
        self.assertEqual([d for d, k in enumerate(ans["dmg_win"]) if k], [3])  # tier 2 + a tier-1 minion
        self.assertEqual([d for d, k in enumerate(ans["dmg_loss"]) if k], [2])  # tier 1 + a tier-1 minion

    def test_a_hero_powers_logged_number(self):
        """Ozumat's Tentacle has the size the power shows, not the 2/2 it starts at (2026-12-23: a fight
        that cost 4 health was shown to cost 5: the real 3/3 kills the 2/3 that hits it)."""
        m = lambda card, atk, hp, tier, **kw: {"card": card, "atk": atk, "hp": hp, "max_hp": hp, "golden": False, "tier": tier, "kw": kw}  # noqa: E731
        us = {"hero": "BG23_HERO_201", "tier": 3, "health": 30, "armor": 15, "powers": ["BG23_HERO_201p"], "extras": [],
              "power_data": {"BG23_HERO_201p": [3, 0, 0, 0]}, "minions": [m("BG37_314", 1, 7, 2), m("BG37_400", 2, 3, 1)]}
        them = {"hero": "BG20_HERO_301", "tier": 3, "health": 30, "armor": 20, "powers": [], "extras": [],
                "minions": [m("BG37_400", 2, 3, 1), m("BG20_100", 8, 9, 1, TAUNT=1)]}
        from taverncompass.sim import Simulator
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us, them, 200)["dmg_loss"], [0, 0, 0, 0, 200])
        finally:
            sim.close()

    def test_a_given_nightmare(self):
        """"Deathrattle: Summon a Timewarped Nightmare", given by one, is an enchantment on the minion
        (2026-12-23: left out, a fight that cost 37 health was shown to cost 18 at most). A 1/1 with it
        leaves an 8/5 that beats the 5/5 which killed it."""
        from taverncompass.sim import Simulator

        def us(ench):
            return {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": [
                {"card": "BG25_001", "atk": 1, "hp": 1, "max_hp": 1, "tier": 1, "kw": {}, "ench": ench}]}
        them = {"hero": "TB_BaconShop_HERO_02", "tier": 4, "health": 30,
                "minions": [{"card": "BGS_004", "atk": 5, "hp": 5, "max_hp": 5, "tier": 1}]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us([]), them, 200, 1, False, 7)["loss"], 200)
            self.assertEqual(sim.run(us(["BG26_055e"]), them, 200, 1, False, 7)["loss"], 0)
        finally:
            sim.close()

    def replayed(self, minions, action, after, hand=(), spent=0):
        """What bgsim makes of a recorded action, held against the state after it."""
        from taverncompass.sim import Simulator

        def state(ms, hand, gold):
            return {"turn": 10, "gold": gold, "tribes": ["DRAGON", "ABERRATION", "UNDEAD", "NAGA", "MECH"], "shop": [], "opponents": [],
                    "me": {"hero": "TB_BaconShop_HERO_17", "tier": 6, "health": 30, "minions": ms}, "hand": list(hand)}
        sim = Simulator(BGSIM)
        try:
            return sim.ask({"replay": [{"state": state(minions, hand, 5), "action": action, "after": state(after, hand[1:], 5 - spent)}], "seed": 1})[0]
        finally:
            sim.close()

    def test_end_of_turn_gains(self):
        """Dragonstorm and Echoing Roar are one enchantment each with the sum of what they give every end
        of turn (2026-12-23: left out, and these Dragons were 5000 of stats short by turn 12)."""
        m = {"card": "BG37_521", "atk": 65, "hp": 53, "tier": 6, "kw": {},
             "ench": ["BG37_311e", "BG28_814e"], "ench_data": [24, 12], "ench_data2": [21, 6]}
        for gain, ok in (((36, 27), True), ((0, 0), False), ((4, 4), False)):
            r = self.replayed([m], {"k": "end"}, [dict(m, atk=65 + gain[0], hp=53 + gain[1])])
            self.assertEqual("drop" not in r and r["checked"], ok, (gain, r.get("drop"), r.get("detail")))

    def test_a_full_countdown(self):
        """"After you spend 5 Gold (5 left!)" is logged [5, 0, 5]: read as 0 left, the next Gold set it off
        (2026-12-23), here giving a Bonus Keyword and so +6/+6 to everyone."""
        a = {"card": "BG37_038", "atk": 5, "hp": 5, "tier": 5, "kw": {}, "data": [5, 0, 5, 0]}
        b = {"card": "BG37_888", "atk": 6, "hp": 6, "tier": 5, "kw": {}, "data": [6, 6, 0, 0]}
        r = self.replayed([a, b], {"k": "refresh"}, [a, b], spent=1)
        self.assertTrue("drop" not in r and r["checked"], r)

    def test_growing_ooze(self):
        """What a Growing Ooze gives when discarded grows with each one discarded before; the card shows it."""
        necro = {"card": "BG37_512", "atk": 7, "hp": 3, "tier": 3, "kw": {"REBORN": 1}}
        ooze = {"card": "BG36_305", "atk": 2, "hp": 1, "tier": 1, "data": [10, 5, 0, 0]}
        for gain, ok in (((10, 5), True), ((2, 1), False)):
            r = self.replayed([necro], {"k": "activate", "i": 0, "target": {"z": "hand", "i": 0}},
                              [dict(necro, atk=7 + gain[0], hp=3 + gain[1])], [ooze])
            self.assertEqual("drop" not in r and r["checked"], ok, (gain, r.get("drop"), r.get("detail")))

    def test_what_the_player_has_for_the_game(self):
        """Goldrinn's Blessing reaches a Beast summoned in a fight, and the Tavern's bonus what a Demon
        eats there (2026-12-23: neither was read; a Fodder of 28/28 was eaten as 2/2)."""
        from taverncompass.sim import Simulator

        def side(minions, **player):
            return {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": minions, "player": player}
        # Manasaber (Deathrattle: two Beasts of 0/1) against a 5/20
        cat = {"card": "BG26_800", "atk": 4, "hp": 1, "tier": 1}
        them = side([{"card": "BGS_004", "atk": 5, "hp": 20, "max_hp": 20, "tier": 1}])
        demon = {"card": "TB_BaconUps_309", "atk": 5, "hp": 5, "tier": 4}
        state = {"turn": 10, "gold": 5, "tribes": ["DEMON", "BEAST"], "shop": [], "opponents": [], "hand": []}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(side([cat]), them, 200, 1, False, 7)["win"], 0)
            self.assertEqual(sim.run(side([cat], BEAST_ATK=20, BEAST_HP=20), them, 200, 1, False, 7)["win"], 200)
            for bonus in (0, 26):
                me = side([demon], TAVERN_ATK=bonus, TAVERN_HP=bonus, FODDER=1)
                r = sim.ask({"replay": [{"state": dict(state, me=me), "action": {"k": "refresh"}}], "seed": 1, "audit": True})[0]
                self.assertEqual({g[0] - r["was"] for g in r["got"]}, {2 * (2 + bonus)})
        finally:
            sim.close()

    def test_what_waits_for_a_choice(self):
        """The rest of what opened a Discover follows the pick: a Primitive Painter's "after you play a card", and
        the Bounty of a Sky Admiral Rogers, who logs [Gold left, Bounties due, 10, 0] meanwhile (2026-12-25)."""
        from taverncompass.sim import Simulator
        painter = {"card": "BG33_893", "atk": 3, "hp": 3, "tier": 3, "data": [1, 1, 0, 0]}
        rogers = {"card": "BG33_823", "atk": 6, "hp": 10, "tier": 6, "data": [10, 1, 10, 0]}
        options = [{"card": c, "atk": 1, "hp": 1, "tier": 1} for c in ("BGS_004", "BG21_015", "BG36_345")]

        def picked(minion, by, how):
            state = {"turn": 10, "gold": 5, "tribes": ["PIRATE", "ELEMENTAL"], "shop": [], "opponents": [], "hand": [],
                     "me": {"hero": "TB_BaconShop_HERO_17", "tier": 6, "health": 30, "minions": [minion]},
                     "choice": {"kind": "discover", "source": "BG28_521", "options": options, "by": by}}
            return sim.ask({"replay": [{"state": state, "action": {"k": "choose", "i": 0}}], "seed": 1, **how})[0]
        sim = Simulator(BGSIM)
        try:
            play, buy = {"k": "play", "card": "BG28_521"}, {"k": "buy", "card": "BGS_004"}
            gain = {by["k"]: {g[0] - r["was"] for g in r["got"]} for by in (play, buy) for r in [picked(painter, by, {"audit": True})]}
            self.assertEqual(gain["buy"], {0})
            self.assertTrue(min(gain["play"]) > 0, gain)
            for due in (0, 1):
                r = picked(dict(rogers, data=[10, due, 10, 0]), buy, {"offers": 8})
                self.assertEqual({(a["hand"][0], len(a["hand"])) for a in r["after"]}, {("BGS_004", 1 + due)})
            # a Zerg asks at the start of the turn what to morph into: nothing comes to the hand
            hydra = {"card": "BG31_HERO_811t4", "atk": 9, "hp": 9, "tier": 1}
            state = {"turn": 3, "gold": 5, "tribes": ["PIRATE"], "shop": [], "opponents": [], "hand": [],
                     "me": {"hero": "BG31_HERO_811", "tier": 1, "health": 30, "minions": [painter, hydra]},
                     "choice": {"kind": "discover", "source": hydra["card"], "options": [dict(hydra, card="BG31_HERO_811t3")]}}
            r = sim.ask({"replay": [{"state": state, "action": {"k": "choose", "i": 0}}], "seed": 1, "offers": 1})[0]
            self.assertEqual([(a["hand"], a["board"]) for a in r["after"]], [([], ["BG33_893", "BG31_HERO_811t3"])])
        finally:
            sim.close()

    def test_choices_still_to_come(self):
        """A golden Battlecry, a card that "Discovers two", three minions: the state shows one choice, the engine knows
        how many follow it, by how many the same card has asked before (34 picks looked like the last, 2026-12-25)."""
        from taverncompass.sim import Simulator
        options = [{"card": c, "atk": 1, "hp": 1, "tier": 1} for c in ("BGS_004", "BG21_015", "BG36_345")]
        lookout = {"card": "BGS_020", "atk": 3, "hp": 2, "tier": 5}
        golden = dict(lookout, card="TB_BaconUps_089")

        def follows(nth):
            state = {"turn": 10, "gold": 5, "tribes": ["MURLOC", "ELEMENTAL"], "shop": [], "opponents": [], "hand": [],
                     "me": {"hero": "TB_BaconShop_HERO_17", "tier": 5, "health": 30, "minions": [golden, lookout]},
                     "choice": {"kind": "discover", "source": golden["card"], "options": options, "nth": nth,
                                "by": {"k": "play", "card": golden["card"], "i": 0}}}
            r = sim.ask({"replay": [{"state": state, "action": {"k": "choose", "i": 0}}], "seed": 1, "offers": 4})[0]
            return {bool(a["choice"]) for a in r["after"]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual([follows(0), follows(1)], [{True}, {False}])
        finally:
            sim.close()

    def test_a_trinket_or_a_quest_on_offer(self):
        """Both are chosen from in the state, a trinket at the price the game shows, and the rest of the turn's start
        waits for the pick: an Accord-o-Tron pays after it (logged 827e87 turn 8)."""
        from taverncompass.sim import Simulator
        accord = {"card": "BG26_147", "atk": 3, "hp": 3, "tier": 3, "data": [1, 0, 0, 0]}
        trinkets = ["BG36_MagicItem_610", "BG35_MagicItem_931t", "BG32_MagicItem_926", "BG32_MagicItem_807"]
        state = {"turn": 8, "gold": 10, "tribes": ["MECHANICAL", "MURLOC"], "shop": [], "opponents": [], "hand": [],
                 "me": {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": [accord]}}
        quests = {"kind": "quest", "source": "BG24_QuestsPlayerEnch_t", "options": [{"card": "BG27_Quest_801"}, {"card": "BG24_Quest_313"}],
                  "rewards": ["BG28_Reward_509", "BG28_Reward_510"]}
        costs = {"kind": "trinket", "source": "BG32_HERO_002p", "options": [{"card": c} for c in trinkets], "costs": [4, 4, 0, 4]}

        def picked(choice, i):
            item = {"state": dict(state, choice=choice), "action": {"k": "choose", "i": i}}
            r = sim.ask({"replay": [item], "seed": 1, "offers": 1})[0]
            self.assertNotIn("drop", r)
            return r["was"], r["after"][0]
        sim = Simulator(BGSIM)
        try:
            was, after = picked(costs, 2)
            self.assertEqual((was["gold"], was["choice"], after["gold"], after["hand"], after["choice"]),
                             (10, ["trinket", trinkets], 11, ["BG27_513"], None))
            self.assertEqual(picked(costs, 1)[1]["gold"], 10 - 4 + 1)
            self.assertEqual(picked(dict(costs, by={"k": "power", "card": "BG32_HERO_002p"}), 1)[1]["gold"], 10 - 4)
            # three Accord-o-Trons on one Mech are one enchantment with the sum of their Gold (read as one, 2 Gold short)
            host = {"card": "BG31_177", "atk": 4, "hp": 10, "tier": 2, "ench": ["BG26_147e"], "ench_data": [3], "ench_data2": [9]}
            state["me"]["minions"] = [host]
            self.assertEqual(picked(costs, 1)[1]["gold"], 10 - 4 + 3)
            state["me"]["minions"] = [accord]
            after = picked(costs, 0)[1]  # that one asks for a minion itself: the Gold waits for this pick too
            self.assertEqual((after["gold"], after["choice"][0]), (10 - 4, "discover"))
            was, after = picked(quests, 1)
            self.assertEqual((was["choice"], after["choice"]), (["quest", ["BG27_Quest_801", "BG24_Quest_313"]], None))
        finally:
            sim.close()

    def test_what_chance_gives(self):
        """The turn a Timewarped Wisdomball was played some Refreshes are helpful, here a card more than the Tavern
        holds; a guess for a Tavern Coin is right half the time when we never saw the opponent's board."""
        from taverncompass.sim import Simulator
        state = {"turn": 8, "gold": 10, "tribes": ["MECHANICAL", "MURLOC", "BEAST", "DEMON", "DRAGON"], "shop": [], "opponents": [],
                 "hand": [], "me": {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": []}}
        guess = {"kind": "discover", "source": "BG23_HERO_303p2", "by": {"k": "power", "card": "BG23_HERO_303p2"},
                 "options": [{"card": c, "atk": 1, "hp": 1, "tier": 1} for c in ("BGS_004", "BG21_015")]}

        def seen(action, **more):
            r = sim.ask({"replay": [{"state": dict(state, **more), "action": action}], "seed": 1, "offers": 300})[0]
            return r["after"]
        sim = Simulator(BGSIM)
        try:
            me = state["me"]
            for flag in ({}, {"BG37_Giant_887": 1}):
                sizes = {len(a["shop"]) for a in seen({"k": "refresh"}, me=dict(me, player=flag))}
                self.assertEqual(sizes, {6, 7} if flag else {6})
            coins = sum(len(a["hand"]) for a in seen({"k": "choose", "i": 0}, me=dict(me, powers=["BG23_HERO_303p2"]), choice=guess))
            self.assertTrue(100 < coins < 200, coins)
        finally:
            sim.close()

    def test_choices_that_are_no_cards(self):
        """A Hero Power, a flightpath, a hero to bet on: none can be held, all can be chosen (65 of them in 60 games
        could not be read, so no advice came, 2026-12-25). A flightpath under way pays at its end."""
        from taverncompass.sim import Simulator

        def done(powers, source, options, action, data=None):
            state = {"turn": 4, "gold": 5, "tribes": ["PIRATE"], "shop": [], "opponents": [{"hero": "TB_BaconShop_HERO_71", "seat": 2}],
                     "hand": [], "me": {"hero": "TB_BaconShop_HERO_17", "tier": 2, "health": 30, "minions": [], "powers": powers,
                                        "power_data": data or {}}}
            if options:
                state["choice"] = {"kind": "discover", "source": source, "options": [{"card": c} for c in options]}
            r = sim.ask({"replay": [{"state": state, "action": action}], "seed": 1, "offers": 1})[0]
            self.assertNotIn("drop", r, (source, r))
            return r["after"][0]
        sim = Simulator(BGSIM)
        try:
            pick = {"k": "choose", "i": 1}
            for powers, source, options in (
                    (["BG20_HERO_202p"], "BG20_HERO_202pt", ["BG34_HERO_001p", "BG28_HERO_801p"]),
                    (["BG31_HERO_811p"], "EBG_Spell_037", ["BG28_HERO_800p", "BG34_HERO_002p"]),
                    (["BG20_HERO_283p"], "BG20_HERO_283p", ["BG20_HERO_283p_t1", "BG20_HERO_283p_t2"]),
                    (["BG22_HERO_001p"], "BG22_HERO_001p", ["BG22_HERO_001p_t2", "BG22_HERO_001p_t4"]),
                    (["TB_BaconShop_HP_081"], "TB_BaconShop_HP_081", ["BG21_HERO_020", "TB_BaconShop_HERO_71_SKIN_G"])):
                after = done(powers, source, options, pick)
                self.assertEqual((after["hand"], after["choice"]), ([], None), source)
            # reading a state adds nothing to a Tavern that "always has 7 cards"
            shop = [{"card": c, "atk": 1, "hp": 1, "tier": 1} for c in ["BGS_004", "BG21_015", "BG36_345"] * 2] + [{"card": "BG28_810", "spell": True}]
            state = {"turn": 6, "gold": 5, "tribes": ["PIRATE"], "opponents": [], "hand": [], "shop": shop,
                     "me": {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": [], "player": {"BG34_Treasure_917": 1}}}
            r = sim.ask({"replay": [{"state": state, "action": {"k": "buy", "i": 2}}], "seed": 1, "offers": 1})[0]
            was, after = ([c[0] for c in x["shop"]] for x in (r["was"], r["after"][0]))
            self.assertEqual(was, [c["card"] for c in shop])
            self.assertEqual((after[:6], len(after), r["after"][0]["hand"]), (was[:2] + was[3:], 7, ["BG36_345"]))
        finally:
            sim.close()

    def test_what_a_card_shows(self):
        """A Lovesick Balladist gives the Health it shows (2 and 2 more for each Gold spent this turn), a
        Magicfin Apprentice casts the spell it names by number, here Defender's Rites (2026-12-23)."""
        pirate = {"card": "BG26_814", "atk": 3, "hp": 5, "tier": 3, "data": [0, 2, 0, 0]}
        shown = dict(pirate, data=[0, 44, 0, 0])
        r = self.replayed([pirate], {"k": "play", "i": 0, "pos": 1, "target": {"z": "board", "i": 0}},
                          [dict(pirate, hp=5 + 44), shown], [shown])
        self.assertTrue("drop" not in r and r["checked"], r)
        fin = {"card": "BG33_890t", "atk": 1, "hp": 1, "tier": 1, "data": [104445, 0, 0, 0]}
        host = {"card": "BGS_004", "atk": 5, "hp": 5, "tier": 1, "data": [2, 2, 0, 0]}
        r = self.replayed([host], {"k": "play", "i": 0, "pos": 1, "target": {"z": "board", "i": 0}},
                          [dict(host, atk=5 + 7, hp=5 + 7, kw={"TAUNT": 1}), fin], [fin])
        self.assertTrue("drop" not in r and r["checked"], r)

    def test_cards_without_an_effect_yet(self):
        """A new patch's card plays as a plain body until the engine has its effect: no odds of a fight
        with it, no advice with it on our board or in hand; one in the Tavern is left out of the advice."""
        from taverncompass.sim import Simulator
        new = {"card": "BG21_030", "atk": 3, "hp": 3, "tier": 2}  # out of the pool, without a script
        old = {"card": "BGS_004", "atk": 3, "hp": 4, "tier": 2}

        def side(*ms):
            return {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": list(ms), "player": {}}

        def answer(**zones):
            state = {"turn": 6, "gold": 5, "tribes": ["DEMON"], "shop": [], "opponents": [], "hand": [], "me": side(old), **zones}
            return sim.ask({"advise": state, "dump": True})["unknown"]
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(side(old), side(old), 10)["unknown"], [])
            self.assertEqual(sim.run(side(old), side(new), 10)["unknown"], ["BG21_030"])
            self.assertEqual(answer(hand=[new]), ["BG21_030"])
            self.assertEqual(answer(shop=[new]), [])
        finally:
            sim.close()

    def test_a_locked_card(self):
        """A card locked in hand (Seek Time's) takes no part in a triple: playing the third Conjurer beside
        it combines nothing. The lock is an enchantment whose data is the turns left."""
        m = {"card": "BG32_821", "atk": 8, "hp": 7, "tier": 6, "data": [1, 1, 0, 0]}
        locked = dict(m, ench=["TB_BaconShop_HP_068e3"], ench_data=[1])
        for other, ok in ((locked, True), (m, False)):
            r = self.replayed([m], {"k": "play", "i": 0, "pos": 1}, [m, m], [m, other])
            self.assertEqual("drop" not in r and r["checked"], ok, (r.get("drop"), r.get("detail")))

    def test_stacked_magnets(self):
        """A second Auto Assembler magnetized onto the same minion merges into the first's
        enchantment, +2/+2 becoming +4/+4: its Deathrattle then summons two Ancestral Automatons.
        One 3/4 loses to a 5/12; two, 6/6 each (+3/+2 for the other), win."""
        from taverncompass.sim import Simulator

        def us(k):
            return {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": [
                {"card": "BG31_177", "atk": 1, "hp": 1, "max_hp": 1, "tier": 2, "kw": {"DEATHRATTLE": 1},
                 "ench": ["BG32_172e"], "ench_data": [2 * k], "ench_data2": [2 * k]}]}
        them = {"hero": "TB_BaconShop_HERO_02", "tier": 4, "health": 30,
                "minions": [{"card": "BGS_004", "atk": 5, "hp": 12, "max_hp": 12, "tier": 1}]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us(1), them, 300, 1, False, 7)["loss"], 300)
            self.assertEqual(sim.run(us(2), them, 300, 1, False, 7)["win"], 300)
        finally:
            sim.close()

    def test_broodmother_whelp_size(self):
        """Broodmother's first number is the size of the Whelp its Avenge (4) summons. Four 1/1s
        leave a 10/12 at 8 Health: a 9/9 Whelp then trades with it, a 1/1 does not."""
        from taverncompass.sim import Simulator
        them = {"hero": "BG21_HERO_030", "tier": 2, "health": 30,
                "minions": [{"card": "BG22_001t2", "atk": 10, "hp": 12, "max_hp": 12, "tier": 1}]}

        def us(data):
            return {"hero": "BG22_HERO_305", "powers": ["BG22_HERO_305p"], "tier": 2, "health": 30,
                    "power_data": {"BG22_HERO_305p": data} if data else {},
                    "minions": [{"card": "BG22_001t2", "atk": 1, "hp": 1, "max_hp": 1, "tier": 1}] * 4}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us(None), them, 300, 1, False, 9)["loss"], 300)
            self.assertEqual(sim.run(us([9, 0, 8, 0]), them, 300, 1, False, 9)["tie"], 300)
        finally:
            sim.close()

    def test_a_rage_let_out(self):
        """Y'Shaarj's power acts in the fight of the turn it was used on, and only then."""
        from taverncompass.sim import Simulator
        sim = Simulator(BGSIM)
        whelp = {"card": "BG22_001t2", "atk": 1, "hp": 1, "max_hp": 1, "tier": 1}
        us = {"hero": "TB_BaconShop_HERO_92", "powers": ["TB_BaconShop_HP_103"], "tier": 3, "health": 30, "minions": [whelp]}
        try:
            for used, tied in (([1, 0, 0, 0], False), ([0, 0, 0, 0], True)):
                r = sim.run({**us, "power_data": {"TB_BaconShop_HP_103": used}}, {"hero": "BG21_HERO_030", "tier": 3, "health": 30, "minions": [whelp]}, 300, 1, False, 9)
                self.assertEqual(r["tie"] == 300, tied)
        finally:
            sim.close()

    def test_unholy_rituals_stack(self):
        """Each Unholy Ritual on an Undead is its own enchantment and Deathrattle (a Deathly Striker
        carried ten), and summons one Skeleton (the server's hotfix, in our engine fork). Our 1/1 with
        four of them leaves four Skeletons, enough for a 1/4; with two, two are not."""
        from taverncompass.sim import Simulator
        them = {"hero": "BG21_HERO_030", "tier": 2, "health": 30,
                "minions": [{"card": "BG22_001t2", "atk": 1, "hp": 4, "max_hp": 4, "tier": 1}]}

        def us(rituals):
            return {"hero": "BG31_HERO_006", "tier": 2, "health": 30,
                    "minions": [{"card": "BG25_011", "atk": 1, "hp": 1, "max_hp": 1, "tier": 2,
                                 "kw": {"DEATHRATTLE": 1}, "ench": ["BG37_900e"] * rituals}]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us(2), them, 300, 1, False, 6)["loss"], 300)
            self.assertEqual(sim.run(us(4), them, 300, 1, False, 6)["win"], 300)
        finally:
            sim.close()

    def test_trinkets(self):
        """Eternal Portrait gives Eternal Knights Taunt and Reborn at Start of Combat: the knight
        trades with the 1/6 twice and wins."""
        from taverncompass.sim import Simulator
        us = {"hero": "TB_BaconShop_HERO_56", "tier": 2, "health": 30,
              "minions": [{"card": "BG25_008", "atk": 4, "hp": 1, "max_hp": 1, "tier": 2}]}
        them = {"hero": "TB_BaconShop_HERO_55", "tier": 2, "health": 30,
                "minions": [{"card": "BG32_330", "atk": 1, "hp": 6, "max_hp": 6, "tier": 1}]}
        sim = Simulator(BGSIM)
        try:
            self.assertEqual(sim.run(us, them, 100, 1, False, 4)["loss"], 100)
            self.assertEqual(sim.run(dict(us, extras=["BG30_MagicItem_301"]), them, 100, 1, False, 4)["win"], 100)
        finally:
            sim.close()
