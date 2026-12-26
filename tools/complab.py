"""Check a comp, look for new ones: comps grown in simulated games and measured against real boards.

Usage:
  python3 tools/complab.py check NAME... [--guides DIR] [--quick] [--hold SPELL...] [--try CARD...] [--games 24] [--out OUT.json]
                                                            is this guide any good, and which cards make it so
                                                            (no NAME: every guide; --quick: without the cards)
  python3 tools/complab.py explore OUT.txt TRIBE... [--seeds 6] [--keep 4]
                                                            new comps of these tribes, as draft guides for `check`
  python3 tools/complab.py improve OUT.txt NAME... [--guides DIR] [--seeds 3] [--keep 1]
                                                            the same, grown from two cards of each of these guides,
                                                            beside the guide as it is
  python3 tools/complab.py evolve FOUND.json [--minutes 15] [--size 7] [--guides DIR]
                                                            the strongest comp of every tribe, for each of three grades
                                                            of how hard it is to find; goes on from FOUND.json. With
                                                            --size 4, the strongest four cards, the rest bought in play.
                                                            --around CARD...: instead, the strongest with each of these;
                                                            --without CARD...: none of these, to get another mechanism
  python3 tools/complab.py judge FOUND.json [--out JUDGED.json]
                                                            the best of those played by the look-ahead pilot, against
                                                            real boards the search has not seen
  python3 tools/complab.py swaps CARD... [--hold SPELL]     which cards could stand in for each card of a board

`check` deals the comp on turn 9 to the look-ahead pilot (tools/complab/src/expert.rs), which plays
it and the REFERENCES to turn 16; their boards fight each other and real ones. It says what the comp
is worth once held; `explore` screens with the rule bot, then hands its best to the same pilot. How
hard the core is to find is estimated apart (`refreshes`), and only real games settle it.

Needs tools/complab built (cargo build --release there); COMPLAB_HOST runs it on another machine. With the rule bot
a plan's seat buys the comp's core cards, then its support cards, levels on the usual curve and cannot die; at each
snapshot turn its board fights the best players' real boards of that turn. See tools/complab/src/main.rs for the job format.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ai")]
from tcai import games  # noqa: E402
from taverncompass import cards  # noqa: E402
from taverncompass.guides import TRIBES, Comp, GuideBook, parse, review  # noqa: E402
from taverncompass.pool import COPIES, SHOP_MINIONS  # noqa: E402

SCORED = [12, 14]  # the turns `score` reads
EXE = ROOT / "tools" / "complab" / "target" / "release" / "complab"


# COMPLAB_HOST: a Windows SSH host to run complab on, in its WSL (glibc 2.34 or later): this
# Linux build is copied to %USERPROFILE%\complab when it changed. A mingw build there was half as
# fast (its malloc, on many threads). Without a host complab runs here, at nice 19 on 4 threads:
# the game may be running on this machine. The other machine is shared: a tenth of it stays free, and ten busy threads already read as all of it.
HOST = os.environ.get("COMPLAB_HOST")
THREADS = int(os.environ.get("COMPLAB_THREADS", "6" if HOST else "4"))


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
        _server = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30",
                                    "-o", "LogLevel=ERROR", HOST,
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


def run_job(plans: list[dict], pnl: dict, games: int, seed: int = 0, fights: int = 10, snaps: list[int] = SCORED) -> list[dict]:
    job = {"games": games, "seed": seed, "snap": snaps, "fights": fights, "plans": plans,
           "threads": THREADS}
    return send(job, panel={t: v for t, v in pnl.items() if HOST or int(t) in snaps})


def send(job: dict, rules: str = "", **panels: dict) -> list[dict]:
    """Run a job on HOST, or here (there under another version of the rules when asked). `panels` are its fields that hold boards by turn."""
    if HOST:
        return remote_job(job | {f"{k}_file": remote_panel(v) for k, v in panels.items()})
    job |= {k: {str(t): v for t, v in pnl.items()} for k, pnl in panels.items()}
    p = subprocess.run(["nice", "-n", "19", str(EXE)], input=json.dumps(job, ensure_ascii=False), capture_output=True,
                       text=True, check=True, env=os.environ | ({"HSBG_RULES": rules} if rules else {}))
    if p.stderr.strip():
        print(p.stderr.strip(), file=sys.stderr)
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


def summary(rows: list[dict]) -> dict:
    """plan name -> turn -> (median stats, win share against the panel, games), from complab's lines."""
    acc = defaultdict(lambda: defaultdict(lambda: [[], 0, 0, 0]))
    for r in rows:
        for t, s in (r.get("snaps") or {}).items():
            a = acc[r["name"]][int(t)]
            a[0] += s["stats"]
            a[1] += s["win"] + s["tie"] / 2
            a[2] += s["n"]
            a[3] += len(s["stats"])
    return {name: {t: (statistics.median(a[0]), a[1] / a[2] if a[2] else None, a[3]) for t, a in sorted(by.items())}
            for name, by in acc.items()}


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


# ---------------------------------------------------------------- the look-ahead pilot

