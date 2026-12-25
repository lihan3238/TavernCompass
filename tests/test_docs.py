"""The documents point at what is there: links, headings, and the files they name."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files", "-co", "--exclude-standard", *patterns],
                         cwd=ROOT, capture_output=True, text=True)
    return [f for f in out.stdout.splitlines() if (ROOT / f).is_file()]


def anchor(heading: str) -> str:
    """GitHub's name for a heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


@unittest.skipUnless((ROOT / ".git").exists(), "needs the repository")
class DocsTest(unittest.TestCase):
    def test_links(self):
        for doc in tracked("*.md"):
            text = re.sub(r"```.*?```", "", (ROOT / doc).read_text(encoding="utf-8"), flags=re.S)
            for link in re.findall(r"\]\((?!https?:)([^)\s]+)\)", text):
                path, _, name = link.partition("#")
                target = (ROOT / doc).parent / path if path else ROOT / doc
                self.assertTrue(target.exists(), f"{doc}: {link}")
                if name:
                    heads = re.findall(r"^#+ (.*)$", target.read_text(encoding="utf-8"), re.M)
                    self.assertIn(name, [anchor(h) for h in heads], f"{doc}: {link}")

    def test_files_named(self):
        """`docs/x.md`, `sim/src/side.rs`: a path in backticks that begins at a folder of the repository."""
        files = tracked()
        tops = {f.split("/")[0] for f in files if "/" in f}
        for doc in tracked("*.md"):
            for name in re.findall(r"`([\w./-]+/[\w.-]+\.(?:md|py|rs|sh|ts|txt|json|ps1))`", (ROOT / doc).read_text(encoding="utf-8")):
                if name.split("/")[0] in tops:
                    # a folder's own document may name a path from that folder
                    self.assertTrue(name in files or f"{doc.rpartition('/')[0]}/{name}" in files, f"{doc}: {name}")

    def test_what_every_session_loads_stays_short(self):
        self.assertLess((ROOT / "AGENTS.md").stat().st_size, 12_000)
