#!/usr/bin/env python3
"""Build the Windows Python runtime that releases bundle, so players need no Python of their own.

  tools/runtime.py          build it (or reuse the cached build) and print its id and size

It is python.org's embeddable CPython for x64 plus tkinter (Tcl/Tk) from the same version's
tcltk.msi, both checked against the hashes pinned here, less what the overlay never imports
(tests/test_runtime.py checks that nothing it imports is dropped). Its python3XX._pth puts the
program folder on the path, and its sitecustomize.py is tools/boot.py. tools/release.py puts it in
runtime/<id>/ of the full download, with the boot files (BOOT) in the program folder; the launcher
(TavernCompass.pyw) keeps those in step with the runtime in use.

The id is the Python version and a hash of the files: the same inputs give the same id, any change
a new one, and an installed overlay fetches a runtime only when the id changes. Downloads and the
part of tcltk.msi it uses are cached in ~/.cache/taverncompass/runtime/; extracting tcltk.msi the
first time needs msiextract (Debian/Ubuntu: apt install msitools; or MSIEXTRACT=path).
To move to another Python version, change PYTHON and SOURCES (python.org's SBOM file beside the
embeddable zip, <zip>.spdx.json, lists its SHA-256).
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = "3.14.11"
TAG = "python" + "".join(PYTHON.split(".")[:2])  # python314: the DLL, the stdlib zip, the ._pth
FTP = f"https://www.python.org/ftp/python/{PYTHON}/"
SOURCES = {  # path under FTP: SHA-256
    f"python-{PYTHON}-embed-amd64.zip": "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    "amd64/tcltk.msi": "43dfb016abb21ba6882098159152cf09d7a6cf5039126fc39384b262f71d6cfe",
}
# From tcltk.msi: tkinter and the Tcl/Tk DLLs, which carry their script libraries inside them.
TCLTK = {"DLLs/_tkinter.pyd": "_tkinter.pyd", "DLLs/tcl90.dll": "tcl90.dll", "DLLs/tcl9tk90.dll": "tcl9tk90.dll",
         "DLLs/zlib1.dll": "zlib1.dll"}
TCLTK_DIRS = {"Lib/tkinter/": "tkinter/"}
# From the embeddable zip, never imported by the overlay or by what it imports.
DROP_FILES = {"python.cat", "_asyncio.pyd", "_decimal.pyd", "_multiprocessing.pyd", "_overlapped.pyd", "_queue.pyd",
              "_remote_debugging.pyd", "_uuid.pyd", "_wmi.pyd", "_zoneinfo.pyd", "_zstd.pyd", "winsound.pyd"}
DROP_STDLIB = {"__phello__", "_pydecimal", "_pyrepl", "antigravity", "asyncio", "cProfile", "concurrent", "curses", "dbm",
               "decimal", "doctest", "ensurepip", "idlelib", "imaplib", "mailbox", "multiprocessing", "pdb",
               "pickletools", "poplib", "profile", "pstats", "pyclbr", "pydoc", "pydoc_data", "smtplib", "tabnanny",
               "this", "timeit", "tomllib", "trace", "turtledemo", "unittest", "venv", "wsgiref", "xmlrpc", "zipapp",
               "zoneinfo"}
STAMP = (2000, 1, 1, 0, 0, 0)  # every entry the same time, so the same files give the same zip
# The boot (tools/boot.py) in the program folder: these runtime files under these names, and the ._pth.
BOOT_EXE = "酒馆罗盘.exe"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "taverncompass" / "runtime"


def boot_pth(rid: str, tag: str = TAG) -> str:
    """The boot's ._pth: the runtime's stdlib and folder (the same text as TavernCompass.pyw writes)."""
    return f"runtime\\{rid}\\{tag}.zip\nruntime\\{rid}\nimport site\n"


def boot_files(rid: str, files: dict[str, bytes], tag: str = TAG) -> dict[str, bytes]:
    """The boot's files in the program folder, from the runtime's."""
    return {BOOT_EXE: files["pythonw.exe"], f"{tag}.dll": files[f"{tag}.dll"],
            "vcruntime140.dll": files["vcruntime140.dll"], f"{tag}._pth": boot_pth(rid, tag).encode()}


def fetch(name: str, sha: str, cache: Path) -> bytes:
    path = cache / name.rsplit("/", 1)[-1]
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
        return path.read_bytes()
    with urllib.request.urlopen(FTP + name, timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{FTP + name} does not match its pinned SHA-256")
    cache.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def tcltk_files(cache: Path) -> dict[str, bytes]:
    """The files TCLTK and TCLTK_DIRS take from tcltk.msi, extracted once and cached."""
    sha = SOURCES["amd64/tcltk.msi"]
    done = cache / f"tcltk-{sha[:12]}"
    if not done.is_dir():
        msi = fetch("amd64/tcltk.msi", sha, cache)
        tool = os.environ.get("MSIEXTRACT") or shutil.which("msiextract")
        if not tool:
            raise SystemExit("extracting tcltk.msi needs msiextract (apt install msitools), once: it is cached after")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "tcltk.msi").write_bytes(msi)
            subprocess.run([tool, "-C", str(Path(d) / "x"), str(Path(d) / "tcltk.msi")], check=True,
                           capture_output=True)
            tmp = cache / (done.name + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            for src in sorted(Path(d, "x").rglob("*")):
                rel = src.relative_to(Path(d, "x")).as_posix()
                if src.is_file() and (rel in TCLTK or any(rel.startswith(p) and rel.endswith(".py")
                                                          and "/" not in rel[len(p):] for p in TCLTK_DIRS)):
                    (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, tmp / rel)
            tmp.rename(done)
    out = {}
    for src in sorted(done.rglob("*")):
        if src.is_file():
            rel = src.relative_to(done).as_posix()
            name = TCLTK.get(rel) or next(v + rel[len(k):] for k, v in TCLTK_DIRS.items() if rel.startswith(k))
            out[name] = src.read_bytes()
    if set(TCLTK.values()) - set(out) or not any(n.startswith("tkinter/") for n in out):
        raise SystemExit(f"{done} lacks part of tkinter: delete it and build again")
    return out


def stdlib_zip(data: bytes) -> bytes:
    """The embeddable stdlib zip without DROP_STDLIB, entries copied as they are."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            top = info.filename.split("/")[0]
            if top.removesuffix(".pyc") not in DROP_STDLIB:
                dst.writestr(info, src.read(info))
    return out.getvalue()


