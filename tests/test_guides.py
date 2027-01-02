"""Imported comp guides: parsing, name matching, and what the panels show."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taverncompass import events as ev
from taverncompass import i18n
from taverncompass.panels import hero, ingame
from taverncompass.guides import ID, SHORT, GuideBook, Match, named, parse, review, standing
from taverncompass.report import print_guides

from .helpers import GUIDES, fixture_bytes

# A made-up guide in the documented format (not advice): file-level author and source, two comps,
# a continued line, shortened and unknown names.
SAMPLE = """# 测试用，不是真实攻略
作者：测试作者
来源：自创
流派：机械发射机
种族：机械
核心：拔线机、机器人发射机，偏折机器人 / 报废废铁回收机
辅助：吵吵模组、坎格尔
英雄：曲奇、玛维、没有这个英雄
成型：6 本，第 9 回合前后
要点：前期拿拔线机，
  中期找发射机。
评级：T1

流派：海盗
种族：海盗
核心：顶尖大盗、不存在的卡
"""


class ParseTest(unittest.TestCase):
    def test_fields_names_and_unknowns(self):
        mech, pirate = parse(SAMPLE, "a.txt")
        self.assertEqual((mech.name, mech.author, mech.source), ("机械发射机", "测试作者", "自创"))
        self.assertEqual(mech.tribes, ["MECHANICAL"])
        self.assertEqual(mech.core, ["拔线机", "机器人发射机", "偏折机器人", "报废废铁回收机"])
        self.assertEqual(mech.extra, ["吵吵模组", "坎格尔的学徒"])  # a shortened name that is unique
        self.assertEqual(mech.heroes, ["BG21_HERO_020", "TB_BaconShop_HERO_62"])
        self.assertEqual(mech.unknown, ["没有这个英雄"])
        self.assertEqual(mech.tips, "前期拿拔线机，\n中期找发射机。")
        self.assertEqual(mech.timing, "6 本，第 9 回合前后")
        self.assertEqual((pirate.author, pirate.core, pirate.unknown), ("测试作者", ["顶尖大盗"], ["不存在的卡"]))

    def test_a_name_written_twice_is_meant_once(self):
        c = parse("流派：甲\n种族：机械、机械\n核心：拔线机、拔线机\n辅助：吵吵模组、吵吵模组\n英雄：没有这个英雄、没有这个英雄\n")[0]
        self.assertEqual((c.tribes, c.core, c.extra, c.unknown), (["MECHANICAL"], ["拔线机"], ["吵吵模组"], ["没有这个英雄"]))

    def test_no_comp(self):
        self.assertEqual(parse("作者：某人\n随便写点什么\n"), [])

    def test_howto_is_written_once_and_not_read(self):
        from taverncompass.guides import HOWTO, HOWTO_NAME
        self.assertEqual(parse(HOWTO), [])
        with tempfile.TemporaryDirectory() as d:
            book = GuideBook(Path(d) / "guides")
            book.write_howto()
            self.assertTrue((Path(d) / "guides" / i18n.t(HOWTO_NAME)).exists())
            book.refresh()
            self.assertEqual((book.comps, book.errors), ([], []))


def taken(ms, pinned=None):
    """As if the player had picked one: `pinned`, else the closest once it fits."""
    return ms[0] if ms and (pinned is not None or ms[0].fit >= 1) else None


def block(g, ms, pinned=None, listing=False):
    return ingame.target_block(g, taken(ms, pinned), ms, listing)


def marks(g, ms):
    return ingame.target_marks(g, taken(ms))


class BookTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.dir.name)
        (self.folder / "机械.txt").write_bytes(b"\xef\xbb\xbf" + SAMPLE.encode("utf-8"))  # Notepad's BOM
        self.book = GuideBook(self.folder)
        self.assertTrue(self.book.refresh())

    def tearDown(self):
        self.dir.cleanup()

    def test_reload_and_errors(self):
        self.assertFalse(self.book.refresh())
        (self.folder / "坏.txt").write_bytes("流派：x".encode("gbk") + b"\xff")
        (self.folder / "空.txt").write_text("没有段落", encoding="utf-8")
        self.assertTrue(self.book.refresh())
        self.assertEqual(len(self.book.comps), 2)
        self.assertEqual(len(self.book.errors), 2)
        with contextlib.redirect_stdout(io.StringIO()) as out:  # python -m taverncompass --stats
            print_guides(self.book)
        status = out.getvalue()
        self.assertIn("攻略 2 篇", status)
        self.assertIn("坏.txt：无法读取", status)
        self.assertIn("机械发射机：认不出 没有这个英雄", status)
        self.assertIn("海盗：认不出 不存在的卡", status)

    def test_matches_follow_lobby_and_board(self):
        lobby = ["BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"]
        self.assertEqual([m.comp.name for m in self.book.matches(lobby, [])], ["机械发射机", "海盗"])
        self.assertEqual([m.comp.name for m in self.book.matches(lobby, ["顶尖大盗"])], ["机械发射机", "海盗"])  # one core card: last
        no_pirates = ["BEAST", "DEMON", "MECHANICAL", "UNDEAD", "QUILBOAR"]
        ms = self.book.matches(no_pirates, ["顶尖大盗"])  # a tribe short: last, whatever is owned
        self.assertEqual([(m.comp.name, m.lacks, m.out) for m in ms], [("机械发射机", [], False), ("海盗", ["PIRATE"], True)])
        m = self.book.matches(lobby, ["拔线机", "拔线机", "偏折机器人"])[0]
        self.assertEqual((m.have, m.missing), (["拔线机", "偏折机器人"], ["机器人发射机", "报废废铁回收机"]))

    def test_fit(self):
        """A core card counts 1, a support card half, a minion of the tribe a tenth: early on, before
        any core card, the tribe already tells the comps apart."""
        lobby = ["BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"]
        fit = {m.comp.name: round(m.fit, 1) for m in self.book.matches(lobby, ["拔线机", "吵吵模组"])}
        self.assertEqual(fit, {"机械发射机": 1.7, "海盗": 0.0})

    def test_panels(self):
        g = ev.BgGame(hero_card="H", hero_name="我", turn=9, tier=5, owned=["拔线机"], shop=["报废废铁回收机", "小鬼"])
        g.confirmed_races.update({"BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"})
        text = block(g, self.book.matches(g.lobby_races, g.owned)).text()
        self.assertIn("攻略 机械发射机  1/4  换", text)
        self.assertIn("缺 ③机器人发射机 |  ③偏折机器人 |  ⑤报废废铁回收机", text)  # by tavern tier, two a line
        self.assertIn("有 ①拔线机", text)  # owned core cards too
        from taverncompass import pool
        p = pool.refresh_any(g, ["机器人发射机", "偏折机器人", "报废废铁回收机"])
        self.assertTrue(0.05 < p < 0.3)
        self.assertIn(f"刷新 {p:.0%} 出货", text)
        g.tier = 2  # every missing one is above tier 2: no odds line
        self.assertNotIn("出货", block(g, self.book.matches(g.lobby_races, g.owned)).text())
        g.tier = 5

        def lit(g, pinned=None):  # the cards lit up where the guide lists them: (row label, card, style)
            p = block(g, self.book.matches(g.lobby_races, g.owned, pinned=pinned), pinned, False)
            return [(r[0].text, x.text, x.style) for r in p.rows for x in r[-1].parts if x.style != r[-1].style]
        self.assertEqual(lit(g), [("", "⑤报废废铁回收机", "hot")])  # a missing core card is for sale, on its line
        g.shop_slots = list(g.shop)
        self.assertEqual(marks(g, self.book.matches(g.lobby_races, g.owned)), [(0, 2, "核心")])
        g.shop = ["拔线机", "小鬼"]  # one we have, not golden yet: a triple is still to come
        self.assertEqual(lit(g), [("有", "①拔线机", "hot")])
        g.golden = ["拔线机"]  # golden already: nothing to buy, reroll
        self.assertEqual(lit(g), [])
        g.shop, g.golden = ["报废废铁回收机", "小鬼"], []
        g.shop = ["吵吵模组", "小鬼"]  # a support card for sale stands out less than a core card
        self.assertEqual(lit(g), [("辅助", "②吵吵模组", "gold")])
        mech = self.book.matches(g.lobby_races, g.owned)[0].comp.key
        self.assertEqual(lit(g, pinned=mech), [("辅助", "②吵吵模组", "gold")])  # picked: the whole list, one lit
        self.assertIn("坎格尔", block(g, self.book.matches(g.lobby_races, g.owned, pinned=mech),
                                                  mech).text())
        g.shop = ["报废废铁回收机", "小鬼"]
        g.shop.append("顶尖大盗")  # the alternate's core card: not this comp's, so not lit up
        self.assertNotIn("顶尖大盗", block(g, self.book.matches(g.lobby_races, g.owned)).text())
        offer = ev.Offer("hero", 1, [("BG21_HERO_020", "厨师曲奇"), ("TB_BaconShop_HERO_62_SKIN_A", "玛维·影歌")],
                         locked={"TB_BaconShop_HERO_62_SKIN_A"})
        p = hero.hero_offer(offer, {}, guided=self.book.for_heroes({"BG21_HERO_020", "TB_BaconShop_HERO_62"}))
        self.assertEqual([c.text for c in p.footer if "适合" in c.text], ["厨师曲奇  适合 机械发射机"])  # not the locked one

    def test_marks_on_the_game(self):
        from taverncompass.panels import hero
        lobby = ["BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"]
        g = ev.BgGame(hero_card="H", hero_name="我", turn=6, tier=4, owned=["拔线机"],
                      shop_slots=["小鬼", "报废废铁回收机", "拼命发掘"])  # the last one: a Tavern spell
        g.confirmed_races.update(lobby)
        ms = self.book.matches(lobby, g.owned)
        self.assertEqual(marks(g, ms), [(1, 3, "核心")])  # on the card the comp still needs
        g.owned = []
        self.assertEqual(marks(g, self.book.matches(lobby, [])), [])  # no comp yet
        offer = ev.Offer("hero", 1, [("BG21_HERO_020", "厨师曲奇"), ("TB_BaconShop_HERO_62_SKIN_A", "玛维·影歌"),
                                     ("X", "某人")], locked={"TB_BaconShop_HERO_62_SKIN_A"})
        guided = self.book.for_heroes({"BG21_HERO_020", "TB_BaconShop_HERO_62", "X"})
        self.assertEqual(hero.hero_marks(offer, guided), [(0, 3, "攻略：机械发射机")])  # not the locked one

    def test_guides_of_known_tribes_lead_until_all_five_are_known(self):
        """On a Mac the tribes come in card by card: a guide of one not seen yet is no better a start for its good games."""
        from taverncompass.events import BgGame
        from taverncompass.panels.ingame import target_block
        with mock.patch("taverncompass.guides.review", return_value=([], [])):  # one core card alone would put the pirates last
            self.assertEqual([m.comp.name for m in self.book.matches([], [])], ["机械发射机", "海盗"])
            first = self.book.matches(["PIRATE", "BEAST"], [])
        self.assertEqual([(m.comp.name, m.out) for m in first], [("海盗", False), ("机械发射机", False)])  # none is ruled out yet
        game = BgGame(hero_card="H", confirmed_races={"PIRATE", "BEAST"})
        self.assertEqual([c.text for c in target_block(game, None, first).footer], ["种族待定 2/5"])
        game.confirmed_races |= {"DEMON", "DRAGON", "MURLOC"}
        self.assertEqual(target_block(game, None, first).footer, [])

    def test_the_list_says_how_each_stands_in_this_lobby(self):
        """Green to go for, white when all of the core can come, yellow when some of it cannot, red when the lobby
        rules the comp out: that last one only in the whole list."""
        from taverncompass import cards
        comps = {"机械": "拔线机、偏折机器人", "机械和海盗": "拔线机、偏折机器人、机器人发射机、顶尖大盗", "海盗": "顶尖大盗、骄傲的私掠者",
                 "野猪": "鲜血勇士、大地之歌萨满祭司"}
        tribes = {"机械": "机械", "机械和海盗": "机械", "海盗": "海盗", "野猪": "野猪人"}
        with tempfile.TemporaryDirectory() as d:
            for name, core in comps.items():
                (Path(d) / f"{name}.txt").write_text(f"流派：{name}\n种族：{tribes[name]}\n核心：{core}\n", encoding="utf-8")
            book = GuideBook(Path(d))
            book.refresh()
            lobby = ["BEAST", "DEMON", "MECHANICAL", "UNDEAD", "QUILBOAR"]
            absent = set(cards.lobby_tribes()) - set(lobby)
            g = ev.BgGame(hero_card="H", hero_name="我", turn=5, tier=3)
            g.confirmed_races.update(lobby)

            def rows(owned, everything):
                p = block(g, book.matches(lobby, owned, absent=absent), None, "all" if everything else True)
                return [(r[1].text, r[1].style) for r in p.rows if len(r) > 1 and r[1].action.startswith("guide:pick:")]
            self.assertEqual(sorted(rows([], True)[:2]), [("机械  0/2", ""), ("野猪  0/2", "")])
            self.assertEqual(rows([], True)[2:], [("机械和海盗  0/3  少 1 张", "gold"), ("海盗  没有海盗", "bad")])
            self.assertEqual(rows(["鲜血勇士"], False), [("野猪  1/2", "good"), ("机械  0/2", ""), ("机械和海盗  0/3  少 1 张", "gold")])
            book.comps[0].heroes = book.comps[-1].heroes = ["X"]
            self.assertEqual(book.for_heroes({"X"}, lobby), {"X": [c.name for c in book.comps[::3] if c.name != "海盗"]})

    def test_pick_a_comp(self):
        lobby = ["BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"]
        g = ev.BgGame(hero_card="H", hero_name="我", turn=5, tier=3, owned=["拔线机"])
        g.confirmed_races.update(lobby)
        auto = self.book.matches(lobby, g.owned)
        pirates = auto[1].comp.key
        listed = ingame.target_block(g, None, auto)
        picks = list(dict.fromkeys(c.action for r in listed.rows for c in r if c.action.startswith("guide:")))
        self.assertEqual(picks, [f"guide:pick:{auto[0].comp.key}", f"guide:pick:{pirates}"])
        empty = ev.BgGame(hero_card="H", hero_name="我", turn=2, tier=1)
        empty.confirmed_races.update(lobby)
        first = ingame.target_block(empty, None, self.book.matches(lobby, []))
        self.assertNotIn("缺", first.text())  # none picked: a list, no guide laid out
        mine = self.book.matches(lobby, [], pinned=auto[0].comp.key)
        self.assertIn("辅助 ②吵吵模组 |  ⑤坎格尔的学徒", block(empty, mine, auto[0].comp.key, False).text())
        pinned = self.book.matches(lobby, g.owned, pinned=pirates)
        self.assertEqual(pinned[0].comp.name, "海盗")
        text = block(g, pinned, pirates, False).text()
        self.assertIn("攻略 海盗  0/1", text)
        self.assertNotIn("备选", text)
        no_pirates = ["BEAST", "DEMON", "MECHANICAL", "UNDEAD", "QUILBOAR"]
        self.assertEqual(self.book.matches(no_pirates, [], pinned=pirates)[0].comp.name, "海盗")  # picked: kept

    def test_session_shows_guide_in_game(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from taverncompass.store import Store
        store = Store(self.folder / "g.sqlite")
        s = Session(store, JsonFileStats(self.folder / "none.json"), guides=self.book)
        s.set_log_path("Hearthstone_2026_12_14_11_13_03")
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        cut = next(i for i in range(g2, len(lines)) if "tag=TURN value=17" in lines[i])  # game 2 (mechs), turn 9 shop
        s.feed(lines[:cut + 3000])
        self.assertIn("已有核心 |  机械发射机  3/4", s.guide_panel.text())  # three of its four core cards: still the player's to pick
        pick = next(c.action for r in s.guide_panel.rows for c in r if "海盗" in c.text and c.action)
        s.action(pick)
        self.assertIn("攻略 海盗  0/1", s.guide_panel.text())
        s.feed(lines[cut + 3000:cut + 3200])
        self.assertIn("攻略 海盗", s.guide_panel.text())  # stays picked while the game goes on
        s.action(pick)  # clicked again: none
        self.assertIn("已有核心", s.guide_panel.text())
        store.close()

    def test_review_stops_plain_mistakes_only(self):
        from taverncompass.guides import Comp, review
        self.assertTrue(review(Comp(name="x", core=["顶尖大盗"], tribes=["PIRATE"]))[0])  # one core card
        self.assertTrue(review(Comp(name="x", core=["拔线机", "偏折机器人"], lost=["甲", "乙"], tribes=["MECHANICAL"]))[0])
        self.assertEqual(review(Comp(name="x", core=["拔线机", "偏折机器人"], tribes=["MECHANICAL"])), ([], []))
        bad, look = review(Comp(name="x", core=["拔线机", "偏折机器人"]))  # a neutral guide of Mechs: odd, not wrong
        self.assertEqual((bad, len(look)), ([], 1))

    def test_unowned_guides_are_listed_by_how_many_played_them(self):
        a, b = self.book.comps[:2]
        a.core, b.core = ["拔线机", "偏折机器人"], ["顶尖大盗", "空军上将罗杰斯"]
        b.learned = {"status": "active", "games": 5}
        self.assertEqual([m.comp.name for m in self.book.matches([], [])], ["海盗", "机械发射机"])

    def test_guide_trace(self):
        """Live, the comp picked and the cards lit go to the trace when they change."""
        import json
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from taverncompass.store import Store
        store = Store(self.folder / "g.sqlite")
        s = Session(store, JsonFileStats(self.folder / "none.json"), guides=self.book, trace_path=self.folder / "t.jsonl")
        s.set_log_path("Hearthstone_2026_12_14_11_13_03")
        s.caught_up()
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        key = next(c.key for c in self.book.comps if c.name == "机械发射机")
        for line in lines:
            s.feed([line])
            if s._guide_pin is None and s.tracker.game is not None and s.tracker.game.hero_card:  # every game anew
                s.action(f"guide:pick:{key}")
        store.close()
        s.trace.close()
        rows = [json.loads(x) for x in (self.folder / "t.jsonl").read_text(encoding="utf-8").splitlines()]
        guide = [(r["guide"], r["lit"]) for r in rows if r["event"] == "Guide"]
        self.assertTrue(any("机械发射机" in comp for comp, _ in guide))
        self.assertTrue(any(lit.get("hot") for _, lit in guide))  # a core card it lacked came up in a shop
        self.assertTrue(all(a != b for a, b in zip(guide, guide[1:])))  # only changes




class TimewarpTipsTest(unittest.TestCase):
    def test_tips_name_the_timewarp_picks(self):
        """A guide lists its timewarp picks in a line of their own or names them in its tips, in full: the option is marked; a
        name the tips only contain inside a longer one is not."""
        from .helpers import replay
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        at = next(i for i in range(g2, len(lines)) if "Source=" in lines[i] and "BG34_BlackMarket" in lines[i])
        t, _ = replay(lines[:at + 8], folder="Hearthstone_2026_12_14_11_13_03")
        comp = parse("流派：机械\n核心：雄斑虎\n"
                     "要点：成型后……时空扭曲卷轴之王\n小时空扭曲可选：时空扭曲绿植\n站位随意\n")[0]
        self.assertEqual((comp.tips, len(comp.picks)), ("成型后……时空扭曲卷轴之王\n站位随意", 1))
        rows = {r[0].text: r[0].style for r in ingame.timewarp_rows(t.game, Match(comp, {}))[1:]}
        self.assertEqual(rows["绿植"], "hot")
        self.assertEqual(rows["卷轴"], "dim")  # 时空扭曲卷轴之王 is another card
        self.assertEqual(rows["雄斑虎"], "hot")  # in its core list
        self.assertEqual(rows["旋翼机  机械×3"], "good")  # not the guide's: how it fits the board


DEMONS = """流派：自伤
种族：恶魔
核心：提克迪奥斯、灵魂回溯者
辅助：灰烬腐蚀者、散漫的睡魔
过渡：愤怒编织者
成型：第 10 回合前后
要点：成型阵容：提克迪奥斯×2、时空扭曲阿克蒙德>灰烬腐蚀者＞灵魂回溯者、舞蹈王子玛克扎尔、刷新位（放最右）
  前期少掉血
