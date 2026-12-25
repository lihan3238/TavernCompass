"""Where guides come from: the comps in real boards, and which of them no guide covers.

  python -m tcai.mine [--guides DIR] [--real BOARDS.jsonl]

Every guide against the real boards (tcai.human's boards.jsonl: both sides of every combat of the games it has):
how many boards from turn 9 on held half its core, and their mean placement; then the 1st-3rd places' last boards
from turn 10 on, grouped by main tribe (of the most minions, at least three of them), each group's commonest cards
and the guide closest to them. A group no guide covers is a comp to write (docs/guide-format.md); a guide no real
board holds is one to doubt. Boards of one player on several turns all count, and any late board is a survivor's:
the placements flatter.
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
from taverncompass.guides import GuideBook  # noqa: E402
from . import games  # noqa: E402


def normal(cid: str) -> str:
    return cards.ids_by_name().get(cards.name_of(cid), cid)


def main_tribe(board) -> str:
    n = Counter(r for c in board for r in cards.races_of(c) if r != "ALL")
    if not n:
        return "MIXED"
    t, k = n.most_common(1)[0]
    return t if k >= 3 else "MIXED"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--guides", default=str(ROOT / "guides"))
    ap.add_argument("--real", default=str(games.human() / "boards.jsonl"))
    args = ap.parse_args()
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


if __name__ == "__main__":
    main()
