"""The player's own finished games in SQLite: one row per game seed."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    seed TEXT PRIMARY KEY,
    game_type TEXT NOT NULL,
    build TEXT,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL,
    hero_card TEXT NOT NULL,
    hero_name TEXT,
    hero_options TEXT,
    placement INTEGER NOT NULL,
    turns INTEGER,
    final_tier INTEGER,
    races TEXT,
    offers TEXT,
    anomaly_dbf INTEGER,
    rating_before INTEGER,
    rating_after INTEGER,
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
CREATE TABLE IF NOT EXISTS traces (lobby TEXT NOT NULL, v INTEGER NOT NULL, data TEXT NOT NULL, shared_at REAL,
    PRIMARY KEY (lobby, v));
CREATE TABLE IF NOT EXISTS traced_logs (name TEXT PRIMARY KEY, size INTEGER NOT NULL, v INTEGER NOT NULL);
"""
# Version 1 is SCHEMA above. To change the table later, change SCHEMA (what a new file gets), raise
# SCHEMA_VERSION, and add the SQL that takes an existing file from version v to v + 1 as MIGRATIONS[v].
SCHEMA_VERSION = 1
MIGRATIONS = [""]  # 0 -> 1: files from before versioning already have every column of SCHEMA
SOLO = ("GT_BATTLEGROUNDS",)


@dataclass
class Spread:
    """Games in some set: how many ended in each place, and the net rating change."""
    places: list  # 8 counts: places[0] is the number of wins
    net: int | None = None  # summed over games with a known rating
    rated: int = 0

    @property
    def games(self) -> int:
        return sum(self.places)

    @property
    def avg_place(self) -> float:
        return sum((i + 1) * n for i, n in enumerate(self.places)) / self.games

    @property
    def top4(self) -> float:
        return sum(self.places[:4]) / self.games


@dataclass
class Totals:
    placements: list  # oldest first
    rating_delta: int | None  # net rating change over games with a known rating
    rated: int = 0  # how many of the games have a known rating


