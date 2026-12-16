"""Silent updates from signed releases.

A release is a zip of the program folder (the folder holding TavernCompass.pyw, ROOT) and a
manifest, latest.json: {"body": "<JSON text>", "sig": "<hex Ed25519 signature of the body>"}, the
body {"version", "file", "size", "sha256", "python"}. Only a body signed by a key in RELEASE_KEYS
counts, so a node or mirror serving releases can withhold one but not alter it.

This thread fetches the manifest, and when it names a newer version, the zip; checks size, hash
and every path in it; and unpacks it into ROOT/.update/<version>/, then writes the version into
ROOT/.update/ready. The launcher (TavernCompass.pyw) moves it into place at its next start, and
the window restarts the overlay for that when no game is going on and Hearthstone is not in front.
A git checkout never updates; a folder without BUILD (a source download) counts as version 0.
"""
from __future__ import annotations

import hashlib
import json
import os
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
# What a release may hold: the program folder's top-level entries, nothing else.
TOP = {"taverncompass", "guides", "TavernCompass.pyw", "run.bat", "run-console.bat", "README.md", "LICENSE",
       "bgsim.exe", "NOTICE.txt", "advisor.safetensors", "BUILD"}
MAX_SIZE = 64 << 20
FIRST_CHECK = 120  # seconds after start: not while the overlay catches up on the log
EVERY = 6 * 3600
TRIAL = 180  # seconds a new version must run before it is kept (the launcher rolls back otherwise)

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


def manifest_body(manifest: dict, keys=None) -> dict | None:
    """The release a manifest names, if a release key signed it and it is well formed."""
    keys = keys or RELEASE_KEYS
    try:
        body, sig = manifest["body"], bytes.fromhex(manifest["sig"])
        if not any(ed25519.verify(bytes.fromhex(k), body.encode(), sig) for k in keys):
            return None
        rel = json.loads(body)
        ok = (isinstance(rel.get("version"), str) and version_key(rel["version"]) > (0,)
              and isinstance(rel.get("file"), str) and "/" not in rel["file"] and "\\" not in rel["file"]
              and isinstance(rel.get("size"), int) and 0 < rel["size"] <= MAX_SIZE
              and isinstance(rel.get("sha256"), str) and len(rel["sha256"]) == 64)
        return rel if ok else None
    except (KeyError, TypeError, ValueError):
        return None


def check_zip(z: zipfile.ZipFile) -> list[str]:
    """The entries of a release zip, or ValueError if any would land outside the program folder."""
    names = z.namelist()
    for n in names:
        parts = n.replace("\\", "/").split("/")
        if n.startswith(("/", "\\")) or ":" in n or ".." in parts or parts[0] not in TOP:
            raise ValueError(f"unexpected path in release: {n!r}")
    if "taverncompass/app.py" not in names or "TavernCompass.pyw" not in names or "BUILD" not in names:
        raise ValueError("release lacks the program")
    return names


def unpack(data: bytes, rel: dict, upd: Path) -> Path:
    """Check a downloaded release against its manifest and unpack it to upd/<version>/."""
    if len(data) != rel["size"] or hashlib.sha256(data).hexdigest() != rel["sha256"]:
        raise ValueError("release does not match its manifest")
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        check_zip(z)
        tmp = upd / (rel["version"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        z.extractall(tmp)
    if current_version(tmp) != rel["version"]:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError("release BUILD does not match its manifest")
    dest = upd / rel["version"]
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest


def sources(nodes) -> list[tuple[str, str]]:
    """(manifest URL, base for the zip): the community nodes first (closer, and they mirror releases),
    then the GitHub release."""
    out = [(n.rstrip("/") + "/api/v2/release/latest.json", n.rstrip("/") + "/api/v2/release/") for n in nodes or []]
    out.append((REPO + "/latest/download/latest.json", REPO + "/download/v{version}/"))
    return out


def fetch(url: str, limit: int, version: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"TavernCompass/{version}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


class Updater:
    """Checks for releases in the background; .ready is the version waiting to be applied."""

    def __init__(self, cfg: dict, root: Path = ROOT, log=None):
        self.cfg, self.root, self.upd = cfg, root, root / ".update"
        self.version = current_version(root)
        self._log = log or (lambda m: None)
        self.ready = self._staged()

    @property
    def enabled(self) -> bool:
        return self.cfg.get("auto_update", True) and not (self.root / ".git").exists()

    def _staged(self) -> str | None:
        try:
            v = (self.upd / "ready").read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return v if version_key(v) > version_key(self.version) and (self.upd / v).is_dir() else None

    def _bad(self) -> set[str]:
        try:
            return set((self.upd / "bad").read_text(encoding="utf-8").split())
        except OSError:
            return set()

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
                if self.enabled and self.ready is None:
                    self.check()
            except Exception as e:  # never let an update problem touch the overlay
                self._log(f"update check failed: {e!r}")
            time.sleep(EVERY)

    def restart(self):
        """Start the launcher again to apply the staged release, once this process has gone; the
        caller then quits."""
        exe = Path(sys.executable)
        if (exe.parent / "pythonw.exe").exists():  # not a console window, even from run-console.bat
            exe = exe.parent / "pythonw.exe"
        flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS, NEW_PROCESS_GROUP
        subprocess.Popen([str(exe), str(self.root / "TavernCompass.pyw"), *sys.argv[1:], "--after", str(os.getpid())],
                         cwd=str(self.root), creationflags=flags, close_fds=True)

    def trial_passed(self):
        """This version has run long enough: the launcher keeps it."""
        try:
            (self.upd / "trial").unlink()
        except OSError:
            pass

    def check(self) -> str | None:
        """Look for a newer release and stage it; returns the version staged."""
        bad = self._bad()
        for murl, base in sources(nodes(self.cfg)):
            try:
                rel = manifest_body(json.loads(fetch(murl, 1 << 16, self.version)))
            except Exception as e:
                if getattr(e, "code", None) != 404:  # a node without releases says 404
                    self._log(f"{murl}: {e!r}")
                continue
            if rel is None or version_key(rel["version"]) <= version_key(self.version) or rel["version"] in bad:
                continue
            if tuple(sys.version_info[:2]) < version_key(rel.get("python", "3.12"))[:2]:
                continue
            try:
                data = fetch(base.format(version=rel["version"]) + rel["file"], rel["size"], self.version)
                self.upd.mkdir(exist_ok=True)
                unpack(data, rel, self.upd)
            except Exception as e:
                self._log(f"release {rel['version']} from {murl}: {e!r}")
                continue
            (self.upd / "ready").write_text(rel["version"], encoding="utf-8")
            self.ready = rel["version"]
            self._log(f"release {rel['version']} staged")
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