"""


class PlacesTest(unittest.TestCase):
    """The final board, place by place: of each only what is better than the card there is worth finding."""

    def match(self, owned, text=DEMONS):
        c, = parse(text)
        return Match(c, standing([*c.core, *c.extra], c.line, owned, c.board))

    def test_reading(self):
        c, = parse(DEMONS)
        self.assertEqual(c.board, {"提克迪奥斯": 2, "灰烬腐蚀者": 1, "舞蹈王子玛克扎尔": 1})
        self.assertEqual(c.ranks, {"灰烬腐蚀者": ["时空扭曲阿克蒙德", "灰烬腐蚀者", "灵魂回溯者"]})
        self.assertEqual(c.core, ["提克迪奥斯", "灰烬腐蚀者"])  # the card the place waits for, not the one that holds it
        self.assertEqual((c.extra, c.early), (["散漫的睡魔", "舞蹈王子玛克扎尔", "愤怒编织者"], ["愤怒编织者"]))
        self.assertEqual((c.aside, c.tips, c.unknown), (["刷新位", "放最右"], "前期少掉血", []))
        own_line = parse(DEMONS.replace("要点：成型阵容", "成型阵容").replace("  前期", "要点：前期"))[0]  # in a line of its own
        self.assertEqual([getattr(own_line, k) for k in ("board", "ranks", "core", "extra", "tips")], [c.board, c.ranks, c.core, c.extra, c.tips])
        en, = parse("Comp: x\nTribes: Beasts\nCore: Goldrinn, the Great Wolf > Banana Slamma, Titus Rivendare\n"
                    "Final board: Goldrinn, the Great Wolf x2, Titus Rivendare\n")
        self.assertEqual((en.board, en.ranks, en.unknown), ({"巨狼戈德林": 2, "提图斯·瑞文戴尔": 1}, {"巨狼戈德林": ["巨狼戈德林", "香蕉猛猿"]}, []))

    def test_what_a_place_waits_for(self):
        """Empty: the card and what holds its place. Held: the better ones only. A time-warped card is never looked for, but when
        it is there nothing is."""
        for owned, wants, spare in (([], ["灰烬腐蚀者", "灵魂回溯者"], []), (["灵魂回溯者"], ["灰烬腐蚀者"], []),
                                    (["灵魂回溯者", "灰烬腐蚀者"], [], ["灵魂回溯者"]), (["灰烬腐蚀者"], [], []),
                                    (["时空扭曲阿克蒙德", "灵魂回溯者"], [], ["灵魂回溯者"])):
            m = self.match(owned)
            self.assertEqual((m.wants("灰烬腐蚀者"), m.spare(owned), len(m.have)), (wants, spare, bool(owned)), owned)
        self.assertEqual((self.match(["提克迪奥斯"]).wants("提克迪奥斯"), self.match(["提克迪奥斯"] * 2).wants("提克迪奥斯")), (["提克迪奥斯"], []))

    def test_one_card_holds_one_place(self):
        text = "流派：龙\n种族：龙\n核心：火铸唤魔师、执念诗心龙\n成型阵容：火铸唤魔师>邪火咒龙、执念诗心龙>邪火咒龙\n"
        self.assertEqual([self.match(["邪火咒龙"] * n, text).have for n in (1, 2)], [["火铸唤魔师"], ["火铸唤魔师", "执念诗心龙"]])

    def test_early_cards(self):
        """Until the core is there or the turn has come; then they have done their part."""
        m = self.match(["愤怒编织者"])
        self.assertEqual((m.early(9), m.early(10), m.spare(["愤怒编织者"])), (["愤怒编织者"], [], []))
        owned = ["愤怒编织者", "提克迪奥斯", "灰烬腐蚀者"]
        self.assertEqual((self.match(owned).early(5), self.match(owned).spare(owned)), ([], ["愤怒编织者"]))

    def test_panel_and_marks(self):
        def at(owned, turn=6):
            shop = ["灵魂回溯者", "灰烬腐蚀者", "愤怒编织者", "舞蹈王子玛克扎尔"]
            g = ev.BgGame(hero_card="H", turn=turn, tier=4, owned=owned, shop=shop, shop_slots=shop)
            m = self.match(owned)
            return ingame.target_block(g, m).text(), [(k, label) for k, _n, label in ingame.target_marks(g, m)]
        text, pins = at([])
        self.assertIn("缺 ⑥提克迪奥斯 ×2 |  ④灰烬腐蚀者 |  先用  ②灵魂回溯者", text)
        self.assertEqual(pins, [(0, "过渡"), (1, "核心"), (2, "过渡")])
        text, pins = at(["灵魂回溯者", "提克迪奥斯"], 10)
        self.assertIn("有 ⑥提克迪奥斯 1/2 | 缺 ④灰烬腐蚀者 |  先用  ②灵魂回溯者", text)
        self.assertEqual(pins, [(1, "核心")])
        text, pins = at(["灵魂回溯者", "灰烬腐蚀者"], 10)
        self.assertIn("有 ④灰烬腐蚀者 | 缺 ⑥提克迪奥斯 ×2", text)
        self.assertIn("可卖 ②灵魂回溯者", text)
        self.assertNotIn("先用", text)
        self.assertEqual(pins, [(1, "核心")])  # a third makes it golden

    def test_hints(self):
        hints = "".join(review(parse(DEMONS.replace("刷新位", "时空扭曲戈德林"))[0])[1])
        self.assertIn("靠运气，不当成型的目标，要和能刷到的写在一格：时空扭曲戈德林", hints)


class AbsentTribeTest(unittest.TestCase):
    """Core cards of a tribe the lobby lacks cannot come: shown apart, not counted, not marked."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        folder = Path(self.dir.name)
        # Made-up comps (not advice): a dragon comp leaning on two pirates, a neutral one on three
        (folder / "a.txt").write_text(
            "流派：龙\n种族：龙\n核心：火铸唤魔师、执念诗心龙、空军上将罗杰斯、骄傲的私掠者\n"
            "流派：中立\n核心：布莱恩·铜须、空军上将罗杰斯、骄傲的私掠者、老迈的船长\n", encoding="utf-8")
        self.book = GuideBook(folder)
        self.book.refresh()

    def tearDown(self):
        self.dir.cleanup()

    def test_cards_of_absent_tribes(self):
        from taverncompass import cards
        self.assertTrue(cards.can_appear("布莱恩·铜须", {"PIRATE"}))  # neutral
        self.assertFalse(cards.can_appear("空军上将罗杰斯", {"PIRATE"}))
        self.assertTrue(cards.can_appear("时空船长钩尾", {"PIRATE"}))  # dragon and pirate: the dragons bring it
        self.assertFalse(cards.can_appear("时空船长钩尾", {"PIRATE", "DRAGON"}))
        lobby = ["BEAST", "DEMON", "DRAGON", "MECHANICAL", "UNDEAD"]
        absent = set(cards.lobby_tribes()) - set(lobby)
        ms = self.book.matches(lobby, ["火铸唤魔师"], absent=absent)
        self.assertEqual([(m.comp.name, m.out) for m in ms], [("龙", False), ("中立", True)])  # three of four of its core cannot come
        m = ms[0]
        self.assertEqual((m.have, m.missing, m.gone, m.core), (["火铸唤魔师"], ["执念诗心龙"],
                                                               ["空军上将罗杰斯", "骄傲的私掠者"], 2))
        g = ev.BgGame(hero_card="H", hero_name="我", turn=7, tier=4, owned=["火铸唤魔师"],
                      shop=["空军上将罗杰斯"], shop_slots=["空军上将罗杰斯"])
        g.confirmed_races.update(lobby[:3])
        g.races.update({"MECHANICAL": 5, "UNDEAD": 4})  # two tribes only from shop counts
        text = block(g, ms).text()
        self.assertIn("龙  1/2", text)
        self.assertIn("可能没有 ⑤骄傲的私掠者 |  ⑥空军上将罗杰斯", text)
        self.assertNotIn("缺 ⑤骄傲的私掠者", text)
        g.confirmed_races.update(lobby[3:])  # read from the game's memory: now it is sure
        self.assertIn("本局没有 ⑤骄傲的私掠者", block(g, ms).text())
        self.assertEqual(marks(g, ms), [(0, 1, "核心")])  # for sale after all: worth buying
        everything = self.book.matches(lobby, [])  # tribes not known: nothing ruled out
        self.assertEqual(len(everything), 2)


