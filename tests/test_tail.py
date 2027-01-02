"""Live tailing: a log written in random chunks gives the same events as one read."""
import os
import random
import tempfile
import time
import unittest
from pathlib import Path

from taverncompass.game import Tracker
from taverncompass.logwatch import Tail, fix_log_config, log_config_problem

from .helpers import FOLDER, fixture_bytes, replay, summarize


def tailed_events(data: bytes, rng: random.Random, folder_switch_at: int | None = None, chunk=None):
    t = Tracker()
    events = []
    with tempfile.TemporaryDirectory() as d:
        logs = Path(d) / "Logs"
        path = logs / FOLDER / "Power.log"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")
        tail = Tail(Path(d))
        tail.SCAN_EVERY = 0  # look for new launches on every poll
        if chunk:
            tail.CHUNK = chunk

        def poll():
            while True:
                lines, switched = tail.poll()
                if switched:
                    t.set_log_path(tail.path)
                events.extend(t.feed_lines(lines))
                if not tail.behind:
                    return

        pos = 0
        while pos < len(data):
            n = rng.choice([1, 7, 100, 4096, 65536, 300000])
            if folder_switch_at is not None and pos <= folder_switch_at < pos + n:
                with open(path, "ab") as f:  # the client restarts and opens a new log folder
                    f.write(data[pos:folder_switch_at])
                poll()
                pos, folder_switch_at = folder_switch_at, None
                path = logs / "Hearthstone_2026_12_14_12_00_00" / "Power.log"
                path.parent.mkdir()
                path.write_bytes(b"")
                continue
            with open(path, "ab") as f:
                f.write(data[pos:pos + n])
            if "12_00_00" in str(path):
                later = time.time() + 5
                os.utime(path, (later, later))
            pos += n
            poll()
        poll()
    return summarize(events + t.close())


