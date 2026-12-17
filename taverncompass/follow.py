"""The overlay follows Hearthstone (Windows). A waiting launcher (TavernCompass.pyw's Waiter) starts
it when Hearthstone starts, and it quits once Hearthstone has closed, so it runs as long as the game
does. It quits only with following on (config.json, right-click menu) and a waiter running to start it
again; otherwise it stays until it is closed, as it did before waiting existed."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

FOLLOW = "follow_hearthstone"  # config.json; TavernCompass.pyw reads the same key
WAITER = "Local\\TavernCompassWaiter"  # the waiter's mutex (TavernCompass.pyw)
GRACE = 20  # seconds without a Hearthstone process before the overlay quits
EVERY = 5  # seconds between looks
ROOT = Path(__file__).resolve().parent.parent
IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenMutexW.restype = wintypes.HANDLE
    _k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]


def available(root: Path = ROOT) -> bool:
    """Whether this copy follows Hearthstone at all: on Windows, and not a git checkout (dev runs)."""
    return IS_WIN and not (root / ".git").exists()


def waiter_running() -> bool:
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
                     creationflags=0x00000008 | 0x00000200 if IS_WIN else 0, close_fds=True)


class Leave:
    """When the overlay quits: no Hearthstone process for GRACE seconds, with following on and a waiter
    to start it with the next one. `on`, `running` and `waiter` are called to ask."""

    def __init__(self, on, running, waiter=None, clock=time.monotonic):
        self.on, self.running, self.waiter, self.clock = on, running, waiter or waiter_running, clock
        self._seen = clock()  # Hearthstone last seen (or this overlay's start)
        self._looked = float("-inf")

    def following(self) -> bool:
        return bool(self.on()) and self.waiter()

    def due(self) -> bool:
        now = self.clock()
        if now - self._looked < EVERY:
            return False
        self._looked = now
        if not self.on() or self.running():
            self._seen = now
            return False
        return now - self._seen >= GRACE and self.waiter()
