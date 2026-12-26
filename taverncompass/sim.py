"""Combat odds from the bgsim helper (sim/: engine/ behind a JSON-lines pipe).

A request is two sides as Tracker._snapshot_combat records them; the answer counts wins, ties
and losses over n simulated fights and the damage of each. `Odds` turns that into what the
overlay shows, with the early-game damage cap and both heroes' health applied. The same helper
answers the advisor (AdviceWorker) and the plan (PlanWorker) with the network's weights beside it
(NET; ai/tcai/export.py).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import cards
from .events import RACE_ZH, base_hero_id
from .game import COUNTER_TAGS, PLAYER_EFFECTS, PLAYER_ENCHANTS, TYPE_STATS

EXE = "bgsim.exe" if sys.platform == "win32" else "bgsim"
NET = "advisor.safetensors"  # the advisor's network, beside EXE; without it there is no advice


@dataclass
class Odds:
    n: int
    win: float
    tie: float
    loss: float
    lethal_us: float  # we die in this fight
    lethal_them: float  # they die
    unknown: list  # card ids the engine lacks (left out) or has no effect for (plain bodies): not to be shown
    unmatched: list = field(default_factory=list)  # cards whose grown numbers bgsim could not map (ran as printed)
    dealt: tuple | None = None  # damage we deal when we win: `spread`
    taken: tuple | None = None  # damage we take when we lose, the same way


# What bgsim maps to the engine's player counters (see Tracker._player_counters and sim/src/main.rs).
PLAYER_TAGS = COUNTER_TAGS + tuple(n for names in PLAYER_ENCHANTS.values() for n in names if n) + tuple(PLAYER_EFFECTS.values()) \
    + tuple(f"{race}_{stat}" for race in RACE_ZH for stat in TYPE_STATS)


def side_input(side: dict) -> dict:
    hero = side.get("hero") or ""
    return {"hero": base_hero_id(hero) if hero else "", "powers": side.get("powers", []), "tier": side.get("tier", 1),
            "power_data": side.get("power_data", {}), "extra_data": side.get("extra_data", {}),
            "health": side.get("health"), "armor": side.get("armor", 0),
            "player": {k: v for k, v in side.get("player", {}).items() if k in PLAYER_TAGS},
            "minions": [{k: m[k] for k in MINION_KEYS if k in m} for m in side.get("minions", [])],
            "loaded": [{k: m[k] for k in MINION_KEYS + ("power",) if k in m} for m in side.get("loaded", [])],
            "hand": [{k: m[k] for k in MINION_KEYS if k in m} for m in side.get("hand", [])],
            "extras": side.get("extras", []), "secrets": side.get("secrets", []),
            "deity": side.get("deity")}


MINION_KEYS = ("card", "atk", "hp", "max_hp", "golden", "kw", "data", "parts", "ench", "ench_data", "ench_data2", "tier")


def spread(hist: list, cap: int | None) -> tuple | None:
    """1st and 99th percentile of a damage histogram (count per damage), held to the cap. What it leaves out must
    not come up: with HDT's 10th and 90th "29–34" was read as all that can happen, and 24 came (8% of the fights)."""
    total = sum(hist)
    if not total:
        return None
    out = []
    for q in (0.01, 0.99):
        seen = 0
        for d, c in enumerate(hist):
            seen += c
            if seen >= q * total:
                out.append(min(d, cap) if cap else d)
                break
    return tuple(out)


def odds(answer: dict, us: dict, them: dict, cap: int | None, ghost: bool = False) -> Odds:
    """Rates from a bgsim answer; lethal uses both sides' health + armor and the damage cap."""
    n = max(1, answer["n"])

    def deadly(hist, side):
        hp = (side.get("health") or 0) + (side.get("armor") or 0)
        if hp <= 0:
            return 0.0
        return sum(c for d, c in enumerate(hist) if (min(d, cap) if cap else d) >= hp) / n
    return Odds(n, answer["win"] / n, answer["tie"] / n, answer["loss"] / n,
                deadly(answer.get("dmg_loss", []), us), 0.0 if ghost else deadly(answer.get("dmg_win", []), them),
                answer.get("unknown", []), answer.get("unmatched", []),
                spread(answer.get("dmg_win", []), cap), spread(answer.get("dmg_loss", []), cap))


