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
    has none: the client writes it at the first game).

    Only that folder counts: when the client exits it renames Power.log to Power_old.log, and an
    older launch's log must not be picked up meanwhile (it would replay an old game as if live)."""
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


LOG_CONFIG = {"Power": {"LogLevel": "1", "FilePrinting": "True", "Verbose": "True"}}  # log.config
CLIENT_CONFIG = {"Log": {"FileSizeLimit.Int": "-1"}}  # client.config in the game's folder


def _set_ini(path: Path, want: dict) -> bool:
    """Put want's {section: {key: value}} into an ini-style file and keep every other line;
    True when the file had to change."""
    have = _ini(path) or {}
    if all(have.get(s, {}).get(k, "").lower() == v.lower() for s, keys in want.items() for k, v in keys.items()):
        return False
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:  # keep the file's own line ends
            text = f.read()
    except FileNotFoundError:
        text = ""
    nl = "\n" if "\n" in text and "\r\n" not in text else "\r\n"  # the game's own files use CRLF
    out, section, done = [], None, {s: set() for s in want}

    def finish(sec):  # the section's wanted keys it did not have, at its end
        if sec in want:
            out.extend(f"{k}={v}" for k, v in want[sec].items() if k not in done[sec])
            done[sec].update(want[sec])
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            finish(section)
            section = line[1:-1]
        elif section in want and "=" in line and line.split("=", 1)[0].strip() in want[section]:
            k = line.split("=", 1)[0].strip()
            if k in done[section]:
                continue  # a repeated key: the game would read either
            done[section].add(k)
            raw = f"{k}={want[section][k]}"
        out.append(raw)
    finish(section)
    for sec, keys in want.items():
        if not done[sec]:
            out += [f"[{sec}]"] + [f"{k}={v}" for k, v in keys.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(nl.join(out) + nl, encoding="utf-8", newline="")
    tmp.replace(path)
    return True


def fix_log_config(hs_dir: Path | None = None) -> list[Path]:
    """Turn on the logging the overlay reads, as HDT and Firestone do: [Power] in log.config and
    no size limit in client.config. Only those keys change. Returns the files written; one it may
    not write (no rights to the game's folder) stays as it is, and log_config_problem says so."""
    targets = []
    if os.environ.get("LOCALAPPDATA"):
        targets.append((Path(os.environ["LOCALAPPDATA"]) / "Blizzard" / "Hearthstone" / "log.config", LOG_CONFIG))
    if hs_dir is not None:
        targets.append((Path(hs_dir) / "client.config", CLIENT_CONFIG))
    written = []
    for path, want in targets:
        try:
            if _set_ini(path, want):
                written.append(path)
        except OSError:
            pass
    return written


def log_config_problem(hs_dir: Path | None = None) -> str | None:
    """Hearthstone writes Power.log only if log.config enables it, and stops writing it at about
    10 MB (often mid-game) unless client.config in the game's folder lifts the limit. HDT and
    Firestone set both up. Returns a short Chinese message when one is missing."""
    base = os.environ.get("LOCALAPPDATA")
    if base:
        path = Path(base) / "Blizzard" / "Hearthstone" / "log.config"
        conf = _ini(path)
        if conf is None:
            return f"炉石没开日志，浮窗读不到对局：缺少 {path}，写法见 README 的“安装”，写好后重启炉石"
        power = conf.get("Power", {})
        if any(power.get(k, "").lower() != v.lower() for k, v in LOG_CONFIG["Power"].items()):
            return "炉石日志没开全：log.config 的 [Power] 要写 LogLevel=1、FilePrinting=True、Verbose=True，写好后重启炉石"
    if hs_dir is not None and (_ini(Path(hs_dir) / "client.config") or {}).get("Log", {}).get("FileSizeLimit.Int") != "-1":
        return (f"炉石日志写到 10 MB 就停，浮窗会在对局中途卡住：在 {Path(hs_dir) / 'client.config'} 里写 [Log] 和"
                " FileSizeLimit.Int=-1，写好后重启炉石")
    return None