class SourcesTest(unittest.TestCase):
    """Guides from the player's folder and the community: one text counts once (the player's copy first), and a revision
    ("基于") hides what it revises."""

    def test_merging(self):
        with tempfile.TemporaryDirectory() as d:
            mine, community = Path(d) / "g", Path(d) / "g" / "社区"
            community.mkdir(parents=True)
            base = "作者：甲\n许可：CC0 1.0\n" + SAMPLE.split("流派：海盗")[0].split("来源：自创\n")[1]
            (community / "x.txt").write_text(base.replace("：", "：  "), encoding="utf-8")
            book = GuideBook(mine)
            book.refresh()
            self.assertEqual([(c.name, c.file, c.own) for c in book.comps], [("机械发射机", "x.txt", False)])
            (mine / "mine.txt").write_text(base, encoding="utf-8")  # spacing differs: the same comp
            book.refresh()
            self.assertEqual([(c.file, c.own) for c in book.comps], [("mine.txt", True)])
            first = book.comps[0].id
            (mine / "mine.txt").unlink()
            (community / "y.txt").write_text(base.replace("拔线机，", "发射机，") + f"基于：{first}\n", encoding="utf-8")
            book.refresh()
            self.assertEqual([c.parent for c in book.comps], [first])  # the revision only

    def test_our_own(self):
        """Every guide of ours names cards that are there, and says who wrote it and how it is licensed."""
        book = GuideBook(GUIDES)
        book.refresh()
        self.assertEqual((book.errors, len(book.comps)), ([], 21))
        self.assertEqual([c.name for c in book.comps if c.unknown or not c.author or not c.license.startswith("CC0")], [])


