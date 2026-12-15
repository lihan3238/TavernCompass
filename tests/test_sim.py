"""Combat odds: the bgsim answer -> rates, the panel rows, the session's request flow."""
import copy
import tempfile
import unittest
from pathlib import Path

from taverncompass import events as ev
from taverncompass.panels import ingame
from taverncompass.sim import Odds, odds, side_input
from taverncompass.store import Store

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
        self.assertEqual((o.dealt, o.taken), ((12, 13), (6, 8)))  # 10th to 90th percentile of each histogram
        self.assertEqual((capped.dealt, capped.taken), ((5, 5), (5, 5)))
        rows = [[c.text for c in r] for r in ingame.fight_rows(o)]
        self.assertEqual(rows[:2], [["本场", "胜 50% · 平 10% · 负 40%"], ["伤害", "赢了打 12–13 · 输了掉 6–8"]])

    def test_rows(self):
        g = ev.BgGame(hero_card="H", turn=7)
        rows = [[c.text for c in r] for r in ingame.odds_rows(g, (Odds(1000, .6, .1, .3, .05, 0, []), 5))]
        self.assertEqual(rows, [["模拟", "胜 60% · 平 10% · 负 30%"]])  # the lethal lines are in the banner
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .6, .1, .3, .05, 0, []))]
        self.assertEqual(rows, [["输了", "17% 会被打死"]])  # 5% of all fights, a sixth of the losses
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .07, .08, .85, .85, .02, []))]
        self.assertEqual(rows, [["输了", "100% 会被打死"], ["赢了", "29% 能打死它"]])
        self.assertEqual(ingame.odds_rows(g, None), [])


class FakeWorker:
    def __init__(self):
        self.asked = []
        self.done = None

    def want(self, key, us, them, cap, ghost):
        self.asked.append((key, us, them, cap, ghost))

    def result(self):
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
            self.assertIn("胜 70% · 平 10% · 负 20%", s.panel.text())
            self.assertIn("赢了 43% 能打死它", s.banner_panel.text())  # 30% of fights, of 70% won
            s._in_game(g)
            self.assertEqual(len(w.asked), 1)  # same boards: not asked again
            g.shop = []  # combat: no odds
            self.assertNotIn("模拟", s._in_game(g).text())
            g.shop, g.turn = ["x"], 7  # the board is 3 turns old now: it says little
            self.assertNotIn("模拟", s._in_game(g).text())
            self.assertEqual(len(w.asked), 1)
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
            self.assertTrue(s.banner_panel.title.startswith("本场 · 对 "))
            w.done = (key, Odds(1000, .55, .15, .3, 0, 0, []))
            s.tick()
            self.assertNotIn("胜 55%", s.panel.text())  # in the banner only
            self.assertEqual(s.banner_panel.rows[0][0].text, "胜 55% · 平 15% · 负 30%")
            ghost = copy.deepcopy(s._held)
            ghost.opponents[seat].dead_turn = 2  # a dead player's last board: it takes no damage
            strip = ingame.fight_strip(ghost, Odds(1000, .6, .1, .3, 0, 0, [], [], (9, 12), (4, 6)), False)
            self.assertTrue(strip.title.endswith("的旧阵容（已出局）"))
            self.assertEqual(strip.rows[1][0].text, "输了掉 4–6")  # no "赢了打"
            strip = ingame.fight_strip(s._held, Odds(1000, .2, .1, .7, .35, .05, []), False)
            self.assertEqual([r[0].text for r in strip.rows[1:]], ["输了 50% 会被打死", "赢了 25% 能打死它"])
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
            self.assertEqual(store.totals().placements, [8, 1])  # recorded at once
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
            def run(self, us, them, n, seed=1, ghost=False):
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
        w.want("b", dict(US, tier=2), THEM, None, False)  # replaced before it starts
        w.want("c", dict(US, tier=3), THEM, None, False)
        gate.set()
        while (w.result() or ("",))[0] != "c" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(seen, [1, 3])
        self.assertEqual(w.result()[1].win, 1.0)
        w.want("d", dict(US, tier=9), THEM, None, False)
        while (w.result() or ("",))[0] != "d" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual((w.result()[1], w.error), (None, "bgsim died"))


class PoolTest(unittest.TestCase):
    def test_refresh_odds(self):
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
        before = pool.refresh_odds(ev.BgGame(hero_card="H", tier=2, confirmed_races=g.confirmed_races), [name])[name]
        after = pool.refresh_odds(g, [name])[name]
        self.assertTrue(0 < after < before < 1)  # fewer copies left: less likely
        self.assertEqual(pool.refresh_odds(g, ["没有这张卡"]), {"没有这张卡": 0.0})
        # drawn without replacement: 2 wanted copies among 4, a shop of 2 -> 1 - C(2,2)/C(4,2) = 5/6
        self.assertAlmostEqual(pool._none_shown({"a": 1, "b": 1, "c": 2}, ["a", "b"], 2), 1 / 6)
        both = pool.refresh_any(g, [name, next(n for n in offered if n != name)])
        self.assertTrue(after < both < 1)
