"""A mirror of the overlay's signed releases (the manifest, the update and the full download for new
players), so overlays and players that reach this node download them from it instead of GitHub
(slow from some networks). The overlay checks the signature and hashes itself
(taverncompass.update): a mirror can withhold a release, not alter one. This one checks them too,
so it never serves a broken download."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from taverncompass import update

UPSTREAM = os.environ.get("COMPASSNODE_RELEASES", update.REPO)  # empty: no mirror
EVERY = 3600


class Mirror:
    def __init__(self, folder: Path):
        self.dir = folder

    def current(self) -> dict | None:
        try:
            return update.manifest_body(json.loads((self.dir / "latest.json").read_bytes()))
        except (OSError, ValueError):
            return None

    @staticmethod
    def files(rel: dict) -> dict[str, dict]:
        """The zips a manifest names (the update and the full download), by name."""
        return {f["file"]: f for f in (rel, rel.get("full")) if f}

    def file(self, name: str) -> Path | None:
        """The mirrored file called `name`: the manifest, or a zip it names."""
        rel = self.current()
        if rel and (name == "latest.json" or name in self.files(rel)):
            return self.dir / name
        return None

    def _have(self, f: dict) -> bool:
        try:
            data = (self.dir / f["file"]).read_bytes()
        except OSError:
            return False
        return len(data) == f["size"] and hashlib.sha256(data).hexdigest() == f["sha256"]

    def refresh(self) -> str | None:
        """Fetch the newest release, and whatever of it is not here yet; returns its version."""
        raw = update.fetch(UPSTREAM + "/latest/download/latest.json", 1 << 16, "node")
        rel = update.manifest_body(json.loads(raw))
        if rel is None:
            return None
        have, files = self.current(), self.files(rel)
        if have and have["version"] == rel["version"] and all(map(self._have, files.values())):
            return None
        self.dir.mkdir(parents=True, exist_ok=True)
        for name, f in files.items():
            if self._have(f):
                continue
            data = update.fetch(f"{UPSTREAM}/download/v{rel['version']}/{name}", f["size"], "node")
            if len(data) != f["size"] or hashlib.sha256(data).hexdigest() != f["sha256"]:
                raise ValueError(f"release {rel['version']}: {name} does not match its manifest")
            self._put(name, data)
        self._put("latest.json", raw)  # once what it names is here
        for old in self.dir.glob("*.zip"):
            if old.name not in files:
                old.unlink()
        for tmp in self.dir.glob("*.tmp"):  # left by a process stopped while writing
            if time.time() - tmp.stat().st_mtime > EVERY:
                tmp.unlink(missing_ok=True)
        return rel["version"]

    def _put(self, name: str, data: bytes):
        tmp = self.dir / f"{name}.{os.getpid()}.tmp"  # its own: another process may mirror the same file
        tmp.write_bytes(data)
        tmp.replace(self.dir / name)

    def loop(self):
        while True:
            try:
                self.refresh()
            except Exception:  # GitHub out of reach: keep serving what is here, try again later
                pass
            time.sleep(EVERY)