# Two texts whose ids begin with the same 12 digits: made on purpose, with 48 million tries.
ALIKE = ("作者：甲\n许可：CC0 1.0\n流派：机械圣盾甲\n种族：机械\n核心：拔线机、偏折机器人、明光生成机\n要点：第 8648729\n",
         "作者：乙\n许可：CC0 1.0\n流派：机械圣盾乙\n种族：机械\n核心：拔线机、多面乐师\n要点：第 17545181\n")


class NamedTest(unittest.TestCase):
    """What a person writes of an id names a guide when one guide's id begins so."""

    def test_by_the_beginning_of_an_id(self):
        ids = ["1" * ID, "2" * SHORT + "3" * (ID - SHORT), "2" * SHORT + "4" * (ID - SHORT)]
        for ref, one in [("1" * ID, ids[0]), ("1" * SHORT, ids[0]), ("1" * (SHORT - 1), ""), ("", ""), ("1" * (ID + 1), ""), ("5" * SHORT, ""),
                         ("2" * SHORT, ""), ("2" * SHORT + "3", ids[1]), (ids[2], ids[2])]:
            self.assertEqual(named(ref, ids), one, ref)

    def test_a_reference_that_fits_two_guides_names_none(self):
        a, b = (parse(x)[0].id for x in ALIKE)
        self.assertEqual((a[:SHORT], a == b, len(a)), (b[:SHORT], False, ID))
        for ref, left in [(a[:SHORT], 3), (a, 2)]:  # the revision, and which of the two it is of is not said; or it is
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "社区").mkdir()
                for i, text in enumerate([*ALIKE, ALIKE[0].replace("第 ", "先拿拔线机，第 ") + f"基于：{ref}\n"]):
                    (Path(d) / "社区" / f"{i}.txt").write_text(text, encoding="utf-8")
                book = GuideBook(Path(d))
                book.refresh()
                self.assertEqual((len(book.comps), b in {c.id for c in book.comps}), (left, True))


