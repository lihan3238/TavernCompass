"""The Windows runtime releases bundle (tools/runtime.py) and its double-click start (tools/boot.py)."""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import runtime  # noqa: E402

from taverncompass import update  # noqa: E402


def imported(paths) -> set[str]:
    """Every top-level module the files import, wherever the import is."""
    out = set()
    for p in paths:
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Import):
                out |= {a.name.split(".")[0] for a in n.names}
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                out.add(n.module.split(".")[0])
    return out


def broken(names, dropped) -> dict[str, str]:
    """Which of the modules cannot be imported without the dropped ones, and for want of which: also those that only a module
    they import needs. Modules of other systems are not looked at."""
    code = ("import importlib, json, sys\n"
            "names, dropped = json.load(sys.stdin)\n"
            "sys.modules.update(dict.fromkeys(dropped))\n"  # None: importing it fails
            "out = {}\n"
            "for n in names:\n"
            "    try: importlib.import_module(n)\n"
            "    except ImportError as e:\n"
            "        if (e.name or '').split('.')[0] in dropped: out[n] = e.name\n"
            "print(json.dumps(out))")
    own = {"taverncompass", "TavernCompass"}
    r = subprocess.run([sys.executable, "-I", "-c", code], input=json.dumps([sorted(set(names) - own), sorted(dropped)]),
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


class RuntimeTest(unittest.TestCase):
    def test_nothing_the_program_imports_is_dropped(self):
        files = [*(ROOT / "taverncompass").rglob("*.py"), ROOT / "TavernCompass.pyw", ROOT / "tools/boot.py"]
        names = imported(files) | {m.strip().split(".")[0] for m in update.SMOKE.split(";")[0][len("import "):].split(",")}
        self.assertIn("tkinter", names)
        self.assertFalse(names & runtime.DROP_STDLIB)
        self.assertFalse(({f"{n}.pyd" for n in names} | {f"_{n}.pyd" for n in names}) & runtime.DROP_FILES)
        dropped = runtime.DROP_STDLIB | {f.removesuffix(".pyd") for f in runtime.DROP_FILES if f.endswith(".pyd")}
        self.assertEqual(broken(names, dropped), {})
        self.assertEqual(broken({"statistics", "json"}, dropped), {"statistics": "decimal"})

    def test_the_boot_names_the_runtime_it_starts(self):
        files = {"pythonw.exe": b"w", "python314.dll": b"d", "vcruntime140.dll": b"v"}
        boot = runtime.boot_files("3.14.11-abc", files, "python314")
        self.assertEqual(sorted(boot), sorted([runtime.BOOT_EXE, "python314.dll", "vcruntime140.dll", "python314._pth"]))
        self.assertEqual(boot["python314._pth"].decode().splitlines(),
                         ["runtime\\3.14.11-abc\\python314.zip", "runtime\\3.14.11-abc", "import site"])
        self.assertRegex("3.14.11-abc", update.RUNTIME_ID)


class BootTest(unittest.TestCase):
    """tools/boot.py, the runtime's sitecustomize.py: a double-clicked 酒馆罗盘.exe starts the launcher."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.rt = self.root / "runtime" / "3.14.11-abc"
        self.rt.mkdir(parents=True)
        self.hook = self.rt / "sitecustomize.py"
        shutil.copyfile(ROOT / "tools/boot.py", self.hook)
        (self.root / "TavernCompass.pyw").write_text("")

    def tearDown(self):
        self.dir.cleanup()

    def run_hook(self, exe: str, argv: list[str]):
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "executable", exe), \
                mock.patch("subprocess.Popen") as popen, mock.patch("os._exit", side_effect=SystemExit) as end:
            try:  # as site imports it (runpy would set sys.argv[0])
                exec(compile(self.hook.read_text(encoding="utf-8"), str(self.hook), "exec"),
                     {"__file__": str(self.hook), "__name__": "sitecustomize"})
            except SystemExit:
                pass
        return popen, end

    def test_double_clicked_it_starts_the_launcher(self):
        popen, end = self.run_hook(str(self.root / "酒馆罗盘.exe"), [""])
        self.assertEqual(popen.call_args.args[0], [os.path.join(str(self.rt), "pythonw.exe"),
                                                   os.path.join(str(self.root), "TavernCompass.pyw"),
                                                   "--after", str(os.getpid())])
        self.assertEqual(popen.call_args.kwargs["cwd"], str(self.root))
        end.assert_called_once_with(0)

    def test_anything_else_runs_as_usual(self):
        for exe, argv in ((str(self.rt / "python.exe"), [""]),  # the console
                          (str(self.rt / "pythonw.exe"), ["TavernCompass.pyw"]), (str(self.rt / "pythonw.exe"), ["-c"])):
            popen, end = self.run_hook(exe, argv)
            popen.assert_not_called()
            end.assert_not_called()
        (self.root / "TavernCompass.pyw").unlink()  # a runtime used for something else
        popen, end = self.run_hook(str(self.root / "酒馆罗盘.exe"), [""])
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
