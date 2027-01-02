#!/usr/bin/env python3
"""Build TavernCompass.app, the download for Macs with Apple silicon, on Linux.

  tools/macapp.py OUT       build it from the working tree into OUT/TavernCompass.app, to try it

  TavernCompass.app/Contents/
    MacOS/TavernCompass     the Python interpreter itself, so the app is one program with a name and an icon of its own
    lib/                    its standard library, as .pyc: nothing is ever written into the signed app
    Resources/program/      the program and the simulator, which tools/macboot.py puts in the player's Library

Python is a python-build-standalone build (python.org has none that can be moved), less what the overlay never imports
(tests/test_mac.py). The app is signed ad hoc, by rcodesign: Apple silicon runs nothing unsigned, and a certificate
Apple would vouch for costs a yearly membership, so the player allows the app once (docs/manual.md). Both downloads are
checked against the hashes pinned here and cached in ~/.cache/taverncompass/macapp/. The .pyc are made by a Python of
the same version on this machine, which uv finds (uv python install 3.14). tools/macapp.icns is the site's
favicon.svg on a rounded square.
The simulator is cross-compiled with Rust's own linker, which needs only the names of the system's libraries (STUB).
"""
from __future__ import annotations

import io
import os
import pickle
import plistlib
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import runtime  # noqa: E402

APP = "TavernCompass.app"
EXE = "Contents/MacOS/TavernCompass"
PROGRAM = "Contents/Resources/program/"
BUNDLE_ID = "io.github.lihan3238.taverncompass"  # TavernCompass.pyw's
PYTHON, BUILD = "3.14.11", "20261215"
PBS = (f"https://github.com/astral-sh/python-build-standalone/releases/download/{BUILD}/"
       f"cpython-{PYTHON}+{BUILD}-aarch64-apple-darwin-install_only_stripped.tar.gz",
       "31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c")
RCODESIGN = ("https://github.com/indygreg/apple-platform-rs/releases/download/apple-codesign%2F0.29.0/"
             "apple-codesign-0.29.0-x86_64-unknown-linux-musl.tar.gz",
             "dbe85cedd8ee4217b64e9a0e4c2aef92ab8bcaaa41f20bde99781ff02e600002")
CACHE = runtime.CACHE.parent / "macapp"
LIB = "lib/python" + ".".join(PYTHON.split(".")[:2]) + "/"
KEEP = (LIB, "lib/tcl9", "lib/tk9", "lib/libtcl9")  # of the Python build; tcl9* and tk9* are Tcl's and Tk's scripts
DROP = {"site-packages", "test", "lib-dynload/_xxtestfuzz", "lib-dynload/xxsubtype", *runtime.DROP_STDLIB,
        *(f"lib-dynload/{n}" for n in ("_curses", "_curses_panel", "_dbm", "_decimal", "_multiprocessing", "_posixshmem",
                                       "_remote_debugging", "_zoneinfo", "_lsprof", "readline"))}
TARGET = "aarch64-apple-darwin"
SIM = ROOT / f"sim/target/{TARGET}/release/bgsim"
MACOS = "12.0"  # Hearthstone's own minimum
STUB = """--- !tapi-tbd
tbd-version: 4
targets: [ arm64-macos ]
install-name: '/usr/lib/libSystem.B.dylib'
exports:
  - targets: [ arm64-macos ]
    symbols: [ dyld_stub_binder ]
...
"""


def build_sim():
    """Cross-compile sim/ (rustup target add aarch64-apple-darwin, which rust-toolchain.toml asks for)."""
    rustc = subprocess.run(["rustc", "--print", "sysroot"], cwd=ROOT / "sim", check=True, capture_output=True, text=True)
    lld = Path(rustc.stdout.strip()) / "lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld"
    with tempfile.TemporaryDirectory() as d:
        for name in ("libSystem.tbd", "libc.tbd", "libm.tbd"):
            (Path(d) / name).write_text(STUB)
        prefix = "CARGO_TARGET_" + TARGET.upper().replace("-", "_")
        env = {**os.environ, "SDKROOT": d, "MACOSX_DEPLOYMENT_TARGET": MACOS, prefix + "_LINKER": str(lld),
               prefix + "_RUSTFLAGS": f"-Clinker-flavor=ld64.lld -Clink-arg=-L{d} -Clink-arg=-undefined -Clink-arg=dynamic_lookup"}
        subprocess.run(["cargo", "build", "--release", "--target", TARGET], cwd=ROOT / "sim", env=env, check=True)


