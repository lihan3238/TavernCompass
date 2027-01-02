# Starts the overlay. Players double-click 酒馆罗盘.exe, which starts this with the bundled Python
# (tools/boot.py); a Python of your own runs it too (pythonw, so no console window). On macOS they
# open TavernCompass.app, which has the Python and a first copy of the program: the one that runs,
# and is updated, is in data_dir()/program (tools/macapp.py). Nobody sees stderr, so errors go to
# error.log in data_dir().
#
# On Windows and in the Mac app a plain start (a double-click, or the logon start this registers) waits instead: see
# "waiting for Hearthstone" below. The overlay itself is this launcher started with --now.
#
# Before it imports the program, the overlay's launcher puts in use what taverncompass/update.py
# checked and unpacked:
# - a runtime (runtime/<id>/, a Windows Python from tools/runtime.py) named in runtime/ready, else
#   the one in runtime/current: started by another Python, it starts itself again on that one. It
#   keeps the boot in this folder (酒馆罗盘.exe, a copy of the runtime's pythonw.exe, its DLL and
#   ._pth) in step with the runtime in use, and removes runtimes nothing uses any more.
# - a release (.update/<version>/), moved into this folder; what it replaces goes to .update/previous/.
# A new version or runtime is on trial until it has run a while (update.TRIAL): if it fails to
# start, or the last run of it died before then, the previous one comes back and that version (or,
# when it came alone, that runtime) is never fetched again. Standard library only, and nothing from
# the package: the package is what gets replaced.
import json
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
MAC = sys.platform == "darwin"
DETACHED = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS, NEW_PROCESS_GROUP


def data_dir() -> Path:
    """Where the program keeps its files (taverncompass.config.APP_DIR)."""
    return Path(os.environ.get("APPDATA") or Path.home() / ("Library/Application Support" if MAC else ".config")) / "TavernCompass"


def mac_app() -> Path | None:
    """The Mac app this Python is in, if it is."""
    p = Path(sys.executable)
    return p.parents[2] if MAC and p.parent.name == "MacOS" and p.parents[2].suffix == ".app" else None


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


def _put_back(src: Path, keep: Path, names: list):
    """Undo a swap that did not get to its last entry; it may have stopped, and may stop again, between any two moves."""
    for name in names:
        if not (src / name).exists() and (ROOT / name).exists():
            (ROOT / name).rename(src / name)
        if not (ROOT / name).exists() and (keep / name).exists():
            (keep / name).rename(ROOT / name)


def _swap(src: Path, keep: Path):
    """Move every entry of src into ROOT, what it replaces into keep; all or nothing. This launcher goes last, and in one step:
    until then the old one is there to undo a swap that was cut off (`settle`), which .update/moving tells it of."""
    shutil.rmtree(keep, ignore_errors=True)
    keep.mkdir(parents=True)
    me = ROOT / "TavernCompass.pyw"
    names = sorted((e.name for e in src.iterdir()), key=lambda n: (n == me.name, n))
    with open(UPD / "moving", "w", encoding="utf-8") as f:
        json.dump([src.name, keep.name, names], f)
        f.flush()
        os.fsync(f.fileno())
    try:
        for name in names:
            old = ROOT / name
            if name == me.name and old.exists():
                shutil.copy2(old, keep / name)
                os.replace(src / name, old)
                continue
            if old.exists():
                old.rename(keep / name)
            (src / name).rename(old)
    except OSError:
        _put_back(src, keep, names)
        _unlink(UPD / "moving")
        raise


def settle() -> str | None:
    """Undo a swap that the last start did not live to finish (a power cut), or, when its last entry is in place, take it for
    done. Returns what it found."""
    try:
        src, keep, names = json.loads(_read(UPD / "moving") or "null") or ("", "", [])
    except ValueError:  # cut off while this was written: nothing had moved yet
        src, keep, names = "", "", []
    done = None
    if names and not (UPD / src / names[-1]).exists():
        done = f"{src} was in place"
    elif names:
        _put_back(UPD / src, UPD / keep, names)
        done = f"{src} was half in place: undone"
    _unlink(UPD / "moving")
    return done


def apply_staged() -> str | None:
    """Put a staged release in place; returns its version."""
    v = _read(UPD / "ready")
    staged = UPD / v
    if not v or not staged.is_dir() or _key(v) <= _key(_read(ROOT / "BUILD") or "0"):
        return None
    _swap(staged, UPD / "previous")
    (UPD / "trial").write_text(v, encoding="utf-8")
    _unlink(UPD / "moving")
    shutil.rmtree(staged, ignore_errors=True)
    (UPD / "ready").unlink()
    return v


