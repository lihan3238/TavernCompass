import argparse
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PATH = Path(__file__).parent.parent / "ai/tcai/run.py"
spec = importlib.util.spec_from_file_location("training_run", PATH)  # by its path: tcai itself needs PyTorch
training_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(training_run)


def begin(*argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--init")
    ap.add_argument("--ref")
    ap.add_argument("--win", type=float, default=0.0)
    ap.add_argument("--iterations", type=int, default=0)
    ap.add_argument("--tactics", type=json.loads, default={})
    return training_run.begin(ap, [str(a) for a in argv])


class TrainingRun(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.addCleanup(self.release)
        self.dir = Path(d.name)
        self.net = self.dir / "start.pt"
        self.net.write_bytes(b"start")

    def release(self):
        while training_run.HELD:
            training_run.HELD.pop().close()

    def refused(self, why, *argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            begin(*argv)
        self.assertIn(why, err.getvalue())

    def test_a_taken_name_is_refused_and_nothing_in_it_changes(self):
        old = self.dir / "c1"
        old.mkdir()
        (old / "net.pt").write_bytes(b"another run's")
        self.refused("is there already", old, "--init", self.net, "--ref", self.net)
        self.assertEqual([(f.name, f.read_bytes()) for f in old.iterdir()], [("net.pt", b"another run's")])

    def test_a_run_goes_on_with_the_settings_it_began_with(self):
        a = self.dir / "a"
        begin(a, "--init", self.net, "--ref", self.net, "--win", "0.5", "--iterations", "8", "--tactics", '{"target": 0}')
        self.assertEqual((a / "net.pt").read_bytes(), b"start")
        self.release()
        args = begin(a, "--iterations", "16")
        self.assertEqual((args.win, args.iterations, args.tactics, args.init), (0.5, 16, {"target": 0}, str(self.net)))
        self.release()
        self.assertEqual(begin(a).iterations, 16)

    def test_a_run_begins_from_another_with_its_earlier_networks(self):
        a, b = self.dir / "a", self.dir / "b"
        begin(a, "--init", self.net, "--ref", self.net)
        (a / "pool/20.pt").write_bytes(b"20")
        begin(b, "--init", a, "--ref", self.net)
        self.assertEqual(((b / "net.pt").read_bytes(), (b / "pool/20.pt").read_bytes()), (b"start", b"20"))

    def test_what_is_no_run_is_refused(self):
        self.refused("is no run to go on with", self.dir / "typo")
        self.assertFalse((self.dir / "typo").exists())
        self.refused("there is no", self.dir / "a", "--init", self.dir / "missing.pt", "--ref", self.net)
        self.refused("needs --ref", self.dir / "a", "--init", self.net)
        self.assertFalse((self.dir / "a").exists())

    def test_one_process_at_a_time(self):
        a = self.dir / "a"
        begin(a, "--init", self.net, "--ref", self.net)
        code = ("import argparse, importlib.util as u, sys; s = u.spec_from_file_location('r', sys.argv[1]); m = u.module_from_spec(s);"
                "s.loader.exec_module(m); p = argparse.ArgumentParser(); [p.add_argument(x) for x in ('run', '--init', '--ref')]; m.begin(p, sys.argv[2:])")
        other = subprocess.run([sys.executable, "-c", code, PATH, a], capture_output=True, text=True)
        self.assertNotEqual(other.returncode, 0)
        self.assertIn("another process", other.stderr)


if __name__ == "__main__":
    unittest.main()
