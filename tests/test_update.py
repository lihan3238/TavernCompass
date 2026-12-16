import hashlib
import importlib.util
import io
import json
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


def manifest(version: str, data: bytes, secret=SECRET, **over) -> dict:
    body = {"version": version, "file": f"TavernCompass-{version}.zip", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), "python": "3.12", **over}
    text = json.dumps(body)
    return {"body": text, "sig": ed25519.sign(secret, text.encode()).hex()}


def load_launcher(root: Path):
    loader = SourceFileLoader("tc_launcher", str(LAUNCHER))
    spec = importlib.util.spec_from_loader("tc_launcher", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.ROOT, mod.UPD = root, root / ".update"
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

    def test_versions_compare_as_numbers(self):
        self.assertLess(update.version_key("20261216.959"), update.version_key("20261216.1000"))
        self.assertLess(update.version_key("0"), update.version_key("20261216.0000"))
        self.assertEqual(update.version_key("dev"), (0,))


class UnpackTest(unittest.TestCase):
    def test_paths_stay_in_the_program_folder(self):
        for bad in ("../evil.py", "/etc/x", "C:/x", "evil.py", "taverncompass/../../x"):
            with zipfile.ZipFile(io.BytesIO(release_zip("1", {bad: "x"}))) as z, self.assertRaises(ValueError):
                update.check_zip(z)
        with zipfile.ZipFile(io.BytesIO(release_zip("1", {"guides/a.txt": "x"}))) as z:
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

            def fetch(url, limit, version):
                fetched.append(url)
                return m if url.endswith("latest.json") else data
            with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
                self.assertEqual(u.check(), "20261217.0100")
                self.assertEqual(fetched, ["https://bg.lihan3238.com/api/v2/release/latest.json",  # the public node first
                                           "https://bg.lihan3238.com/api/v2/release/TavernCompass-20261217.0100.zip"])
                self.assertEqual(update.Updater({}, root=root).ready, "20261217.0100")
                (root / ".update/bad").write_text("20261217.0100\n")
                self.assertIsNone(update.Updater({}, root=root).check())
                (root / "BUILD").write_text("20261218.0000")  # deployed past it
                self.assertIsNone(update.Updater({}, root=root).ready)
            (root / ".git").mkdir()
            self.assertFalse(update.Updater({}, root=root).enabled)
            self.assertFalse(update.Updater({"auto_update": False}, root=root).enabled)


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
        with mock.patch.object(Path, "rename", rename):
            self.assertIsNone(self.launcher.apply_staged())
        self.assertEqual((self.root / "taverncompass/app.py").read_text(), "# old\n")
        self.assertEqual((self.root / "BUILD").read_text(), "20261216.0000")
        self.assertEqual((self.root / ".update/ready").read_text(), "20261217.0100")
        self.assertTrue((self.root / ".update/20261217.0100/taverncompass/app.py").exists())


if __name__ == "__main__":
    unittest.main()
