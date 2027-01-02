import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

from taverncompass import update
from taverncompass.commons import ed25519

SECRET = bytes(range(32))
KEY = ed25519.public_key(SECRET).hex()
LAUNCHER = Path(__file__).resolve().parent.parent / "TavernCompass.pyw"


def release_zip(version: str, extra: dict | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("taverncompass/app.py", f"# {version}\n")
        z.writestr("TavernCompass.pyw", "# launcher\n")
        z.writestr("BUILD", version + "\n")
        for name, text in (extra or {}).items():
            z.writestr(name, text)
    return out.getvalue()


def full_zip(version: str, rid: str, pythonw: bytes = b"pythonw") -> bytes:
    """A full download: the program and runtime rid in TavernCompass/, and the boot."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        with zipfile.ZipFile(io.BytesIO(release_zip(version))) as prog:
            for name in prog.namelist():
                z.writestr("TavernCompass/" + name, prog.read(name))
        for name, data in {"pythonw.exe": pythonw, "python314.dll": b"dll", "vcruntime140.dll": b"vc",
                           "python314.zip": b"stdlib", "tkinter/__init__.py": b""}.items():
            z.writestr(f"TavernCompass/runtime/{rid}/{name}", data)
        z.writestr("TavernCompass/runtime/current", rid)
        z.writestr("TavernCompass/酒馆罗盘.exe", pythonw)
    return out.getvalue()


def manifest(version: str, data: bytes, secret=SECRET, full: bytes | None = None, rid: str | None = None,
             **over) -> dict:
    body = {"version": version, "file": f"TavernCompass-{version}-update.zip", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "python": "3.12", **over}
    if full is not None:
        body["full"] = {"file": f"TavernCompass-{version}.zip", "size": len(full),
                        "sha256": hashlib.sha256(full).hexdigest()}
        body["runtime"] = rid
    text = json.dumps(body)
    return {"body": text, "sig": ed25519.sign(secret, text.encode()).hex()}


def net_zip(network: bytes) -> tuple[bytes, dict]:
    """The zip of an advisor's network, and what a manifest says of it."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(update.NET, network)
    data, holds = out.getvalue(), hashlib.sha256(network).hexdigest()
    return data, {"file": f"TavernCompass-net-{holds[:12]}.zip", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "holds": holds}


def load_launcher(root: Path):
    loader = SourceFileLoader("tc_launcher", str(LAUNCHER))
    spec = importlib.util.spec_from_loader("tc_launcher", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.ROOT, mod.UPD, mod.RT = root, root / ".update", root / "runtime"
    return mod


class ManifestTest(unittest.TestCase):
    def test_only_a_release_key_signs_a_release(self):
        data = release_zip("20261217.0100")
        m = manifest("20261217.0100", data)
        self.assertEqual(update.manifest_body(m, keys=(KEY,))["version"], "20261217.0100")
        self.assertIsNone(update.manifest_body(m))  # the shipped key is not the test key
        forged = dict(m, body=m["body"].replace("20261217.0100", "20991231.0000"))
        self.assertIsNone(update.manifest_body(forged, keys=(KEY,)))
        self.assertIsNone(update.manifest_body(manifest("20261217.0100", data, secret=bytes(32)), keys=(KEY,)))
        self.assertIsNone(update.manifest_body({"body": "{}"}, keys=(KEY,)))
        self.assertIsNone(update.manifest_body(manifest("1", data, file="../x.zip"), keys=(KEY,)))

    def test_a_runtime_comes_with_the_full_download(self):
        data, full = release_zip("20261217.0100"), full_zip("20261217.0100", "3.14.11-abc")
        rel = update.manifest_body(manifest("20261217.0100", data, full=full, rid="3.14.11-abc"), keys=(KEY,))
        self.assertEqual((rel["runtime"], rel["full"]["size"]), ("3.14.11-abc", len(full)))
        for rid in ("..", "../x", "a/b", "a\\b", "", ".hidden"):  # it names a folder
            self.assertIsNone(update.manifest_body(manifest("1", data, full=full, rid=rid), keys=(KEY,)), rid)
        self.assertIsNone(update.manifest_body(manifest("1", data, runtime="3.14.11-abc"), keys=(KEY,)))  # no full
        broken = manifest("1", data, full=full, rid="x")
        body = json.loads(broken["body"])
        for bad in ({"file": "a/b.zip"}, {"size": update.MAX_FULL + 1}, {"sha256": "00"}):
            text = json.dumps(dict(body, full={**body["full"], **bad}))
            self.assertIsNone(update.manifest_body({"body": text, "sig": ed25519.sign(SECRET, text.encode()).hex()},
                                                   keys=(KEY,)), bad)

    def test_versions_compare_as_numbers(self):
        self.assertLess(update.version_key("20261216.959"), update.version_key("20261216.1000"))
        self.assertLess(update.version_key("0"), update.version_key("20261216.0000"))
        self.assertEqual(update.version_key("dev"), (0,))


class UnpackTest(unittest.TestCase):
    def test_paths_stay_in_the_program_folder(self):
        for bad in ("../evil.py", "/etc/x", "C:/x", "evil.py", "taverncompass/../../x"):
            with zipfile.ZipFile(io.BytesIO(release_zip("1", {bad: "x"}))) as z, self.assertRaises(ValueError):
                update.check_zip(z)
        with zipfile.ZipFile(io.BytesIO(release_zip("1", {"taverncompass/data/a.txt": "x"}))) as z:
            update.check_zip(z)

    def test_a_download_must_match_its_manifest(self):
        data = release_zip("20261217.0100")
        rel = update.manifest_body(manifest("20261217.0100", data), keys=(KEY,))
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                update.unpack(data + b"x", rel, Path(d))
            dest = update.unpack(data, rel, Path(d))
            self.assertEqual(update.current_version(dest), "20261217.0100")

    def test_updater_stages_a_newer_release_once(self):
        data = release_zip("20261217.0100")
        m = json.dumps(manifest("20261217.0100", data)).encode()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "BUILD").write_text("20261216.0000")
            u = update.Updater({}, root=root)
            fetched = []

            def fetch(url, limit, version, timeout=30):
                fetched.append(url)
                return m if url.endswith("latest.json") else data
            with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
                self.assertEqual(u.check(), "20261217.0100")
                self.assertEqual(fetched, ["https://bg.lihan3238.com/release/latest.json",  # the public node first
                                           "https://bg.lihan3238.com/release/TavernCompass-20261217.0100-update.zip"])
                self.assertEqual(update.Updater({}, root=root).ready, "20261217.0100")
                (root / ".update/bad").write_text("20261217.0100\n")
                self.assertIsNone(update.Updater({}, root=root).check())
                (root / "BUILD").write_text("20261218.0000")  # deployed past it
                self.assertIsNone(update.Updater({}, root=root).ready)
            (root / ".git").mkdir()
            self.assertFalse(update.Updater({}, root=root).enabled)
            self.assertFalse(update.Updater({"auto_update": False}, root=root).enabled)

    def test_a_newer_release_takes_the_place_of_one_that_waits(self):
        serve = {}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "BUILD").write_text("20261216.0000")

            def fetch(url, limit, version, timeout=30):
                return serve[url.rsplit("/", 1)[1]]

            def release(v):
                serve[f"TavernCompass-{v}-update.zip"] = release_zip(v)
                serve["latest.json"] = json.dumps(manifest(v, release_zip(v))).encode()
            with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
                release("20261217.0100")
                self.assertEqual(update.Updater({}, root=root).check(), "20261217.0100")
                self.assertIsNone(update.Updater({}, root=root).check())  # not again
                release("20261220.0100")
                u = update.Updater({}, root=root)
                self.assertEqual((u.ready, u.check(), u.ready), ("20261217.0100", "20261220.0100", "20261220.0100"))
            (root / "BUILD").write_text("20261220.0100")  # applied
            update.Updater({}, root=root).trial_passed()
            self.assertEqual([p.name for p in (root / ".update").iterdir() if p.is_dir()], [])


