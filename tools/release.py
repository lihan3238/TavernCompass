#!/usr/bin/env python3
"""Build a signed release of the overlay. tools/ship.py puts it on the public repository's Releases
page, where installed overlays fetch it (taverncompass/update.py).

  tools/release.py [--out DIR] [--no-build]

A release is up to six zips and latest.json, the manifest naming them:
- TavernCompass-<version>-update.zip, what installed overlays update to: the committed program
  files of HEAD (never the working tree), BUILD (the version: UTC date and time) and the Windows
  simulator with its NOTICE.
- TavernCompass-net-<hash>.zip, when there is one, the advisor's network (ai/advisor.safetensors, from
  ai/tcai/export.py): its name says what is in it, and an overlay that has it does not fetch it again.
- TavernCompass-<version>.zip, the download for new players: both in a folder TavernCompass/,
  with the Windows Python runtime (tools/runtime.py) in runtime/<id>/ and the boot that starts it
  (酒馆罗盘.exe), so nothing else needs installing. Overlays fetch it only when the runtime changes.
- TavernCompass-<version>-mac-update.zip and TavernCompass-<version>-mac.zip, the same two for macOS: the simulator is
  the Mac's, and the download is TavernCompass.app (tools/macapp.py).
- TavernCompass-<version>-node.zip, a community node's program: nodes put it in use themselves (node/run.py).
latest.json is signed with the release key: hex in TC_RELEASE_KEY, or the file TC_RELEASE_KEY_FILE
(default ~/.local/share/taverncompass/release.key).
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
import macapp  # noqa: E402
import runtime  # noqa: E402
from taverncompass import update  # noqa: E402
from taverncompass.commons import ed25519  # noqa: E402

FILES = ["taverncompass", "TavernCompass.pyw", "run-console.bat", "README.md", "LICENSE"]
NODE = ["taverncompass", "node/compassnode", "node/requirements.txt"]
SIM = ROOT / "sim/target/x86_64-pc-windows-gnu/release/bgsim.exe"
NET = ROOT / "ai/advisor.safetensors"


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


def program(files: dict[str, bytes]) -> dict[str, bytes]:
    """The program folder on Windows, by path: the program's files, the simulator and its NOTICE."""
    return {**files, "bgsim.exe": SIM.read_bytes(), "NOTICE.txt": (ROOT / "sim/NOTICE.txt").read_bytes()}


def mac_program(files: dict[str, bytes]) -> dict[str, bytes]:
    """The same on macOS."""
    return {**{p: b for p, b in files.items() if p != "run-console.bat"}, "bgsim": macapp.SIM.read_bytes(),
            "NOTICE.txt": (ROOT / "sim/NOTICE.txt").read_bytes()}


def zip_of(files: dict[str, bytes], folder: str = "", stamp: tuple = ()) -> bytes:
    out = io.BytesIO()
    stamp = stamp or time.gmtime()[:6]
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            info = zipfile.ZipInfo(folder + name, stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if macapp.runs(name) else 0o100644) << 16
            z.writestr(info, data, compresslevel=9)
    return out.getvalue()


def full(prog: dict[str, bytes], rid: str, rfiles: dict[str, bytes]) -> bytes:
    """The download for new players: the program, the runtime and the boot, in one folder."""
    files = dict(prog)
    files.update({f"{update.RUNTIMES}/{rid}/{p}": b for p, b in sorted(rfiles.items())})
    files[f"{update.RUNTIMES}/current"] = rid.encode()
    files.update(runtime.boot_files(rid, rfiles))
    return zip_of(files, update.FOLDER + "/")


