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

    def test_our_counters_are_the_players_own(self):
        """The counters attached for a combat stay from it: ours go on in the player's own tags."""
        t = turn7()
        g = t.parser.game
        pe = g.player_entity(g.local_player_id)
        old = next(e for e in g.in_play.values() if e.card_id == "Bacon_TagTransferPlayerE" and e.tag("ATTACHED") == str(pe.id))
        old.tags["TAVERN_SPELL_ATTACK_INCREASE"], pe.tags["TAVERN_SPELL_ATTACK_INCREASE"] = "16", "20"
        self.assertEqual(t.recruit_snapshot()["me"]["player"]["TAVERN_SPELL_ATTACK_INCREASE"], 20)

    def test_effects_for_the_simulator(self):
        """What lasts this game or waits for the next purchase, by its enchantment: on the player or the hero, added up
        where each copy counts; the types of Eonar's Favor from the Tavern's minions that carry it."""
        from taverncompass.logparse import Entity
        from taverncompass.sim import side_input
        t = turn7()
        g = t.parser.game
        me, hero = g.player_entity(g.local_player_id), t._local_hero(g)
        shop = [e for e in t._minions.values() if e.tag("ZONE") == "PLAY" and e.tag("CONTROLLER") != str(g.local_player_id)]
        host = next(e for e in shop if len(cards.races_of(e.card_id)) == 1)

        def attach(card, to, a=0, b=0, creator="7"):
            n = max(g.entities) + 1
            g.entities[n] = g.in_play[n] = Entity(n, card, tags={"CARDTYPE": "ENCHANTMENT", "ZONE": "PLAY", "ATTACHED": str(to.id),
                                                                 "TAG_SCRIPT_DATA_NUM_1": str(a), "TAG_SCRIPT_DATA_NUM_2": str(b), "CREATOR": creator})
        for card, to, a, b in (("BG37_009e", hero, 1, 0), ("BG37_009e", hero, 2, 0), ("BG31_330e", hero, 1, 0), ("BG31_873pe2", me, 8, 0),
                               ("BG34_854pe", me, 26, 26), ("BG34_Treasure_917e", me, 0, 0), ("BG_ShopBuff_Elemental", me, 2, 3)):
            attach(card, to, a, b)
        me.tags["1853"] = "9"
        attach("BG_ShopBuff_MultiRace_Ench", host, 3, 4)
        attach("BG_ShopBuff_MultiRace_Ench", host, creator="8")  # another cast, its numbers not in the log yet
        race = cards.races_of(host.card_id)[0]
        got = side_input(t.recruit_snapshot()["me"])["player"]
        for k, v in {"BATTLECRY_OFF": 4,  # one was there
                      "SPELL_OFF": 1, "TURN_TAVERN": 8, "REFRESH_ATK": 26, "BG34_Treasure_917": 1, "ELEMENTAL_ATK": 2,
                     "ELEMENTAL_HP": 3, "1853": 9, f"{race}_TAVERN_ATK": 6, f"{race}_TAVERN_HP": 7}.items():
            self.assertEqual(got.get(k), v, k)
        hero.tags["PLAYER_TECH_LEVEL"] = "6"  # a client started again brings the Tier with the hero
        t.on_tag(g, me, "RESOURCES", "9", "9")
        self.assertEqual((t.game.tier, t.recruit_snapshot()["me"]["tier"]), (6, 6))

    def test_free_refreshes_kept_for_the_next_turn(self):
        """In the Timewarped Tavern the Refresh button has no count yet: the enchantment says it."""
        t = turn7()
        g = t.parser.game
        self.assertEqual(t.recruit_snapshot()["free_refreshes"], 0)
        kept = next(e for e in g.in_play.values() if e.card_id == "Bacon_TagTransferPlayerE"
                    and e.tag("CONTROLLER") == str(g.local_player_id))
        kept.card_id, kept.tags["BACON_FREE_REFRESH_COUNT"] = "Bacon_Free_Refresh_Player_Ench", "2"
        self.assertEqual(t.recruit_snapshot()["free_refreshes"], 2)

    def test_resilient(self):
        """The log's name for it is KEYWORD_RESILIENT: read as RESILIENT, no fight ever had it."""
        t = turn7()
        ids = {}
        t.recruit_snapshot(ids)
        t.parser.game.entity(ids["board"][0]).tags["KEYWORD_RESILIENT"] = "1"
        self.assertEqual([m["kw"].get("KEYWORD_RESILIENT") for m in t.recruit_snapshot()["me"]["minions"]][:2], [1, None])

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
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG31_301", "pos": 2}), f"打出 {n}  第 3 位")
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG31_301", "pos": None}), f"打出 {n}")
        self.assertEqual(ingame.advice_text({"kind": "freeze"}), "冻结")
        self.assertEqual(ingame.advice_text({"kind": "upgrade"}), "升本")
        moved = {"best": {"kind": "end"}, "order": [{"kind": "move", "card": "BG31_301", "i": 0, "to": 3}]}
        self.assertEqual([c.text for c in ingame.advice_rows((moved, True))[0]], ["建议", f"{n} 移到第 4 位"])

    def test_what_it_is_used_on(self):
        n, m = cards.name_of("BG31_301"), cards.name_of("BG28_300")
        on = {"zone": "board", "i": 2, "card": "BG31_301", "twin": None}
        self.assertEqual(ingame.advice_text({"kind": "power", "card": "X", "on": on}), f"英雄技能  给 {n}")
        power = "TB_BaconShop_HP_068"  # said by name: a hero can have two
        self.assertEqual(ingame.advice_text({"kind": "power", "card": power}), f"技能 {cards.name_of(power)}")
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG28_300", "pos": None, "on": dict(on, twin=[2, 3])}),
                         f"打出 {m}  给 {n} 左数第 2 个")
        for kind, verb in (("sell", "卖"), ("activate", "使用")):  # two of one name on the board
            self.assertEqual(ingame.advice_text({"kind": kind, "card": "BG28_300", "twin": [2, 2]}), f"{verb} {m} 右边的")
        self.assertEqual(ingame.advice_text({"kind": "magnetize", "card": "BG28_300", "target": "BG31_301", "twin": [1, 2]}),
                         f"{m}  吸附到 {n} 左边的")
        self.assertEqual(ingame.advice_text({"kind": "play", "card": "BG28_300", "pos": 0, "mode": 1}),
                         f"打出 {m}  第 1 位  右边")

    def test_a_long_name_stays_whole_on_its_own_line(self):
        def lines(target):
            a = {"kind": "magnetize", "card": "BG_DEEP_015", "target": target}
            return [row[1].text for row in ingame.advice_rows(({"best": a}, True))]
        self.assertEqual(lines("BG37_Giant_911"), ["义肢假手  吸附到", "时空扭曲深海融合怪"])
        self.assertEqual(lines("BG30_123"), ["义肢假手", "吸附到 无畏的食客"])

    def test_nothing_left_to_do(self):
        """The player cannot end the turn, nor leave the Timewarped Tavern: neither is advised."""
        for kind in ("end", "leave"):
            self.assertEqual(ingame.advice_rows(({"best": {"kind": kind}, "order": []}, True)), [])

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
