"""The advisor: the recruit snapshot from the log, the engine game made of it, the panel and the
session's request flow."""
import tempfile
import unittest
from pathlib import Path

from taverncompass import cards
from taverncompass import events as ev
from taverncompass.panels import ingame
from taverncompass.store import Store

from .helpers import FOLDER, fixture_bytes
from .test_sim import BGSIM


def turn7_lines() -> list:
    """The first game of the fixture up to turn 7 of its shop phase, a buy in (ICC_901 played): 6 gold
    left of 9, tier 5, five cards in hand (two minions, three spells), four minions and a spell for sale."""
    lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
    start = next(i for i, x in enumerate(lines) if "GameState" in x and "Entity=GameEntity tag=TURN value=13 " in x)
    return lines[:start + 1500]


def turn7():
    from taverncompass.game import Tracker
    t = Tracker()
    t.set_log_path(FOLDER)
    t.feed_lines(turn7_lines())
    return t


class SnapshotTest(unittest.TestCase):
    def test_turn7(self):
        snap = turn7().recruit_snapshot()
        self.assertEqual((snap["turn"], snap["me"]["tier"], snap["gold"], snap["upgrade"]), (7, 5, 6, 10))
        self.assertEqual([m["card"] for m in snap["me"]["minions"]][-1], "BG26_ICC_901")
        self.assertEqual([(c["card"], c.get("spell", False)) for c in snap["hand"]],
                         [("BG30_123", False), ("BG24_715", False), ("BG28_503", True), ("BG28_503", True),
                          ("BG20_GEM", True)])
        self.assertEqual([(c["card"], c.get("atk"), c.get("hp"), c["frozen"]) for c in snap["shop"]],
                         [("BG26_147", 3, 3, False), ("BG28_300", 1, 1, False), ("BG31_301", 5, 6, False),
                          ("BG37_180", 3, 1, False), ("BG28_520", None, None, False)])
        self.assertEqual((snap["next"], snap["last"], snap["result"]), (3, 6, "L"))
        seen = {o["seat"]: (o["board_turn"], [m["card"] for m in o["board"]]) for o in snap["opponents"]}
        self.assertEqual(seen[6], (6, ["BG28_590", "BG26_159", "BG34_Giant_302", "BG29_503", "BG28_303"]))
        self.assertEqual(seen[3], (0, []))  # never fought yet

    def test_none_in_combat(self):
        from taverncompass.game import Tracker
        t = Tracker()
        t.set_log_path(FOLDER)
        lines = turn7_lines()
        t.feed_lines(lines[:next(i for i, x in enumerate(lines) if "Entity=GameEntity tag=TURN value=12 " in x) + 1])
        self.assertIsNone(t.recruit_snapshot())


@unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
class RecruitTest(unittest.TestCase):
    def test_engine_matches_the_log(self):
        """The engine's game made of the snapshot has the log's board, hand, Tavern, gold, tier and
        prices, the lobby's types, and the opponents' boards as we last saw them."""
        from taverncompass.sim import Simulator
        snap = turn7().recruit_snapshot()
        sim = Simulator(BGSIM)
        try:
            got = sim.ask({"advise": snap, "dump": True})
        finally:
            sim.close()
        stats = lambda c: (c["card"], c.get("atk"), c.get("hp"))  # noqa: E731
        self.assertEqual([stats(m) for m in got["board"]], [stats(m) for m in snap["me"]["minions"]])
        self.assertEqual([stats(c) for c in got["hand"]], [stats(c) for c in snap["hand"]])
        self.assertEqual([stats(c) for c in got["shop"]], [stats(c) for c in snap["shop"]])
        self.assertEqual((got["gold"], got["tier"], got["upgrade"], got["refresh"], got["turn"]), (6, 5, 10, 1, 7))
        self.assertEqual((got["hero"], got["powers"][0], got["health"]), ("TB_BaconShop_HERO_62", "TB_BaconShop_HP_068", 15))
        self.assertEqual(sorted(got["lobby"]), sorted(snap["tribes"]))
        self.assertEqual({o["seat"]: [m["card"] for m in o["seen"]] for o in got["opponents"]},
                         {o["seat"]: [m["card"] for m in o["board"]] for o in snap["opponents"]})
        self.assertEqual((got["next"], got["unknown"], got["unmatched"]), (3, [], []))


