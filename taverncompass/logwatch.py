"""Follow the newest Hearthstone Power.log (the client starts a new Logs/Hearthstone_* folder per launch)."""
from __future__ import annotations

import os
import time
from pathlib import Path

DEFAULT_HS_DIRS = [
    r"C:\Program Files (x86)\Hearthstone",
    r"C:\Program Files\Hearthstone",
    r"D:\Hearthstone",
]


def find_hs_dir(configured: str | None = None) -> Path | None:
    for d in ([configured] if configured else []) + DEFAULT_HS_DIRS:
        if d and (Path(d) / "Logs").is_dir():
            return Path(d)
    return None


def newest_launch(hs_dir: Path) -> tuple[str | None, Path | None]:
    """(name of the latest launch's Logs/Hearthstone_<time> folder, its Power.log or None while it
    has none: the client writes it at the first game)."""
    logs = hs_dir / "Logs"
    try:
        with os.scandir(logs) as it:  # the listing says which entries are folders: no stat per entry
            folders = sorted(e.name for e in it if e.name.startswith("Hearthstone_") and e.is_dir())
    except OSError:
        return None, None
    if not folders:
        return None, None
    p = logs / folders[-1] / "Power.log"
    return folders[-1], (p if p.is_file() else None)


def newest_power_log(hs_dir: Path) -> Path | None:
    """Power.log of the latest launch: the Logs/Hearthstone_<time> folder with the highest name.

    Only that folder counts. Its Power.log appears at the first game, and when the client
    exits it renames the file to Power_old.log; an older launch's log must not be picked up
    meanwhile (it would replay an old game as if it were live)."""
    logs = hs_dir / "Logs"
    try:
        folders = sorted(p.name for p in logs.iterdir() if p.is_dir() and p.name.startswith("Hearthstone_"))
    except OSError:
        return None
    p = logs / folders[-1] / "Power.log" if folders else None
    return p if p is not None and p.is_file() else None


class Tail:
    """Non-blocking reader of the newest Power.log, at most CHUNK bytes per poll."""

    CHUNK = 4 * 1024 * 1024
    SCAN_EVERY = 2.0  # seconds between looks for a new client launch; in between, one stat of the log

    def __init__(self, hs_dir: Path):
        self.hs_dir = hs_dir
        self.launch: str | None = None  # the client launch being followed (its log folder's name)
        self._scanned = -1e9  # time.monotonic() of the last look at the Logs folder
        self.path: Path | None = None
        self.pos = 0
        self.buf = b""
        self.behind = False  # more data is waiting after the last poll

    def poll(self) -> tuple[list[str], bool]:
        """Return (complete new lines, switched). switched: the client was started again (path is
        None until that launch writes its Power.log), or that launch's Power.log appeared."""
        switched = False
        now = time.monotonic()
        if now - self._scanned >= self.SCAN_EVERY or (self.path is None and self.launch is None):
            self._scanned = now
            launch, newest = newest_launch(self.hs_dir)
        else:
            launch, newest = self.launch, self.path
        if launch is not None and launch != self.launch:
            if self.launch is not None or newest is None:  # not the first look: the client restarted
                self.path, self.pos, self.buf = None, 0, b""
                switched = True
            self.launch = launch
        if newest is not None and newest != self.path:
            self.path, self.pos, self.buf = newest, 0, b""
            switched = True
        self.behind = False
        if self.path is None:
            return [], switched
        try:
            size = os.path.getsize(self.path)
            if size < self.pos:  # truncated or rewritten
                self.pos, self.buf = 0, b""
            if size == self.pos:
                return [], switched
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(min(size - self.pos, self.CHUNK))
            self.pos += len(data)
            self.behind = self.pos < size
        except OSError:
            return [], switched
        data = self.buf + data
        *complete, self.buf = data.split(b"\n")
        return [c.decode("utf-8", "replace") for c in complete], switched


def _ini(path: Path) -> dict | None:
    """{section: {key: value}} of an ini-style file, None if it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    out, section = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = out.setdefault(line[1:-1], {})
        elif section is not None and "=" in line:
            k, v = line.split("=", 1)
            section[k.strip()] = v.strip()
    return out


def log_config_problem(hs_dir: Path | None = None) -> str | None:
    """Hearthstone writes Power.log only if log.config enables it, and stops writing it at about
    10 MB (often mid-game) unless client.config in the game's folder lifts the limit. HDT and
    Firestone set both up. Returns a short Chinese message when one is missing."""
    base = os.environ.get("LOCALAPPDATA")
    if base:
        path = Path(base) / "Blizzard" / "Hearthstone" / "log.config"
        conf = _ini(path)
        if conf is None:
            return f"缺少 {path}：炉石不会写 Power.log"
        power = conf.get("Power", {})
        want = {"LogLevel": "1", "FilePrinting": "True", "Verbose": "True"}
        if any(power.get(k, "").lower() != v.lower() for k, v in want.items()):
            return "log.config 的 [Power] 需要 LogLevel=1、FilePrinting=True、Verbose=True（改完重启炉石）"
    if hs_dir is not None and (_ini(Path(hs_dir) / "client.config") or {}).get("Log", {}).get("FileSizeLimit.Int") != "-1":
        return f"炉石日志写到 10 MB 就停：在 {Path(hs_dir) / 'client.config'} 写 [Log] 和 FileSizeLimit.Int=-1（改完重启炉石）"
    return None
