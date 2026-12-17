"""Between games: waiting, the end of a game, the turn-by-turn review."""
from __future__ import annotations

from .. import cards, ratings
from ..events import BgGame, RACE_ZH
from .base import SEP, Cell, Panel, fmt_delta, place_style, record_text, result_text, sparkline, watched


def waiting(status: str, problem: str | None = None, rating: int | None = None, guides=None,
            session=(), ratings=(), shown: str | None = None, notice=()) -> Panel:
    """Between games: the current session (store.Store.session), newest first; a click on a game
    spells out its final board (`shown`: that game's seed). `notice`: one-time hints."""
    rows = ([[Cell(problem, "bad")]] if problem else []) + [[Cell(n, "gold")] for n in notice]
    trend = f" {sparkline(ratings)}" if len(ratings) >= 2 else ""
    rows.append([Cell("等待对局")] + ([Cell(f"分数 {rating}{trend}", "dim")] if rating else []))
    if session:
        rows += [[]] + session_rows(session, shown)
    return Panel("waiting", "酒馆罗盘", rows=rows,
                 footer=guide_status(guides) + ([Cell(status, "dim")] if status else []))


SESSION_SHOWN = 8  # games of the session listed, newest first; the head line counts them all


def session_rows(games, shown: str | None) -> list:
    """The current session (store.Store.session, newest first): totals, then the newest games;
    a click on one spells out its final board (shown: that game's seed)."""
    places = [g["place"] for g in games]
    rated = [g for g in games if g["before"] is not None and g["after"] is not None]
    head = f"本次 {len(games)} 局  均 {sum(places) / len(places):.1f} 名"
    if rated:
        start, end = rated[-1]["before"], rated[0]["after"]
        head += f"  {start}→{end}  {end - start:+d}"
    rows = [[Cell(head, "dim")]]
    for g in games[:SESSION_SHOWN]:
        act = f"game:{g['seed']}"
        delta = g["after"] - g["before"] if g["before"] is not None and g["after"] is not None else None
        comp = RACE_ZH.get(g["comp"], g["comp"]) if g["comp"] else ""
        rows.append([Cell(g["hero"] or "?", "", act), Cell(f"第 {g['place']} 名", place_style(g["place"]), act),
                     Cell(fmt_delta(delta), "good" if delta and delta > 0 else "bad" if delta and delta < 0 else "dim", act),
                     Cell(comp, "dim", act)])
        if g["seed"] == shown:
            rows += [[Cell(""), Cell(final_minion_text(m), "dim", act)] for m in g["board"]]
    if len(games) > SESSION_SHOWN:
        rows.append([Cell(f"更早的 {len(games) - SESSION_SHOWN} 局没列出", "dim")])
    return rows


def final_minion_text(m) -> str:
    """A final board entry [card id, attack, health] as "12/14 金拔线机"."""
    card, atk, hp = m
    return f"{atk}/{hp} {'金' if card.endswith('_G') else ''}{cards.name_of(card) or card}"


def interrupted(game: BgGame) -> Panel:
    """The client stopped in the middle of a game (crash, quit, lost connection and restart)."""
    return Panel("waiting", "对局中断", rows=[
        [Cell(f"{game.hero_name or '这局'}  第 {game.turn} 回合中断", "bad")],
        [Cell("重连后继续", "dim")]])


def guide_status(book) -> list[Cell]:
    """Between games: how many comps were imported, which of the player's own the ratings retired
    (taverncompass.ratings: they still show, marked), and what in the files needs fixing."""
    if book is None or (not book.comps and not book.errors):
        return []
    out = [Cell(f"攻略 {len(book.comps)} 个流派", "dim")] if book.comps else []
    retired = [c for c in book.comps if c.learned and c.learned.get("status") == "retired"]
    if retired:
        shown = SEP.join(f"{c.name} {ratings.text(c.learned)}" for c in retired[:3]) + ("…" if len(retired) > 3 else "")
        out.append(Cell(f"自己的淘汰 {len(retired)}{SEP}{shown}", "dim"))
    out += [Cell(e, "bad") for e in book.errors[:3]]
    unknown = [(c.name, n) for c in book.comps for n in c.unmatched()]
    if unknown:
        shown = "、".join(f"{n}（{c}）" for c, n in unknown[:4]) + ("…" if len(unknown) > 4 else "")
        out.append(Cell(f"认不出 {len(unknown)} 个名字：{shown}", "bad"))
    return out


REVIEW_NAME = 4  # characters of a hero's name in the review: it sits in the strip left of the leaderboard


def review(game: BgGame) -> Panel | None:
    """After a game: one row per turn, narrow enough for the strip left of the leaderboard (the
    totals of gold and rerolls are in the end panel). A fight against a dead seat's last board
    shows that hero's name dim, as the game greys its portrait."""
    if not game.turns:
        return None
    rows = []
    for r in game.turns.values():
        o = game.opponents.get(r.opponent)
        name = ((o.hero_name if o else "") or "—").split("·")[0]
        if len(name) > REVIEW_NAME:
            name = name[:REVIEW_NAME - 1] + "…"
        ghost = o is not None and o.dead_turn is not None and o.dead_turn < r.turn
        rows.append([Cell(str(r.turn), "dim"), Cell(str(r.tier)), Cell(name, "dim" if ghost or not r.result else ""),
                     Cell(result_text(r), {"W": "good", "L": "bad"}.get(r.result, "dim")),
                     Cell("" if r.health is None else str(r.health), "dim")])
    return Panel("review", "对局复盘", header=["回合", "等级", "对手", "结果", "血"], rows=rows, compact=True)


def game_end(game: BgGame, rating=None, session=(), shown: str | None = None) -> Panel:
    """rating: (before, after) read from the game's memory or HDT's file, or None while unknown; session: store.Store.session(),
    listed under the result."""
    if game.completed:
        result = Cell(f"第 {game.placement} 名", place_style(game.placement))
    elif game.spectated:
        result = Cell("离开观战", "dim")
    else:
        result = Cell("对局中断", "dim")
    rows = [[Cell(game.hero_name or game.hero_card, "bold"), result, Cell(f"{game.turn} 回合", "dim")]]
    if game.final_board:
        n = sum(1 for m in game.final_board if game.comp in m.races or "ALL" in m.races)
        comp = RACE_ZH.get(game.comp, game.comp) + (f" {n}/{len(game.final_board)}" if game.comp != "MIXED" else "")
        rows.append([Cell("阵容", "dim"), Cell(comp)])
    if game.results():
        recs = game.turns.values()
        rows.append([Cell("战斗", "dim"), Cell(record_text(game))])
        unspent = sum(r.unspent for r in recs)
        rows.append([Cell("操作", "dim"), Cell(f"刷新 {sum(r.rerolls for r in recs)}  冻结 {sum(r.freezes for r in recs)}"
                                              + (f"  浪费铸币 {unspent}" if unspent else ""), "")])
    if rating and rating[0] is not None and rating[1] is not None:
        d = rating[1] - rating[0]
        rows.append([Cell("分数", "dim"), Cell(f"{rating[0]} → {rating[1]}  {d:+d}", "good" if d > 0 else "bad" if d < 0 else "")])
    if session:
        rows += [[]] + session_rows(session, shown)
    return Panel("end", watched("对局结束", game), rows=rows)
