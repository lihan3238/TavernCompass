"""This game's plan: bgsim's rollouts from a recruit snapshot, the panel and shop marks made of
it, and the session asking for it once a turn."""
import json
import random
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from taverncompass import cards
from taverncompass import events as ev
from taverncompass.panels import ingame
from taverncompass.store import Store

from .helpers import FOLDER
from .test_advise import turn7, turn7_lines
from .test_sim import BGSIM


def tiny_net(path: Path, d: int = 16, heads: int = 2, seed: int = 1):
    """A network of random weights in the shapes sim/src/net.rs reads (one small block): enough
    for the rollouts to run, fast."""
    L = json.loads(subprocess.run([str(BGSIM), "--layout"], check=True, capture_output=True, text=True).stdout)
    hidden = 8 * d // 3
    g_in = L["GLOBAL_F"] + L["N_QUESTS"] * L["QUEST_F"] + L["PENDING_KINDS"]
    tokens = 2 + L["N_BOARD"] + L["N_HAND"] + L["N_SHOP"] + L["N_CHOICE"] + L["N_OPP"]
    shapes = {"card.weight": [L["N_CARDS"], d], "slot": [tokens, d], "norm.weight": [d]}
    for name, out, inp, bias in (("glob", d, g_in, 1), ("minion", d, L["MINION_F"], 1), ("item", d, L["ITEM_F"], 1),
                                 ("opp", d, L["OPP_F"], 1), ("opp_board.0", d, L["MINION_F"], 1), ("opp_board.2", d, d, 1),
                                 ("blocks.0.qkv", 3 * d, d, 0), ("blocks.0.out", d, d, 0), ("blocks.0.up", 2 * hidden, d, 0),
                                 ("blocks.0.down", d, hidden, 0), ("fixed", 8, d, 1), ("buy", 1, d, 1), ("board_act", 2, d, 1),
                                 ("choose", 1, d, 1), ("play", 8, d, 1), ("mag_h", d, d, 0), ("mag_b", d, d, 0),
                                 ("value.0", d, d, 1), ("value.2", 8, d, 1)):
        shapes[f"{name}.weight"] = [out, inp]
        if bias:
            shapes[f"{name}.bias"] = [out]
    for name, n in (("n1", d), ("n2", d), ("qn", d // heads), ("kn", d // heads)):
        shapes[f"blocks.0.{name}.weight"] = [n]
    rng = random.Random(seed)
    header, blobs, off = {"__metadata__": {"d": str(d), "layers": "1", "heads": str(heads)}}, [], 0
    for name, shape in shapes.items():
        n = 1
        for x in shape:
            n *= x
        blob = struct.pack(f"<{n}f", *(1.0 if name.endswith(("n1.weight", "n2.weight", "qn.weight", "kn.weight", "norm.weight"))
                                       else rng.gauss(0, 0.3) for _ in range(n)))
        header[name] = {"dtype": "F32", "shape": shape, "data_offsets": [off, off + len(blob)]}
        blobs.append(blob)
        off += len(blob)
    head = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(head)) + head + b"".join(blobs))


@unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
class PlanRequestTest(unittest.TestCase):
    def test_rollouts(self):
        """From turn 7 of the fixture: every rollout ends with a placement, the cards listed are
        pool minions with their tiers, the same seed gives the same plan, and a short budget stops
        the rollouts, the value head's estimate standing in for the rest."""
        from taverncompass.sim import Simulator
        snap = turn7().recruit_snapshot()
        with tempfile.TemporaryDirectory() as d:
            net = Path(d) / "net.safetensors"
            tiny_net(net)
            sim = Simulator(BGSIM)
            try:
                ask = lambda **kw: sim.ask({"plan": snap, "net": str(net), "seed": 3, **kw})  # noqa: E731
                a, b = ask(rollouts=6, ms=60000), ask(rollouts=6, ms=60000)
                cut = ask(rollouts=6, ms=1)
            finally:
                sim.close()
        self.assertEqual(a, {**b, "ms": a["ms"]})
        self.assertEqual((a["n"], a["ended"], a["timed_out"], a["unknown"]), (6, 6, False, []))
        self.assertAlmostEqual(sum(a["places"]), 1, places=4)
        self.assertAlmostEqual(a["top4"], sum(a["places"][:4]), places=4)
        self.assertTrue(a["cards"] and all(c["tier"] >= 1 and 0 < c["share"] <= 1.0001 and cards.name_of(c["card"])
                                           for c in a["cards"]))
        self.assertLessEqual(set(a["core"]), {c["card"] for c in a["cards"]})
        self.assertTrue(cut["timed_out"])
        self.assertLess(cut["ended"], 6)
        self.assertAlmostEqual(sum(cut["places"]), 1, places=4)
        self.assertLess(cut["ms"], 1000)