REFERENCES = ["关键词元素", "手牌鱼人", "巨狼野兽", "圣盾机械", "挂机野猪"]  # what a comp is compared with
PILOT_SNAPS = [10, 12, 14, 16]
FORMED_FROM = 9  # real boards from this turn on count as a finished comp
JUDGED = (12, 14, 16)  # the turns its strength is the mean of
LOOKS = {"screen": 3, "confirm": 8}  # playouts per action: fewer, and the pilot plays no better than the rule bot
LATEST = 15  # few games last longer: the boards of later turns count as this one's


def real_boards() -> list[dict]:
    """The boards of real games of the present version (ai/tcai/human.py)."""
    return [json.loads(line) for line in (games.human() / "boards.jsonl").read_text().splitlines()]


def bench(rows: list[dict], half: int | None, best: int) -> dict:
    """Boards of players who finished in the top `best`, by turn; `half` splits the players in two."""
    out = defaultdict(list)
    for r in rows:
        mine = half is None or int(hashlib.md5(str(r["who"]).encode()).hexdigest(), 16) % 2 == half
        if mine and r["place"] and r["place"] <= best and r["turn"] >= 9 and len(out[min(r["turn"], LATEST)]) < 40:
            out[min(r["turn"], LATEST)].append(r["side"])
    return {t: v for t, v in out.items() if v}


def pilot(plans: list[dict], games: int, seed: int = 0) -> list[dict]:
    """The plans, the references first, played by the look-ahead pilot: its lines (expert.rs)."""
    rows = real_boards()
    job = {"expert": LOOKS, "refs": len(REFERENCES), "games": games, "seed": seed, "snap": PILOT_SNAPS, "plans": plans,
           "threads": THREADS, "keep": True}
    return send(job, panel=bench(rows, 0, 4), test=bench(rows, 1, 2))


def strength(lines: list[dict], plan: int, refs: list[int], turns=JUDGED) -> dict[int, float]:
    """game -> its mean win share against the reference comps' boards, over `turns`."""
    by_game = defaultdict(list)
    for r in lines:
        if r["plan"] == plan and r["turn"] in turns:
            faced = [r["vs"][str(q)] for q in refs if q != plan and str(q) in r["vs"]]
            for i, k in enumerate(r["games"]):
                by_game[k].append(statistics.mean(v[i] for v in faced))
    return {k: statistics.mean(v) for k, v in by_game.items() if len(v) == len(turns)}


def versus(a: dict[int, float], b: dict[int, float]) -> tuple[float, float]:
    """How much better a does than b, game by game, and the standard error."""
    d = [a[k] - b[k] for k in a if k in b]
    return statistics.mean(d), statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else float("inf")


def average(v: dict[int, float]) -> tuple[float, float]:
    return versus(v, dict.fromkeys(v, 0.0))


FINAL_RE = re.compile(r"成型阵容：([^\n]*)")
TIMES_RE = re.compile(r"[×xX*](\d)")


def kept(c: Comp) -> list[str]:
    """The guide's cards once it is complete: its 过渡 cards are for the turns before."""
    return c.core + [n for n in c.extra if n not in c.early]


def final_board(c: Comp) -> list[str]:
    """The guide's finished board: the minions its 成型阵容 line names ("血鳍智者×2" is two), or its
    core and support cards in order. Seven at most."""
    minions = {r[1] for r in cards.pool() if r[2] == "MINION"}
    out = []
    if m := FINAL_RE.search(c.tips):
        for part in re.split(r"[、，,；;]", m.group(1)):
            name = max((n for n in minions if part.strip().startswith(n)), key=len, default=None)
            if name:
                n = TIMES_RE.search(part)
                out += [name] * (int(n.group(1)) if n else 1)
    for n in c.core if out else kept(c):
        if n in minions and n not in out:
            out.append(n)
    return out[:7]


def held_spells(c: Comp) -> list[str]:
    """Spells the tips say to keep ("剧烈生长别用掉，留作…")."""
    spells = {r[1] for r in cards.pool() if r[2] != "MINION"}
    return [n for n in c.core + c.extra if n in spells
            and re.search(re.escape(n) + "(别用|不要用|留着|留作|留在手)", c.tips)]


def refreshes(names: list[str], tier: int = 6) -> float:
    """Refreshes at `tier` until each of these has been seen once, on average, with nobody else
    taking any and an average lobby (5 of the 10 tribes): how hard they are to find."""
    size, of = 0.0, {}
    for _cid, name, kind, t, races, duos in cards.pool():
        if kind == "MINION" and t and t <= tier and not duos:
            size += COPIES[t] * (0.5 if races and "ALL" not in races else 1)
            of[name] = COPIES[t]
    miss = [(1 - of[n] / size) ** SHOP_MINIONS[tier] for n in dict.fromkeys(names) if n in of]
    out = 0.0
    for picks in range(1, 1 << len(miss)):
        some = [m for i, m in enumerate(miss) if picks >> i & 1]
        out += (-1) ** (len(some) + 1) / (1 - math.prod(some))
    return out


def seen(names: list[str], rows: list[dict]) -> list[int]:
    """The places of the real players who ever held all of these but one (two at least)."""
    places = {}
    for r in rows:
        have = {cards.name_of(m["card"]) for m in r["side"]["minions"]}
        if len(have & set(names)) >= max(2, len(set(names)) - 1):
            places[r["who"]] = r["place"]
    return sorted(p for p in places.values() if p)


