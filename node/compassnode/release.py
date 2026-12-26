"""A mirror of the overlay's signed releases (the manifest, the update, the full download for new
players and the node's own program), so overlays, players and other nodes that reach this node download
them from it instead of GitHub (slow from some networks). The overlay checks the signature and hashes
itself (taverncompass.update): a mirror can withhold a release, not alter one. This one checks them too,
so it never serves a broken download.

The node keeps itself on the newest release the same way: run by run.py, it unpacks a newer program where
that looks and quits, and run.py starts it (or the old one again, should the new one fail)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from taverncompass import update

UPSTREAM = os.environ.get("COMPASSNODE_RELEASES", update.REPO)  # empty: no mirror
UPDATE = os.environ.get("COMPASSNODE_UPDATE", "on") != "off"
EVERY = 3600
TOP = {"taverncompass", "node", "BUILD"}  # what the node's program may hold


class Mirror:
    def __init__(self, folder: Path, nodes=()):
        self.dir, self.nodes = folder, nodes
        self._read: tuple = (None, None)  # latest.json, and the release it signs

    def current(self) -> dict | None:
        try:
            raw = (self.dir / "latest.json").read_bytes()
            if raw != self._read[0]:
                self._read = raw, update.manifest_body(json.loads(raw))
            return self._read[1]
        except (OSError, ValueError):
            return None

    @staticmethod
    def files(rel: dict) -> dict[str, dict]:
        """The zips a manifest names, by name."""
        return {f["file"]: f for f in (rel, rel.get("full"), rel.get("node")) if f}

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

    def offers(self) -> list[tuple[dict, bytes, str]]:
        """(release, its manifest, where its zips are) of every source that answers, the newest first; of the
        same one, the nodes this one follows before GitHub."""
        out = []
        for url, base in [*update.sources(self.nodes)[:-1],
                          (UPSTREAM + "/latest/download/latest.json", UPSTREAM + "/download/v{version}/")]:
            try:
                raw = update.fetch(url, 1 << 16, "node")
                rel = update.manifest_body(json.loads(raw))
            except Exception:  # out of reach, or a node without releases
                continue
            if rel is not None:
                out.append((rel, raw, base.format(version=rel["version"])))
        return sorted(out, key=lambda o: update.version_key(o[0]["version"]), reverse=True)

    def refresh(self) -> str | None:
        """Fetch the newest release, and whatever of it is not here yet; returns its version."""
        have = self.current()
        for rel, raw, base in self.offers():
            files = self.files(rel)
            if have and (update.version_key(rel["version"]) < update.version_key(have["version"])
                         or have["version"] == rel["version"] and all(map(self._have, files.values()))):
                return None
            self.dir.mkdir(parents=True, exist_ok=True)
            try:
                for name, f in files.items():
                    if self._have(f):
                        continue
                    data = update.fetch(base + name, f["size"], "node")
                    if len(data) != f["size"] or hashlib.sha256(data).hexdigest() != f["sha256"]:
                        raise ValueError(f"release {rel['version']}: {name} does not match its manifest")
                    self._put(name, data)
            except (OSError, ValueError):  # the next source
                continue
            self._put("latest.json", raw)  # once what it names is here
            for old in self.dir.glob("*.zip"):
                if old.name not in files:
                    old.unlink()
            for tmp in self.dir.glob("*.tmp"):  # left by a process stopped while writing
                if time.time() - tmp.stat().st_mtime > EVERY:
                    tmp.unlink(missing_ok=True)
            return rel["version"]
        return None

    def _put(self, name: str, data: bytes):
        tmp = self.dir / f"{name}.{os.getpid()}.tmp"  # its own: another process may mirror the same file
        tmp.write_bytes(data)
        tmp.replace(self.dir / name)

    def stage(self, programs: Path, image: Path) -> str | None:
        """The mirrored release's node program, unpacked into programs/<version>/ when it is newer than the one
        running and has not failed here; returns its version."""
        rel = self.current()
        node = rel and rel.get("node")
        if not node or update.version_key(rel["version"]) <= update.version_key(update.current_version()):
            return None
        version, dest = rel["version"], programs / rel["version"]
        if version in update._read(programs / "bad").split():
            return None
        if tuple(sys.version_info[:2]) < update.version_key(node["python"])[:2]:
            print(f"release {version} needs Python {node['python']}: build the image again", file=sys.stderr)
            return None
        tmp = programs / f"{version}.tmp"
        with zipfile.ZipFile(io.BytesIO((self.dir / node["file"]).read_bytes())) as z:
            files = update.entries(z)
            if {n.split("/")[0] for n in files} != TOP or "node/compassnode/app.py" not in files:
                raise ValueError(f"release {version}: not a node's program")
            update._extract(z, files, tmp)
        if update.current_version(tmp) != version:
            raise ValueError(f"release {version}: its BUILD says another version")
        needs = "node/requirements.txt"  # what the image does not have goes into site/
        if (tmp / needs).read_bytes() != (image / needs).read_bytes():
            subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check", "--quiet",
                            "--target", str(tmp / "site"), "-r", str(tmp / needs)], check=True)
        shutil.rmtree(dest, ignore_errors=True)
        tmp.rename(dest)
        return version

    def loop(self):
        programs, image = os.environ.get("COMPASSNODE_PROGRAMS"), os.environ.get("COMPASSNODE_IMAGE")
        while True:
            try:
                self.refresh()
                if UPDATE and programs and image and (version := self.stage(Path(programs), Path(image))):
                    print(f"release {version} is here: restarting into it", file=sys.stderr)
                    os.kill(os.getpid(), signal.SIGTERM)  # uvicorn finishes the requests it has
                    return
            except Exception as e:  # keep serving what is here, try again later
                print(f"release: {type(e).__name__}: {e}", file=sys.stderr)
            time.sleep(EVERY)
