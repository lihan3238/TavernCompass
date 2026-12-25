#!/usr/bin/env python3
"""Build a signed release of the overlay, and with --publish put it on the public repository's
Releases page, where installed overlays fetch it (taverncompass/update.py).

  tools/release.py [--out DIR] [--publish]

A release is three zips and latest.json, the manifest naming them:
- TavernCompass-<version>-update.zip, what installed overlays update to: the committed program
  files of HEAD (never the working tree), BUILD (the version: UTC date and time), the Windows
  simulator with its NOTICE and, when there is one, the advisor's network (ai/advisor.safetensors,
  from ai/tcai/export.py).
- TavernCompass-<version>.zip, the download for new players: the same in a folder TavernCompass/,
  with the Windows Python runtime (tools/runtime.py) in runtime/<id>/ and the boot that starts it
  (酒馆罗盘.exe), so nothing else needs installing. Overlays fetch it only when the runtime changes.
- TavernCompass-<version>-node.zip, a community node's program: nodes put it in use themselves (node/run.py).
latest.json is signed with the release key: hex in TC_RELEASE_KEY, or the file TC_RELEASE_KEY_FILE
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
sys.path.insert(0, str(ROOT / "tools"))
import runtime  # noqa: E402
from taverncompass import update  # noqa: E402
from taverncompass.commons import ed25519  # noqa: E402

FILES = ["taverncompass", "guides", "TavernCompass.pyw", "run-console.bat", "README.md", "LICENSE"]
NODE = ["taverncompass", "node/compassnode", "node/requirements.txt"]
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


def committed(paths: list[str], version: str) -> dict[str, bytes]:
    """The files under these paths as HEAD has them, by path, and BUILD."""
    tree = subprocess.run(["git", "archive", "--format=tar", "HEAD", *paths], cwd=ROOT, check=True,
                          capture_output=True).stdout
    out = {}
    with tarfile.open(fileobj=io.BytesIO(tree)) as t:
        for m in t.getmembers():
            if m.isfile():
                out[m.name] = t.extractfile(m).read()
    out["BUILD"] = (version + "\n").encode()
    return out


def program(version: str) -> dict[str, bytes]:
    """The program folder's files, by path."""
    out = committed(FILES, version)
    out["bgsim.exe"] = SIM.read_bytes()
    out["NOTICE.txt"] = (ROOT / "sim/NOTICE.txt").read_bytes()
    if NET.is_file():  # an installed copy keeps the one it has when a release comes without
        out[NET.name] = NET.read_bytes()
    return out


def zip_of(files: dict[str, bytes], folder: str = "") -> bytes:
    out = io.BytesIO()
    stamp = time.gmtime()[:6]
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(folder + name, stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data, compresslevel=9)
    return out.getvalue()


def full(prog: dict[str, bytes], rid: str, rfiles: dict[str, bytes]) -> bytes:
    """The download for new players: the program, the runtime and the boot, in one folder."""
    files = dict(prog)
    files.update({f"{update.RUNTIMES}/{rid}/{p}": b for p, b in sorted(rfiles.items())})
    files[f"{update.RUNTIMES}/current"] = rid.encode()
    files.update(runtime.boot_files(rid, rfiles))
    return zip_of(files, update.FOLDER + "/")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--no-build", action="store_true", help="use the simulator already built")
    args = ap.parse_args()

    if git("status", "--porcelain", "--", *FILES, *NODE, "engine", "sim", "tools/boot.py", "tools/runtime.py"):
        print("uncommitted changes in the program files: commit them first", file=sys.stderr)
        return 1
    if args.publish and git("rev-parse", "public^{tree}") != git("rev-parse", "HEAD^{tree}"):
        print("the public branch does not hold this tree: sync it first (AGENTS.local.md)", file=sys.stderr)
        return 1
    if not args.no_build:
        subprocess.run(["cargo", "build", "--release", "--target", "x86_64-pc-windows-gnu"], cwd=ROOT / "sim",
                       check=True)
    version = time.strftime("%Y%m%d.%H%M", time.gmtime())
    rid, rfiles = runtime.build()
    prog = program(version)
    data, everything, node = zip_of(prog), full(prog, rid, rfiles), zip_of(committed(NODE, version))
    name, full_name, node_name = f"TavernCompass-{version}-update.zip", f"TavernCompass-{version}.zip", f"TavernCompass-{version}-node.zip"
    body = json.dumps({"version": version, "file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                       "python": "3.12", "runtime": rid,
                       "full": {"file": full_name, "size": len(everything),
                                "sha256": hashlib.sha256(everything).hexdigest()},
                       "node": {"file": node_name, "size": len(node), "sha256": hashlib.sha256(node).hexdigest(),
                                "python": "3.12"}}, separators=(",", ":"))
    secret = release_key()
    if ed25519.public_key(secret).hex() not in update.RELEASE_KEYS:
        print("this key is not one the overlay trusts (update.RELEASE_KEYS)", file=sys.stderr)
        return 1
    manifest = {"body": body, "sig": ed25519.sign(secret, body.encode()).hex()}

    rel = update.manifest_body(manifest)  # what an installed overlay will do with it
    with tempfile.TemporaryDirectory() as d:
        update.unpack(data, rel, Path(d) / "a")
        update.unpack(everything, rel, Path(d) / "b", full=True)
        with zipfile.ZipFile(io.BytesIO(everything)) as z:
            if f"{update.RUNTIMES}/{rid}/pythonw.exe" not in update.entries(z, update.FOLDER):
                raise SystemExit("the full download lacks its runtime")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(data)
    (out / full_name).write_bytes(everything)
    (out / node_name).write_bytes(node)
    (out / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
    print(f"version {version}, runtime {rid}\n{out / full_name}  {len(everything) / 1e6:.1f} MB  (new players)\n"
          f"{out / name}  {len(data) / 1e6:.1f} MB  (updates)")

    if args.publish:
        notes = git("log", "-1", "--format=%s", "public")
        subprocess.run(["gh", "release", "create", "v" + version, str(out / full_name), str(out / name), str(out / node_name),
                        str(out / "latest.json"),
                        "-R", REPO, "--target", git("rev-parse", "public"), "--title", version, "--notes", notes],
                       check=True)
        print("published v" + version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
