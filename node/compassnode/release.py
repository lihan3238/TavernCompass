"""A mirror of the overlay's signed releases, so overlays that reach this node download updates
from it instead of GitHub (slow from some networks). The overlay checks the signature and hash
itself (taverncompass.update): a mirror can withhold a release, not alter one. This one checks
them too, so it never serves a broken download."""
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

    def file(self, name: str) -> Path | None:
        """The mirrored file called `name`: the manifest, or the zip it names."""
        rel = self.current()
        if rel and name in ("latest.json", rel["file"]):
            return self.dir / name
        return None

    def refresh(self) -> str | None:
        """Fetch the newest release if it is not here yet; returns its version."""
        raw = update.fetch(UPSTREAM + "/latest/download/latest.json", 1 << 16, "node")
        rel = update.manifest_body(json.loads(raw))
        have = self.current()
        if rel is None or (have and have["version"] == rel["version"]):
            return None
        data = update.fetch(f"{UPSTREAM}/download/v{rel['version']}/{rel['file']}", rel["size"], "node")
        if len(data) != rel["size"] or hashlib.sha256(data).hexdigest() != rel["sha256"]:
            raise ValueError(f"release {rel['version']} does not match its manifest")
        self.dir.mkdir(parents=True, exist_ok=True)
        for old in self.dir.glob("*.zip"):
            old.unlink()
        (self.dir / (rel["file"] + ".tmp")).write_bytes(data)
        (self.dir / (rel["file"] + ".tmp")).replace(self.dir / rel["file"])
        (self.dir / "latest.json.tmp").write_bytes(raw)
        (self.dir / "latest.json.tmp").replace(self.dir / "latest.json")  # last: it names the zip
        return rel["version"]

    def loop(self):
        while True:
            try:
                self.refresh()
            except Exception:  # GitHub out of reach: keep serving what is here, try again later
                pass
            time.sleep(EVERY)
