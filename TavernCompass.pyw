# Starts the overlay. Players double-click 酒馆罗盘.exe, which starts this with the bundled Python
# (tools/boot.py); a Python of your own runs it too (pythonw, so no console window). pythonw
# discards stderr, so errors go to %APPDATA%\TavernCompass\error.log.
#
# Before it imports the program, this launcher puts in use what taverncompass/update.py checked and
# unpacked:
# - a runtime (runtime/<id>/, a Windows Python from tools/runtime.py) named in runtime/ready, else
#   the one in runtime/current: started by another Python, it starts itself again on that one. It
#   keeps the boot in this folder (酒馆罗盘.exe, a copy of the runtime's pythonw.exe, its DLL and
#   ._pth) in step with the runtime in use, and removes runtimes nothing uses any more.
# - a release (.update/<version>/), moved into this folder; what it replaces goes to .update/previous/.
# A new version or runtime is on trial until it has run a while (update.TRIAL): if it fails to
# start, or the last run of it died before then, the previous one comes back and that version (or,
# when it came alone, that runtime) is never fetched again. Standard library only, and nothing from
# the package: the package is what gets replaced.
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UPD = ROOT / ".update"
RT = ROOT / "runtime"
BOOT = "酒馆罗盘.exe"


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


def _unlink(p: Path):
    try:
        p.unlink()
    except OSError:
        pass


def note(msg: str, log_dir: Path):
    with open(log_dir / "update.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def wait_for(pid: int, seconds: float = 20):
    """The process that started this one has to be gone before its files are moved."""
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


# --- the bundled runtime -------------------------------------------------------------------------
def runtime_ok(rid: str) -> bool:
    return bool(rid.strip(".")) and "/" not in rid and "\\" not in rid and (RT / rid / "pythonw.exe").is_file()


def bad_runtimes() -> set[str]:
    return set(_read(RT / "bad").split())


def runtime_of(exe: str) -> str | None:
    """The bundled runtime an interpreter belongs to, if it does."""
    try:
        p = Path(exe).resolve()
        return p.parent.name if exe and p.parent.parent == RT.resolve() else None
    except OSError:
        return None


def running_runtime() -> str | None:
    """The bundled runtime this process runs on, if it does."""
    return runtime_of(sys.executable)


def wanted_runtime() -> str | None:
    """The runtime this start should run on: one update.py staged, else the one in use."""
    bad = bad_runtimes()
    for rid in (_read(RT / "ready"), _read(RT / "current")):
        if runtime_ok(rid) and rid not in bad:
            return rid
    return None


def adopt_runtime(rid: str, came_from: str | None):
    """This process runs on runtime rid, which update.py staged: make it the one in use, on trial;
    the interpreter before it (the one that started this, or the runtime in use) is where a
    failure goes back to."""
    cur = _read(RT / "current")
    prev = came_from or (str(RT / cur / "pythonw.exe") if runtime_ok(cur) else "")
    (RT / "trial").write_text(prev, encoding="utf-8")
    (RT / "current").write_text(rid, encoding="utf-8")
    _unlink(RT / "ready")


def roll_back_runtime(blame: bool = True) -> tuple[str | None, str | None]:
    """The runtime on trial failed: go back to the interpreter before it. Returns the failed runtime
    and that interpreter. Unless blame is False (a new version on trial too, more likely the cause),
    the runtime is never fetched again."""
    if not (RT / "trial").exists():
        return None, None
    prev, failed = _read(RT / "trial"), _read(RT / "current")
    if blame and failed:
        with open(RT / "bad", "a", encoding="utf-8") as f:
            f.write(failed + "\n")
    back = runtime_of(prev) or ""
    if runtime_ok(back):
        (RT / "current").write_text(back, encoding="utf-8")
    else:
        _unlink(RT / "current")
    _unlink(RT / "trial")
    return failed or None, prev or None


def boot_pth(rid: str, tag: str) -> str:
    """The boot's ._pth (tools/runtime.py writes the same): the runtime's stdlib and folder."""
    return f"runtime\\{rid}\\{tag}.zip\nruntime\\{rid}\nimport site\n"


def sync_boot(rid: str | None):
    """Make the boot in this folder start runtime rid (tools/boot.py), or remove it when there is
    none. Nothing runs from these copies by now: the boot exits as soon as it has started the
    launcher, which waits for it (--after)."""
    want = {}
    if rid:
        src = RT / rid
        dlls = [p.name for p in src.glob("python3*.dll") if p.name.lower() != "python3.dll"]
        if len(dlls) != 1:
            return
        tag = dlls[0][:-4]
        want = {BOOT: (src / "pythonw.exe").read_bytes(), dlls[0]: (src / dlls[0]).read_bytes(),
                "vcruntime140.dll": (src / "vcruntime140.dll").read_bytes(), tag + "._pth": boot_pth(rid, tag).encode()}
    for name, data in want.items():
        p = ROOT / name
        try:
            if p.read_bytes() == data:
                continue
        except OSError:
            pass
        tmp = ROOT / (name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)
    for p in [ROOT / BOOT, ROOT / "vcruntime140.dll", *ROOT.glob("python3*.dll"), *ROOT.glob("python3*._pth")]:
        if p.name not in want and p.exists():
            p.unlink()


def clean_runtimes(keep: set):
    """Remove the runtimes nothing uses (and partly unpacked ones)."""
    if RT.is_dir():
        for d in RT.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)


