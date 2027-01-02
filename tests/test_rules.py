"""taverncompass/rules.py: the version of the rules a game tells, and bgsim answering by it."""
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

from taverncompass import rules
from taverncompass.session import Session
from taverncompass.sim import Simulator
from taverncompass.stats import JsonFileStats
from taverncompass.store import Store

from .helpers import FOLDER, fixture_bytes

NOW, OLD = "260747", "258741"
BOAR_NOW, BOAR_OLD, SAME = ("BG20_101", 2, 5, {}), ("BG20_101", 2, 4, {}), ("BG25_011", 1, 4, {})  # Roadboar; the same in both


def state(*shop):
    return {"shop": [{"card": c, "atk": a, "hp": h, **more} for c, a, h, more in shop] + [{"card": "BG28_810"}]}


class TwoVersions(unittest.TestCase):
    """Whatever versions the tables have by now, these two."""

    def setUp(self):
        two = {NOW: {"BG20_101": (2, 5), "BG25_011": (1, 4)}, OLD: {"BG20_101": (2, 4), "BG25_011": (1, 4)}}
        p = unittest.mock.patch.object(rules, "prints", lambda: two)
        p.start()
        self.addCleanup(p.stop)


class RulesOfTest(TwoVersions):
    def test_the_tavern_tells_the_version(self):
        self.assertEqual(rules.rules_of([state(BOAR_NOW)]), NOW)
        self.assertEqual(rules.rules_of([state(BOAR_OLD)]), OLD)
        self.assertEqual(rules.rules_of([state(SAME)]), rules.current())  # the same in both: the newest

    def test_only_untouched_minions_count(self):
        touched = state(("BG20_101", 3, 9, {"ench": ["BG_ShopBuff"]}), ("BG20_101", 4, 10, {"golden": True}), BOAR_NOW)
        self.assertEqual(rules.rules_of([touched]), NOW)

    def test_a_patch_nobody_has_followed(self):
        self.assertIsNone(rules.rules_of([state(("BG20_101", 2, 7, {}))]))
        self.assertEqual(rules.odd(rules.shown([state(("BG20_101", 2, 7, {}))]), NOW), [("BG20_101", 2, 7)])


class TellerTest(TwoVersions):
    def test_a_server_that_has_not_changed_over(self):
        t = rules.Teller()
        self.assertFalse(t.look(state(SAME)))
        self.assertTrue(t.look(state(BOAR_OLD)))
        self.assertEqual(t.rules, OLD)
        t.new_game()
        self.assertFalse(t.look(state(SAME)))  # nothing says otherwise: the same server
        self.assertEqual(t.rules, OLD)
        self.assertTrue(t.look(state(BOAR_NOW)))  # now it has
        self.assertEqual(t.rules, NOW)

    def test_what_no_version_prints_changes_nothing(self):
        t = rules.Teller()
        self.assertFalse(t.look(state(("BG20_101", 2, 7, {}), SAME)))
        self.assertEqual((t.rules, t.unknown), (NOW, [("BG20_101", 2, 7)]))
        t.new_game()
        self.assertEqual(t.unknown, [])

    def test_one_minion_read_wrong_does_not_hide_the_version(self):
        t = rules.Teller()
        t.look(state(("BG25_011", 9, 9, {})))
        self.assertTrue(t.look(state(BOAR_OLD)))
        self.assertEqual((t.rules, t.unknown), (OLD, [("BG25_011", 9, 9)]))


@unittest.skipIf(os.name == "nt", "a script stands in for bgsim")
class SimulatorTest(unittest.TestCase):
    def test_another_version_from_the_next_request_on(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "bgsim"
            exe.write_text(f"#!{sys.executable}\nimport json, os, sys\nfor _ in sys.stdin:\n"
                           "    print(json.dumps([os.environ.get('HSBG_RULES'), os.getpid()]), flush=True)\n")
            exe.chmod(0o755)
            sim = Simulator(exe)
            try:
                (_, first), (_, again) = sim.ask({}), sim.ask({})
                sim.rules = OLD
                (version, other), (_, kept) = sim.ask({}), sim.ask({})
            finally:
                sim.close()
        self.assertEqual((version, first == again, other == kept, first == other), (OLD, True, True, False))


class SessionTest(TwoVersions):
    def session(self, d):
        worker = SimpleNamespace(sim=SimpleNamespace(rules=""), asked=[], result=lambda *_: None)
        worker.want = lambda *a, **k: worker.asked.append(a[0])
        s = Session(Store(Path(d) / "g.sqlite"), JsonFileStats(Path(d) / "none.json"), advisor=worker)
        s.set_log_path(FOLDER)
        return s, worker

    def test_the_advice_is_asked_again_by_the_servers_version(self):
        with tempfile.TemporaryDirectory() as d:
            s, worker = self.session(d)
            s.caught_up()
            s.tracker.recruit_snapshot = lambda *_: state(BOAR_OLD)
            s.feed(["x\n"])  # the log is still coming: the shop may be half written
            self.assertEqual((worker.sim.rules, len(worker.asked)), ("", 1))
            s.feed([])
            self.assertEqual((worker.sim.rules, len(worker.asked)), (OLD, 2))
            s.feed([])
            self.assertEqual(len(worker.asked), 2)
            s.tracker.recruit_snapshot = lambda *_: state(BOAR_NOW)
            s.rules.new_game()
            s.feed(["x\n"])
            s.feed([])
            self.assertEqual(worker.sim.rules, "")  # the newest, which bgsim plays by itself
            s.store.close()



class RealGameTest(unittest.TestCase):
    session = SessionTest.session

    def test_a_real_game_shows_one_version(self):
        with tempfile.TemporaryDirectory() as d:
            s, worker = self.session(d)
            s.caught_up()
            lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
            for i in range(0, len(lines), 1500):
                s.feed(lines[i:i + 1500])
            s.feed([])
            self.assertEqual((s.rules.rules, s.rules.unknown), (rules.fits(s.rules.seen)[0], []))
            self.assertIn(NOW, rules.fits(s.rules.seen))
            self.assertEqual(worker.sim.rules, "" if s.rules.rules == rules.current() else s.rules.rules)
            s.store.close()


if __name__ == "__main__":
    unittest.main()
