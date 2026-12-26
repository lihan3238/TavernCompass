"""Runs a community node, and keeps it on the newest release: the container's one command (Dockerfile).

  python node/run.py [uvicorn's options, e.g. --host 0.0.0.0 --port 8000]

The node looks for signed releases itself (compassnode/release.py) and unpacks a newer one into
programs/<version>/ beside its database; then it quits, and this starts that one. The program that came with
the image is the first of them: whichever is newest runs.

A new program is on trial. If it does not answer within TRIAL seconds, or quits within SETTLED, its version goes
into programs/bad, its files are deleted and the one before runs again. When it keeps its database in another
format, it first writes a new file from the old one (`python -m compassnode convert OLD NEW`); the old file stays
as <database>.before, and comes back with the program before. Once the new one has run for SETTLED seconds, its
version is written into programs/good, and what was kept for going back is deleted: the old file and the older
programs.
programs/current links to the program running, for the owner's commands (PYTHONPATH in the Dockerfile).

Standard library only, and nothing of the package: it must start whatever is in the volume.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

IMAGE = Path(__file__).resolve().parent.parent
TRIAL, SETTLED = 120, 3600
FORMAT = "from taverncompass.commons.store import FORMAT; print(FORMAT)"


def key(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in version.split("."))


def version_of(program: Path) -> str:
    try:
        return (program / "BUILD").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


def format_of(db: Path) -> int | None:
    """The format of a database file; None: there is none yet, or nothing in it."""
    if not db.exists():
        return None
    c = sqlite3.connect(db)
    try:
        if c.execute("SELECT 1 FROM sqlite_master").fetchone():
            return c.execute("PRAGMA user_version").fetchone()[0]
        return None
    finally:
        c.close()


def move(db: Path, to: Path) -> None:
    for end in ("", "-wal", "-shm"):
        Path(f"{to}{end}").unlink(missing_ok=True)
        if Path(f"{db}{end}").exists():
            os.replace(f"{db}{end}", f"{to}{end}")


class Runner:
    def __init__(self, args: list[str], db: Path, image: Path = IMAGE, trial: float = TRIAL, settled: float = SETTLED):
        self.args, self.db, self.image, self.trial, self.settled = args, db, image, trial, settled
        self.before = Path(f"{db}.before")
        self.programs = db.parent / "programs"
        port = args[args.index("--port") + 1] if "--port" in args else "8000"
        self.url = f"http://127.0.0.1:{port}/healthz"
        self.child: subprocess.Popen | None = None
        self.stopping = False

    def say(self, what: str) -> None:
        print(f"run.py: {what}", flush=True)

    def bad(self) -> set[str]:
        try:
            return set((self.programs / "bad").read_text(encoding="utf-8").split())
        except OSError:
            return set()

    def candidates(self) -> list[Path]:
        """The programs that can run, newest first; the image's own always can."""
        bad, own = self.bad(), key(version_of(self.image))
        kept = [p for p in self.programs.glob("*/") if version_of(p) == p.name and p.name not in bad and key(p.name) > own]
        return sorted(kept, key=lambda p: key(p.name), reverse=True) + [self.image]

    def environ(self, program: Path) -> dict:
        path = [program / "site", program, program / "node"]
        return {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, path)), "COMPASSNODE_DB": str(self.db),
                "COMPASSNODE_PROGRAMS": str(self.programs), "COMPASSNODE_IMAGE": str(self.image)}

    def convert(self, program: Path) -> bool:
        """The database in the format of `program`, the old file kept."""
        had = format_of(self.db)
        own = {"cwd": program, "env": self.environ(program)}  # Python looks for modules in the working directory first
        want = subprocess.run([sys.executable, "-c", FORMAT], capture_output=True, text=True, **own)
        if want.returncode:
            self.say(want.stderr.strip()[-500:])
            return False
        if had is None or had == int(want.stdout):
            return True
        new = Path(f"{self.db}.new")
        for end in ("", "-wal", "-shm"):
            Path(f"{new}{end}").unlink(missing_ok=True)
        self.say(f"database from format {had} to {want.stdout.strip()}")
        if subprocess.run([sys.executable, "-m", "compassnode", "convert", str(self.db), str(new)], **own).returncode \
                or format_of(new) != int(want.stdout):
            return False
        move(self.db, self.before)
        move(new, self.db)
        return True

    def answers(self) -> bool:
        """Whether the child answers within the trial."""
        until = time.monotonic() + self.trial
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() < until and self.child.poll() is None and not self.stopping:
            try:
                with opener.open(self.url, timeout=5) as r:
                    json.load(r)
                    return True
            except (OSError, ValueError):
                time.sleep(0.5)
        return False

    def stop(self, *_) -> None:
        self.stopping = True
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()

    def link(self, program: Path) -> None:
        self.programs.mkdir(exist_ok=True)
        current = self.programs / "current"
        current.unlink(missing_ok=True)
        current.symlink_to(program, target_is_directory=True)

    def settle(self, program: Path) -> None:
        """It stays: nothing is kept for going back."""
        (self.programs / "good").write_text(version_of(program), encoding="utf-8")
        for end in ("", "-wal", "-shm"):
            Path(f"{self.before}{end}").unlink(missing_ok=True)
        for p in self.programs.glob("*/"):
            if not p.is_symlink() and key(p.name.removesuffix(".tmp")) < key(version_of(program)):
                shutil.rmtree(p, ignore_errors=True)

    def good(self) -> str:
        try:
            return (self.programs / "good").read_text(encoding="utf-8")
        except OSError:
            return ""

    def serve(self, program: Path) -> int | None:
        """Run a program until it quits: its exit code; None: it failed its trial."""
        known = version_of(program) == self.good()
        started = time.monotonic()
        if not self.convert(program):
            return None
        self.link(program)
        self.say(f"starting {version_of(program)}")
        self.child = subprocess.Popen([sys.executable, "-m", "uvicorn", "compassnode.app:app", *self.args],
                                      cwd=program, env=self.environ(program))
        if not self.answers() and not self.stopping:
            self.child.kill()
            return self.child.wait() if self.candidates()[0] != program else None  # it quit for a newer one at once
        if self.stopping:
            self.stop()
        try:
            code = self.child.wait(None if known else self.settled)
        except subprocess.TimeoutExpired:
            self.settle(program)
            code = self.child.wait()
            known = True
        newer = self.candidates()[0] != program  # it quit for that one, which is no failure
        self.say(f"it ran for {time.monotonic() - started:.0f} s")
        return code if known or newer or self.stopping else None

    def run(self) -> int:
        while True:
            if not self.db.exists():  # stopped while a converted file was taking its place
                for end in ("", "-wal", "-shm"):
                    if Path(f"{self.before}{end}").exists():
                        os.replace(f"{self.before}{end}", f"{self.db}{end}")
            program, had = self.candidates()[0], format_of(self.db)
            version = version_of(program)
            code = self.serve(program)
            if self.stopping:
                return 0
            if code is not None:
                if self.candidates()[0] != program:
                    continue
                return code or 1
            if program == self.image or version == self.good():
                return 1  # nothing to go back to: the container starts again
            self.say(f"{version} failed: back to the one before")
            self.programs.mkdir(exist_ok=True)
            with open(self.programs / "bad", "a", encoding="utf-8") as f:
                f.write(version + "\n")
            shutil.rmtree(program, ignore_errors=True)
            if format_of(self.db) != had:
                move(self.before, self.db)


def main() -> int:
    db = Path(os.environ.get("COMPASSNODE_DB", "compassnode.sqlite")).resolve()
    runner = Runner(sys.argv[1:], db)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, runner.stop)
    return runner.run()


if __name__ == "__main__":
    sys.exit(main())