def name(card_id):
    return cards.name_of(card_id)


# The fixture's turn-7 shop: BG26_147, BG28_300, BG31_301, BG37_180 and a spell; BG30_123 in hand.
PLAN = {"n": 16, "top4": 0.69, "places": [0.3, 0.2, 0.1, 0.09, 0.1, 0.1, 0.1, 0.01],
        "core": ["BG31_301", "BG30_123", "BG28_300"],
        "cards": [{"card": "BG31_301", "share": 0.8}, {"card": "BG30_123", "share": 0.7}, {"card": "BG28_300", "share": 0.5},
                  {"card": "BG37_180", "share": 0.3}, {"card": "BG26_147", "share": 0.12}],
        "tribes": [["DRAGON", 2.7], ["BEAST", 1.2]], "complete": 9}


class PlanPanelTest(unittest.TestCase):
    def test_rows_and_marks(self):
        shop = [name(c) for c in ("BG26_147", "BG31_301", "BG37_180", "BG28_300")]
        g = ev.BgGame(hero_card="H", turn=7, owned=[name("BG30_123")], shop=shop, shop_slots=shop + ["spell"])
        rows = ingame.plan_rows(g, PLAN)
        text = {r[0].text: r[1] for r in rows if r[0].text}
        self.assertEqual(text["流派"].text, "龙×3")  # beasts: one on a good board, not a tribe of the comp
        self.assertIn(name("BG30_123"), text["有"].text)
        self.assertEqual(text["有"].style, "good")
        lit = {p.text.lstrip("①②③④⑤⑥⑦"): p.style for r in rows for c in r for p in c.parts if p.style != c.style}
        # missing and in the shop: buy (hot); a supporting card in the shop: worth a look (gold)
        self.assertEqual(lit, {name("BG31_301"): "hot", name("BG28_300"): "hot", name("BG37_180"): "gold"})
        self.assertEqual(text["成型"].text, "第 9 回合")
        self.assertEqual(ingame.plan_marks(g, PLAN), [(1, 5, "核心"), (3, 5, "核心")])
        self.assertEqual(ingame.plan_block(g, None).rows, [[ingame.Cell("推演中…", "dim")]])  # still rolling out
        self.assertEqual(ingame.plan_marks(g, None), [])


class FakePlanner:
    def __init__(self):
        self.asked, self.done, self.error = [], None, ""

    def want(self, key, snap):
        self.asked.append((key, snap))

    def result(self):
        return self.done

    def pending(self):
        return False


class SessionPlanTest(unittest.TestCase):
    def test_asked_once_a_turn_and_shown(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            w = FakePlanner()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), planner=w)
            s.set_log_path(FOLDER)
            s.feed(turn7_lines())
            self.assertEqual(w.asked, [])  # not live yet: catching up on the log
            s.caught_up()
            self.assertEqual(w.asked, [])  # once the snapshot is the same at the next poll
            self.assertEqual(s.guide_panel.text(), "[推演] 推演中…")
            s.feed(["\n"])
            self.assertEqual(len(w.asked), 1)
            s.feed(["\n"])
            self.assertEqual(len(w.asked), 1)  # the same turn: not asked again
            w.done = (w.asked[0][0], PLAN)
            s.tick()
            self.assertIn("流派 龙×3", s.guide_panel.text())
            self.assertNotIn("%", s.guide_panel.text().split("刷新")[0])  # no placement: a prediction
            self.assertIn(("shop", 2, 5, "核心"), s.marks)  # BG31_301, missing, third in the shop
            g = s.tracker.game
            w.done = ((g.game_seed, g.turn + 1) + w.asked[0][0][2:], dict(PLAN, top4=0.1))
            s.tick()
            self.assertIs(s._plan_of(g), PLAN)  # the next turn's plan waits for the combat on screen
            s.set_plan(False)  # the menu's 用攻略代替推演: the guides as before, no more requests
            self.assertIsNone(s.guide_panel)  # no guides in this session: as without a network
            self.assertEqual(s.marks, [])
            s.feed(["\n"])
            self.assertEqual(len(w.asked), 1)
            store.close()


