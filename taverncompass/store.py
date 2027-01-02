"""The player's own finished games in SQLite: one row per game seed."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import cards
from .commons.logs import sound

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    seed TEXT PRIMARY KEY,
    game_type TEXT NOT NULL,
    build TEXT,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    hero_card TEXT NOT NULL,
    hero_options TEXT,
    placement INTEGER NOT NULL,
    turns INTEGER,
    final_tier INTEGER,
    races TEXT,
    offers TEXT,
    anomaly_dbf INTEGER,
    final_board TEXT,
    comp TEXT,
    conceded INTEGER,
    tier_turns TEXT,
    lobby TEXT,
    turn_log TEXT,
    hero_locked TEXT,
    shared_at REAL,
    combats TEXT
);
CREATE INDEX IF NOT EXISTS games_hero ON games(hero_card);
CREATE INDEX IF NOT EXISTS games_end ON games(ended_at);
CREATE TABLE IF NOT EXISTS traced_logs (name TEXT PRIMARY KEY, size INTEGER NOT NULL, v INTEGER NOT NULL);
"""
SOLO = "game_type = 'GT_BATTLEGROUNDS'"  # the statistics are of solo games


@dataclass
class Spread:
    """Games in some set: how many ended in each place."""
    places: list  # 8 counts: places[0] is the number of wins

    @property
    def games(self) -> int:
        return sum(self.places)

    @property
    def avg_place(self) -> float:
        return sum((i + 1) * n for i, n in enumerate(self.places)) / self.games

    @property
    def top4(self) -> float:
        return sum(self.places[:4]) / self.games


