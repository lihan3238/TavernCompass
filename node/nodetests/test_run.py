"""The launcher (node/run.py) with stand-in programs: a `uvicorn` that answers, or does not."""
import importlib.util
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from taverncompass import update

spec = importlib.util.spec_from_file_location("compassnode_run", Path(__file__).resolve().parents[1] / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)

SERVER = """
import http.server, os, pathlib, sqlite3, sys
with sqlite3.connect(os.environ["COMPASSNODE_DB"]) as c:
    c.execute("PRAGMA user_version = %d"); c.execute("CREATE TABLE IF NOT EXISTS items (x)")
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"version": "%s"}')
    def log_message(self, *a): pass
http.server.HTTPServer.allow_reuse_address = True
http.server.HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
"""
CONVERT = """
import sqlite3, sys
assert sys.argv[1] == "convert"
with sqlite3.connect(sys.argv[3]) as c:
    c.execute("PRAGMA user_version = %d"); c.execute("CREATE TABLE converted (x)")
"""


def program(at: Path, version: str, fmt: int = 3, server: str | None = None) -> Path:
    for path, text in {"BUILD": version, "taverncompass/__init__.py": "", "taverncompass/commons/__init__.py": "",
                       "taverncompass/commons/store.py": f"FORMAT = {fmt}", "node/compassnode/__init__.py": "",
                       "node/compassnode/__main__.py": CONVERT % fmt, "node/compassnode/app.py": "", "node/requirements.txt": "x==1\n",
                       "uvicorn.py": SERVER % (fmt, version) if server is None else server}.items():
        (at / path).parent.mkdir(parents=True, exist_ok=True)
        (at / path).write_text(text)
    return at


class RunTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.image = program(self.dir / "image", "20260101.0000")
        (self.dir / "data").mkdir()
        self.db = self.dir / "data/node.sqlite"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.runner = run.Runner(["--port", str(self.port)], self.db, self.image, trial=10, settled=0.6)
        self.said = []
        self.runner.say = self.said.append
        self.thread = threading.Thread(target=self.runner.run, daemon=True)
        self.addCleanup(lambda: self.thread.ident and self.thread.join(10))
        self.addCleanup(self.runner.stop)

    def version(self):
        try:
            with run.urllib.request.build_opener(run.urllib.request.ProxyHandler({})).open(self.runner.url, timeout=2) as r:
                return json.load(r)["version"]
        except OSError:
            return None

    def until(self, what, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if what():
                return
            time.sleep(0.05)
        self.fail(f"not within {timeout} s; {self.said}")

    def quit_for(self, version, **kw):
        """As the mirror does: the new program is there, and the running one quits."""
        program(self.runner.programs / version, version, **kw)
        self.runner.child.terminate()

    def test_a_newer_program_takes_over_and_nothing_is_kept_for_going_back(self):
        self.thread.start()
        self.until(lambda: self.version() == "20260101.0000")
        self.quit_for("20260201.0000", fmt=4)
        self.until(lambda: self.version() == "20260201.0000")
        self.assertEqual((self.runner.programs / "current").resolve().name, "20260201.0000")
        self.until(lambda: self.runner.good() == "20260201.0000")
        self.until(lambda: not self.runner.before.exists())
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM converted").fetchone(), (0,), "the new file is in use")
        self.quit_for("20260301.0000", fmt=4)
        self.until(lambda: self.runner.good() == "20260301.0000")
        self.until(lambda: not (self.runner.programs / "20260201.0000").exists())

    def test_one_that_fails_gives_way_to_the_one_before(self):
        self.thread.start()
        self.until(lambda: self.version() == "20260101.0000")
        self.quit_for("20260201.0000", fmt=4, server="raise SystemExit(3)")
        self.until(lambda: self.runner.bad() == {"20260201.0000"} and self.version() == "20260101.0000")
        self.assertEqual(run.format_of(self.db), 3, "with the database it had")
        self.assertFalse(self.runner.before.exists())
        self.assertFalse((self.runner.programs / "20260201.0000").exists())

    def test_one_that_cannot_convert_the_database_changes_nothing(self):
        self.thread.start()
        self.until(lambda: self.version() == "20260101.0000")
        bad = program(self.runner.programs / "20260201.0000", "20260201.0000", fmt=4)
        (bad / "node/compassnode/__main__.py").write_text("raise SystemExit(2)")
        self.runner.child.terminate()
        self.until(lambda: self.runner.bad() == {"20260201.0000"} and self.version() == "20260101.0000")
        self.assertEqual(run.format_of(self.db), 3)

    def test_a_change_of_files_cut_short_is_taken_back(self):
        """The computer stopped after the old database was put aside and before the new one was in place."""
        with sqlite3.connect(self.runner.before) as c:
            c.execute("PRAGMA user_version = 3")
            c.execute("CREATE TABLE items (x)")
            c.execute("INSERT INTO items VALUES (7)")
        self.thread.start()
        self.until(lambda: self.version() == "20260101.0000")
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT x FROM items").fetchall(), [(7,)])

    def test_a_release_is_unpacked_once_it_is_newer(self):
        import hashlib
        import io
        import zipfile

        from compassnode.release import Mirror
        from tests.test_update import KEY, manifest, release_zip
        version, src = "20260201.0000", program(self.dir / "src", "20260201.0000")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for p in src.rglob("*"):
                if p.is_file() and p.name != "uvicorn.py":
                    z.write(p, p.relative_to(src).as_posix())
        data = out.getvalue()
        node = {"file": f"TavernCompass-{version}-node.zip", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "python": "3.12"}
        mirror = Mirror(self.dir / "release")
        mirror.dir.mkdir()
        (mirror.dir / node["file"]).write_bytes(data)
        (mirror.dir / "latest.json").write_text(json.dumps(manifest(version, release_zip(version), node=node)))
        programs = self.runner.programs
        with mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
            with mock.patch.object(update, "current_version", lambda root=None, real=update.current_version: real(root) if root else version):
                self.assertIsNone(mirror.stage(programs, self.image), "the one running")
            self.assertEqual(mirror.stage(programs, self.image), version)
            self.assertEqual(self.runner.candidates(), [programs / version, self.image])
            (programs / "bad").write_text(version + "\n")
            self.assertIsNone(mirror.stage(programs, self.image), "it failed here")
        self.assertEqual(self.runner.candidates(), [self.image])


if __name__ == "__main__":
    unittest.main()
