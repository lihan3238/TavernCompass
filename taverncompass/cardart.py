"""Card pictures shown while the mouse rests on a card's name in our windows.

The names are found in the text itself (`card_at`): the panels stay plain text. Pictures are
HearthstoneJSON's Battlegrounds renders in our language, downloaded on first use and kept on disk; a golden
card has none of its own and shows the plain one. Card art belongs to Blizzard.
"""
from __future__ import annotations

import http.client
import os
import re
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path

from . import cards, i18n

URL = "https://art.hearthstonejson.com/v1/bgs/latest/{locale}/{size}x/{card}.png"
LOCALE = {i18n.ZH: "zhCN", i18n.EN: "enUS"}
FOLDER = {i18n.ZH: "cards", i18n.EN: "cards-en"}  # where they are kept (ArtCache), in config.APP_DIR
# Kinds of card a name in our windows can be; heroes have no picture there (and their names
# are on the leaderboard anyway).
KINDS = {"MINION", "BATTLEGROUND_SPELL", "SPELL", "BATTLEGROUND_TRINKET", "BATTLEGROUND_QUEST_REWARD",
         "BATTLEGROUND_ANOMALY"}
SHORTEST = 3  # a name this short or longer counts anywhere; shorter ones only if in the shop pool
LETTER = re.compile("[A-Za-z]{2}")
GOLDEN = re.compile(r"_G(t\d*)?$")  # BG19_010_G, its token BG19_010_Gt (not BG34_Giant_001)


@lru_cache(maxsize=1)
def names() -> dict[str, str]:
    """Card name -> the card shown for it: the shop pool's if it has one, then a plain (not
    golden) one, then the shortest id."""
    def rank(item):
        cid, row = item
        return (not row.get("pool"), bool(GOLDEN.search(cid)), len(cid), cid)
    out: dict[str, str] = {}
    for cid, row in sorted(cards._table()[0].items(), key=rank):
        name = row.get("name", "")
        if row.get("type") in KINDS and (len(name) >= SHORTEST or row.get("pool")) and len(name) >= 2:
            out.setdefault(name, cid)
            out.setdefault(cards.short(name), cid)
    return out


@lru_cache(maxsize=1)
def _longest() -> int:
    return max(map(len, names()), default=0)


def card_at(text: str, k: int) -> str | None:
    """The card whose name in `text` covers character `k` (the longest such name), or None."""
    if not 0 <= k < len(text):
        return None
    index = names()
    for n in range(min(_longest(), len(text)), 1, -1):
        for i in range(max(0, k - n + 1), min(k, len(text) - n) + 1):
            cid = index.get(text[i:i + n])
            if cid is not None and not LETTER.fullmatch(text[i - 1:i] + text[i:i + 1]) \
                    and not LETTER.fullmatch(text[i + n - 1:i + n + 1]):  # not a part of a longer word
                return cid
    return None


def plain(card_id: str) -> str:
    """The card a golden one's picture is drawn from: BG19_010_G -> BG19_010."""
    return card_id[:-2] if card_id.endswith("_G") else card_id


class ArtCache:
    """Pictures on disk, `folder`/<size>/<card>.png, fetched in the background on first request."""

    def __init__(self, folder: Path, fetch=None):
        self.folder = Path(folder)
        self._fetch = fetch or _download
        self._queue: list[tuple[str, int]] = []
        self._failed: set = set()  # (card, size) that could not be had this run: not asked again
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None

    def path(self, card_id: str, size: int) -> Path:
        return self.folder / str(size) / f"{plain(card_id)}.png"

    def get(self, card_id: str, size: int) -> Path | None:
        """The picture's file if it is here; otherwise it is fetched, and None for now."""
        p = self.path(card_id, size)
        if p.is_file():
            return p
        key = (plain(card_id), size)
        with self._cv:
            if p.is_file():  # fetched just now: the file is in place before the queue lets go of it
                return p
            if key not in self._failed and key not in self._queue:
                self._queue.append(key)
                self._cv.notify()
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True, name="cardart")
                self._thread.start()
        return None

    def bad(self, card_id: str, size: int):
        """Its file would not load: gone, and not fetched again this run."""
        self.path(card_id, size).unlink(missing_ok=True)
        with self._cv:
            self._failed.add((plain(card_id), size))

    def _loop(self):
        while True:
            with self._cv:
                while not self._queue:
                    self._cv.wait()
                card, size = self._queue[-1]  # the latest asked: the one under the mouse now
            ok = False
            try:
                data = self._fetch(URL.format(locale=LOCALE[i18n.language()], size=size, card=card))
                if data[:8] == b"\x89PNG\r\n\x1a\n":
                    p = self.folder / str(size) / f"{card}.png"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    tmp = p.with_suffix(".part")
                    tmp.write_bytes(data)
                    os.replace(tmp, p)
                    ok = True
            except (OSError, http.client.HTTPException, ValueError):  # a URLError is an OSError
                pass
            with self._cv:
                self._queue.remove((card, size))
                if not ok:
                    self._failed.add((card, size))


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "TavernCompass"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()