def build(cache: Path = CACHE) -> tuple[str, dict[str, bytes]]:
    """The runtime's id and its files (paths inside runtime/<id>/)."""
    name = f"python-{PYTHON}-embed-amd64.zip"
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(fetch(name, SOURCES[name], cache))) as z:
        for info in z.infolist():
            if not info.is_dir() and info.filename not in DROP_FILES:
                files[info.filename] = z.read(info)
    files[f"{TAG}.zip"] = stdlib_zip(files[f"{TAG}.zip"])
    files.update(tcltk_files(cache))
    files[f"{TAG}._pth"] = f"{TAG}.zip\n.\n..\\..\nimport site\n".encode()  # ..\.. is the program folder
    files["sitecustomize.py"] = (ROOT / "tools/boot.py").read_bytes()
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(f"{path}\0{hashlib.sha256(files[path]).hexdigest()}\n".encode())
    return f"{PYTHON}-{digest.hexdigest()[:10]}", files


def write(z: zipfile.ZipFile, name: str, data: bytes):
    info = zipfile.ZipInfo(name, STAMP)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    z.writestr(info, data, compresslevel=9)


def main() -> int:
    rid, files = build()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for path in sorted(files):
            write(z, path, files[path])
    print(f"runtime {rid}: {len(files)} files, {sum(map(len, files.values())) / 1e6:.1f} MB,"
          f" {len(out.getvalue()) / 1e6:.1f} MB zipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
