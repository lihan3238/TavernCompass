import lzma
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from taverncompass import events as ev
from taverncompass.gamelog import Keeper, Part, lobby_id
from taverncompass.session import Session
from taverncompass.stats import JsonFileStats
from taverncompass.store import Store

from .helpers import FOLDER, fixture_bytes, replay


def settle():
    while any(t.name == "taverncompass-gamelog" for t in threading.enumerate()):
        time.sleep(0.01)


class KeeperTest(unittest.TestCase):
    def test_each_finished_game_kept_once(self):
        lines = fixture_bytes().decode("utf-8").splitlines()
        games = [e.game for e in replay()[1] if isinstance(e, ev.GameEnded) and e.game.completed]
        with tempfile.TemporaryDirectory() as d:
            for _ in range(2):  # the overlay reads the whole log again when it starts
                store = Store(Path(d) / "g.sqlite")
                s = Session(store, JsonFileStats(Path(d) / "none.json"), keeper=Keeper(Path(d) / "logs"))
                s.set_log_path(FOLDER)
                for i in range(0, len(lines), 5000):
                    s.feed([x + "\r" for x in lines[i:i + 5000]])  # as the client writes them on Windows
                s.close()
                settle()
                store.close()
                kept = sorted(Path(d, "logs").glob("*.log.xz"))
                self.assertEqual([p.name for p in kept], sorted(f"{lobby_id(g.game_seed)}.log.xz" for g in games))
            for g in games:
                text = lzma.decompress(Path(d, "logs", f"{lobby_id(g.game_seed)}.log.xz").read_bytes()).decode()
                self.assertNotIn("\r", text)
                again = [e.game for e in replay(text.splitlines())[1] if isinstance(e, ev.GameEnded)]
                self.assertEqual([(x.game_seed, x.placement, x.hero_card) for x in again][-1:],
                                 [(g.game_seed, g.placement, g.hero_card)])

    def test_the_oldest_logs_go_first(self):
        with tempfile.TemporaryDirectory() as d:
            for i, name in enumerate(("oldest.log.xz", "older.log.xz", "newer.log.xz")):
                p = Path(d) / name
                p.write_bytes(b"x" * 1000)
                os.utime(p, (i + 1, i + 1))
            keeper = Keeper(Path(d))
            keeper.CAP = 2500
            keeper._write([], Path(d) / "now.log.xz")
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["newer.log.xz", "now.log.xz", "older.log.xz"])

    def test_a_file_that_is_held_for_a_moment(self):
        """Nobody else has the lines: the write is tried again, and what an overlay that was stopped left behind goes."""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "half.log.xz.tmp").write_bytes(b"x")
            kept, held, real = [], [PermissionError(), PermissionError()], os.replace
            keeper = Keeper(Path(d), lambda: kept.append(1))
            keeper.AGAIN = (0, 0)
            part = Part()
            part.add(["D 00:00:00.0000000 GameState.DebugPrintPower() - CREATE_GAME"])
            with mock.patch("taverncompass.gamelog.os.replace", lambda *a: held and (_ for _ in ()).throw(held.pop()) or real(*a)):
                keeper._write([part], Path(d) / "now.log.xz")
            self.assertEqual((sorted(p.name for p in Path(d).iterdir()), kept), (["now.log.xz"], [1]))
            self.assertIn("CREATE_GAME", lzma.open(Path(d) / "now.log.xz", "rt").read())

    def test_lines_wait_compressed(self):
        """A game's lines are 30 to 75 MB: kept compressed until it ends, and read back as they came."""
        lines = [x for x in fixture_bytes().decode("utf-8").splitlines() if " GameState." in x]
        part = Part()
        for i in range(0, len(lines), 700):
            part.add(lines[i:i + 700])
        self.assertEqual(list(part.lines()), lines)
        self.assertEqual(list(part.lines()), lines)  # and again
        self.assertLess(len(part._data), sum(map(len, lines)) / 10)
        self.assertEqual(part.seed, "1474019145")