class Simulator:
    """One bgsim process, started on first use; requests are serialised."""

    WAIT = 60  # seconds for an answer: the longest, a plan, takes 4 on a slow machine

    def __init__(self, exe: Path, rules: str = ""):
        """`rules`: a version of the rules other than the newest bgsim has (engine/src/cards.rs `db`)."""
        self.exe = Path(exe)
        self.env = {**os.environ, "HSBG_RULES": rules} if rules else None
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self):
        # below normal priority: the game comes first (BELOW_NORMAL_PRIORITY_CLASS)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        self.proc = subprocess.Popen([str(self.exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
                                     creationflags=flags, env=self.env)

    def run(self, us: dict, them: dict, n: int = 1000, seed: int = 1, ghost: bool = False, turn: int = 0, tribes=()) -> dict:
        return self.ask({"n": n, "seed": seed, "a": side_input(us), "b": side_input(them), "ghost": ghost, "turn": turn,
                         "tribes": list(tribes)})

    def ask(self, req: dict) -> dict:
        """One request, one answer (sim/src/main.rs). One that takes too long is given up: a chain of effects
        without end would hold every later request for the rest of the game."""
        line = json.dumps(req)
        with self.lock:
            for attempt in (0, 1):  # a crashed helper is restarted once
                if self.proc is None or self.proc.poll() is not None:
                    self._start()
                late = threading.Event()
                timer = threading.Timer(self.WAIT, lambda p=self.proc: (late.set(), p.kill()))
                timer.daemon = True
                timer.start()
                try:
                    self.proc.stdin.write(line + "\n")
                    self.proc.stdin.flush()
                    out = self.proc.stdout.readline()
                    if out:
                        return json.loads(out)
                except (OSError, ValueError):
                    pass
                finally:
                    timer.cancel()
                self.close()
                if late.is_set():  # the same question would take as long again
                    raise RuntimeError(f"bgsim took over {self.WAIT} s: {line[:60]}")
        raise RuntimeError("bgsim did not answer")

    def combat(self, record: dict, n: int = 1000, seed: int = 1, tribes=()) -> Odds:
        """Odds for a recorded combat (Tracker._snapshot_combat)."""
        us, them = record["sides"]
        ans = self.run(us, them, n, seed, record.get("ghost", False), record.get("turn") or 0, tribes)
        if "error" in ans:
            raise RuntimeError(ans["error"])
        return odds(ans, us, them, record.get("cap"), record.get("ghost", False))

    def close(self):
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            for f in (self.proc.stdin, self.proc.stdout):
                try:
                    f.close()
                except OSError:
                    pass
            self.proc = None


class OddsWorker:
    """Runs simulations off the UI thread, of two kinds (`slot`): the combat being fought, asked once
    and first in line, and the next one, where only the latest request matters: a board that changes
    while a simulation runs replaces the waiting request. The shop phase that follows a combat in the
    log within a second never takes the combat's place."""

    SLOTS = ("fight", "next")

    def __init__(self, sim: Simulator, n: int = 10000):
        self.sim, self.n = sim, n
        self._want: dict = {}  # slot -> (key, us, them, cap, ghost, turn, tribes)
        self._done: dict = {}  # slot -> (key, Odds or None: it cannot be simulated)
        self._running = False
        self._cv = threading.Condition()
        self.error = ""
        threading.Thread(target=self._loop, daemon=True, name="bgsim").start()

    def want(self, key, us: dict, them: dict, cap, ghost: bool, turn: int = 0, tribes=(), slot: str = "next"):
        with self._cv:
            self._want[slot] = (key, us, them, cap, ghost, turn, tribes)
            self._cv.notify()

    def result(self, slot: str = "next"):
        with self._cv:
            return self._done.get(slot)

    def pending(self) -> bool:
        """A request is waiting or being simulated (the window then looks for the answer sooner)."""
        with self._cv:
            return bool(self._want) or self._running

    def _loop(self):
        while True:
            with self._cv:
                while not self._want:
                    self._cv.wait()
                slot = next(s for s in self.SLOTS if s in self._want)
                key, us, them, cap, ghost, turn, tribes = self._want.pop(slot)
                self._running = True
            try:
                ans = self.sim.run(us, them, self.n, seed=1, ghost=ghost, turn=turn, tribes=tribes)
                o = odds(ans, us, them, cap, ghost) if "error" not in ans and not ans.get("unknown") else None
                self.error = ans.get("error", "")
            except (RuntimeError, OSError) as e:
                o, self.error = None, str(e)
            with self._cv:
                self._done[slot] = (key, o)
                self._running = False


