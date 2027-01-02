"""The guide the player picks: the right strip and the shop marks; and a small network for the advice to be asked of."""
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
    for the advice to be asked, fast."""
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
    shapes.update({"tavern.weight": [d, L["TAVERN_G"]], "tavern.bias": [d], "gift.weight": [d, d], "more.weight": [d, d], "theirs.weight": [d, L["THEIRS_F"]], "copies": [d],
                   "grown.weight": [d, L["GROWN_F"]], "tally.weight": [d, L["TALLY_F"]], "seen": [d]})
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


def name(card_id):
    return cards.name_of(card_id)


# The fixture's turn-7 shop: BG26_147, BG28_300, BG31_301, BG37_180 and a spell; BG30_123 in hand.
GUIDES = ("流派：甲\n种族：龙\n核心：高效机师、无害的骨颅\n辅助：机器人发射机\n\n"
          "流派：乙\n种族：机械\n核心：手风琴机器人、机器人发射机\n")


class TargetTest(unittest.TestCase):
    def test_early_cards_and_shape(self):
        """过渡 cards are support cards (ratings and the community site read those) and
        early ones besides; 成型 gives the tier and turn the comp is together by."""
        from taverncompass.guides import parse
        c, = parse("流派：x\n种族：龙\n核心：高效机师、无害的骨颅\n辅助：机器人发射机\n过渡：手风琴机器人\n"
                   "成型：4 本拿高效机师，6 本骨颅；第 9 回合前后\n")
        self.assertEqual((c.extra, c.early, c.shape), ([name("BG37_180"), name("BG26_147")], [name("BG26_147")], (6, 9)))
        self.assertEqual(parse("流派：y\n核心：高效机师\n成型：拿到就能打\n")[0].shape, (0, 0))
        self.assertEqual(parse("流派：y\n核心：高效机师\n成型：7 回合 5 本\n")[0].shape, (5, 7))
        # Early cards stop lighting up in the shop once the comp should be together
        self.assertEqual((c.support_at(8), c.support_at(9)), ([name("BG37_180"), name("BG26_147")], [name("BG37_180")]))

    @unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
    def test_a_network_answers(self):
        """The advice of a network, whatever its weights, is one of the moves there are."""
        from taverncompass.sim import Simulator
        with tempfile.TemporaryDirectory() as d:
            net = Path(d) / "net.safetensors"
            tiny_net(net)
            sim = Simulator(BGSIM)
            try:
                a = sim.ask({"advise": turn7().recruit_snapshot(), "net": str(net), "seed": 1, "ms": 2000})
            finally:
                sim.close()
        self.assertIn(a["best"]["kind"], ("buy", "sell", "play", "refresh", "upgrade", "freeze", "power", "magnetize"))
        self.assertAlmostEqual(sum(a["places"]), 1, places=4)

    def test_rows(self):
        from taverncompass.guides import Comp, Match
        shop = [name(c) for c in ("BG26_147", "BG31_301", "BG37_180", "BG28_300")]
        g = ev.BgGame(hero_card="H", turn=7, owned=[name("BG30_123")], shop=shop, shop_slots=shop + ["spell"])
        a = Comp(name="甲", file="t.txt", core=[name("BG31_301"), name("BG28_300")], extra=[name("BG37_180")])
        matches = [Match(a, [], a.core, [])]
        text = lambda rows: [" ".join(c.text for c in r if c.text) for r in rows]  # noqa: E731
        def rows(ms, m=None, listing=False):
            return ingame.target_block(g, m, ms, listing).rows
        self.assertEqual(text(rows(matches)), ["已有核心", "甲  0/2"])  # none picked: what to pick from, the best first
        many = [Match(Comp(name=n, file=f"{k}.txt", core=a.core), [], a.core, []) for k, n in enumerate("甲甲乙丙丁戊己庚")]
        many.append(Match(Comp(name="辛（某卡）", file="x.txt", core=a.core), [], a.core, []))
        self.assertEqual(text(rows(many))[1:], [f"{n}  0/2" for n in "甲乙丙丁戊己"] + ["全部 8 篇 ▾"])  # one of a name
        self.assertEqual(text(rows(many, listing="all")), ["已有核心 收起"] + [f"{n}  0/2" for n in "甲乙丙丁戊己庚辛"])
        pinned = rows(matches, matches[0])
        self.assertEqual(text(pinned)[0], "攻略 甲  0/2  换")
        self.assertIn(f"缺 ①{name('BG28_300')} | ⑤{name('BG31_301')}", " | ".join(text(pinned)))  # the comp's own cards
        self.assertEqual(text(rows(matches, matches[0], True)), ["已有核心 收起", "✓ 甲  0/2"])
        self.assertEqual(ingame.target_marks(g, matches[0]), [(1, 5, "核心"), (3, 5, "核心")])
        self.assertIsNone(ingame.target_block(g, None))  # nothing to pick from
        self.assertEqual(ingame.target_marks(g, None), [])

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
            a = FakeAdvisor()
            s = Session(store, JsonFileStats(Path(d) / "none.json"), advisor=a, guides=GuideBook(folder))
            s.set_log_path(FOLDER)
            s.feed(turn7_lines())
            s.caught_up()
            s.tracker.game.owned = [name("BG31_301"), name("BG28_300"), name("BG37_180")]  # all of 甲: still not picked for the player
            s.refresh()
            self.assertTrue(s.guide_panel.text().startswith("[推荐阵容]  已有核心 |  甲  2/2"), s.guide_panel.text())
            self.assertEqual(s.marks, [])
            s.tracker.game.owned = []
            asked = len(a.asked)
            s.action("guide:pick:t.txt|甲")
            self.assertIn("甲  0/2  换", s.guide_panel.text())
            self.assertIn(("shop", 2, 5, "核心"), s.marks)  # BG31_301, missing, third in the shop
            s.action("guide:list")
            self.assertIn("✓ 甲  0/2", s.guide_panel.text())
            s.action("guide:pick:t.txt|乙")
            self.assertIn("乙  0/2  换", s.guide_panel.text())
            s.action("guide:pick:t.txt|乙")  # the one picked again: none
            self.assertIn("已有核心", s.guide_panel.text())
            self.assertEqual((s.marks, len(a.asked)), ([], asked))  # the advice does not look at the guide
            store.close()