class NetworkUpdateTest(unittest.TestCase):
    """The advisor's network is many times the program: it is fetched when it is another one, and goes with its version."""
    V = "20261217.0100"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        (self.root / "BUILD").write_text("20261216.0000")
        self.data = release_zip(self.V)
        self.net, self.said = net_zip(b"new network")
        self.serve = {"latest.json": json.dumps(manifest(self.V, self.data, net=self.said)).encode(),
                      f"TavernCompass-{self.V}-update.zip": self.data, self.said["file"]: self.net}
        self.fetched = []

    def check(self):
        def fetch(url, limit, version, timeout=30):
            self.fetched.append(url.rsplit("/", 1)[1])
            return self.serve[url.rsplit("/", 1)[1]]
        u = update.Updater({"nodes": []}, root=self.root, runtimes=False)
        with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
            return u.check(), u.ready

    def test_another_network_comes_and_goes_with_its_version(self):
        (self.root / update.NET).write_bytes(b"old network")
        self.assertEqual(self.check(), (self.V, self.V))
        self.assertEqual((self.root / update.NET).read_bytes(), b"old network")  # in use until the next start
        launcher = load_launcher(self.root)
        self.assertEqual(launcher.apply_staged(), self.V)
        self.assertEqual((self.root / update.NET).read_bytes(), b"new network")
        self.assertEqual(launcher.roll_back(), self.V)
        self.assertEqual((self.root / update.NET).read_bytes(), b"old network")

    def test_the_same_network_is_not_fetched_again(self):
        (self.root / update.NET).write_bytes(b"new network")
        self.assertEqual(self.check()[0], self.V)
        self.assertEqual(self.fetched, ["latest.json", f"TavernCompass-{self.V}-update.zip"])

    def test_an_installed_version_still_gets_its_network(self):
        (self.root / "BUILD").write_text(self.V)  # and no network beside it
        self.assertEqual(self.check(), (self.V, self.V))  # the window starts again for it
        self.assertEqual(self.fetched, ["latest.json", self.said["file"]])
        self.assertEqual((self.root / update.NET).read_bytes(), b"new network")
        self.assertEqual(self.check(), (None, None))

    def test_no_version_without_its_network(self):
        self.serve[self.said["file"]] = net_zip(b"tampered")[0]
        self.assertEqual(self.check(), (None, None))
        self.assertFalse((self.root / ".update/ready").exists())
        for bad in ({"file": "../x"}, {"size": update.MAX_SIZE + 1}, {"holds": None}):
            self.assertIsNone(update.manifest_body(manifest(self.V, self.data, net={**self.said, **bad}), keys=(KEY,)), bad)