def roll_back() -> str | None:
    """The version on trial failed: bring back the one it replaced; returns the failed version."""
    v = _read(UPD / "trial")
    prev = UPD / "previous"
    if not v or not prev.is_dir():
        return None
    failed = UPD / "failed"
    _swap(prev, failed)
    with open(UPD / "bad", "a", encoding="utf-8") as f:
        f.write(v + "\n")
    (UPD / "trial").unlink()
    _unlink(UPD / "moving")
    shutil.rmtree(failed, ignore_errors=True)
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


def start(args: list[str], exe: str | None = None):
    """Start this launcher with args, on exe or this interpreter. The Mac app's overlay is opened as a program of
    its own (update.restart does the same): as a child of this one macOS lets its timers come late, 90 ms for 50."""
    app = mac_app() if "--now" in args else None
    subprocess.Popen([*(["/usr/bin/open", "-n", "-g", str(app), "--args"] if app else [exe or sys.executable]),
                      str(ROOT / "TavernCompass.pyw"), *args], cwd=str(ROOT), creationflags=DETACHED,
                     start_new_session=MAC, close_fds=True)


def relaunch(args: list[str], exe: str | None = None):
    """Start this launcher again, on exe or this interpreter, once this process has ended."""
    start([*args, *(["--from", sys.executable] if exe else []), "--after", str(os.getpid())], exe)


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
    try:
        done = settle()
    except OSError as e:  # the next start tries again; nothing else may move before that
        note(f"an update was cut off, and cannot be undone: {e!r}", log_dir)
        return
    if done:
        note(f"an update was cut off: {done}", log_dir)
        v = _read(UPD / "ready")
        if v and v == _read(ROOT / "BUILD"):  # all of it is here, and has not run yet: its trial begins now
            (UPD / "trial").write_text(v, encoding="utf-8")
            on_trial = False
    back = None
    if on_trial:  # the last run of a new version ended before its trial did
        try:
            v = roll_back()
            if v:
                note(f"rolled back {v}: it stopped during its trial", log_dir)
        except OSError as e:
            note(f"not rolled back: {e!r}", log_dir)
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


# --- waiting for Hearthstone (Windows, the Mac app) -----------------------------------------------
# A plain start does not run the overlay: it becomes the waiter, which stays and starts the overlay
# (this launcher with --now) whenever a Hearthstone it has not served yet runs and no overlay does,
# once per Hearthstone process: an overlay quit from the menu comes back with the next Hearthstone,
# or with a double-click. The overlay quits once Hearthstone has closed (taverncompass/follow.py).
# The waiter registers itself to start at logon (HKCU Run, on macOS a LaunchAgent; no administrator needed). It imports
# nothing of the package and moves no files: updates, runtimes and their trials are the overlay's
# (a start of prepare() during a trial would roll back the version the overlay is trying). When the
# program or the runtime in use changes, it starts a fresh waiter on them and ends.
FOLLOW = "follow_hearthstone"  # config.json; false: no waiting, a start runs the overlay until it is closed
WAITER, OVERLAY = "Local\\TavernCompassWaiter", "Local\\TavernCompassOverlay"  # per desktop session
RUN_KEY, RUN_VALUE = r"Software\Microsoft\Windows\CurrentVersion\Run", "TavernCompass"
BUNDLE_ID = "io.github.lihan3238.taverncompass"  # the Mac app's (tools/macapp.py)
GAME = "hearthstone.exe"
POLL = 3  # seconds between looks
CHECK_EVERY = 6 * 3600  # seconds between update checks while no overlay runs (update.EVERY)
FRESH = 600  # a check this recent does for a Hearthstone that starts; an older one is made again then
HOLD = 60  # seconds a new Hearthstone's overlay waits for the update check under way: the game itself is still loading
COVER = 30  # an overlay that ran this long beside a Hearthstone serves it (it outlives a quick restart of the game)
OPTIONS = ("--trace", "--hs-dir")  # taverncompass.app's options for the overlay, each with a value: a start
# with anything else (a command-line mode such as --stats) runs it at once
_held = []  # the mutexes this process holds, for its whole life
_k32 = None