def formed(comps: list[Comp], rows: list[dict]) -> dict[str, dict[int, list[float]]]:
    """guide id -> turn -> the win share of each real board that held most of its core (six in ten,
    three cards at least) against the other real boards of that turn. No pilot plays here, so this
    says how strong a comp is once players have it, and from which turn; few have had some comps."""
    named = [{cards.name_of(m["card"]) for m in r["side"]["minions"]} for r in rows]
    held = {c.id: [i for i, have in enumerate(named) if rows[i]["turn"] >= FORMED_FROM
                   and len(have & set(c.core)) >= max(min(3, len(set(c.core))), round(0.6 * len(set(c.core))))] for c in comps}
    turns = defaultdict(list)
    for r in rows:
        if r["side"]["minions"]:
            turns[r["turn"]].append(r)
    asked = [i for i in sorted({i for v in held.values() for i in v})
             if len([o for o in turns[rows[i]["turn"]] if o["who"] != rows[i]["who"]]) >= 8]
    meet = [{"turn": rows[i]["turn"], "side": rows[i]["side"],
             "opps": [o["side"] for o in turns[rows[i]["turn"]] if o["who"] != rows[i]["who"]][:60]} for i in asked]
    share = dict(zip(asked, (x["share"] for x in send({"meet": meet, "threads": THREADS})))) if meet else {}
    out: dict = {c.id: defaultdict(list) for c in comps}
    for c in comps:
        for i in held[c.id]:
            if i in share:
                out[c.id][rows[i]["turn"]].append(share[i])
    return out


def dealt(name: str, tribes: list[str], board: list[str], more: list[str] = (), hold: list[str] = (),
          turn: int = 9, tier: int = 5) -> dict:
    """A plan for the pilot: this board and these spells in hand on `turn`; `more` it buys when it can."""
    return {"name": name, "tribes": tribes, "cards": board + [n for n in more if n not in board], "hold": list(hold),
            "start": {"turn": turn, "tier": tier, "cards": board}}


def references(book: dict[str, Comp], **kw) -> list[dict]:
    return [dealt(c.name, [t for t in c.tribes if t != "ALL"], final_board(c), kept(c), **kw)
            for c in (book[n] for n in REFERENCES)]


def book_of(folder: Path | None) -> dict[str, Comp]:
    """The guides by name; of two with a name, the later version."""
    book = GuideBook(Path("/nonexistent"), builtin=folder or ROOT / "guides")
    book.refresh()
    return {c.name: c for c in book.comps}


def every_guide(folder: str | None, names: list[str]) -> list[Comp]:
    """The guides of a folder: those in use, or those of these names or ids, whether in use or not."""
    if not names:
        return list(book_of(Path(folder) if folder else None).values())
    comps = {c.id: c for f in sorted(Path(folder or ROOT / "guides").glob("*.txt")) if not f.name.startswith("_")
             for c in parse(f.read_text(encoding="utf-8-sig"), f.name)}
    if missing := set(names) - {x for c in comps.values() for x in (c.name, c.id)}:
        raise SystemExit(f"没有这些攻略：{'、'.join(missing)}")
    return [c for c in comps.values() if c.name in names or c.id in names]


def by_turn(lines: list[dict], plan: int, refs: list[int]) -> str:
    out = []
    for r in sorted((r for r in lines if r["plan"] == plan), key=lambda r: r["turn"]):
        vs = statistics.mean(average(strength(lines, plan, [q], (r["turn"],)))[0] for q in refs if q != plan)
        out.append(f"第 {r['turn']} 回合 {vs:.0%}/{statistics.mean(r['real']):.0%}")
    return "  ".join(out)


def variants(c: Comp, hold: list[str] | None, tries: list[str], quick: bool = False) -> list[dict]:
    """The guide's comp as it is, then (unless `quick`) with one thing changed at a time."""
    tribes = [t for t in c.tribes if t != "ALL"]
    board, hold = final_board(c), held_spells(c) if hold is None else hold
    minions = {r[1] for r in cards.pool() if r[2] == "MINION"}
    more = [n for n in kept(c) if n not in hold]
    spare = [n for n in more if n not in board and n in minions][:1]
    out = [dealt("原样", tribes, board, more, hold)]
    if set(more) - set(board):  # the pilot spends on the support cards it is given: a long list can cost 20 points
        out.append(dealt("不买辅助卡", tribes, board, [n for n in dict.fromkeys(board) if n not in hold], hold))
    if quick:
        return out
    for n in dict.fromkeys(board):  # in its place, the first support card not on the board
        out.append(dealt(f"去掉 {n}", tribes, [x for x in board if x != n] + spare * board.count(n), [x for x in more if x != n], hold))
    out += [dealt(f"不留 {n}", tribes, board, more, [x for x in hold if x != n]) for n in hold]
    return out + [dealt(f"换上 {n}", tribes, board[:-1] + [n], more, hold) for n in tries]


