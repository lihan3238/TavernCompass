"""Real games for the training: the recruit decisions players made, and the boards of every combat.

  PYTHONPATH=.:ai python3 -m tcai.human [--out DIR] [--bgsim PATH]

The games are tcai.games': the logs kept on this machine and what tcai.pull fetched from the community nodes. Each
version of the rules has its own folder in OUT, and its games are replayed under it, so that no training or exam
meets the boards of another version. A game of a version the engine does not know is left out; one of an old trace
format, whose states lack something, gives only its boards.

bgsim's `replay` request (sim/src/replay.rs) rebuilds each decision in the engine: the network's observation and
mask before it and the action's index. A decision is dropped when the engine cannot take the action or, where the
outcome does not depend on chance, ends somewhere else than the log's next state; summary.json counts why.
Moves are not decisions here (the network has no move action). Conceded games are left out:
their placement says when the player left, not how the game went.

Each game becomes one .npz, rebuilt when its trace or bgsim changes: floats f16, cards i16, masks, action, turn,
damage (the bin of the damage taken in that turn's combat, as the arena's samples), and of the game place (1-8)
and held. One lobby in every ten is held out (`held`): no training lobby follows its players, and tcai.exam reports
how often the network picks the player's action there. boards.jsonl gets both boards of every combat (not ghosts),
{"turn", "place", "side": sim.side_input, "who": the player (a hash of lobby and hero), "held":
its lobby held out}: the arena's evaluation against real boards, and its seats that follow real
players.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from . import games
from taverncompass import trace
from taverncompass.sim import Simulator

ROOT = games.ROOT
DAMAGE_BINS = (0, 3, 6, 10, 15)  # upper bounds of the arena's damage bins (ai/arena damage_bin)


def player(lobby: str, hero: str | None) -> str:
    """A player of a game (the arena's seats follow one)."""
    return hashlib.sha1(f"{lobby}|{hero}".encode()).hexdigest()[:12]


def held_out(lobby: str) -> bool:
    return int(lobby[:8], 16) % 10 == 0


def damage_bin(d: int) -> int:
    return next((i for i, hi in enumerate(DAMAGE_BINS) if d <= hi), len(DAMAGE_BINS))


def replay_game(sim: Simulator, t: dict) -> tuple[dict, Counter]:
    """One trace's samples (arrays) and what became of its decisions."""
    states = trace.states(t)
    taken = {turn: dmg for turn, _, dmg in t["turns"]}
    items, void = [], trace.void(t)
    for k, (s, d) in enumerate(zip(states, t["decisions"])):
        if d["a"]["k"] == "move" or k in void:
            continue
        nxt = states[k + 1] if k + 1 < len(states) else None
        after = nxt if nxt is not None and nxt["turn"] == s["turn"] and d["a"]["k"] != "end" else None
        items.append({"state": s, "action": d["a"], "after": after})
    out = sim.ask({"replay": items, "seed": 1})
    tally = Counter()
    rows = {"floats": [], "cards": [], "masks": [], "action": [], "turn": [], "damage": []}
    for it, r in zip(items, out):
        kind = it["action"]["k"]
        if "drop" in r:
            tally[f"drop: {r['drop']}"] += 1
            tally[f"{kind}: dropped"] += 1
            continue
        tally["kept, checked" if r["checked"] else "kept, not checkable"] += 1
        tally[f"{kind}: kept"] += 1
        for st in r["steps"]:
            rows["floats"].append(np.frombuffer(bytes.fromhex(st["f"]), np.float16))
            rows["cards"].append(np.array(st["c"], np.int16))
            rows["masks"].append(np.frombuffer(st["m"].encode(), np.uint8) == ord("1"))
            rows["action"].append(st["a"])
            rows["turn"].append(it["state"]["turn"])
            rows["damage"].append(damage_bin(taken.get(it["state"]["turn"], 0)))
    tally["moves"] = len(t["decisions"]) - len(items)
    return rows, tally


def boards(t: dict) -> list[dict]:
    """Both sides of the trace's combats against living players."""
    out = []
    for c in t["combats"]:
        if c["ghost"] or len(c["sides"]) != 2:
            continue
        for side, place in ((c["sides"][0], t["place"]), (c["sides"][1], c["place"])):
            if side.get("minions"):
                out.append({"turn": c["t"], "place": place, "side": side})
    return out


def build(g: games.Game, sim: Simulator) -> tuple[dict, Counter]:
    """A game's arrays and what became of its decisions."""
    r, tally = replay_game(sim, g.trace)
    n = len(r["action"])
    table = lambda k, dt: np.array(r[k], dt).reshape(n, -1 if n else 0)  # noqa: E731
    return {"floats": table("floats", np.float16), "cards": table("cards", np.int16), "masks": table("masks", np.bool_),
            "action": np.array(r["action"], np.int16), "turn": np.array(r["turn"], np.uint8),
            "damage": np.array(r["damage"], np.uint8), "place": np.uint8(g.trace["place"]), "held": held_out(g.lobby)}, tally


def write(found: list[games.Game], rules: str, out: Path, bgsim: Path) -> dict:
    """The samples and boards of one version's games in `out`; the summary."""
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "index.json"
    had, now = json.loads(index_path.read_text()) if index_path.exists() else {}, {}
    exe, sim = hashlib.sha1(bgsim.read_bytes()).hexdigest()[:12], Simulator(bgsim, rules)
    try:
        for g in found:
            if not g.whole:
                continue
            who = player(g.lobby, g.trace["hero"])
            key = f"{exe}:{hashlib.sha1(json.dumps(g.trace).encode()).hexdigest()[:12]}"
            if had.get(who, {}).get("key") == key and (out / f"{who}.npz").exists():
                now[who] = had[who]
                continue
            arrays, tally = build(g, sim)
            np.savez_compressed(out / f"{who}.npz", **arrays)
            now[who] = {"key": key, "samples": len(arrays["action"]), **tally}
    finally:
        sim.close()
    for p in out.glob("*.npz"):
        if p.stem not in now:
            p.unlink()
    index_path.write_text(json.dumps(now, indent=1))
    lines = {}  # two players of one lobby both saw some of its boards: each once
    for g in found:
        for b in boards(g.trace):
            who = player(g.lobby, b["side"].get("hero"))
            lines.setdefault((who, b["turn"]), json.dumps({**b, "who": who, "held": held_out(g.lobby)}, ensure_ascii=False))
    (out / "boards.jsonl").write_text("".join(x + "\n" for x in lines.values()))
    total = Counter()
    for v in now.values():
        total.update({k: n for k, n in v.items() if k != "key"})
    decisions = sum(n for k, n in total.items() if k.endswith((": kept", ": dropped")))
    kept = total["kept, checked"] + total["kept, not checkable"]
    summary = {"rules": rules, "games": len(found), "with decisions": len(now), "decisions": decisions, "kept": kept, "kept share": round(kept / max(decisions, 1), 3),
               "checked against the log": total["kept, checked"], "samples": total["samples"], "moves": total["moves"],
               "games that gave none": sum(not v["samples"] for v in now.values()),
               "dropped": dict(sorted(((k[6:], n) for k, n in total.items() if k.startswith("drop: ")), key=lambda x: -x[1])),
               "kept by action": {k[:-6]: f"{n}/{n + total.get(k[:-6] + ': dropped', 0)}"
                                  for k, n in sorted(total.items()) if k.endswith(": kept")},
               "boards": len(lines)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=games.DATA / "human")
    ap.add_argument("--bgsim", type=Path, default=ROOT / "sim/target/release/bgsim")
    args = ap.parse_args()
    by = defaultdict(list)
    for g in games.load():
        if g.rules and not g.trace["conceded"]:
            by[g.rules].append(g)
    for rules, found in by.items():
        print(json.dumps(write(found, rules, args.out / rules, args.bgsim), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