def python_files(cache: Path = CACHE) -> dict[str, bytes]:
    """The app's Python by path under Contents/, its modules compiled."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(runtime.fetch(*PBS, cache))) as t:
        for m in t:
            name = m.name.removeprefix("python/")
            if m.isfile() and name == "bin/python" + LIB.removeprefix("lib/python").rstrip("/"):
                files["MacOS/TavernCompass"] = t.extractfile(m).read()
            elif m.isfile() and name.startswith(KEEP) and not dropped(name):
                files[name] = t.extractfile(m).read()
    files[LIB + "sitecustomize.py"] = (ROOT / "tools/macboot.py").read_bytes()
    return compiled(files)


def dropped(name: str) -> bool:
    if not name.startswith(LIB):
        return False
    parts = name.removeprefix(LIB).split("/")
    first = parts[0].removesuffix(".py")
    return (first in DROP or first.startswith(("config-", "_sysconfig")) or "__pycache__" in parts
            or parts[0] == "lib-dynload" and "lib-dynload/" + parts[-1].split(".")[0] in DROP)


def compiled(files: dict[str, bytes]) -> dict[str, bytes]:
    """The files with each module as the .pyc that stands in for it (without its source it is never written again)."""
    minor = PYTHON.rsplit(".", 1)[0]
    python = subprocess.run(["uv", "python", "find", minor], check=True, capture_output=True, text=True).stdout.strip()
    code = ("import importlib._bootstrap_external as b, pickle, sys\n"
            "names = pickle.load(sys.stdin.buffer)\n"
            f"assert sys.version_info[:2] == ({minor.replace('.', ', ')})\n"
            f"pyc = lambda n, d: bytes(b._code_to_timestamp_pyc(compile(d, n.removeprefix({LIB!r}), 'exec', dont_inherit=True)))\n"
            "pickle.dump({n + 'c': pyc(n, d) for n, d in names.items()}, sys.stdout.buffer)")
    modules = {n: b for n, b in files.items() if n.endswith(".py")}
    done = subprocess.run([python, "-I", "-W", "ignore", "-c", code], input=pickle.dumps(modules), check=True, stdout=subprocess.PIPE)
    return {**{n: b for n, b in files.items() if n not in modules}, **pickle.loads(done.stdout)}


def plist(version: str) -> bytes:
    return plistlib.dumps({
        "CFBundleIdentifier": BUNDLE_ID, "CFBundleName": "TavernCompass", "CFBundleDisplayName": "TavernCompass",
        "CFBundleExecutable": EXE.rsplit("/", 1)[1], "CFBundlePackageType": "APPL", "CFBundleIconFile": "TavernCompass",
        "CFBundleShortVersionString": version, "CFBundleVersion": version, "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleDevelopmentRegion": "en", "CFBundleLocalizations": ["en", "zh-Hans"], "LSHasLocalizedDisplayName": True,
        "LSMinimumSystemVersion": MACOS, "LSUIElement": True, "NSHighResolutionCapable": True})


def build(prog: dict[str, bytes], version: str, cache: Path = CACHE) -> dict[str, bytes]:
    """The signed app's files by path (inside TavernCompass.app/), around the program's files."""
    files = {"Contents/" + p: b for p, b in python_files(cache).items()}
    files.update({PROGRAM + p: b for p, b in prog.items()})
    files["Contents/Info.plist"] = plist(version)
    files["Contents/Resources/TavernCompass.icns"] = (ROOT / "tools/macapp.icns").read_bytes()
    files["Contents/Resources/zh-Hans.lproj/InfoPlist.strings"] = 'CFBundleDisplayName = "酒馆罗盘";\n'.encode()
    files["Contents/Resources/en.lproj/InfoPlist.strings"] = b'CFBundleDisplayName = "TavernCompass";\n'
    with tempfile.TemporaryDirectory() as d:
        app = Path(d) / APP
        write(app, files)
        with tarfile.open(fileobj=io.BytesIO(runtime.fetch(*RCODESIGN, cache))) as t:
            m = next(m for m in t if m.name.endswith("/rcodesign"))
            (Path(d) / "rcodesign").write_bytes(t.extractfile(m).read())
        (Path(d) / "rcodesign").chmod(0o755)
        r = subprocess.run([str(Path(d) / "rcodesign"), "sign", str(app)], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("rcodesign failed:\n" + r.stderr[-2000:])
        return {p.relative_to(app).as_posix(): p.read_bytes() for p in sorted(app.rglob("*")) if p.is_file()}


def runs(name: str) -> bool:
    """Whether a file of the app or of the Mac update is a program (or a library), which zips must say."""
    return name.endswith((EXE, ".so", ".dylib")) or name.rsplit("/", 1)[-1] == "bgsim"


def write(folder: Path, files: dict[str, bytes]):
    for name, data in files.items():
        p = folder / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o755 if runs(name) else 0o644)


def main() -> int:
    import release
    out = Path(sys.argv[1]) / APP
    if out.exists():
        raise SystemExit(f"{out} is there already")
    build_sim()
    listed = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard", *release.FILES], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout.split("\0")
    version = release.time.strftime("%Y%m%d.%H%M", release.time.gmtime())
    prog = {p: (ROOT / p).read_bytes() for p in listed if (ROOT / p).is_file()}
    prog = release.mac_program({**prog, "BUILD": version.encode()})
    if release.NET.is_file():
        prog[release.NET.name] = release.NET.read_bytes()
    files = build(prog, version)
    write(out, files)
    print(f"{out}: {version}, {len(files)} files, {sum(map(len, files.values())) / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
