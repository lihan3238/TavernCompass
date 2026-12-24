"""Real games for the training: the recruit decisions players made, and the boards of every combat.

  PYTHONPATH=.:ai python3 -m tcai.human [--logs DIR] [--traces DIR] [--out DIR] [--bgsim PATH]

Two sources of traces (taverncompass/trace.py): anonymized Power.logs (taverncompass.gamelog
keeps each game's in the overlay's logs folder; --logs, any number of folders, default
~/.local/share/taverncompass/games), run through `trace.from_log`, and the trace files tcai.pull
fetches from the community nodes (JSON: one {"lobby", "trace"} each). bgsim's `replay` request (sim/src/replay.rs) rebuilds each
decision in the engine: the network's observation and mask before it and the action's index. A
decision is dropped when the engine cannot take the action or, where the outcome does not depend
on chance, ends somewhere else than the log's next state; summary.json counts why.
Moves are not decisions here (the network has no move action). Conceded games are left out:
their placement says when the player left, not how the game went.

Each source becomes one .npz in OUT, rebuilt when the source, bgsim or the trace format changes:
floats f16, cards i16, masks, action, place (1-8), turn, damage (the bin of the damage taken in
that turn's combat, as the arena's samples), game (index into lobby, hero, v, held). One lobby in
every ten is held out (`held`): no training lobby follows its players, and tcai.exam reports how often
the network picks the player's action there. boards.jsonl gets both boards of every combat (not ghosts),
{"turn", "place", "side": sim.side_input, "who": the player (a hash of lobby and hero), "held":
its lobby held out}: the arena's evaluation against real boards, and its seats that follow real
players.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

from taverncompass import trace
from taverncompass.sim import Simulator

ROOT = Path(__file__).resolve().parents[2]
DATA = Path.home() / ".local/share/taverncompass"
DAMAGE_BINS = (0, 3, 6, 10, 15)  # upper bounds of the arena's damage bins (ai/arena damage_bin)


def held_out(lobby: str) -> bool:
    return int(lobby[:8], 16) % 10 == 0


def damage_bin(d: int) -> int:
    return next((i for i, hi in enumerate(DAMAGE_BINS) if d <= hi), len(DAMAGE_BINS))


def replay_game(sim: Simulator, t: dict) -> tuple[dict, Counter]:
    """One trace's samples (arrays) and what became of its decisions."""
    states = trace.states(t)
    taken = {turn: dmg for turn, _, dmg in t["turns"]}
    items = []
    for k, (s, d) in enumerate(zip(states, t["decisions"])):
        if d["a"]["k"] == "move":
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


def traces_of(path: Path) -> list[tuple[str, dict]]:
    if path.name.endswith((".log", ".log.gz")):
        return trace.from_log(path)
    x = json.loads(path.read_text(encoding="utf-8"))
    return [(x["lobby"], x["trace"])]


def build(path: Path, sim: Simulator) -> tuple[dict, dict]:
    """A source's arrays and its counts."""
    rows = {"floats": [], "cards": [], "masks": [], "action": [], "turn": [], "damage": [], "place": [], "game": []}
    games = {"lobby": [], "hero": [], "v": [], "boards": []}
    tally = Counter()
    for lobby, t in traces_of(path):
        if t["v"] > trace.VERSION:  # from a newer overlay: this trace.py may not read it right
            tally["games: newer trace version"] += 1
            continue
        if t["conceded"]:
            tally["games: conceded"] += 1
            continue
        r, c = replay_game(sim, t)
        tally.update(c)
        tally["games"] += 1
        g = len(games["lobby"])
        games["lobby"].append(lobby)
        games["hero"].append(t["hero"])
        games["v"].append(t["v"])
        games["boards"].append(json.dumps([dict(b, lobby=lobby) for b in boards(t)]))
        n = len(r["action"])
        for k, v in r.items():
            rows[k] += v
        rows["place"] += [t["place"]] * n
        rows["game"] += [g] * n
    n = len(rows["action"])
    table = lambda k, dt: np.array(rows[k], dt).reshape(n, -1 if n else 0)  # noqa: E731
    arrays = {
        "floats": table("floats", np.float16), "cards": table("cards", np.int16), "masks": table("masks", np.bool_),
        "action": np.array(rows["action"], np.int16), "turn": np.array(rows["turn"], np.uint8),
        "damage": np.array(rows["damage"], np.uint8), "place": np.array(rows["place"], np.uint8),
        "game": np.array(rows["game"], np.int32),
        "lobby": np.array(games["lobby"], str), "hero": np.array(games["hero"], str),
        "held": np.array([held_out(x) for x in games["lobby"]], np.bool_), "v": np.array(games["v"], np.int32),
        "boards": np.array(games["boards"], str),
    }
    return arrays, dict(tally)