def runtime_start(came_from: str | None, back: str | None) -> str | None:
    """Settle which runtime this start runs on. Returns the interpreter to start this launcher
    again with when it is not this one; otherwise puts a staged runtime in use and the boot in step."""
    want, here = wanted_runtime(), running_runtime()
    if want and want != here:
        return str(RT / want / "pythonw.exe")
    if not want:  # no bundled runtime to run on
        if here and back and Path(back).is_file():  # this one failed its trial: back to a Python of their own
            return back
        if not here and RT.is_dir() and not runtime_ok(_read(RT / "current")):  # back from a failed one
            sync_boot(None)
            clean_runtimes({_read(RT / "ready")})
        return None
    if _read(RT / "current") != here:
        adopt_runtime(here, came_from)
    sync_boot(here)
    clean_runtimes({here, _read(RT / "ready"), runtime_of(_read(RT / "trial"))})
    return None


def relaunch(args: list[str], exe: str | None = None):
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS, NEW_PROCESS_GROUP
    extra = ["--from", sys.executable] if exe else []
    subprocess.Popen([exe or sys.executable, str(ROOT / "TavernCompass.pyw"), *args, *extra,
                      "--after", str(os.getpid())], cwd=str(ROOT), creationflags=flags, close_fds=True)


def single_instance() -> bool:
    """One overlay at a time (a second one would also move files under the first)."""
    if sys.platform != "win32":
        return True
    import ctypes
    k = ctypes.windll.kernel32
    global _mutex
    _mutex = k.CreateMutexW(None, False, "Local\\TavernCompassOverlay")
    return k.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def _take(args: list[str], flag: str) -> str | None:
    if flag not in args:
        return None
    i = args.index(flag)
    value = args[i + 1] if i + 1 < len(args) else None
    del args[i:i + 2]
    return value


def prepare(came_from: str | None, args: list[str], log_dir: Path):
    """Roll back what failed its trial, then put in use what update.py staged (restarting on
    another runtime when that is needed)."""
    on_trial = (UPD / "trial").exists()
    back = None
    if on_trial:  # the last run of a new version ended before its trial did
        v = roll_back()
        if v:
            note(f"rolled back {v}: it stopped during its trial", log_dir)
    if (RT / "trial").exists():
        r, back = roll_back_runtime(blame=not on_trial)
        if r:
            note(f"rolled back runtime {r}: it stopped during its trial", log_dir)
    try:
        exe = runtime_start(came_from, back)
    except OSError as e:
        note(f"runtime not changed: {e!r}", log_dir)
        exe = None
    if exe and Path(exe) != Path(sys.executable):
        try:
            relaunch(args, exe)
            sys.exit(0)
        except OSError as e:
            note(f"could not start {exe}: {e!r}", log_dir)
    try:
        v = apply_staged()
        if v:
            note(f"updated to {v}", log_dir)
    except OSError as e:
        note(f"update not applied: {e!r}", log_dir)


def main():
    log_dir = Path(os.environ.get("APPDATA", Path.home())) / "TavernCompass"
    log_dir.mkdir(parents=True, exist_ok=True)
    sys.stderr = open(log_dir / "error.log", "a", encoding="utf-8", buffering=1)
    args = sys.argv[1:]
    after = _take(args, "--after")  # started by another process: let it end first
    came_from = _take(args, "--from")  # the interpreter that started this one on a runtime
    if after:
        wait_for(int(after))
    sys.argv[1:] = args
    if not single_instance():
        sys.exit(0)
    if not (ROOT / ".git").exists():
        prepare(came_from, args, log_dir)
    try:
        from taverncompass.app import main as run

        code = run()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        on_trial = (UPD / "trial").exists()
        if on_trial or (RT / "trial").exists():
            v = roll_back() if on_trial else None
            r, back = roll_back_runtime(blame=not on_trial)
            for what in ([f"{v}"] if v else []) + ([f"runtime {r}"] if r else []):
                note(f"rolled back {what}: it failed to run", log_dir)
            if v or r:
                relaunch(args, back if r and back and Path(back).is_file() else None)
                sys.exit(1)
        raise
    for p in (UPD / "trial", RT / "trial"):  # closed by the player: not a failure
        _unlink(p)
    sys.exit(code)


if __name__ == "__main__":
    main()