ANSWER = {"best": {"kind": "buy", "i": 2, "card": "BG31_301"}, "order": []}


class PanelTest(unittest.TestCase):
    def test_a_chained_card_is_not_played(self):
        """A card chained until next turn (LITERALLY_UNPLAYABLE) was advised (2026-12-23)."""
        t = turn7()
        ids = {}
        t.recruit_snapshot(ids)
        for i in ids["hand"]:
            t.parser.game.entity(i).tags["LITERALLY_UNPLAYABLE"] = "1"
        snap = t.recruit_snapshot()
        self.assertTrue(snap["hand"] and all(c["locked"] == 1 for c in snap["hand"]))

    def test_a_used_activate(self):
        """An Activate used this turn was advised again (2026-12-23)."""
        t = turn7()
        ids = {}
        t.recruit_snapshot(ids)
        for i, v in zip(ids["board"], "01"):
            t.parser.game.entity(i).tags["INTERACTABLE_OBJECT"] = v
        self.assertEqual([m.get("used", 0) for m in t.recruit_snapshot()["me"]["minions"]][:2], [1, 0])

    def test_texts(self):
        n = cards.name_of("BG31_301")
        self.assertEqual(ingame.advice_text(ANSWER["best"]), f"买 {n}")
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG31_301", "pos": 2, "board": 4}), f"打出 {n}  第 3 位")
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG31_301", "pos": 0, "board": 0}), f"打出 {n}")
        self.assertEqual(ingame.advice_text({"kind": "freeze", "frozen": True}), "解冻")
        self.assertEqual(ingame.advice_text({"kind": "upgrade"}), "升本")
        moved = {"best": {"kind": "end"}, "order": [{"kind": "move", "card": "BG31_301", "i": 0, "to": 3}]}
        self.assertEqual([c.text for c in ingame.advice_rows((moved, True))[0]], ["建议", f"{n} 移到第 4 位"])

    def test_stale_and_marks(self):
        g = ev.BgGame(hero_card="H", shop_slots=["a", "b", "c", "d"])
        self.assertEqual(ingame.advice_rows((ANSWER, True))[0][1].style, "gold")
        self.assertEqual(ingame.advice_rows((ANSWER, False))[0][1].style, "dim")  # a newer state is being looked at
        self.assertEqual(ingame.advice_marks(g, (ANSWER, True)), [(2, 4, "买")])
        self.assertEqual(ingame.advice_marks(g, (ANSWER, False)), [])
        play = {"kind": "play", "i": 0, "card": "BG32_330"}
        later = {"best": play, "cands": [play, {"kind": "buy", "i": 1, "card": "BG31_301"}, {"kind": "end"}]}
        self.assertEqual(ingame.advice_marks(g, (later, True)), [])  # only what to do next: no "buy" beside another advice
        ending = {"best": play, "cands": [play, {"kind": "end"}, {"kind": "buy", "i": 1, "card": "BG31_301"}]}
        self.assertEqual(ingame.advice_marks(g, (ending, True)), [])
        self.assertEqual(ingame.advice_rows((None, True)), [])  # the advisor failed


class FakeAdvisor:
    def __init__(self):
        self.asked, self.done = [], None

    def want(self, key, snap):
        self.asked.append((key, snap))

    def result(self):
        return self.done

    def pending(self):
        return False


class SessionAdviceTest(unittest.TestCase):
    def test_request_show_and_switch_off(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            w = FakeAdvisor()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), advisor=w)
            lines = turn7_lines()
            s.set_log_path(FOLDER)
            s.feed(lines)
            self.assertEqual(w.asked, [])  # not live yet: catching up on the log
            s.caught_up()
            self.assertEqual(len(w.asked), 1)
            s.feed(["\n"])
            self.assertEqual(len(w.asked), 1)  # nothing changed: not asked again
            w.done = (w.asked[0][0], ANSWER)
            s.tick()
            self.assertIn("建议 买 ", s.panel.text())
            self.assertIn(("shop", 2, 5, "买"), s.marks)
            s.set_advise(False)
            self.assertNotIn("建议", s.panel.text())
            self.assertNotIn(("shop", 2, 5, "买"), s.marks)
            store.close()