class RuntimeUpdateTest(unittest.TestCase):
    """On Windows a release also names the Python runtime it bundles; it comes in the full download."""
    V, RID = "20261217.0100", "3.14.11-abc"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "BUILD").write_text("20261216.0000")
        self.data, self.full = release_zip(self.V), full_zip(self.V, self.RID)
        self.serve = {"latest.json": json.dumps(manifest(self.V, self.data, full=self.full, rid=self.RID)).encode(),
                      f"TavernCompass-{self.V}-update.zip": self.data, f"TavernCompass-{self.V}.zip": self.full}
        self.fetched, self.smoked = [], []

    def tearDown(self):
        self.dir.cleanup()

    def check(self, smoke=None, runtimes=True):
        def fetch(url, limit, version, timeout=30):
            self.fetched.append(url.rsplit("/", 1)[1])
            return self.serve[url.rsplit("/", 1)[1]]

        def smoke_test(folder):
            self.smoked.append(folder.name)
            self.assertTrue((folder / "pythonw.exe").is_file())  # run where it is unpacked, beside its place
            return smoke
        u = update.Updater({"nodes": []}, root=self.root, runtimes=runtimes)
        with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)), \
                mock.patch.object(update, "smoke_test", smoke_test):
            return u.check(), u

    def test_a_new_runtime_comes_with_its_program(self):
        got, u = self.check()
        self.assertEqual(got, self.V)
        self.assertEqual(self.fetched, ["latest.json", f"TavernCompass-{self.V}.zip"])  # not the update as well
        self.assertEqual(self.smoked, [self.RID + ".tmp"])
        self.assertEqual((self.root / f"runtime/{self.RID}/pythonw.exe").read_bytes(), b"pythonw")
        self.assertEqual((self.root / "runtime/ready").read_text(), self.RID)
        self.assertFalse((self.root / f"runtime/{self.RID}.tmp").exists())
        self.assertEqual((self.root / ".update/ready").read_text(), self.V)
        self.assertEqual(sorted(p.name for p in (self.root / f".update/{self.V}").iterdir()),
                         ["BUILD", "TavernCompass.pyw", "taverncompass"])  # the program only
        self.assertEqual(update.Updater({}, root=self.root).ready, self.V)
        (self.root / ".update/ready").unlink()
        self.fetched.clear()
        self.assertEqual(self.check()[0], self.V)
        self.assertEqual(self.fetched, ["latest.json", f"TavernCompass-{self.V}-update.zip"])  # the runtime waits already

    def test_an_installed_version_still_gets_its_runtime(self):
        (self.root / "BUILD").write_text(self.V)  # updated by an overlay on a Python of its own
        got, u = self.check()
        self.assertEqual((got, u.ready), (self.RID, self.RID))
        self.assertFalse((self.root / ".update/ready").exists())
        self.assertEqual(update.Updater({}, root=self.root).ready, self.RID)  # the window restarts for it

    def test_a_node_that_lags_behind_brings_no_older_runtime(self):
        (self.root / "BUILD").write_text("20261218.0000")
        self.assertIsNone(self.check()[0])
        self.assertEqual(self.fetched, ["latest.json"])
        self.assertFalse((self.root / "runtime/ready").exists())

    def test_the_runtime_in_use_is_not_fetched_again(self):
        (self.root / f"runtime/{self.RID}").mkdir(parents=True)
        (self.root / f"runtime/{self.RID}/pythonw.exe").write_bytes(b"pythonw")
        (self.root / "runtime/current").write_text(self.RID)
        self.assertEqual(self.check()[0], self.V)
        self.assertEqual(self.fetched, ["latest.json", f"TavernCompass-{self.V}-update.zip"])
        self.assertEqual(self.smoked, [])

    def test_a_download_that_does_not_match_is_refused(self):
        self.serve[f"TavernCompass-{self.V}.zip"] = full_zip(self.V, self.RID, pythonw=b"tampered")
        self.assertIsNone(self.check()[0])
        self.assertEqual(self.smoked, [])
        self.assertFalse((self.root / f"runtime/{self.RID}").exists())
        self.assertFalse((self.root / f"runtime/{self.RID}.tmp").exists())
        self.assertFalse((self.root / "runtime/ready").exists())
        self.assertFalse((self.root / "runtime/bad").exists())  # another mirror may have the right one
        self.assertFalse((self.root / ".update/ready").exists())

    def test_a_runtime_that_does_not_run_is_never_fetched_again(self):
        got, u = self.check(smoke="exit 1: ImportError")
        self.assertEqual(got, self.V)  # the update still comes
        self.assertEqual(self.fetched[-1], f"TavernCompass-{self.V}-update.zip")
        self.assertEqual((self.root / "runtime/bad").read_text().split(), [self.RID])
        self.assertFalse((self.root / f"runtime/{self.RID}").exists())
        self.assertFalse((self.root / f"runtime/{self.RID}.tmp").exists())
        self.assertFalse((self.root / "runtime/ready").exists())
        self.fetched.clear()
        (self.root / ".update/ready").unlink()
        self.check()
        self.assertNotIn(f"TavernCompass-{self.V}.zip", self.fetched)

    def test_the_runtime_brings_a_python_new_enough(self):
        self.serve["latest.json"] = json.dumps(manifest(self.V, self.data, full=self.full, rid=self.RID,
                                                        python="99.0")).encode()
        self.assertIsNone(self.check(runtimes=False)[0])  # no runtime to bring (not Windows): too old
        self.assertEqual(self.check()[0], self.V)

    def test_a_trial_that_passes_keeps_both(self):
        (self.root / ".update").mkdir()
        (self.root / "runtime").mkdir()
        for p in (".update/trial", "runtime/trial"):
            (self.root / p).write_text("x")
        update.Updater({}, root=self.root).trial_passed()
        self.assertFalse((self.root / ".update/trial").exists() or (self.root / "runtime/trial").exists())


