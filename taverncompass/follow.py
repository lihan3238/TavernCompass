"""The overlay follows Hearthstone (Windows and macOS). A waiting launcher (TavernCompass.pyw's Waiter) starts
it when Hearthstone starts, and it quits once Hearthstone has closed, so it runs as long as the game
does. It quits only with following on (config.json, right-click menu) and a waiter running to start it
again; otherwise it stays until it is closed."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from .config import APP_DIR

FOLLOW = "follow_hearthstone"  # config.json; TavernCompass.pyw reads the same key
WAITER = "Local\\TavernCompassWaiter"  # the waiter's mutex (TavernCompass.pyw), on macOS the lock it holds:
WAITER_LOCK = APP_DIR / "TavernCompassWaiter.lock"
GRACE = 20  # seconds without a Hearthstone process before the overlay quits
HURRY = 3  # the same while an update waits: a Hearthstone started again at once then finds the new version
EVERY = 5  # seconds between looks, 1 while an update waits
ROOT = Path(__file__).resolve().parent.parent
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenMutexW.restype = wintypes.HANDLE
    _k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]


def available(root: Path = ROOT) -> bool:
    """Whether this copy follows Hearthstone at all: on Windows and in the Mac app, and not a git checkout (dev runs)."""
    return (IS_WIN or mac_app() is not None) and not (root / ".git").exists()


def mac_app() -> Path | None:
    """The Mac app this Python is in, if it is."""
    p = Path(sys.executable)
    return p.parents[2] if IS_MAC and p.parent.name == "MacOS" and p.parents[2].suffix == ".app" else None


def game_running() -> bool:
    """Whether a Hearthstone runs (yes where nobody can tell: development)."""
    if IS_WIN:
        from . import memory
        return memory.find_pid() is not None
    if IS_MAC:
        from . import mac
        return mac.find_pid() is not None
    return True


def game_dir() -> Path | None:
    """The folder of the Hearthstone that runs, if one does."""
    if IS_WIN:
        from . import memory
        pid = memory.find_pid()
        exe = pid and memory.game_path(pid)
        return Path(exe).parent if exe else None
    if IS_MAC:
        from . import mac
        pid = mac.find_pid()
        exe = pid and mac.game_path(pid)
        return Path(exe).parents[3] if exe else None  # Hearthstone/Hearthstone.app/Contents/MacOS/Hearthstone
    return None


def locked(path: Path) -> bool:
    """Whether another process holds the lock on this file (TavernCompass.pyw's take_mutex)."""
    import fcntl
    try:
        with open(path) as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def waiter_running() -> bool:
    if IS_MAC:
        return locked(WAITER_LOCK)
    if not IS_WIN:
        return False
    h = _k32.OpenMutexW(0x00100000, False, WAITER)  # SYNCHRONIZE: only to see that it is there
    if not h:
        return False
    _k32.CloseHandle(h)
    return True


def start_waiter(root: Path = ROOT):
    """Start the launcher plainly, with this overlay's arguments: it becomes the waiter (and registers
    the logon start), or ends if one runs by then."""
    exe = Path(sys.executable)
    if (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"
    subprocess.Popen([str(exe), str(root / "TavernCompass.pyw"), *sys.argv[1:]], cwd=str(root),
                     creationflags=0x00000008 | 0x00000200 if IS_WIN else 0, start_new_session=not IS_WIN, close_fds=True)


class Leave:
    """When the overlay quits: no Hearthstone process for GRACE seconds, with following on and a waiter
    to start it with the next one. `on`, `running` and `waiter` are called to ask."""

    def __init__(self, on, running, waiter=None, clock=time.monotonic):
        self.on, self.running, self.waiter, self.clock = on, running, waiter or waiter_running, clock
        self._seen = clock()  # Hearthstone last seen (or this overlay's start)
        self._looked = float("-inf")

    def following(self) -> bool:
        return bool(self.on()) and self.waiter()

    def due(self, waits: bool = False) -> bool:
        """`waits`: an update does, so HURRY seconds without Hearthstone are enough."""
        now = self.clock()
        if now - self._looked < (1 if waits else EVERY):
            return False
        self._looked = now
        if not self.on() or self.running():
            self._seen = now
            return False
        return now - self._seen >= (HURRY if waits else GRACE) and self.waiter()
