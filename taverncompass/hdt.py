"""Ratings from Hearthstone Deck Tracker's own results file, when HDT is installed.

The Power.log has no rating. HDT reads it from game memory and writes each finished
Battlegrounds game to %APPDATA%\\HearthstoneDeckTracker\\BgsLastGames.xml, a few seconds
after the game ends. This module only reads that file.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .events import base_hero_id

ISO_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")
MATCH_WINDOW = 180  # seconds between our start time and HDT's


def default_path() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "HearthstoneDeckTracker" / "BgsLastGames.xml"


def parse_time(s: str) -> float | None:
    m = ISO_RE.match(s or "")
    if not m:
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")  # .NET writes 7 fraction digits
    tz = m.group(3) or ""
    tz = "+00:00" if tz == "Z" else tz
    return datetime.fromisoformat(f"{m.group(1)}.{frac}{tz}").timestamp()


@dataclass
class HdtGame:
    start: float
    hero: str
    placement: int | None
    rating: int | None
    rating_after: int | None
    duos: bool
    friendly: bool


def _int(s):
    return int(s) if s and s.lstrip("-").isdigit() else None


class HdtResults:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_path()
        self._mtime = None
        self.games: list[HdtGame] = []

    def refresh(self) -> bool:
        """Reload if the file changed; returns True when it did."""
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return False
        if m == self._mtime:
            return False
        try:
            root = ET.parse(self.path).getroot()
        except (OSError, ET.ParseError):
            return False  # HDT may be writing it right now: try again next time
        self._mtime = m
        games = []
        for g in root.iter("Game"):
            start = parse_time(g.get("StartTime", ""))
            if start is None:
                continue
            games.append(HdtGame(start, g.get("Hero", ""), _int(g.get("Placemenent") or g.get("Placement")),
                                 _int(g.get("Rating")), _int(g.get("RatingAfter")),
                                 g.get("Duos") == "True", g.get("FriendlyGame") == "True"))
        self.games = games
        return True

    def find(self, started_at, hero_card: str = "") -> HdtGame | None:
        """The HDT record of a game that started at `started_at`: one time, or several when the
        client reconnected (HDT then gives the reconnect time as the start)."""
        starts = started_at if isinstance(started_at, (list, tuple)) else [started_at]
        best, best_d = None, None
        for g in self.games:
            d = min(abs(g.start - s) for s in starts)
            same_hero = not hero_card or not g.hero or base_hero_id(g.hero) == base_hero_id(hero_card)
            if d <= MATCH_WINDOW and same_hero and (best_d is None or d < best_d):
                best, best_d = g, d
        return best

    def latest_rating(self, duos: bool = False) -> int | None:
        for g in sorted(self.games, key=lambda g: g.start, reverse=True):
            if g.duos == duos and not g.friendly and g.rating_after:
                return g.rating_after
        return None
