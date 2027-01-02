"""Each finished game's log, kept on this machine (APP_DIR/logs/<lobby id>.log.xz) and anonymized:
GameState lines only (PowerTaskList repeats them), every player name and account id replaced.
taverncompass.trace turns them into the decision traces the network in ai/ learns from, and again
when an update raises trace.REREAD. tools/make_fixture.py uses the same
anonymizer for test fixtures."""
from __future__ import annotations

import gzip
import hashlib
import lzma
import os
import re
import threading
import time
import zlib
from pathlib import Path

NAME_POS = [
    re.compile(r"(DebugPrintGame\(\) - PlayerID=\d+, PlayerName=)(.*)$"),
    re.compile(r"(TAG_CHANGE Entity=)(?!\[|GameEntity |\d+ )(.+?)( tag=)"),
    re.compile(r"(BLOCK_START BlockType=\w+ Entity=)(?!\[|GameEntity |\d+ )(.+?)( EffectCardId=)"),
    re.compile(r"((?:DebugPrintEntityChoices|DebugPrintEntitiesChosen|SendChoices|DebugPrintOptions)\(\) - id=\d+ Player=)"
               r"(.+?)( (?:TaskList|EntitiesCount|ChoiceType)=)"),
    re.compile(r"(DebugPrintOptions\(\) - id=\d+ Player=)(.+?)$"),
]
LOBBY_SALT = "taverncompass-lobby-v1:"  # same for everyone: records of one lobby share an id
ACCOUNT = re.compile(r"GameAccountId=\[hi=(\d+) lo=\d+\]")


def lobby_id(seed: str) -> str:
    return hashlib.sha256((LOBBY_SALT + seed).encode()).hexdigest()[:16]


def open_log(path):
    """A log to read as text: plain, .gz or .xz."""
    opener = {".gz": gzip.open, ".xz": lzma.open}.get(Path(path).suffix, open)
    return opener(path, "rt", encoding="utf-8", errors="replace")


class Anonymizer:
    """Names become Player1, Player2, ... in order of appearance; one instance per file."""

    def __init__(self):
        self.names: dict[str, str] = {}

    def _alias(self, n: str) -> str:
        n = n.strip()
        if n not in self.names:
            self.names[n] = f"Player{len(self.names) + 1}"
        return self.names[n]

    def scrub(self, line: str) -> str:
        for rx in NAME_POS:
            line = rx.sub(lambda m: m.group(1) + self._alias(m.group(2)) + (m.group(3) if m.lastindex >= 3 else ""), line)
        return ACCOUNT.sub(lambda m: "GameAccountId=[hi=0 lo=0]" if m.group(1) == "0"
                           else "GameAccountId=[hi=144115193835963207 lo=1]", line)


def write(lines, out: Path) -> int:
    """GameState lines of `lines`, anonymized, to `out`, .xz or .gz (written whole or not at all)."""
    a, n = Anonymizer(), 0
    tmp = Path(out).with_name(Path(out).name + ".tmp")
    # Preset 3: of a log's 30 MB it leaves 0.54 MB in 0.24 s (gzip: 0.93 MB in 0.16 s; preset 6: 0.59 MB in 1.3 s)
    with lzma.open(tmp, "wt", preset=3, encoding="utf-8", newline="\n") if Path(out).suffix == ".xz" \
            else gzip.open(tmp, "wt", encoding="utf-8", newline="\n") as w:
        for line in lines:
            if " GameState." in line:
                w.write(a.scrub(line.rstrip("\r\n")) + "\n")
                n += 1
    os.replace(tmp, out)
    return n


class Part:
    """The GameState lines from one CREATE_GAME to the next, compressed as they come (a game's 30 to 75 MB
    in 2.5; read again as `lines`)."""

    SEED = re.compile(r"tag=GAME_SEED value=(\d+)")
    SEED_LINES = 200  # the seed is among the first lines

    def __init__(self):
        self.n = 0
        self.seed: str | None = None
        self._zip, self._data = zlib.compressobj(1), bytearray()

    def add(self, lines: list[str]) -> None:
        if self.seed is None and self.n < self.SEED_LINES:
            self.seed = next((m.group(1) for x in lines[:self.SEED_LINES] if (m := self.SEED.search(x))), None)
        self.n += len(lines)
        self._data += self._zip.compress("".join(x.rstrip("\r\n") + "\n" for x in lines).encode())

    def lines(self):
        unzip, rest = zlib.decompressobj(), b""
        data = memoryview(bytes(self._data) + self._zip.copy().flush())
        for i in range(0, len(data), 1 << 16):
            *whole, rest = (rest + unzip.decompress(data[i:i + (1 << 16)])).split(b"\n")
            for x in whole:
                yield x.decode()


class Keeper:
    """Collects the GameState lines the session reads, cut at each CREATE_GAME; at a game's end
    writes the parts up to that game's last one (a reconnect's earlier part included) in a
    background thread, which then calls `kept`. Events come after a whole batch is read, so the next
    game may have begun."""

    CAP = 300 * 1024 * 1024  # bytes of kept logs; the oldest go first (about 500 games)
    MAX_LINES = 3_000_000  # a game is about 150 000; more means no game has ended for a long time
    AGAIN = (1, 5, 20)  # seconds until a write that failed is tried again: a virus scanner may hold the file, and the lines are nowhere else

    def __init__(self, folder: Path, kept=lambda: None):
        self.folder, self.kept = Path(folder), kept
        self.parts: list[Part] = [Part()]
        for p in self.folder.glob("*.tmp"):  # the overlay was stopped while it wrote
            p.unlink(missing_ok=True)

    def add(self, lines) -> None:
        batch: list[str] = []
        for x in lines:
            if " GameState." in x:
                if "- CREATE_GAME" in x:
                    self.parts[-1].add(batch)
                    self.parts.append(Part())
                    batch = []
                batch.append(x)
        if batch:
            self.parts[-1].add(batch)
        while len(self.parts) > 1 and sum(p.n for p in self.parts) > self.MAX_LINES:
            self.parts.pop(0)

    def keep(self, seed: str, lobby: str) -> None:
        last = max((i for i, p in enumerate(self.parts) if p.seed == seed), default=None)
        if last is None:
            return
        done, self.parts = self.parts[:last + 1], self.parts[last + 1:] or [Part()]
        path = self.folder / f"{lobby}.log.xz"
        if not path.exists():  # read again at start: already kept
            threading.Thread(target=self._write, args=(done, path), daemon=True, name="taverncompass-gamelog").start()

    def _write(self, parts: list[Part], path: Path) -> None:
        for wait in (*self.AGAIN, None):
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                write((x for p in parts for x in p.lines()), path)
                break
            except OSError:
                if wait is None:
                    raise
                time.sleep(wait)
        self.kept()
        logs = sorted(self.folder.glob("*.log.xz"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in logs)
        for p in logs[:-1]:
            if total <= self.CAP:
                break
            total -= p.stat().st_size
            p.unlink()