def digest(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:12]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", type=Path, action="append", help="folders of logs (.log, .log.gz; searched recursively)")
    ap.add_argument("--traces", type=Path, default=DATA / "traces", help="trace files from the nodes (.json)")
    ap.add_argument("--out", type=Path, default=DATA / "human")
    ap.add_argument("--bgsim", type=Path, default=ROOT / "sim/target/release/bgsim")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    sources = sorted(p for d in args.logs or [DATA / "games"] for p in d.rglob("*") if p.name.endswith((".log", ".log.gz")))
    sources += sorted(args.traces.rglob("*.json")) if args.traces.is_dir() else []
    index_path = args.out / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    key = f"{trace.VERSION}:{digest(args.bgsim)}"
    sim = Simulator(args.bgsim)
    fresh = {}
    try:
        for p in sources:
            st = p.stat()
            name = f"{'log' if p.name.endswith(('.log', '.log.gz')) else 'trace'}-{hashlib.sha1(str(p).encode()).hexdigest()[:16]}.npz"
            was = index.get(str(p))
            if was and (was["size"], was["mtime"], was["key"]) == (st.st_size, st.st_mtime, key) and (args.out / was["npz"]).exists():
                fresh[str(p)] = was
                continue
            arrays, tally = build(p, sim)
            np.savez_compressed(args.out / name, **arrays)
            fresh[str(p)] = {"size": st.st_size, "mtime": st.st_mtime, "key": key, "npz": name, "samples": len(arrays["action"]), **tally}
            print(f"{p.name}: {tally.get('games', 0)} games, {len(arrays['action'])} samples", flush=True)
    finally:
        sim.close()
    for gone in set(index) - set(fresh):
        (args.out / index[gone]["npz"]).unlink(missing_ok=True)
    index_path.write_text(json.dumps(fresh, indent=1))

    # One game may come from several sources (the player's log and the node's copy of its trace):
    # boards once per (lobby, turn, hero).
    seen, lines = set(), []
    for v in fresh.values():
        with np.load(args.out / v["npz"]) as z:
            for bs in z["boards"]:
                for b in json.loads(str(bs)):
                    lobby = b.pop("lobby")
                    k = (lobby, b["turn"], b["side"].get("hero"))
                    if k not in seen:
                        seen.add(k)
                        # the player, not the lobby: the arena's seats follow one (set_real_seats)
                        b["who"] = hashlib.sha1(f"{lobby}|{k[2]}".encode()).hexdigest()[:12]
                        b["held"] = held_out(lobby)
                        lines.append(json.dumps(b, ensure_ascii=False))
    (args.out / "boards.jsonl").write_text("\n".join(lines) + "\n" if lines else "")

    total = Counter()
    for v in fresh.values():
        total.update({k: n for k, n in v.items() if isinstance(n, int) and k not in ("size",)})
    decisions = sum(n for k, n in total.items() if k.endswith((": kept", ": dropped")))
    kept = total["kept, checked"] + total["kept, not checkable"]
    summary = {"sources": len(fresh), "games": total["games"],
               "games left out": {k[7:]: n for k, n in total.items() if k.startswith("games: ")},
               "decisions": decisions, "kept": kept, "kept share": round(kept / max(decisions, 1), 3),
               "checked against the log": total["kept, checked"], "samples": total["samples"], "moves": total["moves"],
               "dropped": dict(sorted(((k[6:], n) for k, n in total.items() if k.startswith("drop: ")), key=lambda x: -x[1])),
               "kept by action": {k[:-6]: f"{n}/{n + total.get(k[:-6] + ': dropped', 0)}"
                                  for k, n in sorted(total.items()) if k.endswith(": kept")},
               "boards": len(lines)}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