def check(comps: list[Comp], book: dict[str, Comp], hold: list[str] | None, tries: list[str], games: int,
          quick: bool = False) -> list[dict]:
    """What each guide's comp is worth once held, and which of its cards make it so."""
    rows = real_boards()
    asked = [variants(c, hold, tries, quick) for c in comps]
    plans, late = references(book), references(book, turn=11, tier=6)
    at = []  # where each comp's plans begin
    for vs in asked:
        at.append(len(plans))
        plans += vs
        late.append(vs[0] | {"start": vs[0]["start"] | {"turn": 11, "tier": 6}})
    formed_by = formed(comps, rows)
    with ThreadPoolExecutor() as pool:  # the texts first: the games take minutes
        played = pool.submit(lambda: (pilot(plans, games), pilot(late, max(games // 2, 8))))
        for c, vs in zip(comps, asked):
            real, held = seen(c.core, rows), formed_by[c.id]
            print(f"== {c.name}：{'、'.join(vs[0]['start']['cards'])}" + (f"；留着 {'、'.join(vs[0]['hold'])}" if vs[0]["hold"] else ""))
            for x in sum(review(c), []):
                print(f"  文字检查：{x}")
            print(f"  6 本刷齐核心平均要刷新 {refreshes(c.core):.0f} 次（参照 "
                  f"{'、'.join(f'{refreshes(book[n].core):.0f}' for n in REFERENCES)}）；"
                  f"实战里差一张以内凑齐核心的玩家 {len(real)} 人" + (f"，名次 {real}" if real else ""), flush=True)
            if held:
                print("  真人凑出大半核心后，对同回合真人阵容的胜率：" + "  ".join(
                    f"第 {t} 回合 {statistics.mean(v):.0%}（{len(v)} 套）" for t, v in sorted(held.items())), flush=True)
        lines, late_lines = played.result()

    out = []
    for i, (c, vs) in enumerate(zip(comps, asked)):
        ids = [q for q, n in enumerate(REFERENCES) if book[n].id != c.id]
        me, late_me = at[i], len(REFERENCES) + i
        own = strength(lines, me, ids)
        ours, err = average(own)
        others = {REFERENCES[q]: average(strength(lines, q, ids))[0] for q in ids}
        late_ours, late_err = average(strength(late_lines, late_me, ids))
        late_refs = statistics.mean(average(strength(late_lines, q, ids))[0] for q in ids)
        print(f"== {c.name}\n  强度 {ours:.0%} ± {err:.0%}（对参照攻略的平均胜率，第 12、14、16 回合），"
              f"在 {len(others) + 1} 套里排第 {1 + sum(v > ours for v in others.values())}："
              + "  ".join(f"{n} {v:.0%}" for n, v in sorted(others.items(), key=lambda x: -x[1])))
        print(f"  互打/对真人前两名：{by_turn(lines, me, ids)}")
        print(f"  第 11 回合才凑齐：{late_ours:.0%} ± {late_err:.0%}（参照也晚凑齐，平均 {late_refs:.0%}）")
        changes = {}
        for k, v in enumerate(vs[1:], me + 1):
            d, e = changes[v["name"]] = versus(strength(lines, k, ids), own)
            word = "变差" if d < -2 * e else "变好" if d > 2 * e else "差别在误差内"
            print(f"  {v['name']}：{d * 100:+.0f} ± {e * 100:.0f}  {word}")
        last = next((r for r in lines if r["plan"] == me and r["turn"] == PILOT_SNAPS[-1]), {})
        end, paid = last.get("cards", {}), last.get("paid", 0)
        if paid >= 1:
            print(f"  每回合自伤 {paid:.1f} 血：模拟里死不了，实际没有这么强")
        print("  第 16 回合场上（平均几张）："
              + "  ".join(f"{n} {v:.1f}" for n, v in sorted(end.items(), key=lambda x: -x[1])[:9]), flush=True)
        out.append({"id": c.id, "name": c.name, "strength": ours, "error": err, "references": others, "late": late_ours,
                    "late_references": late_refs, "changes": changes, "end": end, "paid": paid, "refreshes": refreshes(c.core),
                    "real": seen(c.core, rows), "formed": formed_by[c.id],
                    "turns": {t: average(strength(lines, me, ids, (t,)))[0] for t in PILOT_SNAPS}})
    return out


def screen(plans: list[dict], pnl: dict, games: int, seed: int) -> list[float]:
    """The rule bot's `score` of each plan: cheap, for picking what the pilot should play."""
    s = summary(run_job([p | {"name": str(i)} for i, p in enumerate(plans)], pnl, games, seed=seed, snaps=SCORED, fights=2))
    return [score(s.get(str(i), {})) for i in range(len(plans))]


def explore(tribes: list[str], book: dict[str, Comp], seeds: int, keep: int, of: Comp | None = None) -> list[dict]:
    """New comps of these tribes. A comp is cards that do more together than apart, so: every pair
    of cards (a minion of the tribes, and a minion or a spell kept in hand) is dealt to the rule bot;
    the pairs that beat their better half by most, and are in no guide's core, grow into full boards
    card by card; the look-ahead pilot plays the best of those beside the references. With `of`, the
    pairs are of that guide's cards, one of its core at least, and the guide itself plays too."""
    rows = real_boards()
    pnl = bench(rows, None, 4)
    every = [c for c in catalog() if c["pool"] != "timewarp" and 1 <= c["tier"] <= 6
             and (not c["races"] or "ALL" in c["races"] or set(c["races"]) & set(tribes))]
    spells = {c["name"] for c in every if c["pool"] == "spell"}
    own = [c["name"] for c in every if set(c["races"]) & set(tribes)]
    names = list(dict.fromkeys(c["name"] for c in every))
    known = [set(c.core) | set(c.extra) for c in book.values()]

    def plan(cs: list[str]) -> dict:
        return dealt("", tribes, [n for n in cs if n not in spells], hold=[n for n in cs if n in spells])

    alone = dict(zip(names, screen([plan([n]) for n in names], pnl, 24, 1)))
    if of:
        cs = [n for n in of.core + of.extra if n in alone]
        pairs = list(dict.fromkeys(tuple(sorted((a, b))) for a in of.core for b in cs if a != b and a in alone))
        got, best, known = {}, pairs, []
    else:
        pairs = list(dict.fromkeys(tuple(sorted((a, b))) for a in own for b in names if a != b))
        got = dict(zip(pairs, screen([plan(list(p)) for p in pairs], pnl, 8, 1000)))
        best = sorted(pairs, key=lambda p: -got[p])[:len(pairs) // 10]  # and those again, on other games
    got |= dict(zip(best, screen([plan(list(p)) for p in best], pnl, 40, 2000)))
    base = {n: max(alone[n], 0) for n in names}
    joint = {p: got[p] - max(base[p[0]], base[p[1]]) for p in best}
    starts, used = [], defaultdict(int)
    for p in sorted(best, key=lambda p: -joint[p]):
        if len(starts) < seeds and max(used[p[0]], used[p[1]]) < 2 and not any(set(p) <= k for k in known):
            starts.append(p)
            used[p[0]] += 1
            used[p[1]] += 1
            print(f"  配合：{p[0]} + {p[1]}  得分 {got[p]:.2f}，单独 {base[p[0]]:.2f}、{base[p[1]]:.2f}", flush=True)

    def partner(cs: list[str], n: str) -> float:
        return max([got.get(tuple(sorted((c, n))), 0) for c in cs] + [alone[n]])

    grown = []
    for i, p in enumerate(starts):
        cur = list(p)
        while sum(n not in spells for n in cur) < 7:
            # Its likely partners, and a second copy of what it has.
            more = sorted((n for n in names if n not in cur and not (n in spells and set(cur) & spells)),
                          key=lambda n: -partner(cur, n))[:30]
            more += [n for n in dict.fromkeys(cur) if n not in spells and cur.count(n) < 2]
            first = screen([plan(cur + [n]) for n in more], pnl, 16, 3000 + 100 * i + len(cur))
            top = sorted(zip(first, more), reverse=True)[:4]
            again = screen([plan(cur + [n]) for _, n in top], pnl, 80, 5000 + 100 * i + len(cur))
            cur.append(max(zip(again, (n for _, n in top)))[1])
        if all(len(set(cur) & set(g)) < 5 for g in grown):
            grown.append(cur)
            print(f"  成套：{'、'.join(cur)}", flush=True)

    refs = references(book)
    as_is = [variants(of, None, [], quick=True)[0]] if of else []
    lines = pilot(refs + [plan(g) for g in grown] + as_is, 12)
    ids = list(range(len(refs)))
    out, races = [], cards.races_by_name()
    for i, g in enumerate(grown, len(refs)):
        s, e = average(strength(lines, i, ids))
        minions = [n for n in g if n not in spells]
        paid = next((r["paid"] for r in lines if r["plan"] == i and r["turn"] == PILOT_SNAPS[-1]), 0)
        out.append({"board": minions, "paid": paid, "hold": [n for n in g if n in spells], "strength": s, "error": e,
                    "tribes": [t for t in tribes if any(t in races.get(n, ()) for n in minions)],
                    "refreshes": refreshes(minions), "real": seen(minions, rows)})
    refs_at = sorted((average(strength(lines, q, ids))[0] for q in ids), reverse=True)
    print("  参照攻略的强度：" + "  ".join(f"{v:.0%}" for v in refs_at))
    if of:
        ids = [q for q in ids if REFERENCES[q] != of.name]
        s, e = average(strength(lines, len(refs) + len(grown), ids))
        print(f"  原版 {of.name}[{of.id}]：{s:.0%} ± {e:.0%}")
    out.sort(key=lambda x: -x["strength"])
    for x in out:
        print(f"  强度 {x['strength']:.0%} ± {x['error']:.0%}  刷齐要 {x['refreshes']:.0f} 次  {'、'.join(x['board'])}"
              + (f"；留着 {'、'.join(x['hold'])}" if x["hold"] else "")
              + (f"；每回合自伤 {x['paid']:.1f} 血" if x["paid"] >= 1 else ""), flush=True)
    return out[:keep]


GRADES = 3  # of how hard a comp is to find
TRIES = (8, 24, 64)  # games of the rule bot a comp gets: all of them the first; the others while it may be the best of its cell


class Archive:
    """The comps tried, and the best of each cell: a tribe and a grade of `refreshes`, whose bounds are the thirds of what was
    tried of that tribe (MAP-Elites with sliding boundaries, Fontaine et al. 2019, arXiv 1904.10656, found many good Hearthstone
    decks where a search for the best one finds that one). A cell's best comes from chance as well as from strength,
    so whatever might be it plays more games, others than those that made it look good."""

    def __init__(self, path: Path, around: list[str] = ()):
        self.path, self.of, self.around = path, {}, list(around)  # `around`: a cell for each of these cards instead
        if path.exists():
            self.of = {tuple(x["board"]): x for x in json.loads(path.read_text())["tried"]}
        self.races = cards.races_by_name()

    @staticmethod
    def main(n: Counter, size: int) -> str:
        return next((t for t, k in n.most_common(1) if k >= min(3, (size + 1) // 2)), "")

    def tribe(self, board) -> str:
        return self.main(Counter(t for c in board for t in set(self.races.get(c, ())) - {"ALL"}), len(board))

    def add(self, board, hold, scores) -> dict:
        x = self.of.setdefault(tuple(board), {"board": list(board), "hold": hold, "tribe": self.tribe(board), "refreshes": refreshes(board), "games": 0, "score": 0.0})
        for got, n in scores:
            x["score"] = (x["score"] * x["games"] + got * n) / (x["games"] + n)
            x["games"] += n
        return x

    def cells(self) -> dict[tuple[str, int], list[dict]]:
        """(tribe, grade) -> its comps, the best first: by the score less what luck may have given it."""
        out = defaultdict(list)
        tribes = defaultdict(list)
        for i, n in enumerate(self.around):
            out[n, i] = [x for x in self.of.values() if n in x["board"]]
        for x in self.of.values() if not self.around else ():
            tribes[x["tribe"]].append(x)
        for t, xs in tribes.items():
            at = sorted(x["refreshes"] for x in xs)
            cuts = [at[len(at) * k // GRADES] for k in range(1, GRADES)]
            for x in xs:
                out[t, sum(x["refreshes"] >= c for c in cuts)].append(x)
        return {k: sorted(v, key=lambda x: -self.sure(x)) for k, v in out.items()}

    @staticmethod
    def sure(x: dict) -> float:
        return x["score"] - 0.35 / max(x["games"], 1) ** 0.5  # a game's score varies by about 0.35

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tried": list(self.of.values())}, ensure_ascii=False))
        tmp.replace(self.path)


def evolve(path: Path, book: list[Comp], minutes: float, size: int = 7, around: list[str] = (), without: list[str] = (),
           batch: int = 160) -> Archive:
    """Strong comps of every tribe, bred from the guides' and from the boards of real players who did well: cards of one of a
    cell's best are exchanged for others, or for those of another of its tribe, and the rule bot plays it. The boards it is
    measured by are of half of the real players; `judge` takes the others."""
    rng, rows = random.Random(time.time_ns()), real_boards()
    pnl, races, arc = bench(rows, 0, 4), cards.races_by_name(), Archive(path, around)
    every = [c for c in catalog() if c["pool"] != "timewarp" and 1 <= c["tier"] <= 6 and c["name"] not in without]
    spells = {c["name"] for c in every if c["pool"] == "spell"}
    minions = {c["name"] for c in every} - spells
    of_tribe = lambda t: [n for n in minions if t in races.get(n, ())]  # noqa: E731
    neutral = [n for n in minions if not races.get(n) or "ALL" in races[n]]
    seed = int(time.time()) % 10**6 * 1000

    def plan(board, hold, tribe):
        return dealt("", [tribe] if tribe else [], list(board), hold=hold)

    def play(xs: list[tuple], n: int) -> None:
        nonlocal seed
        seed += 1000
        for (b, h), g in zip(xs, screen([plan(b, h, arc.tribe(b)) for b, h in xs], pnl, n, seed)):
            arc.add(b, h, [(g, n)])

    def whole(names) -> tuple | None:
        b = tuple(sorted(n for n in names if n in minions))
        return b if len(b) == size and max(Counter(b).values()) <= 2 and (not around or set(b) & set(around)) else None

    def filled(names, tribe):
        """A board of `size` from one of another: what is missing comes from its tribe and from no tribe."""
        names = [n for n in names if n in minions]
        names = rng.sample(names, size) if len(names) > size else names
        return whole(names + rng.sample(of_tribe(tribe) + neutral if tribe else sorted(minions), size - len(names)))

    if not arc.of:
        first = [(filled(final_board(c), next((t for t in c.tribes if t != "ALL"), "")), held_spells(c)[:1]) for c in book for _ in range(3 if size == 7 else 8)]
        for r in rows:
            if r["place"] and r["place"] <= 4 and r["turn"] >= 11:
                names = [cards.name_of(m["card"]) for m in r["side"]["minions"]]
                first.append((filled(names, arc.tribe(names)), []))
        for n in around:  # with cards of its tribe, or of any one
            first += [(filled([n] * rng.choice((1, 1, 2)), next(iter(races.get(n) or ()), "") or rng.choice(list(TRIBES.values()))), []) for _ in range(60)]
        first = list({b: (b, h) for b, h in first if b}.values())
        print(f"起步：{len(first)} 套（攻略和真人前四名的）", flush=True)
        play(first, TRIES[0])
    t0, k = time.time(), 0
    while time.time() - t0 < minutes * 60:
        cells = arc.cells()
        new = {}
        for _ in range(batch * 4):
            if len(new) >= batch:
                break
            at = rng.choice(list(cells))
            t = arc.tribe(rng.choice(cells[at][:3])["board"]) if around else at[0]
            mum = rng.choice(cells[at][:3])
            board, hold = list(mum["board"]), list(mum["hold"])
            if rng.random() < 0.25:  # some of another's of its tribe
                dad = rng.choice((cells.get((t, rng.randrange(GRADES))) or cells[at])[:40 if around else None])
                cut = rng.randrange(1, size)
                board, hold = rng.sample(board, cut) + rng.sample(dad["board"], size - cut), rng.choice([hold, dad["hold"]])
            for _ in range(1 + (rng.random() < 0.5) + (rng.random() < 0.25)):
                pick = rng.random()
                board[rng.randrange(size)] = rng.choice(board if pick < 0.15 else of_tribe(t) if t and pick < 0.7 else neutral)
            if rng.random() < 0.05:
                hold = [] if hold else [rng.choice(sorted(spells))]
            if (b := whole(board)) and b not in arc.of:
                new[b] = (b, hold)
        play(list(new.values()), TRIES[0])
        for n in TRIES[1:]:  # those that may be a cell's best, and the best itself, on games of their own
            again = [x for v in arc.cells().values() for x in sorted(v, key=lambda x: -x["score"])[:3] if n // 3 <= x["games"] < n * 4]
            if again:
                play([(tuple(x["board"]), x["hold"]) for x in again], n)
        k += 1
        if k % 10 == 0:
            arc.save()
            best = sorted((v[0] for v in arc.cells().values()), key=lambda x: -x["score"])
            print(f"{(time.time() - t0) / 60:.0f} 分钟，试过 {len(arc.of)} 套；各格最好的平均 {statistics.mean(x['score'] for x in best):.3f}，"
                  f"最高 {best[0]['score']:.3f}（{best[0]['games']} 局）", flush=True)
    arc.save()
    return arc


def judge(path: Path, book: dict[str, Comp], games: int = 12, each: int = 2) -> list[dict]:
    """The best comps of every cell of an archive (two, when they differ by nearly half), played by the look-ahead pilot beside
    the references: the search went by the rule bot's games, which are cheap and which it has fitted itself to."""
    refs, asked = references(book), []
    for (t, g), xs in sorted(Archive(path).cells().items()):
        took: list[dict] = []
        for x in xs:
            if x["games"] >= TRIES[-1] and all(sum((Counter(x["board"]) & Counter(o["board"])).values()) <= len(x["board"]) // 2 + 1 for o in took):
                took.append(x)
            if len(took) == each:
                break
        asked += [x | {"grade": g} for x in took]
    lines = pilot(refs + [dealt("", [x["tribe"]] if x["tribe"] else [], x["board"], hold=x["hold"]) for x in asked], games, seed=77)
    ids = list(range(len(refs)))
    for i, x in enumerate(asked, len(refs)):
        x["strength"], x["error"] = average(strength(lines, i, ids))
        mine = {r["turn"]: r for r in lines if r["plan"] == i}
        x["real"] = {t: statistics.mean(r["real"]) for t, r in sorted(mine.items())}
        x["paid"] = mine[PILOT_SNAPS[-1]].get("paid", 0) if PILOT_SNAPS[-1] in mine else 0
    print("  参照攻略：" + "  ".join(f"{n} {average(strength(lines, q, ids))[0]:.0%}" for q, n in enumerate(REFERENCES)))
    return sorted(asked, key=lambda x: -x["strength"])


def swaps(board: list[str], hold: list[str], games: int = 48) -> dict[str, list[tuple[str, float, float]]]:
    """card -> the cards that could take its place on this board, with how much the board is worth with each (the rule bot's score)
    and without either: a card whose absence costs nothing has no stand-ins, it has no part. Each is looked for with few
    games and measured with others."""
    races = cards.races_by_name()
    tribe = Archive.main(Counter(t for n in board for t in set(races.get(n, ())) - {"ALL"}), len(board))
    every = [c for c in catalog() if c["pool"] not in ("timewarp", "spell") and 1 <= c["tier"] <= 6]
    names = [n for n in dict.fromkeys(c["name"] for c in every) if not races.get(n) or {tribe, "ALL"} & set(races[n])]
    pnl = bench(real_boards(), 1, 4)

    def plan(b: list[str]) -> dict:
        return dealt("", [tribe] if tribe else [], b, hold=hold)

    out: dict[str, list[tuple[str, float, float]]] = {}
    asked = list(dict.fromkeys(board))
    rest = {c: board[:board.index(c)] + board[board.index(c) + 1:] for c in asked}
    whole, *gone = screen([plan(board)] + [plan(rest[c]) for c in asked], pnl, 4 * games, 1)
    print(f"  整套 {whole:.3f}")
    for c, without in zip(asked, gone):
        some = [n for n in names if n != c and rest[c].count(n) < 2]
        first = screen([plan(rest[c] + [n]) for n in some], pnl, games // 4, 1000)
        top = [n for _, n in sorted(zip(first, some), reverse=True)[:12]]
        out[c] = sorted(((n, v, without) for n, v in zip(top, screen([plan(rest[c] + [n]) for n in top], pnl, 4 * games, 2000))), key=lambda x: -x[1])
        print(f"  {c}：不带 {without:.3f}；换成 " + "、".join(f"{n} {v:.3f}" for n, v, _ in out[c][:6]), flush=True)
    return out


def draft(found: list[dict]) -> str:
    """The comps found as a guide file: for `check`, and to be finished by hand (its core, how to get there)."""
    zh = {v: k for k, v in reversed(TRIBES.items())}
    out = ["作者：Claude（模拟推演）", "来源：tools/complab.py explore 的草稿，没有检查过", "许可：CC0 1.0", ""]
    for i, x in enumerate(found, 1):
        board = "、".join(n + (f"×{x['board'].count(n)}" if x["board"].count(n) > 1 else "") for n in dict.fromkeys(x["board"]))
        out += [f"流派：{x['of'].name if x.get('of') else f'草稿 {i}'}", "种族：" + "、".join(zh[t] for t in x["tribes"]), "核心：" + "、".join(dict.fromkeys(x["board"]))]
        out += ["辅助：" + "、".join(x["hold"])] if x["hold"] else []
        out += [f"要点：成型阵容：{board}"] + [f"  {n}别用掉，留着" for n in x["hold"]] + ["评级：待验证"]
        out += [f"基于：{x['of'].id}", ""] if x.get("of") else [""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check")
    a.add_argument("names", nargs="*")
    a.add_argument("--guides")
    a.add_argument("--quick", action="store_true")
    a.add_argument("--hold", nargs="*", help="spells kept in hand (default: those the tips say to keep)")
    a.add_argument("--try", dest="tries", nargs="*", default=[], help="cards to try in place of the board's last one")
    a.add_argument("--games", type=int, default=24)
    a.add_argument("--out")
    a = sub.add_parser("explore")
    a.add_argument("out")
    a.add_argument("tribes", nargs="+", help="中文种族名")
    a.add_argument("--seeds", type=int, default=6)
    a.add_argument("--keep", type=int, default=4)
    a = sub.add_parser("improve")
    a.add_argument("out")
    a.add_argument("names", nargs="+")
    a.add_argument("--guides")
    a.add_argument("--seeds", type=int, default=3)
    a.add_argument("--keep", type=int, default=1)
    a = sub.add_parser("evolve")
    a.add_argument("out")
    a.add_argument("--minutes", type=float, default=15)
    a.add_argument("--size", type=int, default=7)
    a.add_argument("--around", nargs="*", default=[])
    a.add_argument("--without", nargs="*", default=[])
    a.add_argument("--guides")
    a = sub.add_parser("judge")
    a.add_argument("found")
    a.add_argument("--games", type=int, default=12)
    a.add_argument("--out")
    a = sub.add_parser("swaps")
    a.add_argument("cards", nargs="+")
    a.add_argument("--hold", nargs="*", default=[])
    args = ap.parse_args()
    zh = {v: k for k, v in reversed(TRIBES.items())}
    if args.cmd == "judge":
        res = judge(Path(args.found), book_of(None), args.games)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False))
        for x in res:
            print(f"强度 {x['strength']:.0%} ± {x['error']:.0%}  真人前两名 {'/'.join(f'{v:.0%}' for v in x['real'].values())}  "
                  f"{zh.get(x['tribe'], '混合')} 难度 {x['grade'] + 1}（{x['refreshes']:.0f} 次）  规则机器人 {x['score']:.2f}  {'、'.join(x['board'])}"
                  + (f"；留着 {x['hold'][0]}" if x["hold"] else "") + (f"；自伤 {x['paid']:.1f}" if x["paid"] >= 1 else ""))
    elif args.cmd == "swaps":
        swaps(args.cards, args.hold)
    elif args.cmd == "evolve":
        for (t, g), v in sorted(evolve(Path(args.out), every_guide(args.guides, []), args.minutes, args.size, args.around, args.without).cells().items()):
            x = v[0]
            print(f"{zh.get(t, t or '混合')} 难度 {g + 1}（刷齐 {x['refreshes']:.0f} 次） {x['score']:.3f}（{x['games']} 局） {'、'.join(x['board'])}" + (f"；留着 {x['hold'][0]}" if x["hold"] else ""))
    elif args.cmd == "check":
        res = check(every_guide(args.guides, args.names), book_of(None), args.hold, args.tries, args.games, args.quick)
        if args.out:
            Path(args.out).write_text(json.dumps(res, ensure_ascii=False))
    elif args.cmd == "explore":
        found = explore([TRIBES[t] for t in args.tribes], book_of(None), args.seeds, args.keep)
        Path(args.out).write_text(draft(found), encoding="utf-8")
    elif args.cmd == "improve":
        found, book = [], book_of(None)
        for c in every_guide(args.guides, args.names):
            print(f"== {c.name}", flush=True)
            found += [x | {"of": c} for x in explore([t for t in c.tribes if t != "ALL"], book, args.seeds, args.keep, c)]
            Path(args.out).write_text(draft(found), encoding="utf-8")


if __name__ == "__main__":
    main()
