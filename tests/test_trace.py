import json
import sys
import unittest
from collections import Counter
from pathlib import Path

from taverncompass import trace
from taverncompass.sim import Simulator

from .helpers import fixture_bytes
from .test_sim import BGSIM

ROOT = Path(__file__).resolve().parent.parent
TWO_GAMES = Path(__file__).parent / "fixtures" / "bg_two_games.Power.log.gz"


class Keep(trace.Recorder):
    """The recorder, keeping each game's snapshots as taken."""

    snaps: list = []

    def _trace(self, bg):
        self.snaps = self.snaps + [[s for s, _ in self._decisions]]
        return super()._trace(bg)


class TraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = Keep()
        cls.rec.feed_lines(fixture_bytes(TWO_GAMES).decode("utf-8").splitlines(keepends=True))
        cls.rec.close()

    def test_one_trace_per_game(self):
        got = [(len(lobby), t["v"], t["hero"], t["place"]) for lobby, t in self.rec.traces]
        self.assertEqual(got, [(16, trace.VERSION, "TB_BaconShop_HERO_62", 8), (16, trace.VERSION, "BG21_HERO_020", 1)])
        kinds = Counter(d["a"]["k"] for _, t in self.rec.traces for d in t["decisions"])
        self.assertLessEqual({"buy", "sell", "play", "refresh", "upgrade", "power", "choose", "end"}, set(kinds))
        self.assertNotIn("other", kinds)
        for _, t in self.rec.traces:
            self.assertLess(len(json.dumps(t)), 200_000)

    def test_states_are_the_snapshots(self):
        for (_, t), snaps in zip(self.rec.traces, self.rec.snaps):
            got = [dict(s, opponents=[{k: v for k, v in o.items() if k != "board"} for o in s["opponents"]])
                   for s in trace.states(t)]
            want = [trace.slim(dict(s, tribes=t["tribes"], opponents=[{k: v for k, v in o.items() if k != "board"}
                                                                       for o in s["opponents"]])) for s in snaps]
            self.assertEqual(got, want)

    @unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
    def test_replayed_in_the_engine(self):
        """Most decisions map to legal engine actions that end where the log does; the samples
        line up."""
        sys.path.insert(0, str(ROOT / "ai"))
        try:
            from tcai import human
        except ImportError:
            self.skipTest("numpy (ai/) not installed")
        sim = Simulator(BGSIM)
        try:
            a, tally = human.build(TWO_GAMES, sim)
        finally:
            sim.close()
        kept = tally["kept, checked"] + tally["kept, not checkable"]
        dropped = sum(n for k, n in tally.items() if k.startswith("drop: "))
        self.assertGreater(kept / (kept + dropped), 0.85, tally)
        self.assertGreater(tally["kept, checked"], kept / 2)
        n = len(a["action"])
        self.assertEqual([len(a[k]) for k in ("floats", "cards", "masks", "place", "turn", "damage", "game")], [n] * 7)
        self.assertTrue(a["masks"][range(n), a["action"]].all())
        self.assertEqual(sorted(set(a["place"].tolist())), [1, 8])