def _win():
    """kernel32 and user32 typed for this file (instances of its own: the program types windll's its own
    way), and ctypes."""
    global _k32
    if _k32 is None:
        import ctypes
        from ctypes import wintypes

        k, u = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
        k.CreateMutexW.restype = k.OpenMutexW.restype = k.OpenProcess.restype = wintypes.HANDLE
        k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        u.FindWindowExW.restype = wintypes.HWND
        u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        _k32 = (k, u, ctypes)
    return _k32


def lock_file(name: str) -> Path:
    """The file whose lock is the named mutex (macOS; follow.WAITER_LOCK)."""
    return data_dir() / (name.split("\\")[-1] + ".lock")


def take_mutex(name: str) -> bool:
    """Hold a named mutex while this process runs; False when another process holds it. On macOS it is a lock on a
    file: a look at it (mutex_exists) holds it for a moment too, so one refusal is not yet an answer."""
    if MAC:
        import fcntl
        f = open(lock_file(name), "a")
        for wait in (0.05, 0.05, 0.1, 0):
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _held.append(f)
                return True
            except OSError:
                time.sleep(wait)
        f.close()
        return False
    if sys.platform != "win32":
        return True
    k, _, ctypes = _win()
    h = k.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        k.CloseHandle(h)  # a handle kept would keep the name taken after its holder has ended
        return False
    _held.append(h)
    return True


def mutex_exists(name: str) -> bool:
    """Whether a process holds the named mutex (OVERLAY: an overlay runs)."""
    if MAC:
        import fcntl
        try:
            with open(lock_file(name)) as f:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        return False
    k = _win()[0]
    h = k.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE: only to see that it is there
    if not h:
        return False
    k.CloseHandle(h)
    return True


def hearthstone_pids() -> set[int]:
    """The Hearthstone processes with a window on this desktop (another user's, logged on at the same time, is not
    ours to serve), as taverncompass/memory.py's find_pid looks for them. On macOS, this user's."""
    if MAC:
        return mac_pids()
    k, u, ctypes = _win()
    out, hwnd, pid, path = set(), None, ctypes.c_ulong(), ctypes.create_unicode_buffer(1024)
    while hwnd := u.FindWindowExW(None, hwnd, "UnityWndClass", None):
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if h := k.OpenProcess(0x1000, False, pid):  # PROCESS_QUERY_LIMITED_INFORMATION
            if k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(ctypes.c_ulong(1024))) and path.value.lower().endswith("\\" + GAME):
                out.add(pid.value)
            k.CloseHandle(h)
    return out


def mac_pids() -> set[int]:
    """hearthstone_pids on macOS (taverncompass/mac.py's find_pid looks the same way)."""
    import ctypes
    lib, pids, path = ctypes.CDLL("/usr/lib/libproc.dylib"), (ctypes.c_int * 4096)(), ctypes.create_string_buffer(4096)
    n = lib.proc_listpids(4, os.getuid(), pids, ctypes.sizeof(pids)) // ctypes.sizeof(ctypes.c_int)  # PROC_UID_ONLY
    return {p for p in pids[:max(0, n)] if p and lib.proc_pidpath(p, path, len(path)) > 0
            and path.value.endswith(b"/Contents/MacOS/Hearthstone")}


class LoginAgent:
    """The logon start on macOS: a LaunchAgent of this user that opens the app. get and set are RunKey's, with the
    app's path for the command."""

    def __init__(self, folder: Path | None = None):
        self.path = (folder or Path.home() / "Library/LaunchAgents") / (BUNDLE_ID + ".plist")

    def get(self) -> str | None:
        import plistlib
        try:
            return plistlib.loads(self.path.read_bytes())["ProgramArguments"][-1]
        except (OSError, ValueError, KeyError, IndexError, plistlib.InvalidFileException):
            return None

    def set(self, app: str | None):
        import plistlib
        if app is None:
            _unlink(self.path)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(plistlib.dumps({"Label": BUNDLE_ID, "ProgramArguments": ["/usr/bin/open", "-g", app],
                                              "RunAtLoad": True, "AssociatedBundleIdentifiers": [BUNDLE_ID]}))


def logon_start():
    return LoginAgent() if MAC else RunKey()


class RunKey:
    """The logon start: a value of HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run."""

    def __init__(self, name: str = RUN_VALUE):
        self.name = name

    def get(self) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, self.name)[0]
        except OSError:
            return None

    def set(self, command: str | None):
        """Write the command, or with None remove the value."""
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if command is not None:
                winreg.SetValueEx(k, self.name, 0, winreg.REG_SZ, command)
                return
            try:
                winreg.DeleteValue(k, self.name)
            except FileNotFoundError:
                pass


