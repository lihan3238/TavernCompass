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
