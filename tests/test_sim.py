"""Combat odds: the bgsim answer -> rates, the panel rows, the session's request flow."""
import copy
import tempfile
import unittest
from pathlib import Path

from taverncompass import events as ev
from taverncompass.panels import ingame
from taverncompass.sim import Odds, odds, side_input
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
        self.assertEqual((o.dealt, o.taken), ((12, 13), (6, 8)))  # 10th to 90th percentile of each histogram
        self.assertEqual((capped.dealt, capped.taken), ((5, 5), (5, 5)))
        self.assertEqual((ingame.odds_text(o), ingame.damage_text(o)), ("胜 50%  平 10%  负 40%", "赢了打 12–13  输了掉 6–8"))

    def test_rows(self):
        g = ev.BgGame(hero_card="H", turn=7)
        rows = [[c.text for c in r] for r in ingame.odds_rows(g, (Odds(1000, .6, .1, .3, .05, 0, []), 5))]
        self.assertEqual(rows, [["模拟", "胜 60%  平 10%  负 30%"]])  # the lethal lines are in the banner
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .6, .1, .3, .05, 0, []))]
        self.assertEqual(rows, [["输了 17% 会死"]])  # 5% of all fights, a sixth of the losses
        rows = [[c.text for c in r] for r in ingame.lethal_rows(Odds(1000, .07, .08, .85, .85, .02, []))]
        self.assertEqual(rows, [["输了 100% 会死"], ["赢了 29% 斩杀"]])
        self.assertEqual(ingame.odds_rows(g, None), [])


class FakeWorker:
    def __init__(self):
        self.asked = []
        self.done = None

    def want(self, key, us, them, cap, ghost, turn=0):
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
            self.assertIn("胜 70%  平 10%  负 20%", s.panel.text())
            self.assertIn("赢了 43% 斩杀", s.banner_panel.text())  # 30% of fights, of 70% won
            s._in_game(g)
            self.assertEqual(len(w.asked), 1)  # same boards: not asked again
            g.shop = []  # combat: no odds
            self.assertNotIn("模拟", s._in_game(g).text())
            g.shop, g.turn = ["x"], 7  # the board is 3 turns old now: no win rate from it
            self.assertNotIn("模拟", s._in_game(g).text())
            self.assertEqual(len(w.asked), 2)  # asked again after the combat
            self.assertIsNone(s.banner_panel)  # nor a kill share while the bound says no kill
            g.tier, g.my_board = 4, [ev.Minion("X", "甲", 5, 5, tier=3), ev.Minion("Y", "乙", 5, 5, tier=3)]
            w.done = (w.asked[-1][0], Odds(1000, .7, .1, .2, 0, .3, []))
            s.tick()  # 4 + 3 + 3 >= 9 health: a win can kill; the old board says how often
            self.assertEqual(s.banner_panel.text(), "[下一场] 赢了 43% 斩杀 按第 4 回合阵容")
            w.done = (w.asked[-1][0], Odds(1000, .7, .1, .2, 0, 0, []))
            s.tick()  # the simulation finds no kill: the bound stays
            self.assertIn("赢了可能斩杀 你满伤 10  它 9 血", s.banner_panel.text())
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
            def run(self, us, them, n, seed=1, ghost=False, turn=0):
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
                return ans["win"] / ans["n"], ans["loss"] / ans["n"]
            no_deity = [{k: v for k, v in s.items() if k != "deity"} for s in (us, them)]
            self.assertEqual(rates(*no_deity, 7), (1.0, 0.0))  # what we showed before
            win, loss = rates(us, them, 7)
            self.assertLess(win, 0.1)
            self.assertGreater(loss, 0.3)
            self.assertGreater(rates(us, them, 6)[0], 0.3)  # before turn 7 Vanndar copies nothing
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
                         ([], ["BG32_330_G"], ["TB_BaconShop_HP_041c"]))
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