def sync_run(key, command: str | None):
    """Make the logon start this command (None: none), writing only what differs (a value the player
    disabled in Task Manager stays disabled: that is kept elsewhere)."""
    if key.get() != command:
        key.set(command)


def pythonw() -> str:
    """This interpreter, as the pythonw.exe beside it when there is one (no console window)."""
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if sys.platform == "win32" and w.is_file() else exe)


def logon_command(args: list[str], follow: bool) -> str | None:
    """What starts the waiter at logon: nothing from a git checkout (dev runs) or with following off;
    else the boot, which follows the runtime in use, or for a start with arguments (dev machines:
    --trace) this interpreter with them. The Mac app, whatever the arguments."""
    if not follow or (ROOT / ".git").exists():
        return None
    if mac_app():
        return str(mac_app())
    if not args and (ROOT / BOOT).is_file():
        return f'"{ROOT / BOOT}"'
    return subprocess.list2cmdline([pythonw(), str(ROOT / "TavernCompass.pyw"), *args])


def following(config: Path) -> bool | None:
    """config.json's FOLLOW (on unless it says false); None when the file cannot be read now."""
    try:
        with open(config, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):  # being written, or broken (the overlay then uses its defaults)
        return None
    return cfg.get(FOLLOW, True) is not False if isinstance(cfg, dict) else True


def program_stamp() -> tuple:
    """BUILD and what starts the program, this launcher or the Mac app, as they are on disk (None: missing). An
    update or a rollback changes them."""
    out = []
    for p in (ROOT / "BUILD", mac_app() / "Contents/Info.plist" if mac_app() else ROOT / "TavernCompass.pyw"):
        try:
            st = p.stat()
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return tuple(out)


def settled_runtime() -> str | None:
    """The runtime a waiter, which outlives many overlays, should run on: the one in use once it has
    passed its trial (None during one, or when there is no bundled runtime)."""
    rid = _read(RT / "current")
    ok = runtime_ok(rid) and rid not in bad_runtimes() and not (RT / "trial").exists()
    return rid if ok else None


def fix_logs():
    """Turn on the game's logging now, before Hearthstone starts and reads it: an overlay started
    after the game could only ask for the game to be restarted."""
    subprocess.Popen([pythonw(), "-m", "taverncompass", "--fix-logs"], cwd=str(ROOT), stdout=subprocess.DEVNULL,
                     stderr=sys.stderr, creationflags=DETACHED, start_new_session=MAC)


def check_updates():
    """One update check in a process of its own (update.main: the waiter imports nothing of the
    package); it stages what it finds, which the overlay's start then puts in use."""
    return subprocess.Popen([pythonw(), "-m", "taverncompass.update"], cwd=str(ROOT), creationflags=DETACHED,
                            close_fds=True)


