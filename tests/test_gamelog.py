import gzip
import tempfile
import threading
import time
import unittest
from pathlib import Path

from taverncompass import events as ev
from taverncompass.gamelog import Keeper
from taverncompass.session import Session
from taverncompass.share import lobby_id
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
                    s.feed(lines[i:i + 5000])
                s.close()
                settle()
                store.close()
                kept = sorted(Path(d, "logs").glob("*.log.gz"))
                self.assertEqual([p.name for p in kept], sorted(f"{lobby_id(g.game_seed)}.log.gz" for g in games))
            for g in games:
                with gzip.open(Path(d, "logs", f"{lobby_id(g.game_seed)}.log.gz"), "rt", encoding="utf-8") as f:
                    again = [e.game for e in replay(f.read().splitlines())[1] if isinstance(e, ev.GameEnded)]
                self.assertEqual([(x.game_seed, x.placement, x.hero_card) for x in again][-1:],
                                 [(g.game_seed, g.placement, g.hero_card)])
