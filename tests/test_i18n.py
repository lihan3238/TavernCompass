"""Both languages say everything: every Chinese text of the program has an English one, and names and guides work in
either (taverncompass/i18n.py)."""
import ast
import contextlib
import re
import string
import tempfile
import unittest
from pathlib import Path

from taverncompass import cardart, cards, guides, i18n, ratings
from taverncompass.english import TEXTS
from taverncompass.guides import HOWTO
from taverncompass.logwatch import game_locale

from .helpers import FOLDER, GUIDES, fixture_bytes

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "node/web/src"
ZH = re.compile(r"[\u3400-\u9fff]")
# Chinese that is not said to anyone, by file: what the parsers read, names of files, what goes into the shared data.
DATA = {
    "taverncompass/guides.py": {"社区", "、", HOWTO} | {
        "流派", "名称", "作者", "来源", "许可", "赛季", "版本", "种族", "核心", "核心卡", "辅助", "辅助卡", "过渡", "可选", "英雄",
        "时空扭曲", "时空扭曲可选", "小时空扭曲", "小时空扭曲可选", "小时空", "大时空扭曲", "大时空扭曲可选", "大时空",
        "推荐英雄", "成型", "时机", "要点", "思路", "运营", "评级", "强度", "基于", "龙族", "野猪", "畸变", "纳迦", "机甲",
        r"([1-7])\s*本|\btier\s*([1-7])", r"(\d{1,2})\s*回合|\bturn\s*(\d{1,2})"},
    "taverncompass/i18n.py": {"、"},
    "taverncompass/panels/base.py": {"第（「『([", "第 {place} 名"},
    "taverncompass/window.py": {"中文"},
    "taverncompass/commons/store.py": {" 含旧版本", "社区统计 {n} 局{more}"},
    "node/compassnode/app.py": {"酒馆罗盘社区", "网页还没有构建：在 node/web 里运行 pnpm build"},
    "node/compassnode/views.py": {"匿名", "Claude（模拟推演）", "基于："},
}


def texts(path: Path) -> set:
    """The Chinese string literals of a file but its docstrings; an f-string as written, its values in braces."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef,
            ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    whole = [n for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)]
    inner = {id(v) for n in whole for v in n.values}
    out = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
           and id(n) not in docs | inner}
    out |= {"".join(v.value if isinstance(v, ast.Constant) else f"{{{ast.unparse(v.value)}}}" for v in n.values)
            for n in whole if any(isinstance(v, ast.Constant) and ZH.search(str(v.value)) for v in n.values)}
    return {x for x in out if ZH.search(x)}


def fields(text: str) -> set:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f is not None}


class EveryTextTest(unittest.TestCase):
    def setUp(self):
        self.found = {str(p.relative_to(ROOT)): texts(p) for folder in ("taverncompass", "node/compassnode")
                      for p in (ROOT / folder).rglob("*.py") if p.name != "english.py"}

    def test_each_has_its_english(self):
        lacking = {p: sorted(left) for p, xs in self.found.items() if (left := xs - TEXTS.keys() - DATA.get(p, set()))}
        self.assertEqual(lacking, {}, "write them as t(\"…\") and add the English to taverncompass/english.py")

    def test_nothing_is_left_over(self):
        self.assertEqual(sorted(TEXTS.keys() - set().union(*self.found.values())), [])
        self.assertEqual({p: sorted(left) for p, xs in DATA.items() if (left := {x for x in xs if ZH.search(x)} - self.found[p])}, {})

    def test_the_same_values_go_in(self):
        for zh, en in TEXTS.items():
            if "{" in zh and not zh.startswith("#"):
                self.assertEqual(fields(zh), fields(en), zh)
            self.assertFalse(ZH.search(en) and not zh.startswith("#"), en)


class WebsiteTest(unittest.TestCase):
    """The site's own texts: t('…') is Chinese, en.ts has its English (node/web/src/lib/i18n.ts)."""
    def setUp(self):
        src = (WEB / "lib/en.ts").read_text(encoding="utf-8")
        entry = re.compile(r"^\t'((?:[^'\\]|\\.)*)': '((?:[^'\\]|\\.)*)',?$", re.M)
        self.en = dict(entry.findall(src))
        self.server = set(dict(entry.findall(src[:src.index("// end of what the server sends")])))
        self.pages = {str(p.relative_to(WEB)): p.read_text(encoding="utf-8") for p in WEB.rglob("*")
                      if p.suffix in (".svelte", ".ts") and p.name != "en.ts"}

    def test_each_text_has_its_english_and_is_used(self):
        used = {k for text in self.pages.values() for k in re.findall(r"\bt\(\s*'((?:[^'\\]|\\.)*)'", text)}
        self.assertGreater(len(used), 100)
        self.assertEqual(sorted(used - self.en.keys()), [])
        everything = "\n".join(self.pages.values())
        self.assertEqual(sorted(k for k in self.en.keys() - self.server if f"'{k}'" not in everything), [])
        self.assertEqual({k: v for k, v in self.en.items() if ZH.search(v) and "酒馆罗盘.exe" not in v}, {})

    def test_no_other_chinese(self):
        for p, text in self.pages.items():
            text = re.sub(r"<!--.*?-->|/\*.*?\*/|(?<![:'\"])//[^\n]*", "", text, flags=re.S)
            for k in self.en:
                text = text.replace(f"'{k}'", "")
            self.assertEqual([x.strip() for x in text.splitlines() if ZH.search(x)], [], p)


