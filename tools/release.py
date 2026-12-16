#!/usr/bin/env python3
"""Build a signed release of the overlay, and with --publish put it on the public repository's
Releases page, where installed overlays fetch it (taverncompass/update.py).

  tools/release.py [--out DIR] [--publish]

The zip holds the committed program files of HEAD (never the working tree), BUILD (the version:
UTC date and time), the Windows simulator with its NOTICE and, when there is one, the advisor's
network (ai/advisor.safetensors, from ai/tcai/export.py). latest.json is signed with the
release key: hex in TC_RELEASE_KEY, or the file TC_RELEASE_KEY_FILE
(default ~/.local/share/taverncompass/release.key). --publish requires the public branch to hold
exactly HEAD's tree (push it first), so a release is always the public source.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from taverncompass import update  # noqa: E402
from taverncompass.commons import ed25519  # noqa: E402

FILES = ["taverncompass", "guides", "TavernCompass.pyw", "run.bat", "run-console.bat", "README.md", "LICENSE"]
SIM = ROOT / "sim/target/x86_64-pc-windows-gnu/release/bgsim.exe"
NET = ROOT / "ai/advisor.safetensors"
REPO = "lihan3238/TavernCompass"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def release_key() -> bytes:
    if os.environ.get("TC_RELEASE_KEY"):
        return bytes.fromhex(os.environ["TC_RELEASE_KEY"].strip())
    path = Path(os.environ.get("TC_RELEASE_KEY_FILE", Path.home() / ".local/share/taverncompass/release.key"))
    return bytes.fromhex(path.read_text().strip())


def build_zip(version: str) -> bytes:
    tree = subprocess.run(["git", "archive", "--format=tar", "HEAD", *FILES], cwd=ROOT, check=True,
                          capture_output=True).stdout
    out = io.BytesIO()
    stamp = time.gmtime()[:6]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        with tarfile.open(fileobj=io.BytesIO(tree)) as t:
            for m in t.getmembers():
                if m.isfile():
                    info = zipfile.ZipInfo(m.name, stamp)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    z.writestr(info, t.extractfile(m).read())
        z.writestr(zipfile.ZipInfo("BUILD", stamp), version + "\n")
        z.write(SIM, "bgsim.exe")
        z.write(ROOT / "sim/NOTICE.txt", "NOTICE.txt")
        if NET.is_file():  # an installed copy keeps the one it has when a release comes without
            z.write(NET, NET.name)
    return out.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--no-build", action="store_true", help="use the simulator already built")
    args = ap.parse_args()

    if git("status", "--porcelain", "--", *FILES, "sim"):
        print("uncommitted changes in the program files: commit them first", file=sys.stderr)
        return 1
    if args.publish and git("rev-parse", "public^{tree}") != git("rev-parse", "HEAD^{tree}"):
        print("the public branch does not hold this tree: sync it first (AGENTS.local.md)", file=sys.stderr)
        return 1
    if not args.no_build:
        subprocess.run(["cargo", "build", "--release", "--target", "x86_64-pc-windows-gnu"], cwd=ROOT / "sim",
                       check=True)
    version = time.strftime("%Y%m%d.%H%M", time.gmtime())
    data = build_zip(version)
    name = f"TavernCompass-{version}.zip"
    body = json.dumps({"version": version, "file": name, "size": len(data),
                       "sha256": hashlib.sha256(data).hexdigest(), "python": "3.12"}, separators=(",", ":"))
    secret = release_key()
    if ed25519.public_key(secret).hex() not in update.RELEASE_KEYS:
        print("this key is not one the overlay trusts (update.RELEASE_KEYS)", file=sys.stderr)
        return 1
    manifest = {"body": body, "sig": ed25519.sign(secret, body.encode()).hex()}

    rel = update.manifest_body(manifest)  # what an installed overlay will do with it
    with tempfile.TemporaryDirectory() as d:
        update.unpack(data, rel, Path(d))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(data)
    (out / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
    print(f"{out / name}  {len(data) / 1e6:.1f} MB  version {version}")

    if args.publish:
        notes = git("log", "-1", "--format=%s", "public")
        subprocess.run(["gh", "release", "create", "v" + version, str(out / name), str(out / "latest.json"),
                        "-R", REPO, "--target", git("rev-parse", "public"), "--title", version, "--notes", notes],
                       check=True)
        print("published v" + version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
