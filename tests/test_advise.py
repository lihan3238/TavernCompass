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

NET = Path(__file__).resolve().parent.parent / "ai/advisor.safetensors"  # what releases carry; not in the repository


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

    def test_marks_of_a_spell_in_hand(self):
        """One that is locked for some turns, and what a Timewarped Scroll has become."""
        t, ids = turn7(), {}
        t.recruit_snapshot(ids)
        head = "D 20:00:00.0000000 GameState.DebugPrintPower() -     "
        for n, (ench, turns, to) in enumerate((("TB_BaconShop_HP_068e3", 2, ids["hand"][2]), ("BG34_Treasure_610e", 0, ids["hand"][3]), ("TB_BaconShopBadsongE", 0, ids["hand"][4]))):
            tags = {"ZONE": "PLAY", "CARDTYPE": "ENCHANTMENT", "ATTACHED": to, "TAG_SCRIPT_DATA_NUM_1": turns}
            t.feed_lines([f"{head}FULL_ENTITY - Creating ID={99001 + n} CardID={ench}\n", *(f"{head}    tag={k} value={v}\n" for k, v in tags.items()),
                          f"{head}TAG_CHANGE Entity=GameEntity tag=STEP value=MAIN_ACTION \n"])
        hand = t.recruit_snapshot()["hand"]
        self.assertEqual([(c.get("ench"), c.get("ench_data")) for c in hand[2:]], [(["TB_BaconShop_HP_068e3"], [2]), (["BG34_Treasure_610e"], [0]), (None, None)])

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

    @unittest.skipUnless(NET.exists(), "no network here")
    def test_the_network_of_the_releases_fits_this_engine(self):
        """Another number of inputs, and every player is without advice. By each version of the rules, too: after a patch
        a server plays the one before for hours."""
        from taverncompass import rules
        from taverncompass.sim import Simulator
        for version in rules.prints():
            sim = Simulator(BGSIM, version)
            try:
                got = sim.ask({"advise": turn7().recruit_snapshot(), "net": str(NET), "ms": 50, "seed": 1})
            finally:
                sim.close()
            self.assertTrue("best" in got or got.get("unknown"), (version, got))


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
        where each copy counts; Eonar's Favor cast by cast, or as the Tavern's minions carry its sum."""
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
        race = cards.races_of(host.card_id)[0]
        attach("BG_ShopBuff_MultiRace_Ench", host, 3, 4)  # cast before the overlay ran
        g.entities[9001] = Entity(9001, "BG35_912", tags={"CONTROLLER": str(g.local_player_id), "TAG_SCRIPT_DATA_NUM_1": "3", "TAG_SCRIPT_DATA_NUM_2": "3"})
        g.entities[9002] = Entity(9002, next(c for c, r in cards._table()[0].items() if r.get("races") == ["ALL"]))
        t.recruit_snapshot()
        t.on_block(g, "PLAY", g.entities[9001], host.id)  # each cast is one POWER block
        for target in (host.id, 9002):
            t.on_block(g, "POWER", g.entities[9001], target)
        got = side_input(t.recruit_snapshot()["me"])["player"]
        for k, v in {"BATTLECRY_OFF": 4,  # one was there
                      "SPELL_OFF": 1, "TURN_TAVERN": 8, "REFRESH_ATK": 26, "BG34_Treasure_917": 1, "ELEMENTAL_ATK": 2,
                     "ELEMENTAL_HP": 3, "1853": 9, f"{race}_TAVERN_ATK": 6, f"{race}_TAVERN_HP": 7,
                     "ALL_TAVERN_ATK": 3, "ALL_TAVERN_HP": 3}.items():
            self.assertEqual(got.get(k), v, k)
        hero.tags["PLAYER_TECH_LEVEL"] = "6"  # a client started again brings the Tier with the hero
        t.on_tag(g, me, "RESOURCES", "9", "9")
        self.assertEqual((t.game.tier, t.recruit_snapshot()["me"]["tier"]), (6, 6))

    def test_a_trinket_and_a_quest_offer(self):
        """The options with what a trinket costs now and the Reward of each Quest; what the same card asked before."""
        from taverncompass.events import Offer
        from taverncompass.logparse import Entity
        t = turn7()
        g = t.parser.game
        g.entities[9001] = Entity(9001, "BG32_MagicItem_926", tags={"COST": "0"})
        g.entities[9002] = Entity(9002, "BG27_Quest_801", tags={"TAG_SCRIPT_DATA_ENT_1": "9003"})
        g.entities[9003] = Entity(9003, "BG28_Reward_509")

        def see(category, source, *ids):
            t.game.offers.append(Offer("choice", 1, [], list(ids), source_card=source, category=category, turn=t.game.turn))
            return {k: v for k, v in t.recruit_snapshot()["choice"].items() if k != "by"}
        self.assertEqual(see("trinket", "BG32_HERO_002p", 9001),
                         {"kind": "trinket", "source": "BG32_HERO_002p", "options": [{"card": "BG32_MagicItem_926"}], "costs": [0]})
        self.assertEqual(see("quest", "BG24_QuestsPlayerEnch_t", 9002),
                         {"kind": "quest", "source": "BG24_QuestsPlayerEnch_t", "options": [{"card": "BG27_Quest_801"}],
                          "rewards": ["BG28_Reward_509"]})
        got = []
        for _ in range(2):
            got.append(see("discover", "BG28_521", 9001).get("nth"))
            t.game.offers[-1].picked = [("BG32_MagicItem_926", "")]
        self.assertEqual(got, [None, 1])

    def test_what_a_power_has_counted(self):
        """The progress of the powers that have it in tags of their own, or in no tag at all (2026-12-25)."""
        from taverncompass.sim import side_input
        from taverncompass.logparse import Entity
        t = turn7()
        g = t.parser.game
        me = str(g.local_player_id)
        power = next(e for e in g.in_play.values() if e.tag("CARDTYPE") == "HERO_POWER" and e.tag("CONTROLLER") == me)
        shop = [e for e in t._minions.values() if e.tag("ZONE") == "PLAY" and e.tag("CONTROLLER") != me and e.tag("CARDTYPE") == "MINION"]

        def see(card, **tags):
            power.card_id = card
            for i in "1234":
                power.tags.pop(f"TAG_SCRIPT_DATA_NUM_{i}", None)
            power.tags.update(tags)
            return t.recruit_snapshot()
        kael = "TB_BaconShop_HP_066"
        self.assertEqual(see(kael, BACON_VERDANTSPHERES="2")["me"]["power_data"][kael], [2, 0, 0, 0])
        self.assertEqual(see("TB_BaconShop_HP_103", BACON_HERO_POWER_ACTIVATED="1")["me"]["power_data"]["TB_BaconShop_HP_103"], [1, 0, 0, 0])
        shop[0].tags["DARKMOON_TICKET"] = "1"
        s = see("TB_BaconShop_HP_101", BACON_COMEONECOMEALL="1")
        self.assertEqual((s["me"]["power_data"]["TB_BaconShop_HP_101"][0], sum(c.get("ticket", 0) for c in s["shop"])), (1, 1))

        buy = Entity(9001, "TB_BaconShop_DragBuy", tags={"CONTROLLER": me, "ZONE": "PLAY"})
        for e in shop[:3]:
            t.on_block(g, "PLAY", buy, e.id)
        for n, (card, tags) in enumerate((("BG34_889", {}), ("BG34_889", {}),  # "Start of Combat: double...", waiting for the fight
                                          ("BG33_112t", {"TAG_SCRIPT_DATA_NUM_1": "6", "TAG_SCRIPT_DATA_NUM_2": "2"}),
                                          ("BG27_Quest_801", {"QUEST": "1", "QUEST_PROGRESS": "7", "QUEST_PROGRESS_TOTAL": "20",
                                                              "QUEST_REWARD_DATABASE_ID": "110309"}))):
            g.in_secret[9010 + n] = Entity(9010 + n, card, tags={"CONTROLLER": me, "ZONE": "SECRET", **tags})
        side = side_input(t.recruit_snapshot()["me"])
        self.assertEqual([side["player"].get(k) for k in ("BG34_889", "BG28_573", "CARAPACE_ATK", "CARAPACE_HP")], [2, None, 6, 2])
        self.assertEqual(side["quests"], [{"card": "BG27_Quest_801", "reward": "BG28_Reward_509", "progress": 7, "goal": 20}])
        kurtrus, pot, galewing = "BG20_HERO_280p5", "BG21_HERO_020p", "BG20_HERO_283p"
        self.assertEqual(see(kurtrus, TAG_SCRIPT_DATA_NUM_1="1")["me"]["power_memory"], {kurtrus: [e.card_id for e in shop[1:3]]})
        self.assertNotIn("power_memory", see(kurtrus, TAG_SCRIPT_DATA_NUM_1="3")["me"])
        power.card_id = pot
        t.on_block(g, "PLAY", power, shop[0].id)
        self.assertEqual(see(pot, TAG_SCRIPT_DATA_NUM_1="2")["me"]["power_memory"], {pot: [shop[0].card_id]})
        see(galewing + "_t2", TAG_SCRIPT_DATA_NUM_1="1")
        self.assertEqual(see(galewing)["me"]["power_memory"], {galewing: [galewing + "_t2"]})

        def off(card, **tags):
            s = see(card, **tags)
            return s["me"]["powers"].index(card) in s["power_off"]
        kragg, brann = "TB_BaconShop_HP_076", "TB_BaconShop_HP_048"
        self.assertEqual([off(kragg, HERO_POWER_DISABLED=v) for v in "10"], [True, False])  # Shark Bait: 0 again
        self.assertEqual([off(brann), off(brann, USE_ALTERNATE_CARD_TEXT="1", TAG_SCRIPT_DATA_NUM_1="1"), off(brann)],
                         [False, False, True])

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
            foe = next(o for o in s.tracker.game.opponents.values() if o.tier)
            foe.tier += 1
            s.feed(["\n"])
            s._request_advice()
            self.assertEqual(len(w.asked), 1)  # nor for an opponent's upgrade: the advice stays still
            w.done = (w.asked[0][0], ANSWER)
            s.tick()
            self.assertIn("建议 买 ", s.panel.text())
            self.assertIn(("shop", 2, 5, "买"), s.marks)
            s.set_advise(False)
            self.assertNotIn("建议", s.panel.text())
            self.assertNotIn(("shop", 2, 5, "买"), s.marks)
            store.close()
