"""What the pages show beyond a rating: intervals, and a guide's rating split by the landmark turn
its followers took it up at (taverncompass.ratings.Rating.turns; the node tests check that the
parts add up to the rating).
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


def turn_rows(turns: dict | None) -> list[dict]:
    """Per landmark turn: players who took up the guide then, their effective games and mean
    residual (places against those alive at that turn; negative is better), with a 95% interval."""
    rows = []
    for turn in ratings.LANDMARKS:
        n, sw, sw2, swr = (turns or {}).get(turn) or (0, 0.0, 0.0, 0.0)
        n_eff = sw * sw / sw2 if sw2 else 0.0
        mean = swr / sw if sw else None
        rows.append({"turn": turn, "games": n, "n_eff": round(n_eff, 1),
                     "mean": None if mean is None else round(mean, 2),
                     "interval": interval(mean, n_eff) if mean is not None else None})
    return rows
