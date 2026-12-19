"""Comps in winning boards: real ones (where guides come from), and the network's (its meta).

  python -m tcai.mine real [--guides DIR] [--real BOARDS.jsonl]
  python -m tcai.mine play CHECKPOINT RAW.jsonl [--games 64] [--depth 0] [--seed 1]
  python -m tcai.mine report RAW.jsonl [--guides DIR] [--real BOARDS.jsonl] [--min 24]

real: every guide against the real boards (tcai.human's boards.jsonl: both sides of every
combat of the games it has): how many boards from turn 9 on held half its core, and their mean
placement; then the 1st-3rd places' last boards from turn 10 on, grouped by main tribe, each
group's commonest cards and the guide closest to them. A group no guide covers is a comp to
write (docs/guide-format.md); a guide no real board holds is one to doubt. Boards of one player
on several turns all count, and any late board is a survivor's: the placements flatter.

play: lobbies of eight network seats (by the policy, or with --depth N the training search), one
batch per tribe forced into the lobby (RulesConfig.lobby_types), keeping every seat's final board,
its placement, and its tier and board at the start of turns 4-14 (Arena.set_comps marks). One JSON
line per game: {"tribe", "placements", "finals", "marks": {turn: [[tier, board], ...]}}.

report: what the network's lobbies play (not guides: their meta is its own, train.TIER_TURN;
with l11 at 253000 every group was of tier 1-3 cards no real late board held). The 1st and 2nd
places' final boards, grouped by their main tribe (the tribe of the most
minions, at least three of them; else 混合). Per group of at least --min boards:
- core: the cards on at least 35% of them (at most 6), support: 15-35% (at most 4); timewarp
  cards (not in the shop pool) go to the tips, as the guide format wants them;
- early (过渡): cards on at least 25% of the same seats' turn-6 boards and under 10% of their finals;
- 成型: the core's highest tier, and the first turn by which half of these seats held half the core;
- the guide sharing most of its core (its id for 基于 when they share half of the new core);
- real boards (tcai.human's boards.jsonl, turn 10 on): how many held half the core, and those
  players' mean placement: a comp no real player has put together is a guess.
`place` is the mean placement of every seat of these lobbies whose final board held half the
core: flattered by survival, so it ranks comps, it does not rate them. Prints the comps in the
guide format.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from taverncompass import cards  # noqa: E402
from taverncompass.events import RACE_ZH  # noqa: E402

TRIBES = ("BEAST", "DEMON", "DRAGON", "ELEMENTAL", "MECHANICAL", "MURLOC", "NAGA", "PIRATE", "QUILBOAR", "UNDEAD")
MARKS = list(range(4, 15))
CORE, SUPPORT, EARLY, LATE = 0.35, 0.15, 0.25, 0.10


def play(args):
    import numpy as np
    import tcarena

    from . import train as T
    from .comps import load

    dev = "cuda"
    L = tcarena.layout()
    net = load(args.checkpoint, L, dev, np.load(args.text))
    with open(args.out, "a", encoding="utf-8") as out:
        for t in TRIBES:
            rules = json.loads(T.LIVE_RULES)
            rules["lobby_types"] = [t]
            phases = [(16, 1), (8, 2), (4, 4)] if args.depth else []
            a = tcarena.Arena(args.games, args.seed, json.dumps(rules), phases=phases, c_q=8.0, explore=False,
                              record=0.0, depth=[args.depth])
            a.set_comps(json.dumps([None] * 8), MARKS)
            n = 0
            while n < args.games:
                T.act(a, (net, None), L, dev)
                places = [np.frombuffer(bytes(p), np.uint8).tolist() for p in a.take_placements()]
                for p, f, m in zip(places, a.take_finals(), a.take_marks()):
                    if n < args.games:
                        marks = {str(turn): [[tier, b] for tier, b in seats] for turn, seats in zip(MARKS, m)}
                        print(json.dumps({"tribe": t, "placements": p, "finals": f, "marks": marks}), file=out)
                        n += 1
            print(t, n, flush=True)


def normal(cid: str) -> str:
    return cards.ids_by_name().get(cards.name_of(cid), cid)


def in_pool(cid: str) -> bool:
    return cards.name_of(cid) in cards.ids_by_name()


def main_tribe(board) -> str:
    n = Counter(r for c in board for r in cards.races_of(c) if r != "ALL")
    if not n:
        return "MIXED"
    t, k = n.most_common(1)[0]
    return t if k >= 3 else "MIXED"


def real_boards(path):
    out = []
    if path and Path(path).exists():
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            if r.get("turn", 0) >= 10 and r.get("place"):
                out.append((r["place"], {normal(m["card"]) for m in r["side"]["minions"]}))
    return out


def real(args):
    from taverncompass.guides import GuideBook

    rows = [json.loads(line) for line in open(args.real, encoding="utf-8")]
    rows = [r for r in rows if r.get("place")]
    for r in rows:
        r["board"] = {normal(m["card"]) for m in r["side"]["minions"]}
    book = GuideBook(Path(args.guides))
    book.refresh()
    ids = cards.ids_by_name()
    guides = [(c, {ids[n] for n in c.core if n in ids}) for c in book.everything]
    print(f"{len(rows)} 个实战阵容")
    for c, core in guides:
        held = [r["place"] for r in rows if r["turn"] >= 9 and 2 * len(core & r["board"]) >= len(core)]
        print(f"{c.file} {c.name}（{c.id}）：第 9 回合起 {len(held)} 个阵容凑齐一半核心"
              + (f"，平均第 {sum(held) / len(held):.1f} 名" if held else ""))
    last = {}
    for r in rows:  # a player's last board: hero, placement and hero powers tell players apart
        k = (r["side"]["hero"], r["place"], len(r["side"].get("powers", [])))
        if k not in last or r["turn"] > last[k]["turn"]:
            last[k] = r
    groups = defaultdict(list)
    for r in last.values():
        if r["turn"] >= 10 and r["place"] <= 3:
            groups[main_tribe(r["board"])].append(r["board"])
    print()
    for t, bs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        freq = Counter(c for b in bs for c in b)
        twice = {c for c, k in freq.items() if k >= 2}
        best, core = max(guides, key=lambda g: len(g[1] & twice))
        print(f"{RACE_ZH.get(t, t)} 前三 {len(bs)} 个：" + "、".join(f"{cards.name_of(c)} {k}" for c, k in freq.most_common(10))
              + f"\n  最像：{best.name}（{len(core & twice)} 张核心出现两次以上）")


def report(args):
    from taverncompass.guides import GuideBook

    games = [json.loads(line) for line in open(args.raw, encoding="utf-8")]
    seats = []  # (placement, final, {turn: (tier, board)})
    for g in games:
        for s in range(8):
            marks = {int(t): (b[s][0], [normal(c) for c in b[s][1]]) for t, b in g["marks"].items()}
            seats.append((g["placements"][s], [normal(c) for c in g["finals"][s]], marks))
    groups = defaultdict(list)
    for x in seats:
        if x[0] <= 2:
            groups[main_tribe(x[1])].append(x)
    book = GuideBook(Path(args.guides))
    book.refresh()
    guides = [(c, {cards.ids_by_name().get(n) for n in c.core}) for c in book.everything]
    real = real_boards(args.real)
    for tribe, xs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(xs) < args.min:
            continue
        freq = Counter(c for x in xs for c in set(x[1]))
        share = {c: k / len(xs) for c, k in freq.items()}
        ranked = [c for c, _ in freq.most_common()]
        core = [c for c in ranked if share[c] >= CORE and in_pool(c)][:6]
        if len(core) < 2:
            continue
        support = [c for c in ranked if SUPPORT <= share[c] < CORE and in_pool(c)][:4]
        timewarp = [c for c in ranked if share[c] >= SUPPORT and not in_pool(c)][:3]
        six = Counter(c for x in xs if 6 in x[2] for c in set(x[2][6][1]))
        early = [c for c, k in six.most_common() if k / len(xs) >= EARLY and share.get(c, 0) < LATE and in_pool(c)
                 and c not in core][:3]
        need = (len(core) + 1) // 2
        holds = [x for x in seats if len(set(core) & set(x[1])) >= need]
        place = sum(x[0] for x in holds) / len(holds)
        turn = next((t for t in MARKS if sum(len(set(core) & set(x[2].get(t, (0, []))[1])) >= need for x in xs)
                     >= len(xs) / 2), 0)
        tier = max(cards.tier_of(c) for c in core)
        ids = set(core)
        best, overlap = None, 0
        for c, gcore in guides:
            k = len(ids & gcore)
            if k > overlap:
                best, overlap = c, k
        real_hold = [p for p, b in real if len(ids & b) >= need]
        name = lambda cs: "、".join(cards.name_of(c) for c in cs)  # noqa: E731
        print(f"# {RACE_ZH.get(tribe, tribe)}: {len(xs)} 个前二的终局阵容；凑齐一半核心的 {len(holds)} 个座位平均第 {place:.2f} 名；"
              f"实战第 10 回合起的 {len(real)} 个阵容里 {len(real_hold)} 个凑齐一半核心"
              + (f"，平均第 {sum(real_hold) / len(real_hold):.1f} 名" if real_hold else "")
              + (f"；最像的攻略：{best.name}（{best.id}，共有 {overlap} 张核心）" if best else ""))
        print("# 占比：" + "  ".join(f"{cards.name_of(c)} {share[c]:.0%}" for c in core + support))
        print(f"种族：{RACE_ZH.get(tribe, '')}" if tribe != "MIXED" else "种族：")
        print(f"核心：{name(core)}")
        if support:
            print(f"辅助：{name(support)}")
        if early:
            print(f"过渡：{name(early)}")
        print(f"成型：{tier} 本" + (f"，第 {turn} 回合前后" if turn else ""))
        if timewarp:
            print(f"要点：时空扭曲可选：{name(timewarp)}")
        if best and 2 * overlap >= len(core):
            print(f"基于：{best.id}")
        print()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("play")
    p.add_argument("checkpoint")
    p.add_argument("out")
    p.add_argument("--games", type=int, default=64)
    p.add_argument("--depth", type=int, default=0)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--text", default=str(ROOT / "ai/runs/cardtext.npy"))
    boards = str(Path.home() / ".local/share/taverncompass/human/boards.jsonl")
    r = sub.add_parser("report")
    r.add_argument("raw")
    r.add_argument("--guides", default=str(ROOT / "guides"))
    r.add_argument("--real", default=boards)
    r.add_argument("--min", type=int, default=24)
    q = sub.add_parser("real")
    q.add_argument("--guides", default=str(ROOT / "guides"))
    q.add_argument("--real", default=boards)
    args = ap.parse_args()
    {"play": play, "report": report, "real": real}[args.cmd](args)


if __name__ == "__main__":
    main()
