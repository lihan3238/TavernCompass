"""Store, panels and the session that ties them together."""
import contextlib
import gzip
import io
import json
import lzma
import os
import sys
import tempfile
import unittest
from collections import Counter
from importlib import reload
from pathlib import Path
from unittest import mock

from taverncompass import app, share
from taverncompass import events as ev
from taverncompass.cards import base_hero_id
from taverncompass.config import LOGS_DIR
from taverncompass.game import Tracker
from taverncompass.panels import between, hero, ingame, lobby, tiers
from taverncompass.store import Store

from .helpers import FIXTURE, LAST_LEAVES, LAST_LEAVES_FOLDER, fixture_bytes, replay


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
        self.store.set_shared("1474019145", 5.0)
        self.store.record(self.g1)  # a parser fix corrects rows still in the current log
        self.assertEqual([r["seed"] for r in self.store.unshared()], ["1503672337"])  # the first is not sent again
        heroes = {name: (n, avg, first) for name, n, avg, _top4, first in self.store.per_hero()}
        self.assertEqual(heroes["TB_BaconShop_HERO_62"][:2], (1, 8.0))
        self.assertEqual(heroes["BG21_HERO_020"][1:], (1.0, 1.0))
        self.store.db.execute("UPDATE games SET hero_card = 'TB_BaconShop_HERO_201_SKIN_D' WHERE seed = '1474019145'")
        self.store.db.execute("UPDATE games SET hero_card = 'BG20_HERO_201' WHERE seed = '1503672337'")
        self.assertEqual([r[:3] for r in self.store.per_hero()], [("BG20_HERO_201", 2, 4.5)])

    def test_a_spoilt_file_is_set_aside(self):
        """The overlay still starts, with the games that can be read, and nothing is thrown away."""
        path = Path(self.dir.name) / "games.sqlite"
        for n in range(60):
            self.g1.game_seed = str(n)
            self.store.record(self.g1)
        self.store.close()
        whole = path.read_bytes()
        middle = len(whole) // 8192 * 4096
        for spoilt, least in ((whole[:middle] + b"\xff" * 8192 + whole[middle + 8192:], 30), (b"\0" * len(whole), 0), (whole[:middle], 0)):
            path.write_bytes(spoilt)
            with self.subTest(least), contextlib.closing(Store(path)) as store:
                self.assertTrue(least <= store.count() < 60, store.count())
                self.assertTrue(store.record(self.g2))
                kept, = path.parent.glob("*.broken-*")
                self.assertEqual(kept.read_bytes(), spoilt)
                kept.unlink()
        self.store = Store(path)
        self.assertGreater(self.store.count(), 0)  # a sound one is left alone

    def test_incomplete_games_are_not_recorded(self):
        self.g1.completed = False
        self.assertFalse(self.store.record(self.g1))
        self.assertEqual(self.store.placements(), [])

    def test_totals(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        self.assertEqual(self.store.placements(), [8, 1])

    def test_session_and_picks(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        tw = self.g1.offers[0].picked[0][0]
        self.assertEqual(tw, "BG34_Giant_041")
        now = self.g2.ended_at + 60
        session = self.store.session(now)
        self.assertEqual([(g["hero"], g["place"]) for g in session], [("厨师曲奇", 1), ("玛维·影歌", 8)])
        self.assertEqual(self.store.session(now + 3 * 3600), [])  # a break of more than 2 hours: a new session
        text = between.waiting(session=self.store.session(now)).text()
        self.assertIn("本次 2 局  均 4.5 名", text)
        self.assertIn("厨师曲奇 第 1 名 机械", text)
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

    def test_tribe_records(self):
        self.store.record(self.g1)
        self.store.record(self.g2)
        races = self.store.race_spreads()
        self.assertEqual(races["BEAST"].places, [1, 0, 0, 0, 0, 0, 0, 1])
        self.assertEqual((races["BEAST"].avg_place, races["BEAST"].top4), (4.5, 0.5))
        self.assertEqual(races["UNDEAD"].games, 1)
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
        g.turn = 8  # the board was seen 4 turns ago: said to be that turn's
        self.assertEqual([[c.text for c in r] for r in ingame.damage_rows(g)][0], ["输了可能死", "它第 4 回合满伤 10  你 9 血"])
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
        p = hero.hero_offer(offer, {})  # no numbers: the game shows the names, and the panel says why it has none
        self.assertEqual((p.rows, [c.text for c in p.footer]), ([], ["社区战绩还太少，分不出英雄强弱"]))

    def test_in_game_block(self):
        g = ev.BgGame(hero_name="玛维", turn=4, tier=1, placement=5)
        g.confirmed_races.add("DEMON")
        self.assertNotIn("种族", ingame.left_block(g).text())  # the game shows its five tribes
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
        screen = (0, 0, 1920, 1080)
        self.assertEqual(layout.spot("main", hd, screen, (220, 400)), (2, 162))  # left strip, from the leaderboard's top
        self.assertEqual(layout.spot("lobby", hd, screen, (220, 300), below=(2, 162, 220, 400)), (2, 568))  # under it
        self.assertEqual(layout.spot("guide", hd, screen, (220, 300)), (1686, 64))  # right strip
        self.assertEqual(layout.spot("tiers", hd, screen, (220, 300)), (1686, 64))  # the guide not shown: its place
        self.assertEqual(layout.spot("banner", hd, screen, (300, 120)), (810, 5))  # top centre
        self.assertEqual([round(layout.shop_slot(hd, k, 7)[0]) for k in (0, 6)], [546, 1374])  # HDT's slots
        self.assertEqual(layout.shop_slot(hd, 0, 3), (822.0, 300.0))  # left edges 753 / 891 / 1029, 138 wide
        self.assertEqual([round(layout.hero_option(hd, i)[0]) for i in range(4)], [442, 780, 1118, 1457])
        self.assertEqual(layout.beside_portrait(hd, screen, 255, (200, 250)), (34, 255))  # the game's own card opens on the portrait's right
        self.assertEqual(layout.beside_portrait(hd, screen, 814, (200, 250)), (34, 750))  # the last portrait's ends with the strip
        wide, tall, square = (0, 0, 2560, 1080), (0, 0, 1920, 1200), (0, 0, 1440, 1080)
        self.assertEqual(layout.spot("main", wide, wide, (220, 400))[0], 322)  # 21:9: by the leaderboard, not at the far edge
        self.assertEqual(layout.spot("main", tall, tall, (170, 400))[0], 0)  # 16:10: as far from it as the screen goes
        self.assertEqual(layout.spot("main", square, square, (130, 400))[0], 107)  # 4:3: between the leaderboard and the board
        self.assertEqual(layout.spot("guide", square, square, (160, 400))[0], 1280)
        window, desktop = (320, 180, 1280, 720), (0, 0, 1920, 1040)  # a game in a window: out of it where its strip is too narrow
        self.assertEqual(layout.spot("main", window, desktop, (200, 300))[0], 480 - 6 - 200)
        self.assertEqual(layout.spot("guide", window, desktop, (200, 300))[0], 1446)
        x0, x1 = layout.play_area((100, 50, 2560, 1080))  # ultrawide, not at the origin
        self.assertEqual((x0, x1), (100 + 560.0, 100 + 2000.0))

    def test_text_keeps_its_size_beside_the_game(self):
        from taverncompass import layout
        hd = screen = (0, 0, 1920, 1080)
        wide, tall, square, window, desktop = (0, 0, 2560, 1080), (0, 0, 1920, 1200), (0, 0, 1440, 1080), (320, 180, 1280, 720), (0, 0, 1920, 1040)

        def text(rect, area, ppi):  # pixels of the small text (8 points) in the left strip, the right one and the banner
            by = layout.scales(rect, area, ppi)
            return [round(8 * by[key][0]) for key in ("main", "guide", "banner")]
        self.assertEqual(text(hd, screen, 120), [13, 13, 13])  # the design
        self.assertEqual(text(hd, screen, 96), [13, 13, 13])  # as the game: whatever the desktop is set to
        self.assertEqual(text((0, 0, 3840, 2160), (0, 0, 3840, 2160), 144), [27, 27, 27])
        self.assertEqual(text(tall, tall, 120), [11, 11, 15])  # 16:10: less beside the game, where there is less room
        self.assertEqual(text(window, desktop, 120), [11, 11, 11])  # a small window: still legible
        for rect in (hd, wide, tall, square, window):  # a dragged window stays at the same part of the picture
            self.assertEqual(layout.unpin(rect, layout.pin(rect, rect[0] + 300, rect[1] + 200)), (rect[0] + 300, rect[1] + 200))
        self.assertEqual(layout.unpin(window, layout.pin(hd, 240, 162)), (480, 288))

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

    def test_the_leaderboard_keeps_its_order_while_the_shop_is_open(self):
        """Turn 5 of this game: 40 s into the shop somebody's health changes and the server puts four seats in other places;
        the game draws them as before until the next shop opens (a screenshot, 2026-12-26)."""
        lines = fixture_bytes(LAST_LEAVES).decode().splitlines(keepends=True)
        t = Tracker()
        t.set_log_path(LAST_LEAVES_FOLDER)
        opened = {tag: next(i for i, x in enumerate(lines) if f"Entity=GameEntity tag=TURN value={tag} " in x) for tag in (9, 10, 11)}
        order = lambda: [lobby.seat_at(t.game, slot) for slot in range(8)]  # noqa: E731
        logged = lambda: [next((o.player_id for o in t.game.opponents.values() if o.place == n), None) for n in range(1, 9)]  # noqa: E731
        t.feed_lines(lines[:opened[9] + 400])
        drawn = order()
        self.assertEqual(drawn, logged())
        t.feed_lines(lines[opened[9] + 400:opened[10]])
        self.assertNotEqual(logged(), drawn)
        self.assertEqual(order(), drawn)
        t.feed_lines(lines[opened[10]:next(i for i in range(opened[11], len(lines)) if "tag=STEP value=MAIN_ACTION" in lines[i])])
        self.assertEqual(order(), logged())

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
        self.assertNotIn(f"{o.tier} 本", card.text())  # the game's own card has it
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
        self.assertIn("种族待定 0/5", tiers.tier_table(ev.BgGame(hero_card="H", races=Counter(BEAST=3)), 1).footer[-1].text)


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
            kinds, hero_rows, redraws, shown = [], [], 0, None
            for line in fixture_bytes().decode("utf-8").splitlines(keepends=True):
                s.feed([line])  # one line per read: choice listings arrive in pieces
                if s.panel is not shown:
                    redraws, shown = redraws + 1, s.panel
                    if not kinds or kinds[-1] != s.panel.kind:
                        kinds.append(s.panel.kind)
                    if s.panel.kind == "heroes":
                        hero_rows.append(len(s.panel.rows))
            s.caught_up()
            self.assertEqual(store.placements(), [8, 1])
            self.assertEqual(s.panel.kind, "end")
            self.assertEqual(s.lobby_panel.kind, "review")  # after a game the second window shows the turns
            self.assertEqual(len(s.lobby_panel.rows), 13)
            self.assertIsNone(s.tiers_panel)
            self.assertIn("第 1 名", s.panel.text())
            self.assertEqual(kinds[:3], ["waiting", "heroes", "ingame"])
            self.assertEqual(kinds.count("heroes"), 2)
            self.assertEqual(hero_rows, [1, 2, 3, 4] * 2)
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
            self.assertEqual(store.placements(), [8])  # only game 1, our own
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
                cfg.write_bytes(b'\xef\xbb\xbf{"at": [0.1, 0.2]}')  # what PowerShell 5 and old Notepad write
                self.assertEqual(config.load_config(), {"at": [0.1, 0.2]})
                left = '{"share_enabled": false, "nodes": [],}'  # one comma too many
                cfg.write_text(left, encoding="utf-8")
                got = config.load_config()
                self.assertEqual((got["share_enabled"], got["auto_update"], config.nodes(got)), (False, False, []))
                got["show_tiers"] = True
                config.save_config(got)
                self.assertEqual(cfg.read_text(encoding="utf-8"), left)  # the player's to mend

                cfg.write_text('{"at": [1, 2], "show_lobby": true}', encoding="utf-8")
                got = config.load_config()
                cfg.write_text('{"at": [1, 2], "show_lobby": true, "share_enabled": false}', encoding="utf-8")  # edited meanwhile
                got["show_tiers"] = True
                del got["at"]
                config.save_config(got)
                self.assertEqual(json.loads(cfg.read_text(encoding="utf-8")),
                                 {"show_lobby": True, "share_enabled": False, "show_tiers": True})
                self.assertIs(got["share_enabled"], False)  # in force at once
                with mock.patch("os.replace", side_effect=PermissionError("in use")):
                    got["show_tiers"] = False
                    config.save_config(got)
                self.assertTrue(json.loads(cfg.read_text(encoding="utf-8"))["show_tiers"])
                config.save_config(got)
                self.assertFalse(json.loads(cfg.read_text(encoding="utf-8"))["show_tiers"])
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



class SharePreviewTest(unittest.TestCase):
    def test_prints_what_would_be_sent(self):
        out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8") for _ in range(2))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "APP_DIR", Path(d)), mock.patch.object(share, "SEND_WITHIN", 1e9), \
                mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            store = Store(Path(d) / "games.sqlite")
            for e in replay()[1]:
                if isinstance(e, ev.GameEnded):
                    store.record(e.game)
            store.close()
            (Path(d) / LOGS_DIR).mkdir()
            with gzip.open(FIXTURE) as f:
                (Path(d) / LOGS_DIR / "kept.log.xz").write_bytes(lzma.compress(f.read(), preset=0))
            self.assertEqual(app.main(["--share-preview"]), 0)
        out.seek(0)
        got = json.loads(out.read())
        self.assertEqual((len(got), sum("trace" in x for x in got)), (4, 2))
if __name__ == "__main__":
    unittest.main()
