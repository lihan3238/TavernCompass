"""Silent updates from signed releases.

A release has a manifest, latest.json: {"body": "<JSON text>", "sig": "<hex Ed25519 signature of
the body>"}, the body {"version", "file", "size", "sha256", "python", "runtime", "full", "node", "net", "mac"}. Only a
body signed by a key in RELEASE_KEYS counts, so a node or mirror serving releases can withhold one
but not alter it. It names up to six zips, all checked against the size and SHA-256 it gives:

- "file", the update: the program folder's files (TOP) and BUILD, run by any Python of at least
  "python". The update holds nothing else, so overlays that run on a Python of their own take it too.
- "full" ({"file", "size", "sha256"}), the download for new players: the same files and the Windows
  Python runtime (tools/runtime.py) in one folder, TavernCompass/, with the runtime in
  runtime/<id>/ ("runtime" is the id) and the boot (酒馆罗盘.exe and the files beside it, which the
  launcher makes from the runtime). The runtime changes rarely; on Windows, when the one named is
  not the one in use, this fetches the full download instead of the update and takes the runtime
  (and the program, when it is newer) from it.
- "node" ({"file", "size", "sha256", "python"}), a community node's program, which nodes put in use themselves
  (node/compassnode/release.py, node/run.py).
- "net" ({"file", "size", "sha256", "holds"}), the advisor's network, many times the size of the program: "holds" is
  the SHA-256 of the network itself, and only an overlay that has another one, or none, fetches it. It goes in use
  together with the version that names it, and back with it. The full download has it too.
- "mac" ({"file", "size", "sha256", "full"}), the same two for macOS: the update with its simulator, and the download
  for new players, TavernCompass.app (tools/macapp.py). Its Python stays the app's: a release that needs a newer one
  than "python" says is not for that app any more, and the player downloads the new app.

This thread fetches the manifest and what it needs, checks it and every path in it, and unpacks
the program into ROOT/.update/<version>/, writing the version into ROOT/.update/ready, and a runtime
into ROOT/runtime/<id>/ once it has started there (SMOKE), writing the id into ROOT/runtime/ready.
The launcher (TavernCompass.pyw) puts them in use when it next starts the overlay: the window
restarts the overlay for that when no game is going on and Hearthstone is not in front, and an
overlay that quits with Hearthstone (follow.py) leaves it to its next start. The waiting launcher
also runs one check (`python -m taverncompass.update`, main below) when it starts, every EVERY
while no overlay runs, and when Hearthstone starts, holding the overlay back until the check is
done: a release out since the last game is in use from the first game on. A git checkout never
updates; a folder without BUILD (a source download) counts as version 0.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .commons import ed25519
from .config import nodes

RELEASE_KEYS = ("5e7144a72baf3fa80375316b9b413e4b1417540f2fc7e84f706a5e07173bae8c",)  # tools/release.py signs with its secret half
REPO = "https://github.com/lihan3238/TavernCompass/releases"
# What the update may hold: the program folder's top-level entries, nothing else.
TOP = {"taverncompass", "guides", "TavernCompass.pyw", "run-console.bat", "README.md", "LICENSE",
       "bgsim.exe", "bgsim", "NOTICE.txt", "advisor.safetensors", "BUILD"}
NET = "advisor.safetensors"
FOLDER = "TavernCompass"  # the full download's one top-level folder
RUNTIMES = "runtime"  # in the program folder: runtime/<id>/, and the launcher's current, ready, trial, bad
MAX_SIZE = 64 << 20
MAX_FULL = 160 << 20
RUNTIME_ID = re.compile(r"[0-9A-Za-z](?:[0-9A-Za-z.-]{0,62}[0-9A-Za-z])?")  # a folder name, on Windows too
# A runtime is put in use only after it has run this: what the overlay imports, and Tcl.
SMOKE = ("import ctypes, gzip, hashlib, json, sqlite3, ssl, tkinter, unicodedata, urllib.request, zipfile, "
         "xml.etree.ElementTree, taverncompass; tkinter.Tcl()")
TRIAL = 180  # seconds a new version must run before it is kept (the launcher rolls back otherwise)
FIRST_CHECK = TRIAL + 20  # seconds after start: not while the overlay catches up on the log, nor during a
# trial (a restart into the next update then would count as a failure)
EVERY = 6 * 3600

ROOT = Path(__file__).resolve().parent.parent


def version_key(v: str) -> tuple:
    try:
        return tuple(int(p) for p in v.split("."))
    except ValueError:
        return (0,)


def current_version(root: Path = ROOT) -> str:
    try:
        return (root / "BUILD").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def current_runtime(root: Path = ROOT, name: str = "current") -> str | None:
    """The id of the bundled runtime in use (the launcher keeps runtime/current), or with name
    "ready" the one waiting to be, if there is one."""
    rid = _read(root / RUNTIMES / name)
    return rid if rid and (root / RUNTIMES / rid / "pythonw.exe").is_file() else None


def _file_ok(f) -> bool:
    return (isinstance(f.get("file"), str) and f["file"] and "/" not in f["file"] and "\\" not in f["file"]
            and isinstance(f.get("sha256"), str) and len(f["sha256"]) == 64)


def manifest_body(manifest: dict, keys=None) -> dict | None:
    """The release a manifest names, if a release key signed it and it is well formed."""
    keys = keys or RELEASE_KEYS
    try:
        body, sig = manifest["body"], bytes.fromhex(manifest["sig"])
        if not any(ed25519.verify(bytes.fromhex(k), body.encode(), sig) for k in keys):
            return None
        rel = json.loads(body)
        full, rid, node, net, mac = rel.get("full"), rel.get("runtime"), rel.get("node"), rel.get("net"), rel.get("mac")
        ok = (isinstance(rel.get("version"), str) and version_key(rel["version"]) > (0,)
              and _file_ok(rel) and isinstance(rel.get("size"), int) and 0 < rel["size"] <= MAX_SIZE
              and (full is None or isinstance(full, dict) and _file_ok(full) and isinstance(full.get("size"), int)
                   and 0 < full["size"] <= MAX_FULL)
              and (node is None or isinstance(node, dict) and _file_ok(node) and isinstance(node.get("size"), int)
                   and 0 < node["size"] <= MAX_SIZE)
              and (net is None or isinstance(net, dict) and _file_ok(net) and isinstance(net.get("size"), int)
                   and 0 < net["size"] <= MAX_SIZE and isinstance(net.get("holds"), str))
              and (mac is None or all(isinstance(f, dict) and _file_ok(f) and isinstance(f.get("size"), int) and 0 < f["size"] <= most
                                      for f, most in ((mac, MAX_SIZE), (mac.get("full"), MAX_FULL))))
              and (rid is None or full is not None and isinstance(rid, str) and RUNTIME_ID.fullmatch(rid)))
        return rel if ok else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def for_mac(rel: dict) -> dict | None:
    """The release as the Mac app sees it: its own update in place of the Windows one, and no runtime."""
    if rel.get("mac") is None:
        return None
    return {**{k: v for k, v in rel.items() if k != "runtime"}, **rel["mac"]}


def entries(z: zipfile.ZipFile, folder: str = "") -> dict[str, zipfile.ZipInfo]:
    """A release zip's files by their path in the program folder (the full download's are in
    `folder`), or ValueError if any entry would land outside it."""
    out = {}
    for info in z.infolist():
        n = info.filename
        parts = n.replace("\\", "/").split("/")
        if n.startswith(("/", "\\")) or ":" in n or ".." in parts or (folder and parts[0] != folder):
            raise ValueError(f"unexpected path in release: {n!r}")
        if folder:
            parts = parts[1:]
        if not n.endswith("/") and parts and parts[0]:
            out["/".join(parts)] = info
    return out


def check_zip(z: zipfile.ZipFile) -> list[str]:
    """The entries of an update zip, or ValueError if any is not part of the program folder."""
    names = entries(z)
    for n in names:
        if n.split("/")[0] not in TOP:
            raise ValueError(f"unexpected path in release: {n!r}")
    if "taverncompass/app.py" not in names or "TavernCompass.pyw" not in names or "BUILD" not in names:
        raise ValueError("release lacks the program")
    return list(names)


def _matches(data: bytes, f: dict) -> bool:
    return len(data) == f["size"] and hashlib.sha256(data).hexdigest() == f["sha256"]


def _extract(z: zipfile.ZipFile, files: dict[str, zipfile.ZipInfo], dest: Path):
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for path, info in files.items():
        out = dest / path
        out.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst)
        if path == "bgsim":  # a program, on macOS
            out.chmod(0o755)


def unpack(data: bytes, rel: dict, upd: Path, full: bool = False) -> Path:
    """Check a downloaded release (the update, or with `full` the full download) against its
    manifest and unpack the program in it to upd/<version>/."""
    if not _matches(data, rel["full"] if full else rel):
        raise ValueError("release does not match its manifest")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if full:
            files = {p: i for p, i in entries(z, FOLDER).items() if p.split("/")[0] in TOP}
        else:
            check_zip(z)
            files = entries(z)
        tmp = upd / (rel["version"] + ".tmp")
        _extract(z, files, tmp)
    if current_version(tmp) != rel["version"] or not (tmp / "taverncompass/app.py").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError("release BUILD does not match its manifest")
    dest = upd / rel["version"]
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest


def has_net(folder: Path, rel: dict) -> bool:
    """Whether the network in `folder` is the release's, or the release has none."""
    try:
        return rel.get("net") is None or hashlib.sha256((folder / NET).read_bytes()).hexdigest() == rel["net"]["holds"]
    except OSError:
        return False


