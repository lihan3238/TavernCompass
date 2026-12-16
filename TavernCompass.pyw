# Double-click to start the overlay without a console window (pythonw runs .pyw files).
# pythonw discards stderr, so errors go to %APPDATA%\TavernCompass\error.log.
#
# Before it imports the program, this launcher moves a release that taverncompass/update.py
# checked and unpacked (.update/<version>/) into this folder, keeping what it replaces in
# .update/previous/. A new version is on trial until it has run a while (update.TRIAL): if it
# fails to start, or the last run of it died before then, the previous one comes back and that
# version is never fetched again. Standard library only, and nothing from the package: the
# package is what gets replaced.
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UPD = ROOT / ".update"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _key(v: str) -> tuple:
    try:
        return tuple(int(p) for p in v.split("."))
    except ValueError:
        return (0,)


def note(msg: str, log_dir: Path):
    with open(log_dir / "update.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def wait_for(pid: int, seconds: float = 20):
    """The overlay that asked for this restart has to be gone before its files are moved."""
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if h:
            k.WaitForSingleObject(h, int(seconds * 1000))
            k.CloseHandle(h)
        return
    end = time.time() + seconds
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)


def _swap(src: Path, keep: Path) -> bool:
    """Move every entry of src into ROOT, what it replaces into keep; all or nothing."""
    shutil.rmtree(keep, ignore_errors=True)
    keep.mkdir(parents=True)
    done = []
    try:
        for entry in sorted(src.iterdir()):
            old = ROOT / entry.name
            if old.exists():
                old.rename(keep / entry.name)
            done.append(entry.name)
            entry.rename(old)
    except OSError:
        for name in reversed(done):  # undo: put back what was there
            if (ROOT / name).exists():
                (ROOT / name).rename(src / name)
            if (keep / name).exists():
                (keep / name).rename(ROOT / name)
        return False
    return True


def apply_staged() -> str | None:
    """Put a staged release in place; returns its version."""
    v = _read(UPD / "ready")
    staged = UPD / v
    if not v or not staged.is_dir() or _key(v) <= _key(_read(ROOT / "BUILD") or "0"):
        return None
    if not _swap(staged, UPD / "previous"):
        return None
    shutil.rmtree(staged, ignore_errors=True)
    (UPD / "ready").unlink()
    (UPD / "trial").write_text(v, encoding="utf-8")
    return v


def roll_back() -> str | None:
    """The version on trial failed: bring back the one it replaced; returns the failed version."""
    v = _read(UPD / "trial")
    prev = UPD / "previous"
    if not v or not prev.is_dir():
        return None
    failed = UPD / "failed"
    if not _swap(prev, failed):
        return None
    shutil.rmtree(failed, ignore_errors=True)
    with open(UPD / "bad", "a", encoding="utf-8") as f:
        f.write(v + "\n")
    (UPD / "trial").unlink()
    return v


def relaunch(args: list[str]):
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS, NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, str(ROOT / "TavernCompass.pyw"), *args], cwd=str(ROOT),
                     creationflags=flags, close_fds=True)


def single_instance() -> bool:
    """One overlay at a time (a second one would also move files under the first)."""
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.windll.kernel32
    global _mutex
    _mutex = k.CreateMutexW(None, False, "Local\\TavernCompassOverlay")
    return k.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def main():
    log_dir = Path(os.environ.get("APPDATA", Path.home())) / "TavernCompass"
    log_dir.mkdir(parents=True, exist_ok=True)
    sys.stderr = open(log_dir / "error.log", "a", encoding="utf-8", buffering=1)
    args = sys.argv[1:]
    if "--after" in args:  # restarted by the overlay to apply a release
        i = args.index("--after")
        wait_for(int(args[i + 1]))
        del args[i:i + 2]
    sys.argv[1:] = args
    if not single_instance():
        sys.exit(0)
    if not (ROOT / ".git").exists():
        if (UPD / "trial").exists():  # the last run of a new version ended before its trial did
            v = roll_back()
            if v:
                note(f"rolled back {v}: it stopped during its trial", log_dir)
        try:
            v = apply_staged()
            if v:
                note(f"updated to {v}", log_dir)
        except OSError as e:
            note(f"update not applied: {e!r}", log_dir)
    try:
        from taverncompass.app import main as run

        code = run()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        if (UPD / "trial").exists():
            v = roll_back()
            if v:
                note(f"rolled back {v}: it failed to run", log_dir)
                relaunch(args)
                sys.exit(1)
        raise
    try:
        (UPD / "trial").unlink()  # closed by the player: not a failure
    except OSError:
        pass
    sys.exit(code)


if __name__ == "__main__":
    main()
