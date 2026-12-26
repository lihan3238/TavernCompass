"""Every opponent (the second window) and the card shown when a leaderboard portrait is hovered."""
from __future__ import annotations

from ..events import BgGame
from .base import Cell, Panel, TIER_MARK, ago_text, board_lines, board_summary, hp_text


def lobby(game: BgGame, shown: int | None = None) -> Panel | None:
    """Every opponent in leaderboard order, with the board seen at the last combat against
    them (the leaderboard shows their health and tier already). The next opponent is marked; the
    dead are greyed with their turn. One seat's board is spelled out minion by minion: `shown`,
    else the next opponent's (a click on a row switches it, see Session.action; 0 shows none).
    Narrow on purpose: it sits in the strip left of the leaderboard (about 225 pixels at 1080p)."""
    if not game.opponents or not game.hero_card or game.finished:
        return None
    rows = []
    ops = sorted(game.opponents.values(), key=lambda o: (o.dead_turn is not None, o.drawn or o.place or 9, o.player_id))
    shown = game.next_opponent if shown is None else shown
    for o in ops:
        dead = o.dead_turn is not None
        nxt = o.player_id == game.next_opponent
        act = f"seat:{o.player_id}"
        when = f"第 {o.dead_turn} 回合出局" if dead else ago_text(game.turn - o.board_turn) if o.board else ""
        # in leaderboard order already: no place column
        rows.append([Cell(("▶ " if nxt else "") + (o.hero_name or "?"), "dim" if dead else "bold" if nxt else "", act),
                     Cell(when, "dim", act)])
        if o.board and not dead:
            rows.append([Cell("  " + board_summary(o.board, 2), "dim", act)])
        if o.player_id == shown and o.board:
            rows += [[Cell("  " + line, "", act)] for line in board_lines(o.board, per_row=1)]
    return Panel("lobby", "对手", rows=rows, compact=True)


def leaderboard_slot(width: int, height: int, x: float, y: float) -> int | None:
    """Which leaderboard portrait (0 = the top, first place) the game draws at (x, y) of a
    width x height client area, or None. The game draws in a 4:3 area centred in the window;
    the portraits are squares of 0.69/8 of the height from 0.15 of it down, at its left edge
    (HDT's mouse-over regions, from its MIT branch)."""
    if width <= 0 or height <= 0:
        return None
    tile = height * 0.69 / 8
    i = int((y - height * 0.15) // tile)
    if not 0 <= i < 8:
        return None
    ratio = (4 / 3) / (width / height)
    left = width * ratio * 0.001 * (7 - i) + width * (1 - ratio) / 2
    return i if left <= x < left + tile else None


def slot_top(height: int, slot: int) -> float:
    return height * 0.15 + height * 0.69 / 8 * slot


def seat_at(game: BgGame, slot: int) -> int | None:
    """The opponent seat the game draws in a leaderboard slot (slots go by place); None for ours or unknown."""
    for o in sorted(game.opponents.values(), key=lambda o: o.player_id):
        if (o.drawn or o.place) == slot + 1:
            return o.player_id
    return None


def seat_card(game: BgGame, seat: int) -> Panel | None:
    """A hovered leaderboard portrait: that player's tier, health and last board against us."""
    o = game.opponents.get(seat)
    if o is None or game.finished or not game.hero_card:
        return None
    state = f"第 {o.dead_turn} 回合出局" if o.dead_turn is not None else \
        f"{hp_text(o.health, o.armor)} 血"
    rows = [[Cell(f"{state}  {o.tier} 本" + (f"  三连 {o.triples}" if o.triples else ""), "dim")]]
    ups = "  ".join(f"{TIER_MARK[t - 1]}{turn}" for t, turn in sorted(o.tier_turns.items()) if 2 <= t <= 7)
    if ups:
        rows.append([Cell(f"升本 {ups}", "dim")])
    if o.triples_by_tier:
        rows.append([Cell("三连 " + "  ".join(f"{TIER_MARK[t - 1]}×{n}" for t, n in sorted(o.triples_by_tier.items())),
                          "dim")])
    if o.board:
        rows.append([Cell(f"{ago_text(game.turn - o.board_turn)}  {board_summary(o.board)}")])
        rows += [[Cell(line)] for line in board_lines(o.board, per_row=1)]
    else:
        rows.append([Cell("未交手", "dim")])
    return Panel("seat", o.hero_name or "?", rows=rows)
