"""The Mac side, where the tests run too: where the game draws (taverncompass/mac.py), the app and its first start
(tools/macapp.py, tools/macboot.py), and the launcher in it. What needs the system itself was tried on a Mac."""
import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import macapp  # noqa: E402

from taverncompass import follow, logwatch, mac, update  # noqa: E402
from tests.test_follow import ARGS, FakeKey  # noqa: E402
from tests.test_runtime import broken, imported  # noqa: E402
from tests.test_update import KEY, load_launcher, manifest, release_zip  # noqa: E402


class GameFolderTest(unittest.TestCase):
    def test_from_the_running_program(self):
        with mock.patch.object(follow, "IS_WIN", False), mock.patch.object(follow, "IS_MAC", True), mock.patch.object(mac, "find_pid", lambda: 7), \
                mock.patch.object(mac, "game_path", lambda pid: "/Volumes/Games/Hearthstone/Hearthstone.app" + mac.GAME):
            self.assertEqual(follow.game_dir(), Path("/Volumes/Games/Hearthstone"))


class WindowsTest(unittest.TestCase):
    def test_in_every_space_and_not_stationary(self):
        """A hidden stationary window is out of the game's full-screen space once another one ends (docs/overlay.md)."""
        self.assertEqual([bit for bit in range(20) if mac.EVERYWHERE >> bit & 1], [0, 6, 8])


    def test_a_click_does_not_bring_the_overlay_to_the_front(self):
        """Every window is made a panel before Tk makes it (afterwards Tk ignores it), and keeps the style that says so."""
        from taverncompass import overlay, window
        made, root = [], mock.Mock()
        root.tk.call.side_effect = lambda *a: made.append(a)
        root.winfo_children.side_effect = lambda: [None] * (len(made) // 2)
        with mock.patch.object(overlay, "IS_MAC", True), mock.patch.object(overlay.tk, "Toplevel", lambda r, name: made.append(name)):
            overlay.new_window(root), overlay.new_window(root)
        self.assertEqual(made, [("wm", "attributes", ".w0", "-class", "nspanel"), "w0", ("wm", "attributes", ".w1", "-class", "nspanel"), "w1"])
        self.assertEqual(mac.NONACTIVATING, 128)
        self.assertNotIn("Toplevel(", Path(window.__file__).read_text(encoding="utf-8"))


class GameRectTest(unittest.TestCase):
    SCREEN = [(0.0, 0.0, 1440.0, 900.0)]
    MENU = (7, mac.MENU_BAR, (0.0, 0.0, 1440.0, 24.0))

    def drawn(self, *windows, screens=None):
        return mac.drawn_in(5, [self.MENU, *windows], screens or self.SCREEN)

    def test_a_window_without_its_title_bar(self):
        t = mac.TITLE_BAR
        self.assertEqual(self.drawn((5, 0, (100.0, 50.0, 1024.0, 768.0 + t))), (100, 50 + t, 1024, 768))
        self.assertEqual(self.drawn((5, 0, (0.0, 24.0, 1440.0, 876.0))), (0, 24 + t, 1440, 876 - t))  # as large as it goes

    def test_full_screen(self):
        strip = (5, 0, (0.0, -52.0, 1440.0, 52.0))  # the title bar waits above the screen
        self.assertEqual(mac.drawn_in(5, [strip, (5, 0, (0.0, 0.0, 1440.0, 900.0))], self.SCREEN), (0, 0, 1440, 900))
        notch = [(0.0, 0.0, 1512.0, 982.0)]  # below the camera
        self.assertEqual(mac.drawn_in(5, [(5, 0, (0.0, 32.0, 1512.0, 950.0))], notch), (0, 32, 1512, 950))

    def test_only_the_games_own_windows(self):
        self.assertIsNone(self.drawn((6, 0, (0.0, 0.0, 1440.0, 900.0)), (5, 3, (0.0, 0.0, 200.0, 100.0))))


class LauncherTest(unittest.TestCase):
    """TavernCompass.pyw as the Mac app runs it."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        self.app = d / "Applications/TavernCompass.app"
        (self.app / "Contents/MacOS").mkdir(parents=True)
        (self.app / "Contents/Info.plist").write_text("x")
        self.root = d / "TavernCompass/program"
        self.root.mkdir(parents=True)
        (self.root / "BUILD").write_text("20261217.0000")
        (self.root / "TavernCompass.pyw").write_text("# launcher\n")
        self.launcher = load_launcher(self.root)
        for patch in (mock.patch.object(sys, "executable", str(self.app / "Contents/MacOS/TavernCompass")),
                      mock.patch.object(self.launcher, "MAC", True), mock.patch.object(follow, "IS_MAC", True),
                      mock.patch.dict(os.environ, {"APPDATA": self.dir.name})):
            patch.start()
        self.popen = mock.patch.object(self.launcher.subprocess, "Popen").start()
        self.addCleanup(mock.patch.stopall)
        self.key = FakeKey()

    def waiter(self, pids):
        return self.launcher.Waiter(ARGS, self.launcher.data_dir() / "config.json", games=lambda: pids,
                                    overlay=lambda: False, run_key=self.key, checker=mock.MagicMock)

    def test_the_overlay_is_opened_as_a_program_of_its_own(self):
        script = str(self.root / "TavernCompass.pyw")
        self.waiter({100}).step()
        self.assertEqual(self.popen.call_args.args[0], ["/usr/bin/open", "-n", "-g", str(self.app), "--args", script, "--now", *ARGS])
        self.launcher.relaunch(ARGS)  # a waiter stays without one: opening the app again must start it again
        self.assertEqual(self.popen.call_args.args[0][:2], [sys.executable, script])
        with mock.patch.object(update.subprocess, "Popen") as popen, mock.patch.object(sys, "argv", ["x", *ARGS]):
            update.restart(self.root)
        self.assertEqual(popen.call_args.args[0][:8], ["/usr/bin/open", "-n", "-g", str(self.app), "--args", script, "--now", ARGS[0]])

    def test_it_waits_and_starts_at_login_as_on_windows(self):
        self.assertTrue(self.launcher.waits([], self.launcher.data_dir() / "config.json"))
        self.assertTrue(follow.available(self.root))
        w = self.waiter(set())
        self.assertIsNone(w.step())
        self.assertEqual(self.key.value, str(self.app))
        (self.app / "Contents/Info.plist").unlink()  # the app goes to the bin
        self.assertIsNone(w.step())
        self.assertEqual(w.step(), "gone")
        self.assertIsNone(self.key.value)

    def test_the_login_agent(self):
        agent = self.launcher.LoginAgent(Path(self.dir.name) / "LaunchAgents")
        self.assertIsNone(agent.get())
        self.launcher.sync_run(agent, str(self.app))
        self.assertEqual(agent.get(), str(self.app))
        self.assertEqual(plistlib.loads(agent.path.read_bytes())["ProgramArguments"], ["/usr/bin/open", "-g", str(self.app)])
        self.launcher.sync_run(agent, None)
        self.assertFalse(agent.path.exists())
        self.launcher.sync_run(agent, None)  # none there: nothing to do
        self.assertEqual(self.launcher.BUNDLE_ID, macapp.BUNDLE_ID)

    def test_the_locks(self):
        L = self.launcher
        self.assertFalse(L.mutex_exists(L.WAITER))
        self.assertTrue(L.take_mutex(L.WAITER))
        self.assertTrue(L.mutex_exists(L.WAITER))
        with mock.patch.object(L.time, "sleep"):
            self.assertFalse(L.take_mutex(L.WAITER))
        self.assertTrue(follow.locked(self.launcher.data_dir() / follow.WAITER_LOCK.name))  # the overlay sees the same
        self.assertTrue(L.take_mutex(L.OVERLAY))
        while L._held:
            L._held.pop().close()
        self.assertFalse(L.mutex_exists(L.WAITER) or L.mutex_exists(L.OVERLAY))


class BootTest(unittest.TestCase):
    """tools/macboot.py: the app opened."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.app, self.data = Path(self.dir.name) / "TavernCompass.app", Path(self.dir.name) / "TavernCompass"
        self.root = self.data / "program"
        self.seed("20261229.0100")

    def seed(self, version):
        seed = self.app / "Contents/Resources/program"
        (seed / "taverncompass").mkdir(parents=True, exist_ok=True)
        (seed / "taverncompass/app.py").write_text(f"# {version}\n")
        (seed / "TavernCompass.pyw").write_text("")
        (seed / "BUILD").write_text(version + "\n")

    def open(self, app=None, argv=("",)):
        exe = str((app or self.app) / "Contents/MacOS/TavernCompass")
        env = {"__name__": "sitecustomize"}
        with mock.patch.object(sys, "argv", list(argv)), mock.patch.object(sys, "executable", exe), \
                mock.patch.dict(os.environ, {"APPDATA": self.dir.name}), mock.patch("subprocess.Popen") as popen, \
                mock.patch("os._exit", side_effect=SystemExit) as end, mock.patch("ctypes.CDLL") as cdll:
            try:
                exec(compile((ROOT / "tools/macboot.py").read_text(encoding="utf-8"), "macboot", "exec"), env)
            except SystemExit:
                pass
        return popen, end, cdll

    def test_the_first_start_puts_the_program_in_place(self):
        popen, end, _ = self.open()
        self.assertEqual(popen.call_args.args[0][1:], [str(self.root / "TavernCompass.pyw"), "--after", str(os.getpid())])
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# 20261229.0100\n")
        end.assert_called_once_with(0)

    def test_a_newer_app_is_an_update_and_an_older_one_nothing(self):
        self.open()
        (self.root / "BUILD").write_text("20261230.0000")  # updated since
        self.open()
        self.assertFalse((self.root / ".update").exists())
        self.seed("20261231.0000")  # the player downloaded a newer app
        self.open()
        launcher = load_launcher(self.root)
        self.assertEqual((self.root / "BUILD").read_text(), "20261230.0000")
        self.assertEqual(launcher.apply_staged(), "20261231.0000")
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# 20261231.0000\n")
        self.assertEqual(launcher.roll_back(), "20261231.0000")  # it failed its trial: not again
        self.open()
        self.assertFalse((self.root / ".update/ready").exists())

    def test_opened_where_it_was_downloaded_it_asks_to_be_moved(self):
        popen, end, cdll = self.open(Path(self.dir.name) / "AppTranslocation/x/TavernCompass.app")
        popen.assert_not_called()
        cdll.return_value.CFUserNotificationDisplayAlert.assert_called_once()
        end.assert_called_once_with(0)

    def test_any_other_start_is_left_alone(self):
        popen, end, _ = self.open(argv=("TavernCompass.pyw", "--now"))
        popen.assert_not_called()
        end.assert_not_called()


class AppTest(unittest.TestCase):
    def test_nothing_the_program_imports_is_dropped(self):
        files = [*(ROOT / "taverncompass").rglob("*.py"), ROOT / "TavernCompass.pyw", ROOT / "tools/macboot.py"]
        for n in imported(files):
            for name in (f"{n}.py", f"{n}/__init__.py", f"lib-dynload/{n}.cpython-314-darwin.so", f"lib-dynload/_{n}.cpython-314-darwin.so"):
                self.assertFalse(macapp.dropped(macapp.LIB + name), name)
        self.assertEqual(broken(imported(files), {n.removeprefix("lib-dynload/") for n in macapp.DROP}), {})
        for name in ("idlelib/run.py", "lib-dynload/_curses.cpython-314-darwin.so", "config-3.14-darwin/Makefile", "ast/__pycache__/x.pyc"):
            self.assertTrue(macapp.dropped(macapp.LIB + name), name)

    def test_what_runs_says_so(self):
        for name in ("Contents/MacOS/TavernCompass", "bgsim", "Contents/Resources/program/bgsim", "Contents/lib/libtcl9.0.dylib"):
            self.assertTrue(macapp.runs(name), name)
        for name in ("bgsim.exe", "NOTICE.txt", "TavernCompass.pyw", "酒馆罗盘.exe"):
            self.assertFalse(macapp.runs(name), name)


class UpdateTest(unittest.TestCase):
    V = "20261229.0100"

    def signed(self, **mac_over):
        self.mac_zip, self.win_zip = release_zip(self.V, {"bgsim": "mac"}), release_zip(self.V, {"bgsim.exe": "win"})
        import hashlib
        one = lambda name, data: {"file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        return manifest(self.V, self.win_zip, full=b"full", rid="3.14.11-abc",
                        mac={**one("TavernCompass-mac-update.zip", self.mac_zip), "full": one("TavernCompass-mac.zip", b"app"), **mac_over})

    def test_the_mac_takes_its_own_update_and_no_runtime(self):
        m = self.signed()
        fetched = []

        def fetch(url, limit, version, timeout=30):
            fetched.append(url.rsplit("/", 1)[1])
            return json.dumps(m).encode() if url.endswith("latest.json") else self.mac_zip
        with tempfile.TemporaryDirectory() as d, mock.patch.object(update, "fetch", fetch), \
                mock.patch.object(update, "RELEASE_KEYS", (KEY,)), mock.patch.object(update.sys, "platform", "darwin"):
            (Path(d) / "BUILD").write_text("20261228.0000")
            self.assertEqual(update.Updater({}, root=Path(d)).check(), self.V)
            sim = Path(d) / ".update" / self.V / "bgsim"
            self.assertEqual((sim.read_text(), sim.stat().st_mode & 0o777), ("mac", 0o755))
        self.assertEqual(fetched, ["latest.json", "TavernCompass-mac-update.zip"])

    def test_a_malformed_mac_part_is_no_release(self):
        self.assertIsNotNone(update.manifest_body(self.signed(), keys=(KEY,)))
        for bad in ({"file": "../x"}, {"size": 0}, {"full": None}, {"full": {"file": "a.zip"}}):
            self.assertIsNone(update.manifest_body(self.signed(**bad), keys=(KEY,)), bad)
        self.assertIsNone(update.for_mac({"version": self.V}))  # a release without a Mac part


class LogSettingsTest(unittest.TestCase):
    def test_the_games_folder_in_the_library(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(logwatch, "IS_MAC", True), \
                mock.patch.object(logwatch.Path, "home", lambda: Path(d)):
            conf = Path(d) / "Library/Preferences/Blizzard/Hearthstone/log.config"
            self.assertEqual(logwatch.fix_log_config(Path(d)), [conf, Path(d) / "client.config"])
            self.assertNotIn(b"\r", conf.read_bytes())
            self.assertIsNone(logwatch.log_config_problem(Path(d)))


if __name__ == "__main__":
    unittest.main()