class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "taverncompass").mkdir()
        (self.root / "taverncompass/app.py").write_text("# old\n")
        (self.root / "BUILD").write_text("20261216.0000")
        (self.root / "bgsim.exe").write_text("old sim")
        new = self.root / ".update/20261217.0100"
        (new / "taverncompass").mkdir(parents=True)
        (new / "taverncompass/app.py").write_text("# new\n")
        (new / "BUILD").write_text("20261217.0100")
        (self.root / ".update/ready").write_text("20261217.0100")
        self.launcher = load_launcher(self.root)

    def tearDown(self):
        self.dir.cleanup()

    def test_apply_then_roll_back(self):
        self.assertEqual(self.launcher.apply_staged(), "20261217.0100")
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# new\n")
        self.assertEqual((self.root / "BUILD").read_text(), "20261217.0100")
        self.assertEqual((self.root / "bgsim.exe").read_text(), "old sim")  # not in this release: kept
        self.assertTrue((self.root / ".update/trial").exists())
        self.assertFalse((self.root / ".update/ready").exists())
        self.assertIsNone(self.launcher.apply_staged())

        self.assertEqual(self.launcher.roll_back(), "20261217.0100")
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# old\n")
        self.assertEqual((self.root / "BUILD").read_text(), "20261216.0000")
        self.assertEqual((self.root / ".update/bad").read_text().split(), ["20261217.0100"])
        self.assertFalse((self.root / ".update/trial").exists())

    def test_never_older_than_what_is_installed(self):
        (self.root / "BUILD").write_text("20261218.0000")  # deploy.sh put a newer build here
        self.assertIsNone(self.launcher.apply_staged())
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# old\n")

    def test_a_failed_move_changes_nothing(self):
        real = Path.rename
        calls = []

        def rename(p, target):
            calls.append(p)
            if len(calls) == 3:  # the second entry: after the first was swapped
                raise PermissionError("in use")
            return real(p, target)
        with mock.patch.object(Path, "rename", rename), self.assertRaises(OSError):
            self.launcher.apply_staged()
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# old\n")
        self.assertEqual((self.root / "BUILD").read_text(), "20261216.0000")
        self.assertEqual((self.root / ".update/ready").read_text(), "20261217.0100")
        self.assertTrue((self.root / ".update/20261217.0100/taverncompass/app.py").exists())
        self.assertFalse((self.root / ".update/moving").exists())

    def program(self):
        """What a start would run: each part's version."""
        return {n: (self.root / n).read_text() if (self.root / n).is_file() else None
                for n in ("taverncompass/app.py", "BUILD", "bgsim.exe", "TavernCompass.pyw")}

    def moves(self, do, upto: int = 1000) -> int:
        """Run `do`, with the power gone after that many changes to files; how many it made."""
        class Cut(BaseException):
            pass
        made = []

        def counted(real):
            def move(*a, **kw):
                if len(made) == upto:
                    raise Cut
                made.append(a)
                return real(*a, **kw)
            return move
        with mock.patch.object(Path, "rename", counted(Path.rename)), mock.patch("os.replace", counted(os.replace)), \
                mock.patch("shutil.copy2", counted(shutil.copy2)), mock.patch.object(Path, "write_text", counted(Path.write_text)), \
                mock.patch.object(Path, "unlink", counted(Path.unlink)):
            try:
                do()
            except Cut:
                pass
        return len(made)

    def test_a_power_cut_leaves_one_version_whole(self):
        """Wherever an update or a roll-back stops, and wherever mending it stops, the next start has the old or the new."""
        new = self.root / ".update/20261217.0100"
        (new / "bgsim.exe").write_text("new sim")
        (new / "TavernCompass.pyw").write_text("new launcher")
        (self.root / "TavernCompass.pyw").write_text("old launcher")
        old, v = self.program(), "20261217.0100"
        then = {"taverncompass/app.py": "# new\n", "BUILD": v, "bgsim.exe": "new sim", "TavernCompass.pyw": "new launcher"}

        def prepare():
            self.launcher.prepare(None, [], self.root)

        def back_to(folder):
            shutil.rmtree(self.root)
            shutil.copytree(folder, self.root)
        with tempfile.TemporaryDirectory() as d:
            start, tried = Path(d) / "start", Path(d) / "tried"
            shutil.copytree(self.root, start)
            self.launcher.apply_staged()
            shutil.copytree(self.root, tried)
            for begin, ends in ((start, then), (tried, old)):  # an update; a version that died on its trial
                back_to(begin)
                n = self.moves(prepare)
                self.assertEqual(self.program(), ends)
                self.assertGreater(n, 8)
                for first in range(n):
                    for second in (0, 1, 2, 4, 7, 1000):
                        back_to(begin)
                        self.assertEqual(self.moves(prepare, first), first)
                        self.assertIsNotNone(self.program()["TavernCompass.pyw"], first)  # something can start
                        self.moves(prepare, second)
                        prepare()
                        self.assertIn(self.program(), (old, then), (first, second))
                        self.assertFalse((self.root / ".update/moving").exists())

    def test_a_version_found_whole_after_a_power_cut_gets_its_trial(self):
        write = Path.write_text

        def cut(p, *a, **kw):
            if p.name == "trial":
                raise KeyboardInterrupt
            return write(p, *a, **kw)
        with mock.patch.object(Path, "write_text", cut), self.assertRaises(KeyboardInterrupt):
            self.launcher.apply_staged()
        self.launcher.prepare(None, [], self.root)
        self.assertEqual((self.root / "BUILD").read_text(), "20261217.0100")
        self.assertEqual((self.root / ".update/trial").read_text(), "20261217.0100")

    def test_one_restart_for_what_cannot_be_moved_in(self):
        u = update.Updater({}, root=self.root)
        self.assertTrue(u.due())
        with mock.patch.object(update, "restart"):
            u.restart()
        with mock.patch.object(Path, "rename", side_effect=PermissionError("in use")):
            self.launcher.prepare(None, [], self.root)
        self.assertIn("in use", (self.root / "update.log").read_text())
        u = update.Updater({}, root=self.root)
        self.assertEqual((u.ready, u.due()), ("20261217.0100", False))
        (self.root / ".update/20261218.0100").mkdir()
        (self.root / ".update/ready").write_text("20261218.0100")
        self.assertTrue(update.Updater({}, root=self.root).due())  # another one: tried once too