GUIDES = ("流派：甲\n种族：龙\n核心：高效机师、无害的骨颅\n辅助：机器人发射机\n\n"
          "流派：乙\n种族：机械\n核心：手风琴机器人、机器人发射机\n")


class FollowTest(unittest.TestCase):
    """A comp the advice and the plan follow (sim/src/comp.rs): one the player pins, or in the auto
    mode the one the plan finds best among those that fit; the free mode follows none."""

    def test_comp_request(self):
        from taverncompass.guides import Comp
        from taverncompass.sim import comp_request
        c = Comp(name="x", core=[name("BG31_301"), "没有这张"], extra=[name("BG28_300")])
        self.assertEqual(comp_request(c), {"core": ["BG31_301"], "support": ["BG28_300"]})
        self.assertIsNone(comp_request(None))

    def test_early_cards_and_shape(self):
        """过渡 cards are support cards as before (ratings and the community site read those) and
        early ones besides; 成型 gives the tier and turn the comp is together by."""
        from taverncompass.guides import parse
        from taverncompass.sim import comp_request
        c, = parse("流派：x\n种族：龙\n核心：高效机师、无害的骨颅\n辅助：机器人发射机\n过渡：手风琴机器人\n"
                   "成型：4 本拿高效机师，6 本骨颅；第 9 回合前后\n")
        self.assertEqual((c.extra, c.early, c.shape), ([name("BG37_180"), name("BG26_147")], [name("BG26_147")], (6, 9)))
        self.assertEqual(comp_request(c), {"core": ["BG31_301", "BG28_300"], "support": ["BG37_180"],
                                           "early": ["BG26_147"], "tier": 6, "turn": 9})
        self.assertEqual(parse("流派：y\n核心：高效机师\n成型：拿到就能打\n")[0].shape, (0, 0))
        self.assertEqual(parse("流派：y\n核心：高效机师\n成型：7 回合 5 本\n")[0].shape, (5, 7))
        # Early cards stop lighting up in the shop once the comp should be together
        self.assertEqual((c.support_at(8), c.support_at(9)), ([name("BG37_180"), name("BG26_147")], [name("BG37_180")]))
        t, = parse("流派：z\n核心：高效机师、无害的骨颅\n饰品：铁炉堡锻砧\n")
        self.assertEqual(comp_request(t)["trinkets"], ["BG30_MagicItem_403"])

    @unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
    def test_bgsim_follows(self):
        """A heavy bias on a card in the shop makes buying it the advice, whichever card it is; a
        list of comps gives a plan each."""
        from taverncompass.sim import Simulator
        snap = turn7().recruit_snapshot()
        with tempfile.TemporaryDirectory() as d:
            net = Path(d) / "net.safetensors"
            tiny_net(net)
            sim = Simulator(BGSIM)
            try:
                for card in ("BG26_147", "BG31_301"):
                    a = sim.ask({"advise": snap, "net": str(net), "seed": 1, "ms": 2000,
                                 "comp": {"core": [card], "support": [], "weight": 30}})
                    self.assertEqual((a["best"]["kind"], a["best"]["card"]), ("buy", card))
                p = sim.ask({"plan": snap, "net": str(net), "seed": 3, "rollouts": 4, "ms": 60000,
                             "comps": [None, {"core": ["BG31_301"], "support": []}]})
                bad = sim.ask({"advise": snap, "net": str(net), "comp": {"core": ["NOPE_1"]}})
            finally:
                sim.close()
        self.assertEqual([x["n"] for x in p["plans"]], [4, 4])
        self.assertEqual(bad["comp_unknown"], ["NOPE_1"])

    def test_rows(self):
        from taverncompass.guides import Comp, Match
        shop = [name(c) for c in ("BG26_147", "BG31_301", "BG37_180", "BG28_300")]
        g = ev.BgGame(hero_card="H", turn=7, owned=[name("BG30_123")], shop=shop, shop_slots=shop + ["spell"])
        a = Comp(name="甲", file="t.txt", core=[name("BG31_301"), name("BG28_300")], extra=[name("BG37_180")])
        matches = [Match(a, [], a.core, [])]
        text = lambda rows: [" ".join(c.text for c in r if c.text) for r in rows]  # noqa: E731
        listed = ingame.plan_rows(g, PLAN, matches, "free", listing=True)
        self.assertEqual(text(listed)[1:], ["✓ 自由  AI 自己打", "自动  AI 挑攻略", "甲  0/2"])
        self.assertEqual([r[1].action for r in listed[1:]], ["guide:free", "guide:auto", "guide:pick:t.txt|甲"])
        pinned = ingame.plan_rows(g, PLAN, matches, "pin", follow=a)
        self.assertEqual(text(pinned)[0], "流派 ✓甲  ▾")
        self.assertIn(f"缺 ①{name('BG28_300')} | ⑤{name('BG31_301')}", " | ".join(text(pinned)))  # the comp's own cards
        self.assertEqual(ingame.plan_marks(g, PLAN, a), [(1, 5, "核心"), (3, 5, "核心")])
        self.assertEqual(text(ingame.plan_rows(g, None, matches, "auto")), ["流派 自动 挑选中…", "推演中…"])
        self.assertEqual(text(ingame.plan_rows(g, PLAN, (), "free"))[0], "流派 龙×3")  # nothing to pick from

    def test_session(self):
        from taverncompass.guides import GuideBook
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from .test_advise import FakeAdvisor
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "guides"
            folder.mkdir()
            (folder / "t.txt").write_text(GUIDES, encoding="utf-8")
            store = Store(Path(d) / "g.sqlite")
            p, a = FakePlanner(), FakeAdvisor()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), planner=p, advisor=a, guides=GuideBook(folder))
            s.set_log_path(FOLDER)
            s.feed(turn7_lines())
            s.caught_up()
            s.feed(["\n"])
            self.assertEqual([(k[4], x[1]) for k, x in p.asked], [("free", None)])  # the network's own way
            self.assertIsNone(a.asked[-1][1][1])
            s.action("guide:pick:t.txt|甲")
            want = {"core": ["BG31_301", "BG28_300"], "support": ["BG37_180"]}
            self.assertEqual((p.asked[-1][0][4], p.asked[-1][1][1]), ("t.txt|甲", want))
            self.assertEqual(a.asked[-1][1][1], want)  # the advice follows it too
            self.assertIn("✓甲", s.guide_panel.text())
            s.action("guide:auto")  # unpinned (a second click on it would too), the auto mode
            key, (_, comps) = p.asked[-1]
            self.assertEqual((key[4], key[5], len(comps)), ("auto", ("t.txt|甲", "t.txt|乙"), 2))
            self.assertIn("自动 挑选中…", s.guide_panel.text())

            def placed(m):  # 4 rollouts placing m - 1 and m + 1 as often: mean m, variance 1
                return dict(PLAN, n=4, places=[0.5 if i + 1 in (m - 1, m + 1) else 0.0 for i in range(8)])
            for k in range(3):  # 乙 a place better each time: by all the rollouts, 1.41, 1, 0.82 se apart
                p.done = (key + (k,), {"plans": [placed(4), placed(3)]})
                s.tick()
                self.assertIn("自动 乙" if k == 2 else "自动 甲", s.guide_panel.text())  # 甲 the closest until then
            self.assertEqual(a.asked[-1][1][1]["core"], ["BG26_147", "BG37_180"])  # the advice follows 乙
            s.tick()  # the planner still returns the same answer: handled once, its rollouts counted once
            self.assertEqual({k: v[0] for k, v in s._auto_seen[1].items()}, {"t.txt|甲": 12, "t.txt|乙": 12})
            s.action("guide:free")
            self.assertEqual((p.asked[-1][0][4], p.asked[-1][1][1]), ("free", None))
            store.close()
