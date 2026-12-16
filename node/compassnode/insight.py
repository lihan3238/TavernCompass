"""What the pages show about a comp line beyond its rating: who followed it at which landmark turn
and where they finished. It walks the seats exactly as taverncompass.ratings.rate does (same
lines, weights and baselines), only keeping the sums apart per turn; the node tests check that
the per-turn sums add up to the line's rating.
"""
from __future__ import annotations

import math

from taverncompass import ratings

PLACE_SD = 2.29  # standard deviation of a place drawn evenly from 1..8: the spread of one game


def interval(mean: float, n: float) -> tuple[float, float] | None:
    """A 95% interval for a mean of n places (or residuals), from PLACE_SD: wide on purpose."""
    if n <= 0:
        return None
    half = 1.96 * PLACE_SD / math.sqrt(n)
    return round(mean - half, 2), round(mean + half, 2)


def line_details(records, comps) -> dict[str, dict]:
    """Line root -> {"turns": {turn: [games, Σw, Σw², Σw·residual]}, "places": [players per final
    place 1..8 among those who followed it], "final_places": [the same for completed final boards]}."""
    lines = ratings.Lines(comps)
    seats = ratings.merge(records)
    ws = ratings.weights(seats)
    hero, alive = ratings._baselines(seats, ws)
    out: dict[str, dict] = {}

    def line(root):
        return out.setdefault(root, {"turns": {t: [0, 0.0, 0.0, 0.0] for t in ratings.LANDMARKS},
                                     "places": [0] * 8, "final_places": [0] * 8})

    for s, w in zip(seats, ws):
        if not w:
            continue
        followed = set()
        for turn in ratings.LANDMARKS:
            if not s.alive_at(turn):
                break
            board = s.boards.get(turn) or s.boards.get(turn - 1)
            hit = lines.best(board) if board else None
            if hit is None or hit[0] in followed:
                continue
            followed.add(hit[0])
            b = alive[turn]
            r = s.place - (b + hero.get(s.hero, 0.0) * (b - 1) / 3.5)
            acc = line(hit[0])["turns"][turn]
            acc[0] += 1
            acc[1] += w
            acc[2] += w * w
            acc[3] += w * r
            line(hit[0])["places"][s.place - 1] += 1
        if s.final is not None and s.settled:
            hit = lines.best(s.final, ratings.FINAL_SHARE)
            if hit is not None:
                line(hit[0])["final_places"][s.place - 1] += 1
    return out


def turn_rows(detail: dict | None) -> list[dict]:
    """Per landmark turn: players who took up the comp then, their effective games and mean
    residual (places against those alive at that turn; negative is better), with a 95% interval."""
    rows = []
    for turn in ratings.LANDMARKS:
        n, sw, sw2, swr = detail["turns"][turn] if detail else (0, 0.0, 0.0, 0.0)
        n_eff = sw * sw / sw2 if sw2 else 0.0
        mean = swr / sw if sw else None
        rows.append({"turn": turn, "games": n, "n_eff": round(n_eff, 1),
                     "mean": None if mean is None else round(mean, 2),
                     "interval": interval(mean, n_eff) if mean is not None else None})
    return rows
