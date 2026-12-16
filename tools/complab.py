"""Grow the guides' comps in simulated games and measure them against real boards.

Usage:
  python3 tools/complab.py panel OUT.json LOG.gz...       real boards by turn, from logged combats
  python3 tools/complab.py run PANEL.json OUT.jsonl [--guides DIR] [--games 40] [--only NAME...] [--start TURN:TIER]
  python3 tools/complab.py report OUT.jsonl                 strength of each comp by turn
  python3 tools/complab.py search PANEL.json OUT.json TRIBE... [--steps 10]
                                                            build the strongest plan for a tribe
  python3 tools/complab.py climb PANEL.json OUT.json [--only NAME...]
                                                            improve each guide comp's card list

All but `panel` and `report` run tools/complab (cargo build --release there first; COMPLAB_HOST runs it
on another machine, see run_job). A plan's seat follows the
comp's core cards then its support cards, levels on the usual curve, and cannot die; at each
snapshot turn its board fights every top-4 board the logs saw at that turn. See
tools/complab/src/main.rs for the job format.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from taverncompass import events as ev  # noqa: E402
from taverncompass.game import Tracker  # noqa: E402
from taverncompass.guides import GuideBook  # noqa: E402

EXE = ROOT / "tools" / "complab" / "target" / "release" / "complab"
SNAPS = [6, 8, 10, 12, 14]
# The live rules (37.2, CN): the Timewarped Tavern on turns 6 and 9; no trinket offers, no Dark Gifts.
CFG = {"timewarp_enabled": True, "lesser_trinket_turn": 0, "greater_trinket_turn": 999, "dark_gift_unlock_turn": 999}


def games_of(path: Path):
    data = gzip.open(path).read() if path.suffix == ".gz" else path.read_bytes()
    t = Tracker()
    t.set_log_path("Hearthstone_2026_12_14_00_00_00")
    events = t.feed_lines(data.decode("utf-8", "replace").splitlines(keepends=True)) + t.close()
    return [e.game for e in events if isinstance(e, ev.GameEnded)]


def panel(out: Path, logs: list[str]) -> None:
    """Both sides of every logged combat, with the final place of the player behind each."""
    seen, by_turn = set(), defaultdict(list)
    for log in logs:
        for g in games_of(Path(log)):
            if g.game_seed in seen or g.spectated or not g.placement:
                continue
            seen.add(g.game_seed)
            for turn, c in g.combats.items():
                sides = c.get("sides") or []
                if len(sides) != 2:
                    continue
                opp = None if c.get("ghost") else g.opponents.get(c.get("seat"))
                for side, place in ((sides[0], g.placement), (sides[1], opp.place if opp else None)):
                    if side.get("minions") and place:
                        by_turn[turn].append({"place": place, "seed": g.game_seed, "side": side})
    out.write_text(json.dumps(by_turn, ensure_ascii=False))
    print(f"{len(seen)} games; boards by turn:", {t: len(v) for t, v in sorted(by_turn.items())})


def top_panel(path: Path, best: int = 4) -> dict:
    """The boards of players who finished in the top `best`, by turn, as complab takes them."""
    raw = json.loads(path.read_text())
    return {t: [b["side"] for b in v if b["place"] <= best] for t, v in raw.items()}


def plans_of(guides: Path | None, only: list[str], start: tuple | None = None) -> list[dict]:
    book = GuideBook(Path("/nonexistent"), builtin=guides or ROOT / "guides")
    book.refresh()
    out = []
    for c in book.comps:
        if only and c.name not in only:
            continue
        plan = {"name": c.name, "tribes": [t for t in c.tribes if t != "ALL"], "cards": list(c.core) + list(c.extra)}
        if start:
            plan["start"] = {"turn": start[0], "tier": start[1]}
        out.append(plan)
    return out


# COMPLAB_HOST: a Windows SSH host to run complab on, in its WSL (glibc 2.34 or later): this
# Linux build is copied to %USERPROFILE%\complab when it changed. A mingw build there was half as
# fast (its malloc, on many threads). Without a host complab runs here, at nice 19 on 4 threads:
# the game may be running on this machine.
HOST = os.environ.get("COMPLAB_HOST")
THREADS = int(os.environ.get("COMPLAB_THREADS", "20" if HOST else "4"))


def ssh(*cmd: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", "-o", "BatchMode=yes", HOST, *cmd], capture_output=True, text=True, **kw)


def upload_exe() -> None:
    have = ssh("wsl.exe", "-e", "sha256sum", "./complab/complab").stdout.split()[:1]
    if have != [hashlib.sha256(EXE.read_bytes()).hexdigest()]:
        ssh("if not exist complab mkdir complab")
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", str(EXE), f"{HOST}:complab/complab"], check=True,
                       capture_output=True)


_sent: dict[str, str] = {}


def remote_panel(pnl: dict) -> str:
    """Copy the panel to HOST once (named by its hash); its path there."""
    text = json.dumps({str(t): v for t, v in pnl.items()}, ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(text.encode()).hexdigest()[:16]
    if key not in _sent:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            f.write(text)
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f.name, f"{HOST}:complab/panel-{key}.json"],
                       check=True, capture_output=True)
        os.unlink(f.name)
        _sent[key] = f"complab/panel-{key}.json"  # ssh starts in the home folder
    return _sent[key]


_server: subprocess.Popen | None = None


def remote_job(job: dict) -> list[dict]:
    """Run a job on HOST through one `complab serve` kept open for the whole run (starting a
    process over SSH costs about 3 s there)."""
    global _server
    if _server is None or _server.poll() is not None:
        upload_exe()
        _server = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", HOST,
                                    "wsl.exe -e ./complab/complab serve"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    _server.stdin.write(json.dumps(job, ensure_ascii=False) + "\n")
    _server.stdin.flush()
    rows = []
    for line in _server.stdout:
        r = json.loads(line)
        if r.get("done"):
            return rows
        rows.append(r)
    raise RuntimeError(f"complab on {HOST} stopped (exit {_server.wait()})")


def run_job(plans: list[dict], pnl: dict, games: int, seed: int = 0, fights: int = 10, snaps: list[int] = SNAPS,
            per_game: bool = False) -> list[dict]:
    job = {"games": games, "seed": seed, "snap": snaps, "fights": fights, "cfg": CFG, "plans": plans,
           "threads": THREADS, "summary": not per_game}
    if HOST:
        job["panel_file"] = remote_panel(pnl)
        return remote_job(job)
    job["panel"] = {str(t): v for t, v in pnl.items() if int(t) in snaps}
    p = subprocess.run(["nice", "-n", "19", str(EXE)], input=json.dumps(job, ensure_ascii=False), capture_output=True,
                       text=True, check=True)
    if p.stderr.strip():
        print(p.stderr.strip(), file=sys.stderr)
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


def summary(rows: list[dict]) -> dict:
    """plan name -> turn -> (median stats, win share against the panel, games). Takes complab's
    lines per game or per plan (`summary` jobs)."""
    acc = defaultdict(lambda: defaultdict(lambda: [[], 0, 0, 0]))
    for r in rows:
        for t, s in (r.get("snaps") or {}).items():
            a = acc[r["name"]][int(t)]
            stats = s["stats"] if isinstance(s["stats"], list) else [s["stats"]]
            a[0] += stats
            a[1] += s["win"] + s["tie"] / 2
            a[2] += s["n"]
            a[3] += len(stats)
    return {name: {t: (statistics.median(a[0]), a[1] / a[2] if a[2] else None, a[3]) for t, a in sorted(by.items())}
            for name, by in acc.items()}


def report(rows: list[dict]) -> None:
    s = summary(rows)
    print(f"{'流派':16s}" + "".join(f"{'T' + str(t):>16s}" for t in SNAPS))
    order = sorted(s, key=lambda n: -(s[n].get(12, (0, 0, 0))[1] or 0))
    for name in order:
        cells = []
        for t in SNAPS:
            v = s[name].get(t)
            cells.append(f"{v[0]:>7.0f} {v[1]:>6.0%}  " if v and v[1] is not None else f"{'':>16s}")
        print(f"{name[:14]:16s}" + "".join(cells))


def catalog() -> list[dict]:
    p = subprocess.run([str(EXE), "catalog"], capture_output=True, text=True, check=True)
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


def score(v: dict) -> float:
    """A plan's strength: its mean win share against the panel on turns 12 and 14, up to 90%
    (the logged boards are beaten); past that, how big its board is on turn 14 (a tenfold board
    counts as 5 points)."""
    ws = [v[t][1] for t in (12, 14) if t in v and v[t][1] is not None]
    win = sum(ws) / len(ws) if ws else 0.0
    return min(win, 0.9) + 0.05 * math.log10(1 + (v.get(14) or (0,))[0])


START = {"turn": 9, "tier": 5}
SCORED = [12, 14]  # the turns `score` reads
TIMEWARP_MAX = 2  # the Minor and Major Timewarp each give a minion or two


def search(pnl: dict, tribe: str, steps: int, games: int = 30, final: int = 120, top: int = 3) -> dict:
    """Greedy: add, one at a time, the shop card (Tier 1-6, the tribe's or neutral) that most raises
    the plan's score. Then, on that plan, each Timewarp minion of the tribe or neutral in its own
    slot (in place of the plan's seventh minion): what the Minor and Major Timewarp should take."""
    every = [c for c in catalog() if not c["races"] or tribe in c["races"] or "ALL" in c["races"]]
    cands = [c for c in every if c["pool"] == "shop" and 1 <= c["tier"] <= 6]
    plan: list[str] = []
    out = []
    for _ in range(steps):
        trial = [c for c in cands if c["name"] not in plan]
        plans = [{"name": c["name"], "tribes": [tribe], "cards": plan + [c["name"]], "start": START} for c in trial]
        first = summary(run_job(plans, pnl, games, seed=len(plan) * 1000, snaps=SCORED))
        best = sorted(trial, key=lambda c: -score(first.get(c["name"], {})))[:top]
        again = summary(run_job([p for p in plans if p["name"] in {c["name"] for c in best}], pnl, final, seed=50_000 + len(plan)))
        pick = max(best, key=lambda c: score(again.get(c["name"], {})))
        plan.append(pick["name"])
        v = again[pick["name"]]
        out.append((pick["name"], pick["pool"], pick["tier"], score(v), {t: (round(x[0]), round(x[1], 3)) for t, x in v.items()}))
        print(f"  +{pick['name']}  T{pick['tier']}  得分 {score(v):.2f}  胜率 T12 {v.get(12, (0, 0))[1]:.0%} T14 "
              f"{v.get(14, (0, 0))[1]:.0%}  身材 T12 {v.get(12, (0, 0))[0]:.0f} T14 {v.get(14, (0, 0))[0]:.0f}", flush=True)
    # Timewarp: each candidate first in the plan, so it is in hand from the start turn.
    base = summary(run_job([{"name": "plan", "tribes": [tribe], "cards": plan, "start": START}], pnl, final, seed=90_000))
    b = score(base["plan"])
    tws = [c for c in every if c["pool"] == "timewarp"]
    plans = [{"name": c["name"], "tribes": [tribe], "cards": [c["name"]] + plan, "start": START} for c in tws]
    res = summary(run_job(plans, pnl, games, seed=91_000))
    ranked = sorted(tws, key=lambda c: -score(res.get(c["name"], {})))
    timewarp = {}
    for tier in (3, 5):
        best = [c for c in ranked if c["tier"] == tier][:6]
        again = summary(run_job([p for p in plans if p["name"] in {c["name"] for c in best}], pnl, final, seed=92_000))
        timewarp[tier] = sorted(((c["name"], round(score(again[c["name"]]) - b, 3)) for c in best), key=lambda x: -x[1])
        print(f"  {'小' if tier == 3 else '大'}时空扭曲:", "  ".join(f"{n} {d:+.2f}" for n, d in timewarp[tier]), flush=True)
    return {"plan": out, "base": b, "timewarp": timewarp}


def climb(pnl: dict, name: str, tribes: list[str], plan: list[str], rounds: int = 8, games: int = 30,
          final: int = 120, top: int = 3) -> dict:
    """Local search from a guide's plan: each round tries every swap of one of its first seven
    cards (the board it starts from) for a shop card of its tribes or a neutral one, dropping a
    card and adding one at the end; the best of them, checked again with more games, is kept when
    it beats the current plan."""
    every = catalog()
    names = {c["name"] for c in every if c["pool"] == "shop" and 1 <= c["tier"] <= 6
             and (not c["races"] or "ALL" in c["races"] or set(c["races"]) & set(tribes))}
    tribe = tribes or []

    def plans_for(cards_: list[list[str]]) -> list[dict]:
        return [{"name": str(i), "tribes": tribe, "cards": c, "start": START} for i, c in enumerate(cards_)]

    cur = [n for n in dict.fromkeys(plan)]
    cur_v = summary(run_job(plans_for([cur]), pnl, final, seed=70_000, snaps=SCORED))["0"]
    start_v = cur_v
    history = []
    for r in range(rounds):
        moves = []
        for i in range(min(7, len(cur))):
            moves += [cur[:i] + [c] + cur[i + 1:] for c in sorted(names - set(cur))]
        moves += [cur[:i] + cur[i + 1:] for i in range(len(cur)) if len(cur) > 4]
        if len(cur) < 10:
            moves += [cur + [c] for c in sorted(names - set(cur))]
        first = summary(run_job(plans_for(moves), pnl, games, seed=71_000 + r, snaps=SCORED))
        best = sorted(range(len(moves)), key=lambda i: -score(first.get(str(i), {})))[:top]
        again = summary(run_job(plans_for([moves[i] for i in best]), pnl, final, seed=72_000 + r, snaps=SCORED))
        k = max(range(len(best)), key=lambda i: score(again[str(i)]))
        if score(again[str(k)]) <= score(cur_v) + 0.01:
            break
        new = moves[best[k]]
        history.append({"out": [c for c in cur if c not in new], "in": [c for c in new if c not in cur],
                        "score": round(score(again[str(k)]), 3)})
        cur, cur_v = new, again[str(k)]
        print(f"  {name}: -{','.join(history[-1]['out']) or '无'} +{','.join(history[-1]['in']) or '无'} "
              f"得分 {score(cur_v):.2f}", flush=True)
    view = lambda v: {t: (round(x[0]), round(x[1], 3)) for t, x in v.items()}  # noqa: E731
    return {"start": plan, "start_score": round(score(start_v), 3), "start_view": view(start_v),
            "plan": cur, "score": round(score(cur_v), 3), "view": view(cur_v), "history": history}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("panel")
    a.add_argument("out")
    a.add_argument("logs", nargs="+")
    a = sub.add_parser("run")
    a.add_argument("panel")
    a.add_argument("out")
    a.add_argument("--guides")
    a.add_argument("--games", type=int, default=40)
    a.add_argument("--only", nargs="*", default=[])
    a.add_argument("--start", help="TURN:TIER: start from the finished comp (its first 7 minions) on that turn")
    a = sub.add_parser("report")
    a.add_argument("rows")
    a = sub.add_parser("climb")
    a.add_argument("panel")
    a.add_argument("out")
    a.add_argument("--only", nargs="*", default=[])
    a = sub.add_parser("search")
    a.add_argument("panel")
    a.add_argument("out")
    a.add_argument("tribes", nargs="+")
    a.add_argument("--steps", type=int, default=10)
    args = ap.parse_args()
    if args.cmd == "panel":
        panel(Path(args.out), args.logs)
    elif args.cmd == "run":
        start = tuple(int(x) for x in args.start.split(":")) if args.start else None
        rows = run_job(plans_of(Path(args.guides) if args.guides else None, args.only, start), top_panel(Path(args.panel)),
                       args.games, per_game=True)
        Path(args.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        report(rows)
    elif args.cmd == "climb":
        pnl, res = top_panel(Path(args.panel)), {}
        for plan in plans_of(None, args.only):
            res[plan["name"]] = r = climb(pnl, plan["name"], plan["tribes"], plan["cards"])
            print(f"{plan['name']}: {r['start_score']:.2f} -> {r['score']:.2f}  {' '.join(r['plan'])}", flush=True)
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False))
    elif args.cmd == "search":
        pnl, res = top_panel(Path(args.panel)), {}
        for tribe in args.tribes:
            print(tribe, flush=True)
            res[tribe] = search(pnl, tribe, args.steps)
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False))
    elif args.cmd == "report":
        report([json.loads(x) for x in Path(args.rows).read_text().splitlines() if x.strip()])


if __name__ == "__main__":
    main()