class NewestLogTest(unittest.TestCase):
    def test_only_the_latest_launch(self):
        from taverncompass.logwatch import newest_launch
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "Logs"
            old = logs / "Hearthstone_2026_12_14_13_38_13" / "Power.log"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"x")
            self.assertEqual(newest_launch(Path(d)), (old.parent.name, old))
            new = logs / "Hearthstone_2026_12_14_15_01_35"
            new.mkdir()
            self.assertEqual(newest_launch(Path(d)), (new.name, None))  # new launch, no game yet
            (new / "Power.log").write_bytes(b"")
            self.assertEqual(newest_launch(Path(d)), (new.name, new / "Power.log"))
            os.rename(new / "Power.log", new / "Power_old.log")  # what the client does on exit
            self.assertEqual(newest_launch(Path(d)), (new.name, None))  # not the older launch's log

    def test_tail_keeps_its_game_when_the_log_is_renamed(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "Logs"
            (logs / "Hearthstone_2026_12_14_13_38_13").mkdir(parents=True)
            (logs / "Hearthstone_2026_12_14_13_38_13" / "Power.log").write_bytes(b"old\n")
            cur = logs / "Hearthstone_2026_12_14_15_01_35" / "Power.log"
            cur.parent.mkdir()
            cur.write_bytes(b"a\nb\n")
            tail = Tail(Path(d))
            tail.SCAN_EVERY = 0  # look for new launches on every poll
            self.assertEqual(tail.poll(), (["a", "b"], True))
            os.rename(cur, cur.with_name("Power_old.log"))
            self.assertEqual(tail.poll(), ([], False))
            self.assertEqual(tail.path, cur)


class TailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = fixture_bytes()
        cls.expected = summarize(replay()[1])

    def test_random_chunks(self):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                self.assertEqual(tailed_events(self.data, random.Random(seed)), self.expected)

    def test_small_read_limit(self):
        # start-up catch-up on a large existing log reads in bounded pieces
        self.assertEqual(tailed_events(self.data, random.Random(4), chunk=50_000), self.expected)

    def test_new_log_folder_between_games(self):
        cut = self.data.index(b"CREATE_GAME", self.data.index(b"CREATE_GAME") + 1)
        cut = self.data.rindex(b"\n", 0, cut) + 1
        self.assertEqual(tailed_events(self.data, random.Random(9), folder_switch_at=cut), self.expected)


class GameFolderTest(unittest.TestCase):
    """Battle.net puts the game wherever the player says; nobody should have to tell the overlay."""

    def test_what_the_player_wrote_then_the_running_game_then_the_registry(self):
        from unittest import mock
        from taverncompass import follow, logwatch
        with tempfile.TemporaryDirectory() as d, mock.patch.object(follow, "IS_WIN", True):
            written, running, registered = (Path(d) / n for n in ("written", "游戏 running", "registered"))
            for folder in (written, running, registered):
                folder.mkdir()
                (folder / logwatch.GAME).touch()  # no Logs yet: the game has never run
            with mock.patch.object(follow, "game_dir", lambda: running), \
                    mock.patch.object(logwatch, "registered_dir", lambda: str(registered)):
                self.assertEqual(logwatch.find_hs_dir(str(written)), written)
                self.assertEqual(logwatch.find_hs_dir(), running)
                self.assertEqual(logwatch.find_hs_dir(str(Path(d) / "gone")), running)
                with mock.patch.object(follow, "game_dir", lambda: None):
                    self.assertEqual(logwatch.find_hs_dir(), registered)
                    (registered / logwatch.GAME).unlink()  # uninstalled by hand
                    self.assertIsNone(logwatch.find_hs_dir())


class InterruptedGameTest(unittest.TestCase):
    """The client stops mid-game (crash, quit) and is started again."""

    def test_logs_folder_listed_every_few_seconds_only(self):
        from unittest import mock
        from taverncompass import logwatch
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "Logs" / "Hearthstone_2026_12_15_00_05_37" / "Power.log"
            log.parent.mkdir(parents=True)
            log.write_bytes(b"a\n")
            t = Tail(Path(d))
            with mock.patch.object(logwatch, "newest_launch", wraps=logwatch.newest_launch) as scan:
                for _ in range(10):  # 2.5 s of polls
                    t.poll()
                self.assertEqual(scan.call_count, 1)

    def test_tail_reports_the_restart_before_the_new_log(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "Logs"
            old = logs / "Hearthstone_2026_12_14_23_05_21" / "Power.log"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"line\n")
            t = Tail(Path(d))
            t.SCAN_EVERY = 0  # look for new launches on every poll
            self.assertEqual(t.poll(), (["line"], True))
            new = logs / "Hearthstone_2026_12_15_00_05_37"
            new.mkdir()  # the client started again; no game yet, so no Power.log
            self.assertEqual(t.poll(), ([], True))
            self.assertIsNone(t.path)
            self.assertEqual(t.poll(), ([], False))
            (new / "Power.log").write_bytes(b"next\n")
            self.assertEqual(t.poll(), (["next"], True))

    def session(self, d):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats
        from taverncompass.store import Store
        store = Store(Path(d) / "g.sqlite")
        return Session(store, JsonFileStats(Path(d) / "none.json")), store

    def test_reconnect_resumes_the_game(self):
        from .helpers import RECONNECT, RECONNECT_FOLDER
        lines = fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)
        second = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        with tempfile.TemporaryDirectory() as d:
            s, store = self.session(d)
            s.set_log_path(RECONNECT_FOLDER)
            s.feed(lines[:second])
            s.caught_up()
            g, turn = s.tracker.game, s.tracker.game.turn
            s.set_log_path(None)  # the client went down; a new launch folder, no log yet
            self.assertTrue(g.interrupted)
            self.assertEqual(s.panel.title, "对局中断")
            self.assertIn(f"第 {turn} 回合中断", s.panel.text())
            self.assertIsNone(s.tiers_panel)
            s.set_log_path("Hearthstone_2026_12_14_16_00_00")  # back in the game: the same GAME_SEED
            s.feed(lines[second:])
            s.close()
            self.assertIs(s.tracker.game, g)  # resumed, not a new game
            self.assertFalse(g.interrupted)
            self.assertTrue(g.completed)
            self.assertEqual(store.placements(), [g.placement])
            store.close()

    def test_a_new_game_ends_the_interrupted_one(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
        cut = next(i for i, line in enumerate(lines) if "tag=TURN value=9" in line)  # game 1, turn 5
        with tempfile.TemporaryDirectory() as d:
            s, store = self.session(d)
            s.set_log_path(FOLDER)
            s.feed(lines[:cut])
            s.caught_up()
            g1 = s.tracker.game
            s.set_log_path(None)
            s.set_log_path("Hearthstone_2026_12_14_11_30_00")
            s.feed(lines[g2:])
            s.close()
            self.assertTrue(g1.finished and not g1.completed)  # no result: not recorded
            self.assertEqual(store.placements(), [1])  # only game 2
            store.close()





class LogConfigTest(unittest.TestCase):
    def test_power_log_enabled_and_unlimited(self):
        with tempfile.TemporaryDirectory() as d:
            local, hs = Path(d) / "local", Path(d) / "hs"
            (local / "Blizzard" / "Hearthstone").mkdir(parents=True)
            hs.mkdir()
            old = os.environ.get("LOCALAPPDATA")
            os.environ["LOCALAPPDATA"] = str(local)
            try:
                self.assertIn("缺少", log_config_problem(hs))
                (local / "Blizzard" / "Hearthstone" / "log.config").write_text(
                    "[Power]\r\nLogLevel=1\r\nFilePrinting=True\r\nVerbose=False\r\n")
                self.assertIn("Verbose=True", log_config_problem(hs))
                (local / "Blizzard" / "Hearthstone" / "log.config").write_text(
                    "[Power]\r\nLogLevel=1\r\nFilePrinting=true\r\nVerbose=True\r\n")
                # without client.config the game stops writing Power.log at about 10 MB, mid-game
                self.assertIn("10 MB", log_config_problem(hs))
                (hs / "client.config").write_text("[Log]\nFileSizeLimit.Int=20000")
                self.assertIn("FileSizeLimit.Int=-1", log_config_problem(hs))
                (hs / "client.config").write_text("[Log]\nFileSizeLimit.Int=-1")  # what HDT writes
                self.assertIsNone(log_config_problem(hs))
                self.assertIsNone(log_config_problem())  # the game folder unknown: that is reported apart
            finally:
                if old is None:
                    del os.environ["LOCALAPPDATA"]
                else:
                    os.environ["LOCALAPPDATA"] = old

    def test_files_in_another_encoding(self):
        """PowerShell's > writes UTF-16; a comment may be in the encoding of a Chinese Windows."""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "client.config"
            want = b"[Log]\r\nFileSizeLimit.Int=-1\r\n"
            p.write_bytes("[Other]\r\nA=1\r\n".encode("utf-16"))
            fix_log_config(Path(d))
            self.assertEqual(p.read_bytes(), b"[Other]\r\nA=1\r\n" + want)
            p.write_bytes("; 炉石日志\r\n".encode("gbk"))
            fix_log_config(Path(d))
            self.assertEqual(p.read_bytes(), "; 炉石日志\r\n".encode("gbk") + want)
            p.write_bytes(b"\xef\xbb\xbf" + want)
            self.assertEqual(fix_log_config(Path(d)), [])

    def test_written_like_hdt_and_other_lines_kept(self):
        with tempfile.TemporaryDirectory() as d:
            local, hs = Path(d) / "local", Path(d) / "hs"
            conf = local / "Blizzard" / "Hearthstone" / "log.config"
            conf.parent.mkdir(parents=True)
            hs.mkdir()
            conf.write_text("[Zone]\r\nLogLevel=1\r\n[Power]\r\nLogLevel=1\r\nVerbose=False\r\n", newline="")
            old = os.environ.get("LOCALAPPDATA")
            os.environ["LOCALAPPDATA"] = str(local)
            try:
                self.assertEqual(fix_log_config(hs), [conf, hs / "client.config"])
                self.assertIsNone(log_config_problem(hs))
                self.assertEqual(conf.read_bytes(), b"[Zone]\r\nLogLevel=1\r\n[Power]\r\nLogLevel=1\r\nVerbose=True\r\n"
                                                    b"FilePrinting=True\r\n")
                self.assertEqual(fix_log_config(hs), [])  # nothing left to change: nothing written
            finally:
                if old is None:
                    del os.environ["LOCALAPPDATA"]
                else:
                    os.environ["LOCALAPPDATA"] = old


if __name__ == "__main__":
    unittest.main()