def unpack_net(data: bytes, rel: dict, tmp: Path, folder: Path) -> None:
    """Check a downloaded network against the manifest and put it in `folder`; `tmp`: a folder on the same disk."""
    if not _matches(data, rel["net"]):
        raise ValueError("network does not match its manifest")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        (tmp / (NET + ".tmp")).write_bytes(z.read(NET))
    os.replace(tmp / (NET + ".tmp"), folder / NET)
    if not has_net(folder, rel):
        raise ValueError("network is not the one its manifest says")


class Broken(Exception):
    """A runtime that does not run."""


def smoke_test(folder: Path) -> str | None:
    """Run SMOKE with the runtime in `folder`; None when it ran, else what went wrong."""
    try:
        r = subprocess.run([str(folder / "pythonw.exe"), "-c", SMOKE], capture_output=True, timeout=120,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)  # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError) as e:
        return repr(e)
    return None if r.returncode == 0 else f"exit {r.returncode}: {r.stderr.decode(errors='replace')[-300:]}"


def install_runtime(data: bytes, rel: dict, root: Path) -> Path:
    """Check the full download against its manifest and put its runtime in root/runtime/<id>/,
    once it has run SMOKE there (Broken if it does not)."""
    rid = rel["runtime"]
    if not _matches(data, rel["full"]):
        raise ValueError("release does not match its manifest")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        prefix = f"{RUNTIMES}/{rid}/"
        files = {p[len(prefix):]: i for p, i in entries(z, FOLDER).items() if p.startswith(prefix)}
        if "pythonw.exe" not in files:
            raise ValueError(f"release lacks runtime {rid}")
        tmp = root / RUNTIMES / (rid + ".tmp")  # beside its place: the runtime finds the program at ..\..
        _extract(z, files, tmp)
    problem = smoke_test(tmp)
    if problem:
        shutil.rmtree(tmp, ignore_errors=True)
        raise Broken(f"runtime {rid} does not run: {problem}")
    dest = root / RUNTIMES / rid
    shutil.rmtree(dest, ignore_errors=True)
    for wait in (1, 3, 0):  # a virus scanner may still hold the files it just looked at
        try:
            tmp.rename(dest)
            return dest
        except OSError:
            if not wait:
                raise
            time.sleep(wait)


