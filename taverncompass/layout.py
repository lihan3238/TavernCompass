"""Where the game draws things, and where our windows can sit without covering them.

The game draws in a centred 4:3 play area whose size follows the window's height; on a wider
window the strips left and right of it are empty (HDT's model, from its MIT branch:
ScreenRatio r = (4/3) / (W/H), x of fraction f = W*r*f + W*(1-r)/2). At 1920x1080 the play
area is x 240-1680, the leaderboard portraits are at x 240-335 from y 162 (0.15 H) in squares
of 0.69 H / 8, the shop row is y 300-491 and our board y 508-678. Rectangles are
(left, top, width, height) on the screen; `rect` is the game's client area.
"""
from __future__ import annotations

GAP = 6  # pixels between our window and what it sits beside
DESIGN_HEIGHT, DESIGN_PPI = 1080, 120  # what the sizes are made for: a 1080-high game at 125% scaling


def text_scale(rect, px_per_inch: float) -> float:
    """How much larger our text must be to keep its size beside the game's: the game draws in
    proportion to its window's height, our fonts are in points (Tk turns them into pixels by the
    screen's scaling). 1 when within 5% of the design (1080 high at 125%); 1.6 for a 2160-high
    game at 150%."""
    if not rect or not rect[3] or not px_per_inch:
        return 1.0
    f = (rect[3] / DESIGN_HEIGHT) / (px_per_inch / DESIGN_PPI)
    return 1.0 if abs(f - 1) < 0.05 else round(f, 2)


def play_area(rect) -> tuple[float, float]:
    """(left, right) screen x of the area the game draws in."""
    left, top, w, h = rect
    ratio = min(1.0, (4 / 3) / (w / h)) if w and h else 1.0
    x0 = left + w * (1 - ratio) / 2
    return x0, x0 + w * ratio


def left_pillar(rect) -> tuple[float, float]:
    """(left, width) of the empty strip left of the play area (and of the leaderboard)."""
    x0, _ = play_area(rect)
    return rect[0], max(0.0, x0 - rect[0] - GAP)


def right_pillar(rect) -> tuple[float, float]:
    _, x1 = play_area(rect)
    return x1 + GAP, max(0.0, rect[0] + rect[2] - x1 - GAP)


def leaderboard_top(rect) -> float:
    return rect[1] + rect[3] * 0.15


def strip_bottom(key: str, rect) -> float:
    """Lowest y a window in a strip may reach: the left one to 1000 of 1080 and the right one to
    960 (the game's social button and menu gear sit in the corners below)."""
    return rect[1] + rect[3] * (1000 if key in ("main", "lobby") else 960) / 1080


def spot(key: str, rect, size, below=None) -> tuple[int, int]:
    """Default top-left corner of one of our windows (size: its width and height) for a window the
    player has not dragged. Each sits where the game draws nothing:
    - main (the left block) in the strip left of the leaderboard, from its top down;
    - guide in the strip right of the play area, near the top;
    - banner (combat odds, a lethal warning) centred in the band above the tavern keeper;
    - lobby (every opponent) under the main window, tiers (the minion table) under the guide:
      `below` is the (left, top, width, height) of the window to go under, when it is shown."""
    left, top, w, h = rect
    ww, wh = size
    if key in ("main", "lobby"):
        x, _ = left_pillar(rect)
        y = leaderboard_top(rect)
    elif key in ("guide", "tiers"):
        x, _ = right_pillar(rect)
        y = top + h * 0.06
    elif key == "banner":
        return int(left + (w - ww) / 2), int(top + h * 0.005)
    else:
        raise KeyError(key)
    if key in ("lobby", "tiers") and below is not None:
        y = below[1] + below[3] + GAP
    return int(x + (2 if key in ("main", "lobby") else 0)), int(y)


def shop_slot(rect, k: int, n: int) -> tuple[float, float]:
    """(centre x, top y) of the k-th of n cards in the shop row (HDT: 138 px slots centred on the
    window, the row from y 300 at 1080p; the Tavern spell takes the last slot). Checked on a 4K
    screenshot of six minions and a spell (2026-12-17)."""
    left, top, w, h = rect
    scale = h / 1080
    return left + w / 2 + (138 * k - 69 * n + 69) * scale, top + 300 * scale


def hero_option(rect, i: int) -> tuple[float, float]:
    """(centre x, top y) of the i-th hero offered (HDT's hero guide areas: x 322.8 + 338.4 i,
    237.6 wide, from y 227 at 1920x1080)."""
    x0, _ = play_area(rect)
    scale = rect[3] / 1080
    return x0 + (322.8 - 240 + 118.8 + 338.4 * i) * scale, rect[1] + 227 * scale
