"""python -m taverncompass --stats: your recorded results, printed as tables."""
from __future__ import annotations

from . import cards, ratings
from . import events as ev
from .panels import ingame
from .store import Store


def print_guides(book) -> None:
    """The imported guides: how many, what the ratings say of them, and what in the files needs fixing
    (for who writes them: the overlay says nothing of this)."""
    if not book.comps and not book.errors:
        return
    print(f"\n攻略 {len(book.comps)} 篇")
    for c in book.comps:
        r = c.learned or {}
        if r.get("status") == "retired":
            print(f"  {c.name}：已淘汰（{ratings.text(r)}）")
        elif r.get("tier"):
            print(f"  {c.name}：{r['tier']}，{r['games']} 局{'' if r.get('firm') else '，初步'}")
        if c.unmatched():
            print(f"  {c.name}：认不出 {'、'.join(c.unmatched())}")
    for e in book.errors:
        print(f"  {e}")


def print_stats(store: Store) -> int:
    rows = store.per_hero()
    total = store.totals()
    if not total.placements:
        print("还没有记录到完整对局。")
        return 0
    p = total.placements
    net = f"，分数合计 {total.rating_delta:+d}" if total.rating_delta is not None else ""
    print(f"共 {len(p)} 局，平均排名 {sum(p) / len(p):.2f}{net}")
    print(f"{'英雄':<12}{'场次':>4}{'均名':>7}{'前四':>6}{'吃鸡':>6}{'分数/局':>8}")
    for name, n, avg, top4, first, delta in rows:
        d = f"{delta:+.0f}" if delta is not None else "—"
        print(f"{name:<12}{n:>4}{avg:>7.2f}{top4 * 100:>5.0f}%{first * 100:>5.0f}%{d:>8}")
    picks = store.per_pick()
    if picks:
        print(f"\n{'选过的卡':<16}{'场次':>4}{'均名':>7}{'前四':>6}{'吃鸡':>6}{'分数/局':>8}")
        for cat, card, n, avg, top4, first, delta in picks:
            d = f"{delta:+.0f}" if delta is not None else "—"
            label = f"{ingame.OFFER_KINDS.get(cat, cat)}·{cards.name_of(card) or card}"
            print(f"{label:<16}{n:>4}{avg:>7.2f}{top4 * 100:>5.0f}%{first * 100:>5.0f}%{d:>8}")
    anomalies = store.per_anomaly()
    if anomalies:
        print(f"\n{'规则':<16}{'场次':>4}{'均名':>7}{'前四':>6}{'吃鸡':>6}{'分数/局':>8}")
        for dbf, n, avg, top4, first, delta in anomalies:
            d = f"{delta:+.0f}" if delta is not None else "—"
            print(f"{cards.name_of_dbf(dbf) or dbf:<16}{n:>4}{avg:>7.2f}{top4 * 100:>5.0f}%{first * 100:>5.0f}%{d:>8}")
    comps = store.per_comp()
    if comps:
        print(f"\n{'终局阵容':<10}{'场次':>4}{'均名':>7}{'前四':>6}{'吃鸡':>6}{'分数/局':>8}")
        for comp, n, avg, top4, first, delta in comps:
            d = f"{delta:+.0f}" if delta is not None else "—"
            print(f"{ev.RACE_ZH.get(comp, comp):<10}{n:>4}{avg:>7.2f}{top4 * 100:>5.0f}%{first * 100:>5.0f}%{d:>8}")
    races = sorted(store.race_spreads().items(), key=lambda x: x[1].avg_place)
    if races:
        print_spreads("大厅有该种族", [(ev.RACE_ZH.get(r, r), sp) for r, sp in races])
    combos = store.combo_spreads()
    if combos:
        print_spreads("种族组合（2 局以上）", [(" ".join(ev.RACE_ZH.get(r, r) for r in rs), sp) for rs, sp in combos])
    return 0


def print_spreads(title: str, rows) -> None:
    """rows: (label, store.Spread); one column per place, then the net rating change."""
    import unicodedata

    def pad(text, width):  # Chinese characters take two columns in a terminal
        return text + " " * (width - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text))

    width = max(len(title), *(len(label) for label, _ in rows)) * 2 + 2
    print("\n" + pad(title, width) + f"{'局':>4}{'均名':>6}{'前四':>6}  " + "".join(f"{i:>3}" for i in range(1, 9)) + "    净分")
    for label, sp in rows:
        net = "—" if sp.net is None else f"{sp.net:+d}"
        print(pad(label, width) + f"{sp.games:>5}{sp.avg_place:>8.2f}{sp.top4 * 100:>7.0f}%  "
              + "".join(f"{n or '·':>3}" for n in sp.places) + f"{net:>8}")