class LatestWorker:
    """One kind of bgsim request off the UI thread, in a bgsim process of its own so that the
    others never wait for it. Only the latest request matters: one that comes while another runs
    replaces the waiting one. Subclasses say what to ask (`request`)."""

    name = "bgsim"

    def __init__(self, sim: Simulator):
        self.sim = sim
        self._want = None  # (key, payload)
        self._done: tuple | None = None  # (key, answer or None)
        self._running = False
        self._cv = threading.Condition()
        self.error = ""
        threading.Thread(target=self._loop, daemon=True, name=self.name).start()

    def request(self, payload) -> dict:
        raise NotImplementedError

    def want(self, key, payload):
        with self._cv:
            self._want = (key, payload)
            self._cv.notify()

    def result(self):
        with self._cv:
            return self._done

    def pending(self) -> bool:
        with self._cv:
            return self._want is not None or self._running

    def _loop(self):
        while True:
            with self._cv:
                while self._want is None:
                    self._cv.wait()
                key, payload = self._want
                self._want = None
                self._running = True
            try:
                ans = self.sim.ask(self.request(payload))
                self.error = ans.get("error", "")
                ans = None if self.error or ans.get("unknown") else ans  # a card of ours it cannot play
            except (RuntimeError, OSError) as e:
                ans, self.error = None, str(e)
            with self._cv:
                self._done = (key, ans)
                self._running = False


# A real player's levelling, for a comp that says nothing of it: the network's own cards are of low
# tiers, and by them alone it would never level.
PACE = {"tier": 6, "turn": 10}


def comp_request(comp) -> dict:
    """What bgsim plays toward (sim/src/comp.rs): a guide's comp (guides.Comp), its core, support
    and early cards and trinkets by id, and the tier and turn it is together by when it says so; the
    network's planned comp, or None (no comp yet), at a real player's levelling (PACE)."""
    if comp is None:
        return {"core": [], **PACE}
    ids = cards.ids_by_name()
    tier, turn = comp.shape
    out = {"core": [ids[n] for n in comp.core if n in ids],
           "support": [ids[n] for n in comp.extra if n in ids and n not in comp.early]}
    if comp.early:
        out["early"] = [ids[n] for n in comp.early if n in ids]
    if comp.trinkets:
        tr = cards.trinket_ids_by_name()
        out["trinkets"] = [cid for n in comp.trinkets for cid in tr.get(n, [])]
    if not comp.file:
        out.update(PACE)
    if tier:
        out["tier"] = tier
    if turn:
        out["turn"] = turn
    return out


class AdviceWorker(LatestWorker):
    """The advisor (sim/src/advise.rs: the network in bgsim, searching in the engine) for a recruit
    snapshot (Tracker.recruit_snapshot) and the comp the player follows (comp_request, or None)."""

    name = "advisor"

    def __init__(self, sim: Simulator, net: Path, ms: int = 400):
        self.net, self.ms = str(net), ms
        super().__init__(sim)

    def request(self, payload) -> dict:
        snap, comp = payload
        return {"advise": snap, "net": self.net, "ms": self.ms, "seed": 1, **({"comp": comp} if comp else {})}


class PlanWorker(LatestWorker):
    """This game's plan (sim/src/plan.rs): the network's own rollouts from a recruit snapshot to
    the end of the game. Its cost (about 0.15 s a rollout) is hidden when it is
    asked as the log reaches the shop phase: the client animates the combat for 12-45 s more."""

    name = "planner"

    def __init__(self, sim: Simulator, net: Path, rollouts: int = 16, ms: int = 15000):
        self.net, self.rollouts, self.ms = str(net), rollouts, ms
        super().__init__(sim)

    def request(self, payload) -> dict:
        """payload: (snapshot, comp): as AdviceWorker's."""
        snap, comp = payload
        return {"plan": snap, "net": self.net, "rollouts": self.rollouts, "ms": self.ms, "seed": 1,
                **({"comp": comp} if comp else {})}
