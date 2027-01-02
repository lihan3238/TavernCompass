"""The overlay follows Hearthstone: the waiting launcher (TavernCompass.pyw's Waiter) starts it for each
Hearthstone, and it quits once Hearthstone has closed (taverncompass/follow.py)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taverncompass import follow, update
from tests.test_update import LAUNCHER, load_launcher

ARGS = ["--trace", "t.jsonl"]


class FakeKey:
    """HKCU Run's value, in memory."""

    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, command):
        self.value = command


class FakeCheck:
    """An update check under way until `done`."""

    def __init__(self):
        self.done = False

    def poll(self):
        return 0 if self.done else None


class WaiterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        (self.root / "BUILD").write_text("20261217.0000")
        (self.root / "TavernCompass.pyw").write_text("# launcher\n")
        self.cfg = self.root / "config.json"
        self.launcher = load_launcher(self.root)
        self.pids, self.overlay, self.now = set(), False, 0.0
        self.key = FakeKey()
        self.popen = mock.patch.object(self.launcher.subprocess, "Popen").start()
        self.addCleanup(mock.patch.stopall)
        self.checks = []  # the update checks started, in order
        self.waiter = self.new_waiter()

    def check(self):
        c = FakeCheck()
        c.done = True  # most tests: over at once
        self.checks.append(c)
        return c

    def new_waiter(self):
        return self.launcher.Waiter(ARGS, self.cfg, games=lambda: set(self.pids), overlay=lambda: self.overlay,
                                    run_key=self.key, clock=lambda: self.now, checker=lambda: self.check())

    def look(self, seconds: float = 3):
        self.now += seconds
        return self.waiter.step()

    def started(self) -> list[list[str]]:
        """The command lines started since the last call."""
        out = [c.args[0] for c in self.popen.call_args_list]
        self.popen.reset_mock()
        return out

    def test_one_overlay_per_hearthstone(self):
        self.assertIsNone(self.look())
        self.assertEqual(self.started(), [])
        self.pids = {100}
        self.look()
        self.assertEqual(self.started(), [[self.launcher.pythonw(), str(self.root / "TavernCompass.pyw"), "--now", *ARGS]])
        self.overlay = True
        self.look()
        self.overlay = False  # quit from the menu: not again for this Hearthstone
        for _ in range(20):
            self.look()
        self.assertEqual(self.started(), [])
        self.pids = set()  # closed, and started again
        self.look()
        self.pids = {200}
        self.look()
        self.look()
        self.assertEqual(len(self.started()), 1)

    def test_checks_for_updates_before_the_overlay_starts(self):
        """A check when the waiter starts, again when Hearthstone starts unless one is recent, and every
        few hours, never while an overlay runs; a new Hearthstone's overlay waits for the check under
        way, up to HOLD."""
        L = self.launcher
        self.look()
        self.assertEqual(len(self.checks), 1)  # the logon start
        self.now += L.FRESH
        self.checks[0].done = True
        slow = FakeCheck()
        self.waiter.checker = lambda: (self.checks.append(slow), slow)[1]
        self.pids = {100}
        self.look()  # Hearthstone starts: a check, and the overlay waits for it
        self.assertEqual((len(self.checks), self.started()), (2, []))
        self.look()
        self.assertEqual(self.started(), [])
        slow.done = True  # staged (or nothing new): now the overlay, which puts it in use
        self.look()
        self.assertEqual(self.started(), [[L.pythonw(), str(self.root / "TavernCompass.pyw"), "--now", *ARGS]])
        self.overlay = True
        self.now += L.CHECK_EVERY
        self.look()
        self.assertEqual(len(self.checks), 2)  # the overlay checks for itself
        self.overlay, self.pids = False, set()
        self.look()
        self.assertEqual(len(self.checks), 3)  # overdue, once no overlay runs

        stuck = FakeCheck()  # one that never ends does not keep the overlay away
        self.waiter.checker = lambda: (self.checks.append(stuck), stuck)[1]
        self.now += L.FRESH
        self.pids = {200}
        for _ in range(L.HOLD // 3 - 1):
            self.look()
        self.assertEqual(self.started(), [])
        self.look()
        self.look()
        self.assertEqual(len(self.started()), 1)

    def test_a_double_click_beside_hearthstone_shows_the_overlay_at_once(self):
        self.pids = {100}
        self.look()
        self.assertEqual((self.checks, len(self.started())), ([], 1))  # no check to wait for: the overlay makes its own
        self.overlay = True
        self.look(self.launcher.CHECK_EVERY)
        self.assertEqual((self.checks, self.started()), ([], []))

    def test_a_recent_check_does_for_hearthstone(self):
        self.look()
        self.pids = {100}
        self.look()  # the check at the start was moments ago
        self.assertEqual((len(self.checks), len(self.started())), (1, 1))

    def test_not_while_an_overlay_runs(self):
        self.overlay, self.pids = True, {100}  # e.g. one that stays with a Hearthstone started again quickly
        self.look()
        self.assertEqual(self.started(), [])
        self.overlay = False  # it quit before it had served this one: start one (after the update
        self.look()  # check it could not make while the overlay ran)
        self.look()
        self.assertEqual((len(self.checks), len(self.started())), (1, 1))

        self.overlay, self.pids = True, {300}
        for _ in range(11):  # it ran beside this Hearthstone longer than COVER: it serves it
            self.look()
        self.overlay = False  # and the player quit it
        self.look()
        self.assertEqual(self.started(), [])

    def test_a_new_program_starts_a_fresh_waiter(self):
        (self.root / "BUILD").write_text("20261218.0100\n")  # an overlay put an update in place
        self.assertIsNone(self.look())  # maybe halfway through its moves: look again first
        self.assertEqual(self.look(), "moved")
        argv = self.started()[0]
        self.assertEqual(argv[:4], [sys.executable, str(self.root / "TavernCompass.pyw"), *ARGS])
        self.assertEqual(argv[4:6], ["--after", str(os.getpid())])  # a plain start: a waiter, once this one ended

    def test_a_deleted_folder_takes_its_logon_start_along(self):
        self.look()
        self.assertIn(str(self.root), self.key.value)
        (self.root / "TavernCompass.pyw").unlink()
        self.assertIsNone(self.look())
        self.assertEqual(self.look(), "gone")
        self.assertIsNone(self.key.value)
        self.assertEqual(self.started(), [])

    def test_follows_the_runtime_once_it_passed_its_trial(self):
        for rid in ("A", "B"):
            (self.root / "runtime" / rid).mkdir(parents=True)
            (self.root / "runtime" / rid / "pythonw.exe").write_text(rid)
        a, b = (str(self.root / "runtime" / rid / "pythonw.exe") for rid in ("A", "B"))
        (self.root / "runtime/current").write_text("A")
        with mock.patch.object(sys, "executable", a):
            self.assertIsNone(self.look())
            (self.root / "runtime/current").write_text("B")  # an overlay took B, on trial
            (self.root / "runtime/trial").write_text(a)
            self.assertIsNone(self.look())  # B may still fail: stay on A
            (self.root / "runtime/trial").unlink()
            self.assertEqual(self.look(), "moved")
        argv = self.started()[0]
        self.assertEqual(argv[:4], [b, str(self.root / "TavernCompass.pyw"), *ARGS])
        self.assertEqual(argv[4:6], ["--from", a])

    def test_registers_the_logon_start_as_the_config_says(self):
        self.look()
        self.assertEqual(self.key.value, subprocess.list2cmdline(
            [self.launcher.pythonw(), str(self.root / "TavernCompass.pyw"), *ARGS]))
        self.cfg.write_text("{")  # being written: no change
        self.assertIsNone(self.look())
        self.assertIsNotNone(self.key.value)
        self.cfg.write_text(json.dumps({"follow_hearthstone": False}))  # turned off in the menu
        self.assertEqual(self.look(), "off")
        self.assertIsNone(self.key.value)

    def test_the_logon_start(self):
        cmd = self.launcher.logon_command
        self.assertIsNone(cmd([], False))
        self.assertIn("TavernCompass.pyw", cmd([], True))  # no boot: this interpreter and the launcher
        (self.root / "酒馆罗盘.exe").write_bytes(b"pythonw")
        self.assertEqual(cmd([], True), f'"{self.root / "酒馆罗盘.exe"}"')  # follows the runtime in use
        self.assertTrue(cmd(ARGS, True).endswith("TavernCompass.pyw --trace t.jsonl"))  # a dev start keeps its arguments
        (self.root / ".git").mkdir()
        self.assertIsNone(cmd([], True))
        self.waiter = self.new_waiter()
        self.look()
        self.assertIsNone(self.key.value)  # never from a git checkout

    def test_before_hearthstone_it_turns_on_the_game_logs(self):
        with mock.patch.object(self.launcher.time, "sleep", side_effect=[None, StopIteration]):
            with self.assertRaises(StopIteration):
                self.waiter.run()
        self.assertEqual(self.started()[0][1:], ["-m", "taverncompass", "--fix-logs"])

    def test_which_start_waits(self):
        waits = self.launcher.waits
        key = FakeKey("old")
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(self.launcher, "RunKey", lambda: key):
            self.assertTrue(waits([], self.cfg))
            self.assertTrue(waits(ARGS, self.cfg))
            self.assertTrue(waits(["--trace=t.jsonl", "--hs-dir", "D:/Hearthstone"], self.cfg))
            for mode in (["--stats"], [*ARGS, "--headless"], ["--trace"], ["--replay", "Power.log"]):
                self.assertFalse(waits(mode, self.cfg), mode)  # a command-line mode runs at once
            self.assertEqual(key.value, "old")
            self.cfg.write_text(json.dumps({"follow_hearthstone": False}))
            self.assertFalse(waits([], self.cfg))  # runs the overlay until it is closed
            self.assertIsNone(key.value)
            self.cfg.unlink()
            (self.root / ".git").mkdir()
            self.assertFalse(waits([], self.cfg))
        self.assertFalse(waits([], self.cfg))  # not on Windows

    def test_the_overlay_options_are_the_programs(self):
        source = (LAUNCHER.parent / "taverncompass/app.py").read_text(encoding="utf-8")
        for flag in self.launcher.OPTIONS:
            self.assertIn(f'ap.add_argument("{flag}", help=', source)  # each takes a value

    def test_the_overlay_and_the_launcher_agree(self):
        self.assertEqual(self.launcher.WAITER, follow.WAITER)
        self.assertEqual(self.launcher.FOLLOW, follow.FOLLOW)


class StartTest(unittest.TestCase):
    """main(): --now runs the overlay; a plain start waits, or wakes the overlay when a waiter runs."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.launcher = load_launcher(self.root)
        mock.patch.dict(os.environ, {"APPDATA": self.dir.name}).start()
        self.addCleanup(mock.patch.stopall)

    def main(self, *argv: str):
        stderr = sys.stderr
        try:
            with mock.patch.object(sys, "argv", ["TavernCompass.pyw", *argv]), self.assertRaises(SystemExit):
                self.launcher.main()
        finally:
            if sys.stderr is not stderr:
                sys.stderr.close()
            sys.stderr = stderr

    def test_now_runs_the_overlay_without_the_flag(self):
        run = mock.patch.object(self.launcher, "run_overlay", side_effect=SystemExit).start()
        waits = mock.patch.object(self.launcher, "waits").start()
        self.main("--now", *ARGS)
        self.assertEqual(run.call_args.args[1], ARGS)
        waits.assert_not_called()

    def test_a_plain_start_waits(self):
        mock.patch.object(self.launcher, "waits", return_value=True).start()
        waiter = mock.patch.object(self.launcher, "Waiter").start()
        self.main(*ARGS)
        self.assertEqual(waiter.call_args.args[0], ARGS)
        waiter.return_value.run.assert_called_once()

    def test_with_a_waiter_a_double_click_brings_the_overlay_back(self):
        mock.patch.object(self.launcher, "waits", return_value=True).start()
        mock.patch.object(self.launcher, "take_mutex", return_value=False).start()
        popen = mock.patch.object(self.launcher.subprocess, "Popen").start()
        pids = mock.patch.object(self.launcher, "hearthstone_pids", return_value=set()).start()
        self.main()
        popen.assert_not_called()  # no Hearthstone: the waiter starts it with the game
        pids.return_value = {100}
        self.main()
        self.assertEqual(popen.call_args.args[0][2:4], ["--now", "--after"])

    def test_an_update_restart_starts_the_overlay_not_a_waiter(self):
        with mock.patch.object(update.subprocess, "Popen") as popen, mock.patch.object(sys, "argv", ["x", *ARGS]):
            update.restart(self.root)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[1:5], [str(self.root / "TavernCompass.pyw"), "--now", *ARGS])


class LeaveTest(unittest.TestCase):
    def setUp(self):
        self.t, self.hs, self.waiter, self.on = 0.0, True, True, True
        self.asked = 0
        self.leave = follow.Leave(lambda: self.on, self.running, lambda: self.waiter, clock=lambda: self.t)

    def running(self):
        self.asked += 1
        return self.hs

    def at(self, t: float) -> bool:
        self.t = t
        return self.leave.due()

    def test_quits_once_hearthstone_has_been_gone_a_while(self):
        self.assertFalse(self.at(5))
        self.hs = False
        self.assertFalse(self.at(10))
        self.assertFalse(self.at(20))
        self.assertTrue(self.at(25))  # 20 s after it was last seen

    def test_a_hearthstone_started_again_keeps_it(self):
        self.hs = False
        self.assertFalse(self.at(15))
        self.hs = True  # the player restarted the game within the grace
        self.assertFalse(self.at(20))
        self.hs = False
        self.assertFalse(self.at(35))
        self.assertTrue(self.at(40))

    def test_an_update_that_waits_makes_it_quick(self):
        """Nine seconds from one Hearthstone to the next kept the old version another evening."""
        self.assertFalse(self.at(5))
        self.hs = False
        gone = [t for t in range(6, 14) if setattr(self, "t", t) or self.leave.due(waits=True)]
        self.assertEqual(gone[0], 8)  # seen last at 5; the waiter starts the new one with the next Hearthstone
        self.hs = True
        self.t = 20
        self.assertFalse(self.leave.due(waits=True))  # not while it runs

    def test_only_with_a_waiter_to_start_it_again(self):
        self.hs, self.waiter = False, False
        self.assertFalse(self.at(30))
        self.waiter = True
        self.assertTrue(self.at(35))

    def test_not_with_following_off(self):
        self.hs, self.on = False, False
        self.assertFalse(self.at(30))
        self.on = True  # turned on again: the grace starts now
        self.assertFalse(self.at(35))
        self.assertTrue(self.at(55))

    def test_looks_every_few_seconds(self):
        self.at(5)
        self.at(6)
        self.at(9.9)
        self.assertEqual(self.asked, 1)
        self.at(10)
        self.assertEqual(self.asked, 2)


class AvailableTest(unittest.TestCase):
    def test_never_from_a_git_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(follow, "IS_WIN", True):
                self.assertTrue(follow.available(Path(d)))
                (Path(d) / ".git").mkdir()
                self.assertFalse(follow.available(Path(d)))
            with mock.patch.object(follow, "IS_WIN", False):
                self.assertFalse(follow.available(Path(d).parent))  # nor anywhere but Windows (and the Mac app: test_mac.py)


if __name__ == "__main__":
    unittest.main()