@contextlib.contextmanager
def english():
    """A program that speaks English, as from its start: names read in the other language are forgotten."""
    def forget():
        ratings._NAMES.clear()
        for module in (cards, cardart, guides):
            for f in vars(module).values():
                if hasattr(f, "cache_clear"):
                    f.cache_clear()
    forget()
    i18n.use(i18n.EN)
    try:
        yield
    finally:
        i18n.use(i18n.ZH)
        forget()


class EnglishTest(unittest.TestCase):
    def test_our_guides(self):
        """Each guide in use has its English, which names the same cards and is together by the same tier and turn."""
        ours = {c.id: c for f in ("匿名", "推演") for c in guides.parse((GUIDES / f"{f}.txt").read_text(encoding="utf-8"))}
        self.assertEqual(guides.translations().keys(), {i[:guides.SHORT] for i in ours})
        both = [r["names"] for r in cards._table()[0].values() if len(r["names"][0]) > 2 and r["names"][1]]

        def named(text: str, k: int) -> set:
            out = set()
            for name in sorted({b[k] for b in both}, key=len, reverse=True):
                if name in text:
                    out.add(name)
                    text = text.replace(name, "#")
            return out
        of = dict(both)
        for i, c in ours.items():
            en = guides.translations()[i[:guides.SHORT]]
            self.assertEqual({of[n] for n in named(c.tips, 0)} - named(en.tips, 1) - {of[n] for n in en.board}, set(), c.name)
            self.assertEqual((c.shape, c.board, c.ranks, len(c.aside)), (en.shape, en.board, en.ranks, len(en.aside)), c.name)

    def test_a_guide_in_english_is_the_same_comp(self):
        cat, name = next((i, r["names"][0]) for i, r in cards._table()[0].items() if r["names"][1] == "Timewarped Sabercat")
        zh = guides.parse("流派：狼\n种族：野兽、机械\n核心：巨狼戈德林、提图斯·瑞文戴尔\n英雄：尤格\n成型：6 本，第 9 回合前后\n要点：大时空扭曲可选：" + name)[0]
        en = guides.parse("Comp: Wolf\nTribes: Beasts, Mech\nCore: Goldrinn, the Great Wolf, titus rivendare\nHeroes: Yogg-Saron, Hope's End\n"
                          "Timing: Tier 6, around turn 9\nTips: Major: Timewarped Sabercat.\n")[0]
        for k in ("tribes", "core", "heroes", "shape", "unknown"):
            self.assertEqual(getattr(zh, k), getattr(en, k), k)
        self.assertEqual((en.core, en.shape, en.unknown), (["巨狼戈德林", "提图斯·瑞文戴尔"], (6, 9), []))
        self.assertTrue(zh.mentions(cat) and en.mentions(cat))
        with english():
            self.assertEqual(guides.parse("流派：狼\n核心：巨狼戈德林\n")[0].core, ["Goldrinn, the Great Wolf"])

    def test_what_players_call_a_hero(self):
        """No two heroes are both "Captain" or "The" in the review."""
        heroes = {cards.base_hero_id(i) for i in cards._table()[0] if re.fullmatch(r".*_HERO_\d+_SKIN_.*", i)}
        self.assertEqual(cards.hero_known_as("TB_BaconShop_HERO_22"), "巫妖王")
        with english():
            known = {cards.name_of(i): cards.hero_known_as(i) for i in heroes if cards.name_of(i)}
        self.assertEqual({n: known[n] for n in ("The Lich King", "Captain Eudora", "Queen Azshara", "A. F. Kay")},
                         {"The Lich King": "Lich King", "Captain Eudora": "Eudora", "Queen Azshara": "Azshara", "A. F. Kay": "A. F. Kay"})
        self.assertEqual(len(set(known.values())), len(known))

    def test_every_skin_is_a_hero_we_know(self):
        """Some skins' ids are not their hero's: Vol'jin is BG20_HERO_201, Vol'fin TB_BaconShop_HERO_201_SKIN_D."""
        table = cards._table()[0]
        self.assertEqual({i for i, r in table.items() if r["type"] == "HERO" and cards.base_hero_id(i) not in table}, set())
        for i, hero in {"TB_BaconShop_HERO_201_SKIN_D": "沃金", "TB_BaconShop_HERO_201": "沃金", "TB_BaconShop_HERO_44_SKIN_B": "希尔瓦娜斯·风行者",
                        "TB_BaconShop_HERO_59t": "阿兰娜·逐星", "TB_BaconShop_HERO_59_SKIN_Gt": "阿兰娜·逐星", "TB_BaconShop_HERO_62_SKIN_A": "玛维·影歌"}.items():
            self.assertEqual(cards.name_of(cards.base_hero_id(i)), hero, i)
        self.assertEqual(guides.parse("流派：狼\n核心：巨狼戈德林\n英雄：阿兰娜、艾萨拉\n")[0].heroes, ["TB_BaconShop_HERO_59", "BG22_HERO_007"])

    def test_names_do_not_come_from_the_clients_language(self):
        """The same game on a client in another language is the same game to us."""
        from taverncompass.game import Tracker
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        names: dict = {}
        other = [re.sub(r"(?<=entityName=)[^\[\]=]*[\u4e00-\u9fff][^\[\]=]*?(?= id=)",
                        lambda m: names.setdefault(m[0], f"Card {len(names)}"), x) for x in lines]
        self.assertGreater(len(names), 100)
        states = []
        for text in (lines, other):
            tr = Tracker()
            tr.set_log_path(FOLDER)
            got = []
            for i in range(0, len(text), 2000):
                tr.feed_lines(text[i:i + 2000])
                g = tr.game
                got.append((g.hero_name, g.owned, g.shop, [o.hero_name for o in g.opponents.values()], tr.recruit_snapshot()))
            states.append(got)
        self.assertEqual(*states)

    def test_an_english_overlay_shows_no_chinese(self):
        from taverncompass.panels import lobby
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from taverncompass.store import Store
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        with english(), tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            book = guides.GuideBook(GUIDES)
            s = Session(store, JsonFileStats(Path(d) / "none.json"), guides=book)
            s.set_log_path(FOLDER)
            s.live, seen = True, set()
            for i in range(0, len(lines), 700):
                s.feed(lines[i:i + 700])
                s.action("guide:list" if i % 2100 else "guide:all")
                g = s.tracker.game
                cards_ = [lobby.seat_card(g, seat) for seat in g.opponents] if g is not None else []
                for p in (s.panel, s.lobby_panel, s.guide_panel, s.banner_panel, s.tiers_panel, *cards_):
                    if p is not None:
                        seen |= {c.text for r in [*p.rows, p.tabs, p.footer] for c in r} | {p.title, *p.header}
                seen |= {m[-1] for m in s.marks}
                if i == 2100 and book.comps:
                    s.action("guide:pick:" + book.comps[0].key)
            store.close()
        self.assertGreater(len(seen), 300)
        self.assertEqual(sorted(x for x in seen if ZH.search(x)), [])



class ChoiceTest(unittest.TestCase):
    def test_the_overlay_speaks_the_games_language(self):
        """An English Windows with the game in Chinese: Chinese. What the player chose in the menu comes first."""
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(game_locale(Path(d)))
            for held, locale, said in ((b"zhCN", "zhCN", "zh"), (b"enUS\r\n", "enUS", "en"), (b"deDE", "deDE", "en"), (b"zhTW", "zhTW", "zh"), (b"\x00\xff", None, "zh")):
                (Path(d) / "Launcher.db").write_bytes(held)
                self.assertEqual((game_locale(Path(d)), i18n.preferred({}, game_locale(Path(d)))), (locale, said))
        self.assertIsNone(game_locale(None))
        self.assertEqual(i18n.preferred({"language": "en"}, "zhCN"), "en")


if __name__ == "__main__":
    unittest.main()
