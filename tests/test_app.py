"""Store, panels and the session that ties them together."""
import json
import os
from collections import Counter
import tempfile
import time
import unittest
from importlib import reload
from pathlib import Path

from taverncompass import events as ev
from taverncompass.events import base_hero_id
from taverncompass.panels import base, between, hero, ingame, lobby, tiers
from taverncompass.store import Store

from .helpers import fixture_bytes, replay


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / "games.sqlite")
        _, events = replay()
        self.g1, self.g2 = [e.game for e in events if isinstance(e, ev.GameEnded)]

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def test_record_once_and_rewrite(self):
        self.assertTrue(self.store.record(self.g1))
        self.assertFalse(self.store.record(self.g1))  # the log is read again after a restart
        self.assertTrue(self.store.record(self.g2))
        self.store.db.execute("UPDATE games SET placement = 7 WHERE seed = '1474019145'")
        self.store.record(self.g1)  # a parser fix corrects rows still in the current log
        heroes = {name: (n, avg, first) for name, n, avg, _top4, first, _d in self.store.per_hero()}
        self.assertEqual(heroes["玛维·影歌"][:2], (1, 8.0))
        self.assertEqual(heroes["厨师曲奇"][1:], (1.0, 1.0))

    def test_rating_survives_a_reread(self):
        self.store.record(self.g1)
        self.store.set_rating("1474019145", 4569, 4500)
        self.store.record(self.g1)  # the log read again: the rating HDT wrote stays
        self.assertEqual(self.store.rating_of("1474019145"), (4569, 4500))

    def test_incomplete_games_are_not_recorded(self):
        self.g1.completed = False
        self.assertFalse(self.store.record(self.g1))
        self.assertEqual(self.store.totals().placements, [])

    def test_totals(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        self.assertEqual(self.store.totals().placements, [8, 1])

    def test_session_and_picks(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        tw = self.g1.offers[0].picked[0][0]
        self.assertEqual(tw, "BG34_Giant_041")
        now = self.g2.ended_at + 60
        session = self.store.session(now)
        self.assertEqual([(g["hero"], g["place"]) for g in session], [("厨师曲奇", 1), ("玛维·影歌", 8)])
        self.assertEqual(self.store.session(now + 3 * 3600), [])  # a break of more than 2 hours: a new session
        self.store.set_rating("1474019145", 4569, 4500)
        self.store.set_rating("1503672337", 4500, 4601)
        text = between.waiting(session=self.store.session(now)).text()
        self.assertIn("本次 2 局  均 4.5 名  4569→4601  +32", text)
        self.assertIn("厨师曲奇 第 1 名 +101 机械", text)
        self.assertNotIn("金", text)
        many = [dict(session[0], seed=str(i), place=i % 8 + 1) for i in range(10)]  # newest first
        rows = between.session_rows(many, None)
        self.assertTrue(rows[0][0].text.startswith("本次 10 局"))  # the totals count every game
        self.assertEqual([r[0].action for r in rows[1:9]], [f"game:{i}" for i in range(8)])  # the newest 8
        self.assertEqual(rows[-1][0].text, "还有 2 局")
        opened = between.waiting(session=self.store.session(now), shown="1503672337").text()
        self.assertGreater(opened.count("|"), text.count("|") + 5)  # the final board, a minion a line
        picks = {r[1]: r for r in self.store.per_pick()}
        self.assertEqual(len(picks), 5)
        self.assertEqual(picks["BG34_Giant_041"][:4], ("timewarp", "BG34_Giant_041", 1, 8.0))
        self.assertEqual(self.store.ratings(), [4500, 4601])
        self.assertEqual(base.sparkline([4500, 4601, 4550]), "▁█▄")
        self.assertIn("分数 4601 ▁█", between.waiting(rating=4601, ratings=self.store.ratings()).text())

    def test_tribe_records(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        self.store.set_rating("1503672337", 4500, 4601)
        races = self.store.race_spreads()
        self.assertEqual(races["BEAST"].places, [1, 0, 0, 0, 0, 0, 0, 1])
        self.assertEqual((races["BEAST"].avg_place, races["BEAST"].top4, races["BEAST"].net, races["BEAST"].rated),
                         (4.5, 0.5, 101, 1))
        self.assertEqual((races["UNDEAD"].games, races["UNDEAD"].net), (1, None))
        self.assertEqual(self.store.combo_spreads(), [])  # every set seen once
        self.assertEqual(self.store.combo_spreads(min_games=1)[0][1].avg_place, 1.0)

    def test_offers_and_lobby_saved(self):
        self.store.record(self.g2)
        import json
        offers, lobby, turns = map(json.loads, self.store.db.execute("SELECT offers, lobby, turn_log FROM games").fetchone())
        self.assertEqual([t["result"] for t in turns], list("TLLLLWWLWWWWW"))
        self.assertEqual((turns[10]["dealt"], turns[7]["rerolls"]), (31, 3))
        self.assertTrue(any(o["source"] == "BG34_BlackMarket" for o in offers))
        self.assertEqual(sorted(o["place"] for o in lobby), [2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(lobby[0], {"seat": 1, "hero": "BG20_HERO_202", "place": 8, "tier": 5, "triples": 0,
                                    "dead_turn": 7})


class InGameHelpTest(unittest.TestCase):
    """Shop-phase help: lethal either way, an opponent's whole board."""

    def game(self):
        m = lambda name, tier, races=("MECHANICAL",), **kw: ev.Minion("X", name, 2, 3, races, tier, **kw)
        g = ev.BgGame(hero_card="H", turn=6, tier=4, health=9, damage_cap=10, next_opponent=3)
        g.my_board = [m("甲", 3), m("乙", 2), m("丙", 4)]
        g.opponents = {
            3: ev.Opponent(3, "A", "阿", tier=5, health=8, board_turn=4,
                           board=[m("子", 4, golden=True, keywords=("DIVINE_SHIELD", "TAUNT")), m("丑", 3), m("寅", 2)]),
            4: ev.Opponent(4, "B", "贝", tier=3, health=20, board=[m("x", 1), m("y", 1), m("z", 1)]),
            5: ev.Opponent(5, "C", "茨", tier=3, health=0, dead_turn=5, board=[m("x", 1)] * 3),
        }
        return g

    def test_damage(self):
        g = self.game()
        self.assertEqual(ingame.damage(5, g.opponents[3].board, None), (14, False))
        self.assertEqual(ingame.damage(5, g.opponents[3].board, 10), (10, True))
        rows = [[c.text for c in r] for r in ingame.damage_rows(g)]
        self.assertEqual(rows, [["输了可能死", "它满伤 10  你 9 血"],
                                ["赢了可能斩杀", "你满伤 10  它 8 血"]])
        g.health, g.opponents[3].health, g.damage_cap = 30, 40, None
        self.assertEqual(ingame.damage_rows(g), [])  # nobody dies: nothing to say

    def test_lobby_board(self):
        g = self.game()
        text = lobby.lobby(g).text()
        self.assertIn("2/3 金子[盾嘲] |   2/3 丑 |   2/3 寅", text)  # next opponent spelled out, one per line
        self.assertNotIn("2/3 x", text)
        self.assertIn("2/3 x |   2/3 y |   2/3 z", lobby.lobby(g, shown=4).text())
        self.assertNotIn("2/3 金子", lobby.lobby(g, shown=0).text())

    def test_lobby_clicks(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.tracker.game = self.game()
            s.action("seat:4")
            self.assertIn("2/3 x |   2/3 y", s.lobby_panel.text())
            s.action("seat:4")  # the same row again: fold it
            self.assertNotIn("2/3 x", s.lobby_panel.text())
            self.assertNotIn("2/3 金子", s.lobby_panel.text())
            store.close()


class HeroFiguresTest(unittest.TestCase):
    def test_a_few_games_say_nothing(self):
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"heroes": {
                "A": {"games": 1, "avg_place": 7.0, "top4": 0.0, "pick_rate": 0.5, "offered": 2},
                "B": {"games": 40, "avg_place": 4.1, "top4": 0.6, "pick_rate": 0.0, "offered": 3},
                "C": {"avg_place": 3.9, "pick_rate": 0.2, "top4": 0.7}}}), encoding="utf-8")  # the player's own file: no counts
            h = JsonFileStats(p).hero_stats(["A", "B", "C", "D"])
            self.assertEqual(sorted(h), ["B", "C"])
            self.assertEqual((h["B"].avg_place, h["B"].pick_rate, h["C"].pick_rate), (4.1, None, 0.2))


class ViewTest(unittest.TestCase):
    def test_hero_panel_order_and_locks(self):
        from taverncompass.stats import HeroStat
        offer = ev.Offer("hero", 1, [("A", "甲"), ("B", "乙"), ("C", "丙"), ("D", "丁")], locked={"A"})
        ext = {"A": HeroStat(3.0), "B": HeroStat(4.6), "C": HeroStat(3.8)}
        p = hero.hero_offer(offer, ext)
        self.assertEqual([r[0].text for r in p.rows], ["丙", "乙", "丁", "甲 锁"])
        self.assertEqual(p.header, ["英雄", "均名", "前四", "选取"])  # no record of your own: that is history
        self.assertEqual(p.rows[0][1].style, "good")
        self.assertEqual(p.rows[1][1].style, "bad")
        self.assertEqual(p.rows[3][0].style, "dim")
        self.assertEqual(hero.hero_offer(offer, {}).rows, [])  # no numbers: the game shows the names

    def test_in_game_tribe_tabs_only_to_complete_them(self):
        g = ev.BgGame(hero_name="玛维", turn=1, tier=1, placement=5)
        g.races.update({"BEAST": 2, "DEMON": 1})
        g.confirmed_races.add("DEMON")
        tabs = {t.text: t for t in ingame.left_block(g).tabs}  # turn 1: the tribes to click in
        self.assertEqual((tabs["恶魔"].style, tabs["恶魔"].action), ("gold", ""))  # a card proved it
        self.assertEqual((tabs["野兽?"].style, tabs["野兽?"].action), ("", "race:BEAST"))
        self.assertEqual(tabs["鱼人"].style, "dim")
        self.assertNotIn("娜迦", tabs)  # only on dual-tribe minions: never one of the five
        g.turn = 2
        self.assertTrue(ingame.left_block(g).tabs)  # unknown ones left: tabs to turn 3
        g.turn = 4
        self.assertEqual(ingame.left_block(g).tabs, [])
        self.assertNotIn("种族", ingame.left_block(g).text())  # the game shows its five tribes
        g.turn = 1
        g.declared_races.update({"BEAST", "MURLOC", "PIRATE", "UNDEAD"})
        tabs = {t.text: t.style for t in ingame.left_block(g).tabs}  # turn 1: shown to check the clicks
        self.assertEqual((tabs["野兽"], tabs["恶魔"], tabs["畸变怪"]), ("gold", "gold", "dim"))
        g.turn = 2
        self.assertEqual(ingame.left_block(g).tabs, [])  # all five known: nothing to click
        g.confirmed_races.add("MECHANICAL")  # a card proves a tribe not clicked: one click was wrong
        self.assertEqual(g.lobby_races, ["BEAST", "DEMON", "MECHANICAL", "MURLOC", "PIRATE"])  # BEAST seen: kept
        self.assertEqual(g.wrong_clicks, {"UNDEAD"})
        tabs = {t.text: t for t in ingame.left_block(g).tabs}
        self.assertEqual((tabs["亡灵"].style, tabs["亡灵"].action), ("bad", "race:UNDEAD"))  # click it away
        self.assertIn("种族 没有亡灵", ingame.left_block(g).text())
        g.confirmed_races.discard("MECHANICAL")
        g.declared_races.clear()
        g.turn = 4
        g.deity_dbf = 132510
        self.assertNotIn("神明", ingame.left_block(g).text())
        g.confirmed_races.add("ABERRATION")
        self.assertIn("神明 恩佐斯", ingame.left_block(g).text())
        self.assertNotIn("排名", ingame.left_block(g).text())  # the game's own leaderboard shows it

    def test_lobby_panel(self):
        g = ev.BgGame(hero_card="H", hero_name="我", turn=6, next_opponent=2)
        g.opponents = {
            1: ev.Opponent(1, hero_name="甲", tier=5, place=1, health=31, triples=2,
                           board=[ev.Minion("a", "a", 5, 6, ("DRAGON",)), ev.Minion("b", "b", 3, 3, ("DRAGON",))],
                           board_turn=4),
            2: ev.Opponent(2, hero_name="乙", tier=4, place=3, health=8),
            3: ev.Opponent(3, hero_name="丙", tier=3, place=8, health=-2, dead_turn=5),
        }
        p = lobby.lobby(g)
        self.assertEqual([[c.text for c in r] for r in p.rows], [  # health and tier: the leaderboard shows them
            ["甲", "2 回合前"],  # in leaderboard order: no place column
            ["  龙×2  8/9"],
            ["▶ 乙", ""],  # not fought yet: nothing under it
            ["丙", "第 5 回合出局"],
        ])
        self.assertEqual((p.rows[2][0].style, p.rows[3][0].style), ("bold", "dim"))
        g.finished = True
        self.assertIsNone(lobby.lobby(g))

    def test_layout_keeps_windows_off_the_game(self):
        from taverncompass import layout
        hd = (0, 0, 1920, 1080)
        self.assertEqual(layout.play_area(hd), (240.0, 1680.0))  # HDT's 4:3 play area
        self.assertEqual(layout.spot("main", hd, (220, 400)), (2, 162))  # left strip, from the leaderboard's top
        self.assertEqual(layout.spot("lobby", hd, (220, 300), below=(2, 162, 220, 400)), (2, 568))  # under it
        self.assertEqual(layout.spot("guide", hd, (220, 300)), (1686, 64))  # right strip
        self.assertEqual(layout.spot("tiers", hd, (220, 300)), (1686, 64))  # the guide not shown: its place
        self.assertEqual(layout.spot("banner", hd, (300, 120)), (810, 5))  # top centre
        self.assertEqual([round(layout.shop_slot(hd, k, 7)[0]) for k in (0, 6)], [546, 1374])  # HDT's slots
        self.assertEqual(layout.shop_slot(hd, 0, 3), (822.0, 300.0))  # left edges 753 / 891 / 1029, 138 wide
        self.assertEqual([round(layout.hero_option(hd, i)[0]) for i in range(4)], [442, 780, 1118, 1457])
        self.assertEqual(layout.left_pillar((0, 0, 1440, 1080)), (0, 0.0))  # a 4:3 window has no strips
        x0, x1 = layout.play_area((100, 50, 2560, 1080))  # ultrawide, not at the origin
        self.assertEqual((x0, x1), (100 + 560.0, 100 + 2000.0))

    def test_text_keeps_its_size_beside_the_game(self):
        from taverncompass import layout
        self.assertEqual(layout.text_scale((0, 0, 1920, 1080), 120), 1.0)  # the design: 1080p at 125%
        self.assertEqual(layout.text_scale((0, 0, 1920, 1080), 115), 1.0)  # near it: left alone
        self.assertEqual(layout.text_scale((0, 0, 3840, 2160), 144), 1.67)  # 4K at 150%: 10 pt -> 17 pt
        self.assertEqual(layout.text_scale((0, 0, 2560, 1440), 96), 1.67)  # 1440p at 100%
        self.assertEqual(layout.text_scale(None, 144), 1.0)  # no game window: as configured

    def test_counters_only_when_they_matter(self):
        g = ev.BgGame(hero_card="H", hero_name="我", turn=8)
        g.counters = {"gem": (3, 3), "spell": (1, 1), "undead": (5, 0), "deity": (10, 10), "max_gold": 12}
        self.assertEqual([[c.text for c in r] for r in ingame.counter_rows(g)], [["铸币上限 12"]])
        g.my_board = [ev.Minion("a", "a", 1, 1, ("QUILBOAR",)), ev.Minion("b", "b", 1, 1, ("UNDEAD",))]
        g.counters.update(spell=(16, 4), free_refresh=2)
        text = " ".join(c.text for r in ingame.counter_rows(g) for c in r)
        self.assertEqual(text, "血宝石 +3/+3 酒馆法术 +16/+4 亡灵 +5 攻 免费刷新 ×2 铸币上限 12")  # one a line
        self.assertNotIn("神明", text)  # small, and no Aberrations on the board
        live = replay()[0]
        self.assertEqual(live.game.counters, {})  # the game clears them at the end

    def test_leaderboard_hover(self):
        self.assertEqual(lobby.leaderboard_slot(1920, 1080, 280, 170), 0)  # 4:3 area starts at x=240
        self.assertEqual(lobby.leaderboard_slot(1920, 1080, 280, 162 + 93.15 * 3 + 10), 3)
        self.assertEqual(lobby.leaderboard_slot(1920, 1080, 280, 162 + 93.15 * 7 + 90), 7)
        self.assertIsNone(lobby.leaderboard_slot(1920, 1080, 100, 300))  # left of the game area
        self.assertIsNone(lobby.leaderboard_slot(1920, 1080, 280, 950))  # below the eighth
        self.assertIsNone(lobby.leaderboard_slot(1920, 1080, 280, 150))
        self.assertEqual(lobby.leaderboard_slot(1440, 1080, 20, 300), 1)  # a 4:3 window fills it
        _, events = replay()
        g = [e.game for e in events if isinstance(e, ev.GameEnded)][1]  # we won it
        self.assertIsNone(lobby.seat_card(g, 1))  # nothing to hover after the game
        g.finished = False
        self.assertIsNone(lobby.seat_at(g, 0))  # first place is ours
        seat = lobby.seat_at(g, 1)
        o = g.opponents[seat]
        self.assertEqual(o.place, 2)
        self.assertIsNone(lobby.seat_at(g, 8))
        card = lobby.seat_card(g, seat)
        self.assertEqual(card.title, o.hero_name)
        self.assertIn(f"{o.tier} 本", card.text())
        self.assertEqual(sorted(o.tier_turns), list(range(2, o.tier + 1)))  # each tier-up, with its turn
        self.assertTrue(all(a < b for a, b in zip(list(o.tier_turns.values()), list(o.tier_turns.values())[1:])))
        self.assertIn("升本 ②", card.text())
        self.assertEqual(sum(o.triples_by_tier.values()), o.triples)

    def test_tier_table(self):
        g = ev.BgGame(game_type="GT_BATTLEGROUNDS", hero_card="H", tier=3)
        g.confirmed_races.update({"BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"})
        p = tiers.tier_table(g, 1)
        groups = [r[0].text for r in p.rows if r[0].text]
        self.assertEqual(groups, ["恶魔", "机械", "海盗", "野兽", "野猪人", "中立", "法术"])  # no dragons, murlocs...
        text = p.text()
        self.assertIn("雄斑虎", text)
        self.assertNotIn("鱼人", groups)
        self.assertEqual([c.style for c in p.tabs][:5], ["gold", "", "", "", "dim"])  # shown; reachable; later
        self.assertEqual(p.tabs[3].action, "tier:4")
        both = tiers.tier_table(g, 6).text()
        g.confirmed_races = {"BEAST", "DRAGON", "MECHANICAL", "PIRATE", "QUILBOAR"}
        self.assertEqual(tiers.tier_table(g, 6).text().count("空军上将罗杰斯"), 1)
        self.assertIn("空军上将罗杰斯", both)
        self.assertIn("种族待定", tiers.tier_table(ev.BgGame(hero_card="H", races=Counter(BEAST=3)), 1).footer[-1].text)


class SessionTest(unittest.TestCase):
    def test_replay_panels(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            import json
            offered = {base_hero_id(c) for e in replay()[1] if isinstance(e, ev.HeroOffered) for c, _ in e.offer.options}
            stats_file = Path(d) / "hero_stats.json"  # with numbers, the panel lists every offered hero
            stats_file.write_text(json.dumps({"heroes": {h: {"avg_place": 4.0} for h in offered}}), encoding="utf-8")
            s = Session(store, JsonFileStats(stats_file), trace_path=Path(d) / "t.jsonl")
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            kinds, hero_rows, redraws = [], [], 0
            for line in fixture_bytes().decode("utf-8").splitlines(keepends=True):
                s.feed([line])  # one line per read: choice listings arrive in pieces
                if s.dirty:
                    redraws += 1
                    if not kinds or kinds[-1] != s.panel.kind:
                        kinds.append(s.panel.kind)
                    if s.panel.kind == "heroes":
                        hero_rows.append(len(s.panel.rows))
                    s.dirty = False
            s.caught_up()
            self.assertEqual(store.totals().placements, [8, 1])
            self.assertEqual(s.panel.kind, "end")
            self.assertEqual(s.lobby_panel.kind, "review")  # after a game the second window shows the turns
            self.assertEqual(len(s.lobby_panel.rows), 13)
            self.assertIsNone(s.tiers_panel)
            self.assertIn("第 1 名", s.panel.text())
            self.assertEqual(kinds[:3], ["waiting", "heroes", "ingame"])
            self.assertEqual(kinds.count("heroes"), 2)
            self.assertEqual(hero_rows, [1, 2, 3, 4, 4] * 2)  # +1: a tribe confirmed during the pick
            self.assertLess(redraws, 400)  # only real changes are drawn (the shop and our board change often)
            store.close()
            s.trace.close()


    def test_tier_clicks(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        cut = [i for i, l in enumerate(lines) if "tag=TURN value=13" in l][1]  # game 2, turn 7
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:cut])
            tier = s.tracker.game.tier
            self.assertEqual(s.tiers_panel.title, f"{tier} 本随从")
            s.action("tier:6")
            self.assertEqual(s.tiers_panel.title, "6 本随从")
            s.feed(lines[cut:cut + 200])  # other events keep the picked tier
            self.assertEqual(s.tiers_panel.title, "6 本随从")
            s.action(f"tier:{tier}")
            self.assertEqual(s.tiers_panel.title, f"{tier} 本随从")
            self.assertIsNotNone(s.lobby_panel)
            store.close()


    def test_no_history_in_game(self):
        """Records of past games do not help the decisions of this one: none in the game's panels,
        even with a past game of the same tribes and a past pick of the offered card."""
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        listing = next(i for i in range(g2, len(lines)) if "DebugPrintEntityChoices" in lines[i] and "Source=" in lines[i]
                       and "BG34_BlackMarket" in lines[i])
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:g2])
            races = None
            for i in range(g2, listing + 8, 500):
                s.feed(lines[i:min(i + 500, listing + 8)])
                if races is None and len(s.tracker.game.lobby_races) == 5:
                    races = s.tracker.game.lobby_races
                    store.db.execute("UPDATE games SET comp = ?, races = ?", (races[0], json.dumps(races)))
                    store.set_rating(self_seed(store), 4569, 4500)
            text = s.panel.text()
            self.assertEqual(s.panel.kind, "ingame")
            for history in ("你的流派", "同组种族", "你选过它的对局", "上一场"):
                self.assertNotIn(history, text)
            store.close()

    def test_spectated_games_are_not_recorded(self):
        """Banner lines as the client writes them around spectating (format from Firestone's
        MIT log converter; not yet seen in a log of ours)."""
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        mid = next(i for i in range(g2, len(lines)) if "tag=TURN value=9" in lines[i])
        begin = "D 11:40:00.0000000 ================== Begin Spectating 1st player ==================\n"
        second = "D 11:40:01.0000000 ================== Begin Spectating 2nd player ==================\n"
        end = "D 11:50:00.0000000 ================== End Spectator Mode ==================\n"
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:g2] + [begin, second] + lines[g2:mid])
            g = s.tracker.game
            self.assertTrue(g.spectated)
            self.assertTrue(s.panel.title.startswith("观战 "))
            s.feed([end])  # left in the middle of the game
            self.assertTrue(g.finished and not g.completed)
            self.assertEqual(s.panel.title, "观战 对局结束")
            self.assertIn("离开观战", s.panel.text())
            s.feed(lines[mid:])
            s.close()
            self.assertEqual(store.totals().placements, [8])  # only game 1, our own
            s.feed([begin])
            s.set_log_path("Hearthstone_2026_12_14_12_00_00")  # the client restarted mid-spectate
            gametype = next(i for i in range(g2, len(lines)) if "GameType=" in lines[i])
            s.feed(lines[g2:gametype + 1])
            self.assertIsNot(s.tracker.game, g)
            self.assertFalse(s.tracker.game.spectated)
            store.close()


    def test_timewarp_options_fit(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        at = next(i for i in range(g2, len(lines)) if "Source=" in lines[i] and "BG34_BlackMarket" in lines[i])
        picked = next(i for i in range(at, len(lines)) if "DebugPrintEntitiesChosen" in lines[i]) + 3
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:at + 8])
            rows = [r[0] for r in s.panel.rows if len(r) == 1]
            self.assertEqual(rows[0].text, "时空扭曲")  # first: it is the decision now
            fits = {c.text: c.style for c in rows[1:6]}
            self.assertEqual(fits["旋翼机  机械×3"], "good")  # three mechs on the board
            self.assertEqual(fits["雄斑虎"], "dim")
            s.feed(lines[at + 8:picked])
            self.assertNotIn("时空扭曲", s.panel.text())  # picked: gone
            store.close()

    def test_tribes_clicked_in_at_hero_choice(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        offered = next(i for i, line in enumerate(lines) if "DebugPrintEntityChoices" in line and "Source=" in line)
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(lines[:offered + 8])
            g = s.tracker.game
            self.assertEqual(s.panel.kind, "heroes")
            self.assertEqual(len(s.panel.tabs), 10)
            self.assertIn("点选本局 5 个种族", s.panel.text())
            missing = [r for r in ["BEAST", "DRAGON", "MECHANICAL", "QUILBOAR", "UNDEAD"] if r not in g.confirmed_races]
            for r in missing:
                s.action(f"race:{r}")
            self.assertEqual(g.lobby_races, ["BEAST", "DRAGON", "MECHANICAL", "QUILBOAR", "UNDEAD"])
            self.assertNotIn("点上面的种族", s.panel.text())
            self.assertEqual(sum(t.style == "gold" for t in s.panel.tabs), 5)
            s.action(f"race:{missing[0]}")  # a misclick is clicked away again
            self.assertNotIn(missing[0], g.declared_races)
            s.action(f"race:{missing[0]}")
            confirmed = next(iter(g.confirmed_races))
            s.action(f"race:{confirmed}")  # proved by a card: stays
            self.assertIn(confirmed, g.lobby_races)
            store.close()


class ConfigFileTest(unittest.TestCase):
    def test_bom_and_broken_files(self):
        from taverncompass import config, stats
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("APPDATA")
            os.environ["APPDATA"] = d
            try:
                reload(config)
                (Path(d) / "TavernCompass").mkdir()
                cfg = Path(d) / "TavernCompass" / "config.json"
                cfg.write_bytes(b'\xef\xbb\xbf{"x": 1540, "y": 80}')  # what PowerShell 5 and old Notepad write
                self.assertEqual(config.load_config(), {"x": 1540, "y": 80})
                cfg.write_text("{not json", encoding="utf-8")
                self.assertEqual(config.load_config(), {})
            finally:
                if old is None:
                    os.environ.pop("APPDATA")
                else:
                    os.environ["APPDATA"] = old
                reload(config)
            hs = Path(d) / "hero_stats.json"
            hs.write_bytes(b'\xef\xbb\xbf{"heroes": {"TB_BaconShop_HERO_62": {"avg_place": 4.1}}}')
            self.assertEqual(stats.JsonFileStats(hs).hero_stats(["TB_BaconShop_HERO_62_SKIN_A"])
                             ["TB_BaconShop_HERO_62_SKIN_A"].avg_place, 4.1)
            hs.write_text("[]", encoding="utf-8")
            self.assertEqual(stats.JsonFileStats(hs).hero_stats(["TB_BaconShop_HERO_62"]), {})



HDT_XML = """<?xml version="1.0" encoding="utf-8"?>
<BgsLastGames>
<Game StartTime="2026-12-14T11:15:03.1234567+08:00" EndTime="2026-12-14T11:28:43.0000000+08:00" Hero="TB_BaconShop_HERO_62" Rating="4569" RatingAfter="4500" Placemenent="8" FriendlyGame="False" Duos="False" />
<Game StartTime="2026-12-14T11:29:28.0000000+08:00" EndTime="2026-12-14T11:55:44.2576948+08:00" Hero="BG21_HERO_020" Rating="4500" RatingAfter="4601" Placemenent="1" FriendlyGame="False" Duos="False" />
</BgsLastGames>
"""


class HdtRatingTest(unittest.TestCase):
    def test_parse_and_match(self):
        from taverncompass.hdt import HdtResults, parse_time
        self.assertEqual(parse_time("2026-12-14T11:15:03.1234567+08:00"),
                         parse_time("2026-12-14T03:15:03.123456Z"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "BgsLastGames.xml"
            p.write_text(HDT_XML, encoding="utf-8")
            h = HdtResults(p)
            self.assertTrue(h.refresh())
            self.assertFalse(h.refresh())
            self.assertEqual(h.latest_rating(), 4601)

    def test_session_fills_rating_when_hdt_writes_it(self):
        # the log is in China time (UTC+8); HDT's times carry their own offset
        os.environ["TZ"] = "Asia/Shanghai"
        time.tzset()
        from taverncompass.session import Session
        from taverncompass.hdt import HdtResults
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            xml = Path(d) / "BgsLastGames.xml"
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"), hdt=HdtResults(xml))
            s.set_log_path("Hearthstone_2026_12_14_11_13_03")
            s.feed(fixture_bytes().decode("utf-8").splitlines(keepends=True))
            s.caught_up()
            self.assertNotIn("分数", s.panel.text())  # HDT has not written the file yet
            xml.write_text(HDT_XML, encoding="utf-8")
            s.tick()
            self.assertIn("4500 → 4601  +101", s.panel.text())
            self.assertEqual(store.totals().rating_delta, 32)
            self.assertEqual(store.rating_of("1474019145"), (4569, 4500))
            store.close()

    def test_rating_after_a_reconnect(self):
        # HDT starts the game again when the client reconnects: its StartTime is the reconnect
        os.environ["TZ"] = "Asia/Shanghai"
        time.tzset()
        from taverncompass.session import Session
        from taverncompass.hdt import HdtResults
        from taverncompass.stats import JsonFileStats
        from .helpers import RECONNECT, RECONNECT_FOLDER
        with tempfile.TemporaryDirectory() as d:
            xml = Path(d) / "BgsLastGames.xml"
            xml.write_text('<?xml version="1.0" encoding="utf-8"?><BgsLastGames><Game StartTime="2026-12-14T15:11:20.0616053+08:00"'
                           ' EndTime="2026-12-14T15:18:04.0994661+08:00" Hero="BG21_HERO_010" Rating="4521" RatingAfter="4500"'
                           ' Placemenent="7" FriendlyGame="False" Duos="False" /></BgsLastGames>', encoding="utf-8")
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"), hdt=HdtResults(xml))
            s.set_log_path(RECONNECT_FOLDER)
            s.feed(fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True))
            s.caught_up()
            s.tick()
            self.assertEqual(store.totals().rating_delta, -21)
            self.assertIn("4521 → 4500  -21", s.panel.text())
            store.close()




def self_seed(store) -> str:
    return store.db.execute("SELECT seed FROM games").fetchone()[0]


if __name__ == "__main__":
    unittest.main()