class RuntimeLauncherTest(unittest.TestCase):
    """Which runtime the launcher runs on, and the boot it keeps in step with it."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "taverncompass").mkdir()
        (self.root / "taverncompass/app.py").write_text("# app\n")
        (self.root / "BUILD").write_text("20261216.0000")
        self.a = self.runtime("A")
        (self.root / "runtime/current").write_text("A")
        self.launcher = load_launcher(self.root)

    def tearDown(self):
        self.dir.cleanup()

    def runtime(self, rid: str) -> str:
        d = self.root / "runtime" / rid
        d.mkdir(parents=True)
        for name in ("pythonw.exe", "python314.dll", "python3.dll", "vcruntime140.dll"):
            (d / name).write_bytes(f"{name} of {rid}".encode())
        return str(d / "pythonw.exe")

    def start(self, exe: str, came_from=None, back=None):
        with mock.patch.object(sys, "executable", exe):
            return self.launcher.runtime_start(came_from, back)

    def booted(self) -> str:
        """Which runtime the boot in the program folder starts."""
        exe = (self.root / "酒馆罗盘.exe").read_bytes().decode()
        self.assertEqual((self.root / "python314.dll").read_bytes().decode(), exe.replace("pythonw.exe", "python314.dll"))
        rid = exe.rsplit(" ", 1)[1]
        self.assertEqual((self.root / "python314._pth").read_text(), self.launcher.boot_pth(rid, "python314"))
        return rid

    def test_another_python_starts_again_on_the_runtime(self):
        self.assertEqual(self.start(sys.executable), self.a)
        with mock.patch.object(sys, "executable", "/their/pythonw.exe"), \
                mock.patch.object(self.launcher.subprocess, "Popen") as popen, self.assertRaises(SystemExit):
            self.launcher.prepare(None, ["--trace", "t.jsonl"], self.root)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[:4], [self.a, str(self.root / "TavernCompass.pyw"), "--trace", "t.jsonl"])
        self.assertEqual(argv[4:7], ["--from", "/their/pythonw.exe", "--after"])
        self.assertIsNone(self.start(self.a))  # there already
        self.assertEqual(self.booted(), "A")

    def test_a_staged_runtime_goes_in_use_on_trial_and_back_when_it_fails(self):
        self.assertIsNone(self.start(self.a))
        self.assertEqual(self.booted(), "A")
        b = self.runtime("B")
        (self.root / "runtime/ready").write_text("B")  # by update.py
        self.assertEqual(self.start(self.a), b)  # restarted by the overlay to apply it
        self.assertIsNone(self.start(b, came_from=self.a))
        self.assertEqual((self.root / "runtime/current").read_text(), "B")
        self.assertEqual((self.root / "runtime/trial").read_text(), self.a)
        self.assertFalse((self.root / "runtime/ready").exists())
        self.assertEqual(self.booted(), "B")
        self.assertTrue(Path(self.a).is_file())  # kept until B has passed its trial
        self.assertIsNone(self.start(b))

        self.assertEqual(self.launcher.roll_back_runtime(), ("B", self.a))
        self.assertEqual((self.root / "runtime/current").read_text(), "A")
        self.assertEqual((self.root / "runtime/bad").read_text().split(), ["B"])
        self.assertFalse((self.root / "runtime/trial").exists())
        self.assertEqual(self.start(b), self.a)
        self.assertIsNone(self.start(self.a))
        self.assertEqual(self.booted(), "A")
        self.assertFalse((self.root / "runtime/B").exists())
        self.runtime("B")
        (self.root / "runtime/ready").write_text("B")  # a bad runtime never goes in use again
        self.assertEqual(self.launcher.wanted_runtime(), "A")

    def test_a_start_after_both_died_on_trial_goes_back_to_both(self):
        b = self.runtime("B")
        (self.root / "runtime/ready").write_text("B")
        self.start(b, came_from=self.a)
        (self.root / ".update/previous/taverncompass").mkdir(parents=True)  # what apply_staged replaced
        (self.root / ".update/previous/taverncompass/app.py").write_text("# old\n")
        (self.root / ".update/previous/BUILD").write_text("20261215.0000")
        (self.root / ".update/trial").write_text("20261216.0000")
        with mock.patch.object(sys, "executable", b), mock.patch.object(self.launcher.subprocess, "Popen") as popen, \
                self.assertRaises(SystemExit):
            self.launcher.prepare(None, [], self.root)
        self.assertEqual(popen.call_args.args[0][0], self.a)
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# old\n")
        self.assertEqual((self.root / ".update/bad").read_text().split(), ["20261216.0000"])
        self.assertFalse((self.root / "runtime/bad").exists())  # the new version takes the blame
        self.assertEqual((self.root / "runtime/current").read_text(), "A")

    def test_a_new_version_on_trial_too_takes_the_blame(self):
        b = self.runtime("B")
        (self.root / "runtime/ready").write_text("B")
        self.start(b, came_from=self.a)
        self.assertEqual(self.launcher.roll_back_runtime(blame=False), ("B", self.a))
        self.assertFalse((self.root / "runtime/bad").exists())

    def test_a_runtime_that_passed_its_trial_replaces_the_old_one(self):
        b = self.runtime("B")
        (self.root / "runtime/ready").write_text("B")
        (self.root / "runtime/A.tmp").mkdir()  # a download cut short
        self.start(b, came_from=self.a)
        (self.root / "runtime/trial").unlink()  # update.Updater.trial_passed
        self.assertIsNone(self.start(b))
        self.assertEqual(sorted(p.name for p in (self.root / "runtime").iterdir()), ["B", "current"])

    def test_from_a_python_of_their_own_and_back(self):
        """An install from before the runtime: update.py fetched one; if it fails, back to theirs."""
        (self.root / "runtime/current").unlink()
        shutil.rmtree(self.root / "runtime/A")
        b = self.runtime("B")
        (self.root / "runtime/ready").write_text("B")
        theirs = sys.executable  # a file that exists
        self.assertEqual(self.start(theirs), b)
        self.assertIsNone(self.start(b, came_from=theirs))
        self.assertEqual((self.root / "runtime/trial").read_text(), theirs)
        self.assertEqual(self.booted(), "B")
        failed, back = self.launcher.roll_back_runtime()
        self.assertEqual((failed, back), ("B", theirs))
        self.assertFalse((self.root / "runtime/current").exists())
        self.assertEqual(self.start(b, back=back), theirs)
        self.assertIsNone(self.start(theirs))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["BUILD", "runtime", "taverncompass"])  # no boot
        self.assertEqual(sorted(p.name for p in (self.root / "runtime").iterdir()), ["bad"])

    def test_the_boot_follows_a_new_python_version(self):
        (self.root / "python313.dll").write_bytes(b"old")
        (self.root / "python313._pth").write_text("old")
        self.start(self.a)
        self.assertEqual(sorted(p.name for p in self.root.glob("python3*")), ["python314._pth", "python314.dll"])

    def test_the_boot_runs_the_way_tools_runtime_builds_it(self):
        sys.path.insert(0, str(LAUNCHER.parent / "tools"))
        try:
            import runtime
        finally:
            sys.path.remove(str(LAUNCHER.parent / "tools"))
        self.assertEqual(runtime.boot_pth("3.14.11-abc"), self.launcher.boot_pth("3.14.11-abc", runtime.TAG))
        self.assertEqual(runtime.BOOT_EXE, self.launcher.BOOT)


if __name__ == "__main__":
    unittest.main()
