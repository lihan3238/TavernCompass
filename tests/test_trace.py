import hashlib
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

    def test_what_opened_a_choice(self):
        """A choice says which action opened it, or that the turn's start did."""
        for _, t in self.rec.traces:
            for was, d, now in zip(trace.states(t), t["decisions"], trace.states(t)[1:]):
                choice = now.get("choice")
                if choice and choice["kind"] == "discover" and was["turn"] == now["turn"] and d["a"]["k"] in ("play", "sell"):
                    self.assertEqual(choice["by"]["k"], d["a"]["k"])

    def test_output_and_version(self):
        """What the recorder makes of the fixtures, by version of the format. Changed on purpose: raise `trace.VERSION`, write
        the step that makes the older ones alike (ai/tcai/oldtraces.py; what it cannot restore it names in "lacks", and REREAD
        goes up), and put the new digest."""
        out = [trace.from_log(f) for f in sorted(TWO_GAMES.parent.glob("*.gz"))]
        digest = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16]
        self.assertEqual((trace.VERSION, digest), (24, "fa728408329a1d51"))

    def test_actions_the_game_refused(self):
        """Nothing at all changed: the card was let go. A minion moved to where it was, or a turn ended, is none."""
        ds = [{"s": s, "a": {"k": k}} for s, k in (({"gold": 3}, "play"), ({}, "move"), ({}, "end"), ({}, "buy"), ({"gold": 0}, "end"))]
        self.assertEqual(trace.void({"decisions": ds}), {0})

    @unittest.skipUnless(BGSIM.exists(), "bgsim not built (cd sim && cargo build --release)")
    def test_replayed_in_the_engine(self):
        """Most decisions map to legal engine actions that end where the log does; the samples
        line up."""
        sys.path.insert(0, str(ROOT / "ai"))
        try:
            from tcai import games, human
        except ImportError:
            self.skipTest("numpy (ai/) not installed")
        sim = Simulator(BGSIM)
        try:
            made = [human.build(games.Game(lobby, None, t, TWO_GAMES), sim) for lobby, t in self.rec.traces]
        finally:
            sim.close()
        tally = sum((c for _, c in made), Counter())
        kept = tally["kept, checked"] + tally["kept, not checkable"]
        dropped = sum(n for k, n in tally.items() if k.startswith("drop: "))
        self.assertGreater(kept / (kept + dropped), 0.85, tally)
        self.assertGreater(tally["kept, checked"], kept / 2)
        for a, _ in made:
            n = len(a["action"])
            self.assertEqual([len(a[k]) for k in ("floats", "cards", "masks")], [n] * 3)
            self.assertTrue(a["masks"][range(n), a["action"]].all())
        self.assertEqual([a["place"] for a, _ in made], [8, 1])
