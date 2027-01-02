#!/usr/bin/env python3
"""Follow a patch nobody has made yet, from beginning to end, in a copy of the repository: what only the next patch does
breaks here first (docs/patches.md, "What has been tested").

  python3 tools/patchdrill.py DIR [--seed N]      DIR: a new folder for the copy (some GB once built; delete it afterwards)

The patch is made of today's cards: other stats, Tiers, numbers and words, cards gone and come, tags gone and come. Then
`patch.py auto` runs in the copy, every check included, which takes about ten minutes. It has to end with a commit, and to name
the cards that wait for a script: the reworded and BG99_002.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINKED = ("node/.venv", "node/web/node_modules")  # not in Git, and needed to run the checks


def made_up(en: list[dict], zh: list[dict], tags: dict, rows: dict[str, dict], rng: random.Random) -> None:
    """Changes the client's cards, as HearthstoneJSON (en, zh) and the tags tell of them."""
    both = [{c["id"]: c for c in x} for x in (en, zh)]
    here = lambda *pools: [i for i, r in rows.items() if set(pools) & set(r["pools"]) and all(i in x for x in both)]  # noqa: E731
    minions, spells = here("minion"), here("spell")
    for i in rng.sample(minions, 45):
        for x in both:
            x[i] |= {"attack": rows[i]["atk"] + 1, "health": rows[i]["hp"] + 2}
    for i in rng.sample(minions, 10):
        for x in both:
            x[i]["techLevel"] = rows[i]["tier"] + (1 if rows[i]["tier"] < 6 else -1)
    for i in rng.sample([i for i in minions if re.search(r"\+\d", rows[i]["text"])], 15):
        for j, more in ((i, 1), (rows[i]["golden"], 2)):  # where the golden one says "twice", this puts it out of step: marked
            for x in both:
                if j in x:
                    x[j]["text"] = re.sub(r"\+(\d+)", lambda m: f"+{int(m[1]) + more}", x[j].get("text", ""))  # noqa: B023
    for i in rng.sample([i for i in minions if rows[i]["text"]], 3):
        for x in both:
            x[i]["text"] = "Battlecry: Something nobody has ever heard of."
    for i in rng.sample(minions, 4):
        for x in both:
            x[i].pop("isBattlegroundsPoolMinion", None)
    for tag in ("no_random", "tw_offered"):
        for i in rng.sample([i for i in tags if tag in tags[i]], 5):
            del tags[i][tag]
    tags |= {i: tags.get(i, {}) | {"no_random": True} for i in rng.sample(spells, 5)}
    tags |= {i: tags.get(i, {}) | {"no_gift": True} for i in rng.sample(minions, 5)}
    last, like = max(c["dbfId"] for c in en), "BG25_001"
    lesser = next(i for i in tags if "tw_offered" in tags[i] and rows[i]["tier"] == 3)
    for n, (i, old, more) in enumerate((
            ("BG99_001", like, {"text": "<b>Taunt</b>", "mechanics": ["TAUNT"], "battlegroundsPremiumDbfId": last + 2}),
            ("BG99_001_G", rows[like]["golden"], {"text": "<b>Taunt</b>", "mechanics": ["TAUNT"], "battlegroundsNormalDbfId": last + 1}),
            ("BG99_002", like, {"text": "<b>Battlecry:</b> Do a thing of a new kind.", "mechanics": ["BATTLECRY"], "battlegroundsPremiumDbfId": 0}),
            ("BG99_Giant_1", lesser, {"text": "Taunt", "mechanics": ["TAUNT"]})), 1):
        for cards, x in zip((en, zh), both):
            cards.append({**x[old], "id": i, "dbfId": last + n, "name": f"New {i}", **more})
    tags["BG99_Giant_1"] = {"tw_offered": True, "tw_free": True}


def drill(seed: int) -> int:
    """In the copy."""
    import patch
    rows = {r["id"]: r for r in json.loads(patch.TABLE.read_text(encoding="utf-8"))["cards"]}
    now = patch.load()[0]["rules"]
    build = int(now) + 1
    patch.client(int(now))  # fetched, if it is not here yet
    files = lambda b: [patch.CACHE / f"{b}.enUS.json", patch.CACHE / f"{b}.zhCN.json", patch.tags_file(b)]  # noqa: E731
    parts = [json.loads(f.read_text(encoding="utf-8")) for f in files(now)]
    made_up(*parts, rows, random.Random(seed))
    patch.CACHE = ROOT / "dist"  # not in Git
    patch.CACHE.mkdir(exist_ok=True)
    for f, said in zip(files(build), parts):
        f.write_text(json.dumps(said), encoding="utf-8")
    patch.published = lambda: [int(now), build]
    return patch.auto()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir", type=Path)
    ap.add_argument("--seed", type=int, default=5)
    args = ap.parse_args()
    if args.dir.resolve() == ROOT:
        return drill(args.seed)
    args.dir.mkdir(parents=True)
    files = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT, check=True, capture_output=True).stdout
    for f in {x.decode() for x in files.split(b"\0") if x} | {"ai/advisor.safetensors"}:
        if (ROOT / f).is_file():
            (args.dir / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / f, args.dir / f)
    for f in LINKED:
        if (ROOT / f).exists():
            (args.dir / f).symlink_to(ROOT / f)
    for a in (["init", "-q"], ["config", "user.name", "drill"], ["config", "user.email", "drill@localhost"], ["add", "-A"], ["commit", "-qm", "before"]):
        subprocess.run(["git", *a], cwd=args.dir, check=True)
    return subprocess.run([sys.executable, "-u", "tools/patchdrill.py", ".", "--seed", str(args.seed)], cwd=args.dir).returncode


if __name__ == "__main__":
    sys.exit(main())
