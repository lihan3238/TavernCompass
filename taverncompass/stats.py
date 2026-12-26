"""Statistics providers. Each returns {card_id: HeroStat} for the cards asked about."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from .events import base_hero_id


@dataclass
class HeroStat:
    avg_place: float | None = None
    pick_rate: float | None = None
    top4: float | None = None
    games: int | None = None


ENOUGH = 20  # games behind an average place, offers behind a pick rate: from fewer it is noise


class ChainStats:
    """Several stats files, first one wins per hero (the player's own file before the community's)."""

    def __init__(self, sources):
        self.sources = list(sources)

    def hero_stats(self, card_ids):
        out = {}
        for s in reversed(self.sources):
            out.update(s.hero_stats(card_ids))
        return out


class JsonFileStats:
    """Hero stats from a local JSON file the user maintains or a fetcher writes.

    Format: docs/protocol.md, 英雄统计.
    """

    CHECK_EVERY = 5.0  # seconds between stats of the file

    def __init__(self, path: Path):
        self.path = Path(path)
        self._checked = -1e9
        self._mtime = None
        self._data = {}

    def _load(self):
        now = time.monotonic()
        if now - self._checked < self.CHECK_EVERY:
            return
        self._checked = now
        try:
            m = self.path.stat().st_mtime
        except OSError:
            self._data = {}
            return
        if m != self._mtime:
            self._mtime = m
            try:
                with open(self.path, encoding="utf-8-sig") as f:
                    self._data = json.load(f).get("heroes", {})
            except (OSError, ValueError, AttributeError):
                self._data = {}

    def hero_stats(self, card_ids):
        self._load()
        out = {}
        for c in card_ids:
            d = self._data.get(c) or self._data.get(base_hero_id(c)) or {}
            place, top4 = (d.get("avg_place"), d.get("top4")) if d.get("games", ENOUGH) >= ENOUGH else (None, None)
            picked = d.get("pick_rate") if d.get("offered", ENOUGH) >= ENOUGH else None
            if (place, top4, picked) != (None, None, None):
                out[c] = HeroStat(place, picked, top4, d.get("games"))
        return out