class StripWidthTest(unittest.TestCase):
    """The guide window sits in the narrow strip right of the game: no line of it may be wider
    than the strip, whatever a guide calls its comps (ours have long names)."""

    def test_every_guide_of_ours_fits(self):
        from taverncompass.panels.base import TEXT_CHARS, text_width, wrap
        self.assertEqual(wrap("机械发射机加长版本  1/4  待验证  换"), ["机械发射机加长版本  1/4", "待验证  换"])
        self.assertEqual(wrap("5 本拿到废铁枪骑士后，第 9–11 回合"), ["5 本拿到废铁枪骑士后，", "第 9–11 回合"])
        self.assertEqual(wrap("Sell Scaretaker (right)"), ["Sell Scaretaker", "(right)"])  # a word stays whole, its brackets with it
        self.assertEqual(wrap("打出 年迈的枭兽（左数第 3 个）。"), ["打出 年迈的枭兽（左数", "第 3 个）。"])
        book = GuideBook(GUIDES)
        book.refresh()
        g = ev.BgGame(hero_card="H", hero_name="我", turn=9, tier=5)
        for c in book.comps:
            lobby = list(c.tribes) + [r for r in ("BEAST", "DEMON", "MECHANICAL", "PIRATE", "UNDEAD") if r not in c.tribes]
            g.confirmed_races = set(lobby[:5])
            g.owned = c.core[:1]
            m = book.matches(lobby[:5], g.owned, pinned=c.key)
            for listing in (False, True, "all"):
                strip = block(g, m, c.key, listing)
                for row in filter(None, strip.rows):
                    self.assertLessEqual(text_width(row[-1].text), TEXT_CHARS, (c.name, row[-1].text))


if __name__ == "__main__":
    unittest.main()