class Waiter:
    """Starts the overlay for each Hearthstone process once, when no overlay runs. Checks for
    updates when it starts, every CHECK_EVERY and when Hearthstone starts (the overlay waits up to
    HOLD for that check), only while no overlay runs: the overlay checks for itself. Started beside a
    Hearthstone that runs already, by a double-click, it starts the overlay at once: the player is looking."""

    def __init__(self, args: list[str], config: Path, games=hearthstone_pids, overlay=lambda: mutex_exists(OVERLAY),
                 run_key=None, clock=time.monotonic, checker=check_updates):
        self.args, self.config = args, config
        self.games, self.overlay, self.clock = games, overlay, clock
        self.checker, self.checking, self.checked = checker, None, None  # the check under way; when the last began
        self.run_key = run_key if run_key is not None else logon_start()
        self.served: set[int] = set()  # Hearthstone processes the overlay was started for, or ran beside
        self.since: dict[int, float] = {}  # when each Hearthstone process was first seen
        self.files = self.last = program_stamp()
        self.follow = True
        self.first = True  # no look yet
        self._cfg = None  # config.json's size and time when last read
        self._read = False
        self._said: set[str] = set()

    def look(self, pids: set[int], overlay: bool, now: float) -> set[int]:
        """The Hearthstone processes to start the overlay for now: those not served yet, when no
        overlay runs."""
        self.served &= pids
        self.since = {p: self.since.get(p, now) for p in pids}
        new = pids - self.served
        if not overlay:
            return new
        self.served |= {p for p in new if now - self.since[p] >= COVER}
        return set()

    def reread(self) -> bool:
        """Read config.json again when it changed (and the first time); True when it was read."""
        try:
            st = self.config.stat()
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        if self._read and stamp == self._cfg:
            return False
        on = following(self.config)
        if on is None:  # unreadable right now: again at the next look
            return False
        self.follow, self._cfg, self._read = on, stamp, True
        return True

    def step(self) -> str | None:
        """One look; returns why the waiter ends ("off", "gone", "moved"), else None."""
        try:
            if self.reread():
                sync_run(self.run_key, logon_command(self.args, self.follow))
            if not self.follow:  # turned off in the menu
                return "off"
            files = program_stamp()
            steady, self.last = files == self.last, files  # not halfway through an update's moves
            if files != self.files and steady:
                if files[1] is None:  # the folder is being deleted: no logon start of it any more
                    if str(mac_app() or ROOT).lower() in (self.run_key.get() or "").lower():
                        self.run_key.set(None)
                    return "gone"
                relaunch(self.args)
                return "moved"
            want = settled_runtime()
            if want and want != running_runtime():
                relaunch(self.args, str(RT / want / "pythonw.exe"))
                return "moved"
            overlay, now = self.overlay(), self.clock()
            new = self.look(self.games(), overlay, now)
            first, self.first = self.first, False
            if new and first:
                start(["--now", *self.args], pythonw())
                self.served |= new
                return None
            busy = self.checking is not None and self.checking.poll() is None
            age = None if self.checked is None else now - self.checked
            if not overlay and not busy and (age is None or age >= CHECK_EVERY or (new and age >= FRESH)):
                self.checking, self.checked, busy = self.checker(), now, True
            if new and busy and now - min(self.since[p] for p in new) < HOLD:
                return None  # the overlay starts on what the check brings
            if new:
                start(["--now", *self.args], pythonw())
                self.served |= new
        except Exception:  # keep waiting; each problem goes to error.log once
            self.say(traceback.format_exc())
        return None

    def say(self, problem: str):
        if problem not in self._said:
            self._said.add(problem)
            print(problem, file=sys.stderr)

    def run(self) -> str:
        try:
            if not self.games():
                fix_logs()
        except Exception:
            self.say(traceback.format_exc())
        while True:
            why = self.step()
            if why:
                return why
            time.sleep(POLL)


def overlay_only(args: list[str]) -> bool:
    """Whether args are only OPTIONS with their values."""
    i = 0
    while i < len(args):
        name, eq, _ = args[i].partition("=")
        if name not in OPTIONS:
            return False
        i += 1 if eq else 2
    return i == len(args)


def waits(args: list[str], config: Path) -> bool:
    """Whether a start without --now waits: on Windows and in the Mac app with only overlay options, unless it is a git
    checkout (dev runs stay as they were) or following is off (then the logon start goes)."""
    if not (sys.platform == "win32" or mac_app()) or (ROOT / ".git").exists() or not overlay_only(args):
        return False
    if following(config) is False:
        try:
            sync_run(logon_start(), None)
        except OSError:
            traceback.print_exc()
        return False
    return True


def plain_start(args: list[str], log_dir: Path):
    if take_mutex(WAITER):
        Waiter(args, log_dir / "config.json").run()
    elif hearthstone_pids():  # a waiter runs: a player's start (after quitting the overlay, say) wants it now
        relaunch(["--now", *args])


def run_overlay(came_from: str | None, args: list[str], log_dir: Path):
    if not take_mutex(OVERLAY):  # one overlay at a time (a second one would also move files under the first)
        sys.exit(0)
    again = ["--now", *args]  # what starts this overlay again (not a waiter)
    if not (ROOT / ".git").exists():
        prepare(came_from, again, log_dir)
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
                relaunch(again, back if r and back and Path(back).is_file() else None)
                sys.exit(1)
        raise
    for p in (UPD / "trial", RT / "trial"):  # closed by the player, or with Hearthstone: not a failure
        _unlink(p)
    sys.exit(code)


def main():
    log_dir = data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    sys.stderr = open(log_dir / "error.log", "a", encoding="utf-8", buffering=1)
    args = sys.argv[1:]
    after = _take(args, "--after")  # started by another process: let it end first
    came_from = _take(args, "--from")  # the interpreter that started this one on a runtime
    now = "--now" in args  # the overlay itself, not a waiter
    args = [a for a in args if a != "--now"]
    if after:
        wait_for(int(after))
    sys.argv[1:] = args
    if not now and waits(args, log_dir / "config.json"):
        plain_start(args, log_dir)
        sys.exit(0)
    run_overlay(came_from, args, log_dir)


if __name__ == "__main__":
    main()