def build(out: Path = ROOT / "dist", compile_sim: bool = True, version: str = "") -> tuple[str, list[Path]]:
    """The version (this moment), and the files of a release, tried as an installed overlay would take them."""
    if git("status", "--porcelain", "--", *FILES, *NODE, "engine", "sim", "tools/boot.py", "tools/runtime.py",
           "tools/macboot.py", "tools/macapp.py", "tools/macapp.icns"):
        raise SystemExit("uncommitted changes in the program files: commit them first")
    if compile_sim:
        subprocess.run(["cargo", "build", "--release", "--target", "x86_64-pc-windows-gnu"], cwd=ROOT / "sim",
                       check=True)
        macapp.build_sim()
    version = version or time.strftime("%Y%m%d.%H%M", time.gmtime())
    rid, rfiles = runtime.build()
    files = committed(FILES, version)
    prog, mac, net = program(files), mac_program(files), {}
    if NET.is_file():  # an installed copy keeps the one it has when a release comes without
        net = {NET.name: NET.read_bytes()}
    data, everything, node = zip_of(prog), full({**prog, **net}, rid, rfiles), zip_of(committed(NODE, version))
    name, full_name, node_name = f"TavernCompass-{version}-update.zip", f"TavernCompass-{version}.zip", f"TavernCompass-{version}-node.zip"
    mac_name, app_name = f"TavernCompass-{version}-mac-update.zip", f"TavernCompass-{version}-mac.zip"
    mac_zip, app_zip = zip_of(mac), zip_of(macapp.build({**mac, **net}, version), macapp.APP + "/")
    zips = {name: data, full_name: everything, node_name: node, mac_name: mac_zip, app_name: app_zip}
    named = {}
    if net:
        holds = hashlib.sha256(net[NET.name]).hexdigest()
        net_name, net_zip = f"TavernCompass-net-{holds[:12]}.zip", zip_of(net, stamp=(1980, 1, 1, 0, 0, 0))  # the same bytes each time
        zips[net_name] = net_zip
        named = {"net": {"file": net_name, "size": len(net_zip), "sha256": hashlib.sha256(net_zip).hexdigest(), "holds": holds}}
    body = json.dumps({"version": version, "file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                       "python": "3.12", "runtime": rid,
                       "full": {"file": full_name, "size": len(everything),
                                "sha256": hashlib.sha256(everything).hexdigest()},
                       "node": {"file": node_name, "size": len(node), "sha256": hashlib.sha256(node).hexdigest(),
                                "python": "3.12"},
                       "mac": {"file": mac_name, "size": len(mac_zip), "sha256": hashlib.sha256(mac_zip).hexdigest(),
                               "full": {"file": app_name, "size": len(app_zip), "sha256": hashlib.sha256(app_zip).hexdigest()}},
                       **named}, separators=(",", ":"))
    secret = release_key()
    if ed25519.public_key(secret).hex() not in update.RELEASE_KEYS:
        raise SystemExit("this key is not one the overlay trusts (update.RELEASE_KEYS)")
    manifest = {"body": body, "sig": ed25519.sign(secret, body.encode()).hex()}

    rel = update.manifest_body(manifest)  # what an installed overlay will do with it
    with tempfile.TemporaryDirectory() as d:
        update.unpack(data, rel, Path(d) / "a")
        update.unpack(mac_zip, update.for_mac(rel), Path(d) / "mac")
        whole = update.unpack(everything, rel, Path(d) / "b", full=True)
        if net:
            update.unpack_net(net_zip, rel, Path(d), Path(d) / "a")
        if not update.has_net(whole, rel):
            raise SystemExit("the full download lacks the network")
        with zipfile.ZipFile(io.BytesIO(everything)) as z:
            if f"{update.RUNTIMES}/{rid}/pythonw.exe" not in update.entries(z, update.FOLDER):
                raise SystemExit("the full download lacks its runtime")
    out.mkdir(parents=True, exist_ok=True)
    for file, content in zips.items():
        (out / file).write_bytes(content)
    (out / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
    print(f"version {version}, runtime {rid}\n{out / full_name}  {len(everything) / 1e6:.1f} MB  (new players)\n"
          f"{out / name}  {len(data) / 1e6:.1f} MB  (updates)\n"
          f"{out / app_name}  {len(app_zip) / 1e6:.1f} MB  (new players, macOS)\n"
          f"{out / mac_name}  {len(mac_zip) / 1e6:.1f} MB  (updates, macOS)")
    if net:
        print(f"{out / net_name}  {len(net_zip) / 1e6:.1f} MB  (the network, for who has another)")

    return version, [*(out / file for file in zips), out / "latest.json"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    ap.add_argument("--no-build", action="store_true", help="use the simulator already built")
    args = ap.parse_args()
    build(args.out, not args.no_build)