def lobby_record(bg) -> list:
    """The opponents as saved: hero, place (final for the dead), tier, triples, death turn."""
    return [{"seat": o.player_id, "hero": o.hero_card, "place": o.place, "tier": o.tier, "triples": o.triples,
             "dead_turn": o.dead_turn} for o in sorted(bg.opponents.values(), key=lambda o: o.player_id)]


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        if not sound(self.db):
            self._renew(Path(path))
        self.db.executescript(SCHEMA)

    def _renew(self, path: Path) -> None:
        """A power cut or a bad disk spoilt the file: it is kept beside, and what can be read of it goes into a new one."""
        self.db.close()
        spoilt = path.with_suffix(f".broken-{int(time.time())}")
        path.replace(spoilt)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        columns = [c[1] for c in self.db.execute("PRAGMA table_info(games)")]
        with contextlib.closing(sqlite3.connect(str(spoilt))) as old:
            for order in ("", " DESC"):  # up to the bad place, from either end
                with contextlib.suppress(sqlite3.DatabaseError):
                    for row in old.execute(f"SELECT {', '.join(columns)} FROM games ORDER BY rowid{order}"):
                        self.db.execute(f"INSERT OR IGNORE INTO games VALUES ({', '.join('?' * len(columns))})", row)
        self.db.commit()

    def record(self, bg) -> bool:
        """Save a finished game; returns True if it was new.

        Re-reading a log after a restart rewrites the game's row, so a parser fix also
        corrects results that are still in the current log. The upload time is kept.
        """
        if not bg.completed or not bg.hero_card or bg.placement is None or not bg.game_seed:
            return False
        old = self.db.execute("SELECT shared_at FROM games WHERE seed = ?", (bg.game_seed,)).fetchone()
        offers = [{"turn": o.turn, "category": o.category, "source": o.source_card, "options": [c for c, _ in o.options],
                   "picked": [c for c, _ in o.picked]} for o in bg.offers]
        row = {
            "seed": bg.game_seed, "game_type": bg.game_type, "build": bg.build,
            "started_at": bg.started_at, "ended_at": bg.ended_at,
            "hero_card": bg.hero_card,
            "hero_options": json.dumps([c for c, _ in bg.hero_offer.options] if bg.hero_offer else []),
            "hero_locked": json.dumps(sorted(bg.hero_offer.locked) if bg.hero_offer else []),
            "placement": bg.placement, "turns": bg.turn, "final_tier": bg.tier,
            "races": json.dumps(bg.lobby_races), "anomaly_dbf": bg.anomaly_dbf,
            "offers": json.dumps(offers, ensure_ascii=False),
            "final_board": json.dumps([[m.card_id, m.atk, m.health] for m in bg.final_board]),
            "comp": bg.comp, "conceded": int(bg.conceded), "tier_turns": json.dumps(bg.tier_turns),
            "lobby": json.dumps(lobby_record(bg)), "turn_log": json.dumps([asdict(r) for r in bg.turns.values()]),
            "shared_at": old[0] if old else None, "combats": json.dumps(list(bg.combats.values())),
        }
        self.db.execute(f"INSERT OR REPLACE INTO games ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})", row)
        self.db.commit()
        return old is None

    def unshared(self, since: float = 0.0) -> list[sqlite3.Row]:
        """Games that ended after a moment and have not been sent to the community nodes yet."""
        self.db.row_factory = sqlite3.Row
        try:
            return self.db.execute("SELECT * FROM games WHERE shared_at IS NULL AND ended_at >= ? ORDER BY ended_at", (since,)).fetchall()
        finally:
            self.db.row_factory = None

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM games").fetchone()[0]

    def rows(self) -> list[sqlite3.Row]:
        """Every game, oldest first: what the comp ratings learn from (share.Sync.write_ratings)."""
        self.db.row_factory = sqlite3.Row
        try:
            return self.db.execute("SELECT * FROM games ORDER BY ended_at").fetchall()
        finally:
            self.db.row_factory = None

    def set_shared(self, seed: str, at: float) -> None:
        self.db.execute("UPDATE games SET shared_at = ? WHERE seed = ?", (at, seed))
        self.db.commit()

    def unshare(self) -> None:
        """Take every game and kept log as not sent yet."""
        self.db.execute("UPDATE games SET shared_at = NULL")
        self.db.execute("DELETE FROM traced_logs")
        self.db.commit()

    # --- the kept logs whose decision traces are signed (share.unshared_traces) ------------------------
    def traced(self, path) -> int | None:
        """The trace format this log, as long as it is now, was last read with."""
        row = self.db.execute("SELECT v FROM traced_logs WHERE name = ? AND size = ?",
                              (path.name, path.stat().st_size)).fetchone()
        return row[0] if row else None

    def set_traced(self, path, v: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO traced_logs VALUES (?, ?, ?)", (path.name, path.stat().st_size, v))
        self.db.commit()

    def placements(self) -> list[int]:
        """The place of every recorded game, oldest first (`--stats`)."""
        return [p for p, in self.db.execute(f"SELECT placement FROM games WHERE {SOLO} ORDER BY ended_at")]

    def per_hero(self):
        self.db.create_function("hero", 1, cards.base_hero_id)  # skins are their hero
        return self.db.execute(
            f"SELECT hero(hero_card), COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1)"
            f" FROM games WHERE {SOLO} GROUP BY hero(hero_card) ORDER BY COUNT(*) DESC, AVG(placement)").fetchall()

    SESSION_GAP = 2 * 3600  # a longer break starts a new session (HDT's session recap)

    def session(self, now: float) -> list[dict]:
        """The games of the current session, newest first: back from the last game while no gap
        between two is longer than SESSION_GAP; empty once the last one is that long ago."""
        rows = self.db.execute(
            f"SELECT seed, hero_card, placement, comp, final_board, started_at, ended_at"
            f" FROM games WHERE {SOLO} ORDER BY ended_at DESC LIMIT 50").fetchall()
        out, later_start = [], now
        for seed, hero, place, comp, board, started, ended in rows:
            if later_start - ended > self.SESSION_GAP:
                break
            out.append({"seed": seed, "hero": cards.called(hero, hero), "place": place, "comp": comp, "board": json.loads(board)})
            later_start = started
        return out

    def per_pick(self):
        """Per picked card of a time-warp, trinket or quest choice: name of the category, card id,
        games, average place, top-4 rate, first rate."""
        return self.db.execute(
            f"SELECT p.category, p.card, COUNT(*), AVG(g.placement), AVG(g.placement <= 4), AVG(g.placement = 1) FROM"
            f" (SELECT DISTINCT games.seed AS seed, json_extract(o.value, '$.category') AS category, j.value AS card"
            f"  FROM games, json_each(games.offers) o, json_each(o.value, '$.picked') j"
            f"  WHERE json_extract(o.value, '$.category') IN ('timewarp', 'trinket', 'quest')) p"
            f" JOIN games g ON g.seed = p.seed WHERE g.{SOLO}"
            f" GROUP BY p.category, p.card ORDER BY p.category, COUNT(*) DESC, AVG(g.placement)").fetchall()

    def per_anomaly(self):
        return self.db.execute(
            f"SELECT anomaly_dbf, COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1)"
            f" FROM games WHERE {SOLO} AND anomaly_dbf IS NOT NULL"
            f" GROUP BY anomaly_dbf ORDER BY COUNT(*) DESC, AVG(placement)").fetchall()

    def per_comp(self):
        return self.db.execute(
            f"SELECT comp, COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1)"
            f" FROM games WHERE {SOLO} AND comp != '' GROUP BY comp ORDER BY COUNT(*) DESC, AVG(placement)").fetchall()

    def _spreads(self, sql: str) -> dict:
        """rows of (key, placement) -> {key: Spread}"""
        out: dict = {}
        for key, place in self.db.execute(sql):
            out.setdefault(key, Spread([0] * 8)).places[min(max(place, 1), 8) - 1] += 1
        return out

    def race_spreads(self) -> dict[str, Spread]:
        """Per tribe: your games with it in the lobby."""
        return self._spreads(f"SELECT j.value, placement FROM games, json_each(games.races) j WHERE {SOLO}")

    def combo_spreads(self, min_games=2) -> list[tuple[list, Spread]]:
        """Every lobby tribe set you met at least min_games times, most played first."""
        spreads = self._spreads(f"SELECT races, placement FROM games WHERE {SOLO}")
        out = [(json.loads(k), s) for k, s in spreads.items() if s.games >= min_games and json.loads(k)]
        return sorted(out, key=lambda x: (-x[1].games, x[1].avg_place))

    def close(self):
        self.db.close()
