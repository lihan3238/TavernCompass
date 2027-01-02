"""Real games for the training: the recruit decisions players made, and the boards of every combat.

  PYTHONPATH=.:ai python3 -m tcai.human [--out DIR] [--bgsim PATH]

The games are the whole ones of tcai.games (the trace lacks nothing: no training and no exam takes another): the logs
kept on this machine and what tcai.pull fetched from the community nodes. Each
version of the rules has its own folder in OUT, and its games are replayed under it, so that no training or exam
meets the boards of another version. A game of a version the engine does not know is left out.

bgsim's `replay` request (sim/src/replay.rs) rebuilds each decision in the engine: the network's observation and
mask before it and the action's index. A decision is dropped when the engine cannot take the action or, where the
outcome does not depend on chance, ends somewhere else than the log's next state; summary.json counts why.
Moves are not decisions here (the network has no move action). Of a conceded game only the boards are taken: its
placement says when the player left, not how the game went. Of one the player left alone (`left_alone`), nothing.

Each game becomes one .npz, rebuilt when its trace or bgsim changes: floats f16, cards i16, masks, action, and
of the game place (1-8) and held. Three lobbies in ten are held out (`held`): training meets nothing of them, and the test sets (tcai.testset) are made of
them alone. boards.jsonl gets both boards of every combat (not ghosts),
{"turn", "place", "triples": made by then, "side": sim.side_input, "who": the player (a hash of lobby and hero), "held":
its lobby held out}: the arena's evaluation against real boards, and its seats that follow real
players. positions.jsonl gets each game's first position of every turn, whole, {"who", "turn", "place", "held", "hard": how
strong its opponents were (`strengths`), "state": a recruit snapshot}, for games that go on from there (tcai.exam `taken`).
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
REWARD = "TB_BaconShop_Triples_01"


def player(lobby: str, hero: str | None) -> str:
    """A player of a game (the arena's seats follow one)."""
    return hashlib.sha1(f"{lobby}|{hero}".encode()).hexdigest()[:12]


def held_out(lobby: str) -> bool:
    return int(lobby[:8], 16) % 10 < 3


def left_alone(t: dict, turns=2) -> bool:
    """Whether the player was away: turns with Gold for a minion on which they did nothing at all. One such turn happens to
    anybody; `turns` of them were 6 games of 545, each with a place that says nothing of its boards (2027-01-02)."""
    gold, did = {}, set()
    for s, d in zip(trace.states(t), t["decisions"]):
        gold.setdefault(s["turn"], s["gold"])
        if d["a"]["k"] not in ("end", "move") and not d["a"].get("auto"):
            did.add(s["turn"])
    return sum(g >= 3 and turn not in did for turn, g in gold.items()) >= turns


def replay_game(sim: Simulator, t: dict) -> tuple[dict, Counter]:
    """One trace's samples (arrays) and what became of its decisions."""
    states = trace.states(t)
    items, void = [], trace.void(t)
    for k, (s, d) in enumerate(zip(states, t["decisions"])):
        if d["a"]["k"] == "move" or k in void:
            continue
        nxt = states[k + 1] if k + 1 < len(states) else None
        after = nxt if nxt is not None and nxt["turn"] == s["turn"] and d["a"]["k"] != "end" else None
        items.append({"state": s, "action": d["a"], "after": after})
    out = sim.ask({"replay": items, "seed": 1})
    tally = Counter()
    rows = {"floats": [], "cards": [], "masks": [], "action": []}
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
    tally["moves"] = len(t["decisions"]) - len(items)
    return rows, tally


def triples(t: dict) -> dict[int, dict]:
    """{turn: {seat: how many triples it had made as that turn began}}, our own under None: the leaderboard tells the others', ours
    are the Triple Rewards that came to hand."""
    out, made, had = {}, 0, 0
    for s in trace.kept(t):
        now = sum(x["card"].startswith(REWARD) for x in s["hand"])
        made, had = made + max(0, now - had), now
        out.setdefault(s["turn"], {None: made, **{o["seat"]: o["triples"] for o in s["opponents"]}})
    return out


def boards(t: dict) -> list[dict]:
    """Both sides of the trace's combats against living players. Who conceded has no place."""
    out, ours, made = [], None if t["conceded"] else t["place"], triples(t)
    for c in t["combats"]:
        if c["ghost"] or len(c["sides"]) != 2:
            continue
        for side, place, seat in ((c["sides"][0], ours, None), (c["sides"][1], c["place"], c["seat"])):
            if side.get("minions"):
                out.append({"turn": c["t"], "place": place, "triples": made[max(k for k in made if k <= c["t"])][seat], "side": side})
    return out


def strengths(found: list[games.Game], least=20, turns=4) -> dict[str, float]:
    """{player: how strong the boards they met were, 0 to 1: their mean rank, by stats added up, among all that were met on the
    same turn}, of the players who met enough of them. A lobby stronger by 0.1 costs its player half a place (2026-12-28)."""
    met = defaultdict(list)
    for g in found:
        for c in g.trace["combats"]:
            if not c["ghost"] and len(c["sides"]) == 2 and c["sides"][1].get("minions"):
                met[c["t"]].append((sum(m["atk"] + m["hp"] for m in c["sides"][1]["minions"]), player(g.lobby, g.trace["hero"])))
    ranks = defaultdict(list)
    for boards_met in met.values():
        if len(boards_met) >= least:
            order = np.sort([x for x, _ in boards_met])
            for x, who in boards_met:
                ranks[who].append((np.searchsorted(order, x, "left") + np.searchsorted(order, x, "right")) / 2 / len(order))
    return {who: round(float(np.mean(x)), 4) for who, x in ranks.items() if len(x) >= turns}


def positions(t: dict) -> list[dict]:
    """The state at the player's first decision of every turn of a trace."""
    first = {}
    for s, _ in zip(trace.states(t), t["decisions"]):
        first.setdefault(s["turn"], s)
    return list(first.values())


def build(g: games.Game, sim: Simulator) -> tuple[dict, Counter]:
    """A game's arrays and what became of its decisions."""
    r, tally = replay_game(sim, g.trace)
    n = len(r["action"])
    table = lambda k, dt: np.array(r[k], dt).reshape(n, -1 if n else 0)  # noqa: E731
    floats = table("floats", np.float16)
    if g.trace["place"] not in range(1, 9) or np.isnan(floats).any():  # learnt from, it would end a training
        raise ValueError(f"no such game: place {g.trace['place']}, or something that is no number")
    most = np.finfo(np.float16).max  # a minion past 655,040 Attack (an opponent's in 1 of 586 games), as play.finite has it
    return {"floats": np.nan_to_num(floats, posinf=most, neginf=-most), "cards": table("cards", np.int16), "masks": table("masks", np.bool_),
            "action": np.array(r["action"], np.int16), "place": np.uint8(g.trace["place"]), "held": held_out(g.lobby)}, tally


def write(found: list[games.Game], rules: str, out: Path, bgsim: Path) -> dict:
    """The samples and boards of one version's games in `out`; the summary."""
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "index.json"
    had, now = json.loads(index_path.read_text()) if index_path.exists() else {}, {}
    broken = set()
    exe, sim = hashlib.sha1(bgsim.read_bytes()).hexdigest()[:12], Simulator(bgsim, rules)
    try:
        for g in found:
            if g.trace["conceded"]:
                continue
            who = player(g.lobby, g.trace["hero"])
            key = f"{exe}:{hashlib.sha1(json.dumps(g.trace).encode()).hexdigest()[:12]}"
            if had.get(who, {}).get("key") == key and (out / f"{who}.npz").exists():
                now[who] = had[who]
                continue
            try:
                (arrays, tally), _ = build(g, sim), boards(g.trace)
            except Exception as e:  # one from a node may hold anything; what our own logs gave must work
                if g.path.name.endswith("-log.json"):
                    raise
                print(f"{g.path.name}: {type(e).__name__}: {str(e)[:120]}")
                broken.add(who)
                sim.close()
                sim = Simulator(bgsim, rules)
                continue
            np.savez_compressed(out / f"{who}.npz", **arrays)
            now[who] = {"key": key, "samples": len(arrays["action"]), **tally}
    finally:
        sim.close()
    for p in out.glob("*.npz"):
        if p.stem not in now:
            p.unlink()
    index_path.write_text(json.dumps(now, indent=1))
    found = [g for g in found if player(g.lobby, g.trace["hero"]) not in broken]
    lines = {}  # two players of one lobby both saw some of its boards: each once
    for g in found:
        for b in boards(g.trace):
            who = player(g.lobby, b["side"].get("hero"))
            lines.setdefault((who, b["turn"]), json.dumps({**b, "who": who, "held": held_out(g.lobby)}, ensure_ascii=False))
    (out / "boards.jsonl").write_text("".join(x + "\n" for x in lines.values()))
    hard = strengths(found)
    with (out / "positions.jsonl").open("w") as f:
        for g in found:
            if g.trace["conceded"]:
                continue
            about = {"who": player(g.lobby, g.trace["hero"]), "place": g.trace["place"], "held": held_out(g.lobby)}
            for s in positions(g.trace):
                f.write(json.dumps({**about, "hard": hard.get(about["who"]), "turn": s["turn"], "state": json.dumps(s)}) + "\n")
    total = Counter()
    for v in now.values():
        total.update({k: n for k, n in v.items() if k != "key"})
    decisions = sum(n for k, n in total.items() if k.endswith((": kept", ": dropped")))
    kept = total["kept, checked"] + total["kept, not checkable"]
    summary = {"rules": rules, "games": len(found), "conceded": sum(g.trace["conceded"] for g in found), "with decisions": len(now), "decisions": decisions, "kept": kept, "kept share": round(kept / max(decisions, 1), 3),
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
        if g.rules and g.whole and not left_alone(g.trace):
            by[g.rules].append(g)
    for rules, found in by.items():
        print(json.dumps(write(found, rules, args.out / rules, args.bgsim), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