ASK = 8  # seconds a source has to say what is newest: GitHub often does not answer in China, and an overlay may wait for this


# Where a node keeps the releases it mirrors. Not under its API, whose version changes: installed overlays ask here for good.
MIRROR = "/release/"


def sources(nodes) -> list[tuple[str, str]]:
    """(manifest URL, base for the zips): the community nodes first (closer, and they mirror releases),
    then the GitHub release."""
    out = [(n.rstrip("/") + MIRROR + "latest.json", n.rstrip("/") + MIRROR) for n in nodes or []]
    out.append((REPO + "/latest/download/latest.json", REPO + "/download/v{version}/"))
    return out


def fetch(url: str, limit: int, version: str, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"TavernCompass/{version}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


def restart(root: Path = ROOT) -> None:
    """Start the launcher again, once this process has gone, to apply a staged release or speak another language; the
    caller then quits."""
    from .follow import mac_app
    exe, app = Path(sys.executable), mac_app()
    if (exe.parent / "pythonw.exe").exists():  # not a console window, even from run-console.bat
        exe = exe.parent / "pythonw.exe"
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS, NEW_PROCESS_GROUP
    subprocess.Popen([*(["/usr/bin/open", "-n", "-g", str(app), "--args"] if app else [str(exe)]),  # TavernCompass.pyw's start
                      str(root / "TavernCompass.pyw"), "--now", *sys.argv[1:], "--after",
                      str(os.getpid())], cwd=str(root), creationflags=flags, close_fds=True)  # the overlay, not a waiter


class Updater:
    """Checks for releases in the background; .ready is the version or runtime waiting to be applied."""

    def __init__(self, cfg: dict, root: Path = ROOT, log=None, runtimes: bool | None = None):
        self.cfg, self.root, self.upd = cfg, root, root / ".update"
        self.version = current_version(root)
        self._log = log or (lambda m: None)
        self.runtimes = sys.platform == "win32" if runtimes is None else runtimes  # the bundled runtime is Windows'
        self.ready = self._staged()
        self._tried = _read(self.upd / "tried")

    @property
    def enabled(self) -> bool:
        return self.cfg.get("auto_update", True) and not (self.root / ".git").exists()

    def due(self) -> bool:
        """Something waits that no restart was made for yet: one the launcher could not put in place (a file of the program is
        held) waits for the next start."""
        return bool(self.enabled and self.ready and self.ready != self._tried)

    def restart(self):
        self.upd.mkdir(exist_ok=True)
        (self.upd / "tried").write_text(self.ready, encoding="utf-8")
        restart(self.root)

    def _waiting(self) -> str | None:
        """The release that waits to be applied."""
        v = _read(self.upd / "ready")
        return v if v and version_key(v) > version_key(self.version) and (self.upd / v).is_dir() else None

    def _staged(self) -> str | None:
        return self._waiting() or current_runtime(self.root, "ready")

    def _bad(self) -> set[str]:
        try:
            return set((self.upd / "bad").read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def _bad_runtimes(self) -> set[str]:
        return set(_read(self.root / RUNTIMES / "bad").split())

    def start(self):
        t = threading.Timer(TRIAL, self.trial_passed)
        t.daemon = True
        t.start()
        threading.Thread(target=self._loop, daemon=True, name="update").start()
        return self

    def _loop(self):
        time.sleep(FIRST_CHECK)
        while True:
            try:
                if self.enabled:
                    self.check()
            except Exception as e:  # never let an update problem touch the overlay
                self._log(f"update check failed: {e!r}")
            time.sleep(EVERY)

    def trial_passed(self):
        """This version and runtime have run long enough: the launcher keeps them. What waited and was passed over goes."""
        for p in (self.upd / "trial", self.root / RUNTIMES / "trial"):
            try:
                p.unlink()
            except OSError:
                pass
        for p in self.upd.glob("[0-9]*.[0-9]*"):
            if version_key(p.name) <= version_key(self.version):
                shutil.rmtree(p, ignore_errors=True)

    def _fetch_net(self, rel: dict, base: str, folder: Path):
        self.upd.mkdir(exist_ok=True)
        unpack_net(fetch(base.format(version=rel["version"]) + rel["net"]["file"], rel["net"]["size"], self.version), rel, self.upd, folder)

    def _stage(self, data: bytes, rel: dict, base: str, full: bool):
        self.upd.mkdir(exist_ok=True)
        dest = unpack(data, rel, self.upd, full=full)
        if not has_net(self.root, rel) and not has_net(dest, rel):
            self._fetch_net(rel, base, dest)
        (self.upd / "ready").write_text(rel["version"], encoding="utf-8")
        self.ready = rel["version"]
        self._log(f"release {rel['version']} staged")

    def check(self) -> str | None:
        """Look for a release newer than the one in use and the one that waits (Hearthstone may stay closed for days), or the
        runtime or network a release names, and stage it; returns the version or runtime staged."""
        bad, waiting = self._bad(), self._waiting()
        for murl, base in sources(nodes(self.cfg)):
            try:
                rel = manifest_body(json.loads(fetch(murl, 1 << 16, self.version, ASK)))
            except Exception as e:
                if getattr(e, "code", None) != 404:  # a node without releases says 404
                    self._log(f"{murl}: {e!r}")
                continue
            if rel is not None and sys.platform == "darwin":
                rel = for_mac(rel)
            if rel is None:
                continue
            if version_key(rel["version"]) < version_key(self.version):
                continue  # a node that lags behind: the runtime it names is an older one too
            newer = version_key(rel["version"]) > version_key(waiting or self.version) and rel["version"] not in bad
            rid = rel.get("runtime")
            if self.runtimes and rid and rid not in (current_runtime(self.root), current_runtime(self.root, "ready")) \
                    and rid not in self._bad_runtimes():
                try:  # the full download: its runtime, and its program when that is newer
                    data = fetch(base.format(version=rel["version"]) + rel["full"]["file"], rel["full"]["size"],
                                 self.version)
                    (self.root / RUNTIMES).mkdir(exist_ok=True)
                    install_runtime(data, rel, self.root)
                except Broken as e:  # the same bytes everywhere: never again; the update may still do
                    self._log(f"release {rel['version']}: {e}")
                    with open(self.root / RUNTIMES / "bad", "a", encoding="utf-8") as f:
                        f.write(rid + "\n")
                except Exception as e:
                    self._log(f"release {rel['version']} from {murl}: {e!r}")
                    continue
                else:
                    (self.root / RUNTIMES / "ready").write_text(rid, encoding="utf-8")
                    self._log(f"runtime {rid} staged")
                    self.ready = rid
                    if newer:
                        try:
                            self._stage(data, rel, base, full=True)
                        except Exception as e:
                            self._log(f"release {rel['version']} from {murl}: {e!r}")
                    return self.ready
            if rel["version"] == self.version and not has_net(self.root, rel):  # lost, or its download failed
                try:
                    self._fetch_net(rel, base, self.root)
                except Exception as e:
                    self._log(f"network of {rel['version']} from {murl}: {e!r}")
                    continue
                self._log(f"network of {rel['version']} is here")
                self.ready = rel["version"]  # the next start uses it
                return self.ready
            if not newer or tuple(sys.version_info[:2]) < version_key(rel.get("python", "3.12"))[:2]:
                continue
            try:
                data = fetch(base.format(version=rel["version"]) + rel["file"], rel["size"], self.version)
                self._stage(data, rel, base, full=False)
            except Exception as e:
                self._log(f"release {rel['version']} from {murl}: {e!r}")
                continue
            return rel["version"]
        return None


def file_log(path: Path):
    def log(msg: str):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass
    return log


def main() -> int:
    """One check, in a process of its own for the waiting launcher (which imports nothing of the
    package): stages what it finds, for the overlay's next start to put in use."""
    from .config import APP_DIR, load_config
    log = file_log(APP_DIR / "update.log")
    try:
        u = Updater(load_config(), log=log)
        if u.enabled:
            u.check()
    except Exception as e:  # nothing to show it to: the log
        log(f"update check failed: {e!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