def lobby_record(bg) -> list:
    """The opponents as saved: hero, place (final for the dead), tier, triples, death turn."""
    return [{"seat": o.player_id, "hero": o.hero_card, "place": o.place, "tier": o.tier, "triples": o.triples,
             "dead_turn": o.dead_turn} for o in sorted(bg.opponents.values(), key=lambda o: o.player_id)]


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        fresh = self.db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'games'").fetchone() is None
        self.db.executescript(SCHEMA)
        self._migrate(SCHEMA_VERSION if fresh else self.db.execute("PRAGMA user_version").fetchone()[0])

    def _migrate(self, v: int):
        """Bring a file at version v to SCHEMA_VERSION (PRAGMA user_version)."""
        for step in MIGRATIONS[v:SCHEMA_VERSION]:
            self.db.executescript(step)
        if self.db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self.db.commit()

    def record(self, bg) -> bool:
        """Save a finished game; returns True if it was new.

        Re-reading a log after a restart rewrites the game's row, so a parser fix also
        corrects results that are still in the current log. The rating (written later, from
        HDT) and the upload time are kept.
        """
        if not bg.completed or not bg.hero_card or bg.placement is None or not bg.game_seed:
            return False
        old = self.db.execute("SELECT rating_before, rating_after, shared_at FROM games WHERE seed = ?",
                              (bg.game_seed,)).fetchone()
        offers = [{"turn": o.turn, "category": o.category, "source": o.source_card, "options": [c for c, _ in o.options],
                   "picked": [c for c, _ in o.picked]} for o in bg.offers]
        row = {
            "seed": bg.game_seed, "game_type": bg.game_type, "build": bg.build,
            "started_at": bg.started_at, "ended_at": bg.ended_at,
            "hero_card": bg.hero_card, "hero_name": bg.hero_name,
            "hero_options": json.dumps([c for c, _ in bg.hero_offer.options] if bg.hero_offer else []),
            "hero_locked": json.dumps(sorted(bg.hero_offer.locked) if bg.hero_offer else []),
            "placement": bg.placement, "turns": bg.turn, "final_tier": bg.tier,
            "races": json.dumps(bg.lobby_races), "anomaly_dbf": bg.anomaly_dbf,
            "offers": json.dumps(offers, ensure_ascii=False),
            "rating_before": old[0] if old else None, "rating_after": old[1] if old else None,
            "final_board": json.dumps([[m.card_id, m.atk, m.health] for m in bg.final_board]),
            "comp": bg.comp, "conceded": int(bg.conceded), "tier_turns": json.dumps(bg.tier_turns),
            "lobby": json.dumps(lobby_record(bg)), "turn_log": json.dumps([asdict(r) for r in bg.turns.values()]),
            "shared_at": old[2] if old else None, "combats": json.dumps(list(bg.combats.values())),
        }
        self.db.execute(f"INSERT OR REPLACE INTO games ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})", row)
        self.db.commit()
        return old is None

    def unshared(self, settled_before: float) -> list[sqlite3.Row]:
        """Games not yet sent to the community server whose rating is known, or that ended before
        `settled_before` (HDT was not running: no rating will come)."""
        self.db.row_factory = sqlite3.Row
        try:
            return self.db.execute(
                "SELECT * FROM games WHERE shared_at IS NULL AND (rating_after IS NOT NULL OR ended_at < ?)"
                " ORDER BY ended_at", (settled_before,)).fetchall()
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

    # --- decision traces of the kept logs (share.Sync.extract) ---------------------------------------
    def traced(self, name: str):
        """(size, trace version) a kept log was last turned into traces at, or None."""
        row = self.db.execute("SELECT size, v FROM traced_logs WHERE name = ?", (name,)).fetchone()
        return tuple(row) if row else None

    def add_traces(self, name: str, size: int, v: int, traces) -> None:
        """The traces of one kept log, made by trace format `v`; older formats' traces go."""
        self.db.execute("DELETE FROM traces WHERE v < ?", (v,))
        self.db.executemany("INSERT OR IGNORE INTO traces (lobby, v, data) VALUES (?, ?, ?)",
                            [(lobby, v, json.dumps(t, separators=(",", ":"))) for lobby, t in traces])
        self.db.execute("INSERT OR REPLACE INTO traced_logs VALUES (?, ?, ?)", (name, size, v))
        self.db.commit()

    def unshared_traces(self) -> list[tuple]:
        return self.db.execute("SELECT lobby, v, data FROM traces WHERE shared_at IS NULL ORDER BY rowid").fetchall()

    def set_trace_shared(self, lobby: str, v: int, at: float) -> None:
        self.db.execute("UPDATE traces SET shared_at = ? WHERE lobby = ? AND v = ?", (at, lobby, v))
        self.db.commit()

    def set_rating(self, seed: str, before: int | None, after: int | None) -> None:
        self.db.execute("UPDATE games SET rating_before = ?, rating_after = ? WHERE seed = ?", (before, after, seed))
        self.db.commit()

    def rating_of(self, seed: str):
        return self.db.execute("SELECT rating_before, rating_after FROM games WHERE seed = ?", (seed,)).fetchone()

    def totals(self, game_types=SOLO) -> Totals:
        """Every recorded game: places and the net rating change (`--stats`)."""
        t = ",".join("?" * len(game_types))
        rows = self.db.execute(
            f"SELECT placement, rating_after - rating_before FROM games WHERE game_type IN ({t}) ORDER BY ended_at",
            game_types).fetchall()
        deltas = [d for _, d in rows if d is not None]
        return Totals([p for p, _ in rows], sum(deltas) if deltas else None, len(deltas))

    def per_hero(self, game_types=SOLO):
        t = ",".join("?" * len(game_types))
        return self.db.execute(
            f"SELECT hero_name, COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1),"
            f" AVG(rating_after - rating_before) FROM games"
            f" WHERE game_type IN ({t}) GROUP BY hero_card ORDER BY COUNT(*) DESC, AVG(placement)",
            game_types).fetchall()

    SESSION_GAP = 2 * 3600  # a longer break starts a new session (HDT's session recap)

    def session(self, now: float, game_types=SOLO) -> list[dict]:
        """The games of the current session, newest first: back from the last game while no gap
        between two is longer than SESSION_GAP; empty once the last one is that long ago."""
        t = ",".join("?" * len(game_types))
        rows = self.db.execute(
            f"SELECT seed, hero_name, placement, rating_before, rating_after, comp, final_board, started_at, ended_at"
            f" FROM games WHERE game_type IN ({t}) ORDER BY ended_at DESC LIMIT 50", game_types).fetchall()
        out, later_start = [], now
        for seed, hero, place, before, after, comp, board, started, ended in rows:
            if later_start - ended > self.SESSION_GAP:
                break
            out.append({"seed": seed, "hero": hero, "place": place, "before": before, "after": after, "comp": comp or "",
                        "board": json.loads(board or "[]")})
            later_start = started
        return out

    def ratings(self, n=20, game_types=SOLO) -> list[int]:
        """Rating after each of the last n rated games, oldest first."""
        t = ",".join("?" * len(game_types))
        rows = self.db.execute(
            f"SELECT rating_after FROM games WHERE rating_after IS NOT NULL AND game_type IN ({t})"
            f" ORDER BY ended_at DESC LIMIT ?", (*game_types, n)).fetchall()
        return [r[0] for r in reversed(rows)]

    def per_pick(self, game_types=SOLO):
        """Per picked card of a time-warp, trinket or quest choice: name of the category, card id,
        games, average place, top-4 rate, first rate, mean rating change."""
        t = ",".join("?" * len(game_types))
        return self.db.execute(
            f"SELECT p.category, p.card, COUNT(*), AVG(g.placement), AVG(g.placement <= 4), AVG(g.placement = 1),"
            f" AVG(g.rating_after - g.rating_before) FROM"
            f" (SELECT DISTINCT games.seed AS seed, json_extract(o.value, '$.category') AS category, j.value AS card"
            f"  FROM games, json_each(games.offers) o, json_each(o.value, '$.picked') j"
            f"  WHERE json_extract(o.value, '$.category') IN ('timewarp', 'trinket', 'quest')) p"
            f" JOIN games g ON g.seed = p.seed WHERE g.game_type IN ({t})"
            f" GROUP BY p.category, p.card ORDER BY p.category, COUNT(*) DESC, AVG(g.placement)", game_types).fetchall()

    def per_anomaly(self, game_types=SOLO):
        t = ",".join("?" * len(game_types))
        return self.db.execute(
            f"SELECT anomaly_dbf, COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1),"
            f" AVG(rating_after - rating_before) FROM games WHERE game_type IN ({t}) AND anomaly_dbf IS NOT NULL"
            f" GROUP BY anomaly_dbf ORDER BY COUNT(*) DESC, AVG(placement)", game_types).fetchall()

    def per_comp(self, game_types=SOLO):
        t = ",".join("?" * len(game_types))
        return self.db.execute(
            f"SELECT comp, COUNT(*), AVG(placement), AVG(placement <= 4), AVG(placement = 1),"
            f" AVG(rating_after - rating_before) FROM games"
            f" WHERE game_type IN ({t}) AND comp != '' GROUP BY comp ORDER BY COUNT(*) DESC, AVG(placement)",
            game_types).fetchall()

    def _spreads(self, sql: str, args) -> dict:
        """rows of (key, placement, rating change) -> {key: Spread}"""
        out: dict = {}
        for key, place, delta in self.db.execute(sql, args):
            s = out.setdefault(key, Spread([0] * 8))
            s.places[min(max(place, 1), 8) - 1] += 1
            if delta is not None:
                s.net, s.rated = (s.net or 0) + delta, s.rated + 1
        return out

    def race_spreads(self, game_types=SOLO) -> dict[str, Spread]:
        """Per tribe: your games with it in the lobby."""
        t = ",".join("?" * len(game_types))
        return self._spreads(
            f"SELECT j.value, placement, rating_after - rating_before FROM games, json_each(games.races) j"
            f" WHERE game_type IN ({t})", game_types)

    def combo_spreads(self, min_games=2, game_types=SOLO) -> list[tuple[list, Spread]]:
        """Every lobby tribe set you met at least min_games times, most played first."""
        t = ",".join("?" * len(game_types))
        spreads = self._spreads(f"SELECT races, placement, rating_after - rating_before FROM games"
                                f" WHERE races IS NOT NULL AND game_type IN ({t})", game_types)
        out = [(json.loads(k), s) for k, s in spreads.items() if s.games >= min_games and json.loads(k)]
        return sorted(out, key=lambda x: (-x[1].games, x[1].avg_place))

    def close(self):
        self.db.close()
