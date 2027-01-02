"""The real games on this machine, as decision traces (taverncompass/trace.py), each with the version of the
rules it was played by.

`collect` turns the kept logs (DATA/games) into trace files, one a player and game, in DATA/traces, where
tcai.pull puts those of the community nodes too: a log is read once for each trace format. `load` reads the
folder, every trace in today's format (oldtraces.py): tcai.human takes the whole games alone, for training and
exams; tools/enginecheck.py and tools/offercheck.py all of them.

The version is told by the game itself (taverncompass/rules.py). A game that fits no version the engine knows was
played after a patch it has not followed yet (tools/patch.py).
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from taverncompass import trace  # noqa: E402
from taverncompass.rules import current, rules_of  # noqa: E402

from .oldtraces import upgrade  # noqa: E402

DATA = Path.home() / ".local/share/taverncompass"
LOG = (".log", ".log.gz", ".log.xz")
TRACES = DATA / "traces"


class Game(NamedTuple):
    lobby: str
    rules: str | None  # the engine's name of the version; None: none it knows
    trace: dict
    path: Path

    @property
    def whole(self) -> bool:
        """Nothing is missing in it: fit to learn from."""
        return not self.trace["lacks"]


def human() -> Path:
    """Where tcai.human puts the samples of the version now played."""
    return DATA / "human" / current()


def read(path: Path) -> list[tuple[str, dict]]:
    """(lobby, trace) of a log or of a trace file."""
    if path.name.endswith(LOG):
        return trace.from_log(path)
    x = json.loads(path.read_text(encoding="utf-8"))
    return [(x["lobby"], x["trace"])]


def logs(folder: Path = DATA / "games") -> list[Path]:
    """The kept logs."""
    return sorted(p for p in folder.rglob("*") if p.name.endswith(LOG))


def put(path: Path, lobby: str, t: dict) -> None:
    """Write a trace file, unless it says the same already."""
    text = json.dumps({"lobby": lobby, "trace": t}, separators=(",", ":"))
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def collect(folder: Path = DATA / "games", out: Path = TRACES) -> int:
    """The kept logs as trace files `<lobby>-log.json`; how many logs were read anew."""
    out.mkdir(parents=True, exist_ok=True)
    index = out / "logs.index"
    had = json.loads(index.read_text()) if index.exists() else {}
    now, todo = {}, []
    for p in logs(folder):
        key = str(p.relative_to(folder))
        was = had.get(key)
        if was and was[:2] == [p.stat().st_size, trace.VERSION]:
            now[key] = was
        else:
            todo.append((key, p))
    with ProcessPoolExecutor(8) as pool:
        for (key, p), found in zip(todo, pool.map(read, [p for _, p in todo])):
            names = []
            for lobby, t in found:
                names.append(f"{lobby}-log.json")
                put(out / names[-1], lobby, t)
            now[key] = [p.stat().st_size, trace.VERSION, names]
    keep = {n for v in now.values() for n in v[2]}
    for p in out.glob("*-log.json"):
        if p.name not in keep:
            p.unlink()
    index.write_text(json.dumps(now))
    return len(todo)


def _load(path: Path) -> list[Game]:
    out = []
    for lobby, t in read(path):
        if (t := upgrade(t)) is not None:
            out.append(Game(lobby, rules_of(trace.states(t)), t, path))
    return out


def _rank(g: Game) -> tuple[bool, bool]:
    return g.whole, g.path.name.endswith("-log.json")


def load(sources: list[Path] | None = None, rules: str | None = None) -> list[Game]:
    """Each game once (a player's own log and a node's copy of it are one: a whole one, and rather the log), those of
    `rules` only when given; of the collected ones, or of these files."""
    if sources is None:
        collect()
        sources = sorted(TRACES.glob("*.json"))
    with ProcessPoolExecutor(8) as pool:
        found = [g for part in pool.map(_load, sources, chunksize=4) for g in part]
    best: dict[tuple, Game] = {}
    for g in found:
        key = (g.lobby, g.trace["hero"])
        if key not in best or _rank(g) > _rank(best[key]):
            best[key] = g
    games = [g for g in best.values() if rules in (None, g.rules)]
    say = Counter(g.rules or "a version the engine does not know" for g in best.values())
    print(f"{len(games)} games" + (f" of {rules}" if rules else "") + "; all by version of the rules: "
          + ", ".join(f"{k} {n}" for k, n in say.most_common()) + f"; {sum(not g.whole for g in games)} not whole", file=sys.stderr)
    return games
