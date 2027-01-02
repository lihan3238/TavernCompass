#!/usr/bin/env python3
"""What our windows cover on games of many shapes: full screens from 5:4 to 21:9, desktops at 100-200%, games in a window.

  python3 tools/shapes.py [--lang en] [SHAPE]      (needs a display and the system's Tk, as tools/preview.py does)
Draws every panel of a fixture game with the real Overlay and puts it where window.place would; a line for each shape with
what is covered, and by how much in pixels of a 1080-high game. About 20 seconds. To see one: tools/preview.py --game.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import preview  # noqa: E402


def full(w, h, ppi):
    return (0, 0, w, h), (0, 0, w, h), ppi


DESKTOP = (0, 0, 1920, 1040)  # of a 1080p screen, without the taskbar
SHAPES = {  # the game's picture, what we may use of its screen, pixels an inch
    "1080p 100%": full(1920, 1080, 96), "1080p 125%": full(1920, 1080, 120), "1080p 150%": full(1920, 1080, 144),
    "768p": full(1366, 768, 96), "1440p": full(2560, 1440, 96), "4K 150%": full(3840, 2160, 144), "4K 200%": full(3840, 2160, 192),
    "21:9": full(2560, 1080, 96), "21:9 1440p": full(3440, 1440, 96),
    "16:10 1200p 125%": full(1920, 1200, 120), "16:10 1600p 150%": full(2560, 1600, 144), "16:10 Mac": full(1440, 900, 96),
    "3:2": full(2160, 1440, 144), "4:3": full(1440, 1080, 96), "5:4": full(1280, 1024, 96),
    "maximized window": ((0, 30, 1920, 1010), DESKTOP, 120), "window 1600x900": ((160, 60, 1600, 900), DESKTOP, 120),
    "window 1280x720": ((320, 180, 1280, 720), DESKTOP, 120), "window 1280x720 in the corner": ((0, 30, 1280, 720), DESKTOP, 120),
    "window 1024x768": ((450, 130, 1024, 768), DESKTOP, 120), "window 800x600": ((600, 200, 800, 600), DESKTOP, 120),
    "window on the second screen": ((2000, 100, 1280, 720), (1920, 0, 3840, 1040), 120)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("shape", nargs="?", default="")
    ap.add_argument("--lang", choices=("zh", "en"), default="zh")
    args = ap.parse_args()
    from taverncompass import i18n
    i18n.use(args.lang)  # before any name is read
    os.chdir(ROOT)
    tmp = Path(tempfile.mkdtemp())
    preview.use_windows_fonts(tmp)

    import tkinter as tk

    from taverncompass import layout
    from taverncompass.guides import GuideBook
    from taverncompass.overlay import Overlay
    from taverncompass.panels import lobby
    from taverncompass.session import Session
    from taverncompass.stats import JsonFileStats
    from taverncompass.store import Store
    from tests.helpers import GUIDES, fixture_bytes

    lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
    fed = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
    guides = GuideBook(GUIDES)
    s = Session(Store(tmp / "g.sqlite"), JsonFileStats(tmp / "none.json"), guides=guides)
    s.set_log_path("Hearthstone_2026_12_14_11_13_03")
    s.feed(lines[:fed])
    steps = []
    for name, upto in preview.moments(lines, fed):
        s.feed(lines[fed:upto])
        fed = upto
        if name.startswith("3"):
            s.action("guide:pick:" + max(guides.comps, key=lambda c: len(c.core)).key)
        g = s.tracker.game
        seat = lobby.seat_at(g, 1) if g is not None else None
        steps.append((name, {"main": s.panel, "guide": s.guide_panel, "banner": s.banner_panel, "lobby": s.lobby_panel,
                             "tiers": s.tiers_panel, "hover": lobby.seat_card(g, seat) if seat is not None else None}))
    root = tk.Tk()
    root.withdraw()
    for shape, (rect, area, ppi) in SHAPES.items():
        if args.shape not in shape:
            continue
        root.tk.call("tk", "scaling", ppi / 72)
        parts, bad = preview.game_parts(rect), {}
        wins = {key: Overlay(tk.Toplevel(root), {"alpha": 1.0}, key=key) for key in ("guide", "banner", "lobby", "tiers", "hover")}
        wins["main"] = Overlay(tk.Toplevel(root), {"alpha": 1.0}, buttons=preview.buttons)
        for key, by in layout.scales(rect, area, ppi).items():
            wins[key].area = area
            wins[key].scale(*by)
        for name, panels in steps:
            placed = {}
            for key in ("main", "guide", "banner", "lobby", "tiers", "hover"):
                if panels[key] is None:
                    continue
                w = wins[key]
                w.render(panels[key])
                below = placed.get({"lobby": "main", "tiers": "guide"}.get(key, ""))
                if key not in ("banner", "hover"):
                    w.set_max_height(max(1, int(layout.strip_bottom(key, rect) - layout.spot(key, rect, area, (0, 0), below)[1])))
                size = w.root.winfo_reqwidth(), w.root.winfo_reqheight()
                w.move_to(*(layout.beside_portrait(rect, area, rect[1] + lobby.slot_top(rect[3], 1), size) if key == "hover"
                            else layout.spot(key, rect, area, size, below)))
                placed[key] = (*w.pos, *size)
                x, y = w.pos
                for part, (a, b, c, d) in parts.items():
                    dx, dy = min(x + size[0], c) - max(x, a), min(y + size[1], d) - max(y, b)
                    if min(dx, dy) > 1 and key != "hover" and not name.startswith(("1", "5")):  # during a turn
                        bad[key, part] = max(bad.get((key, part), 0), round(dx * 1080 / rect[3]))
                if y + size[1] > rect[1] + rect[3]:
                    bad[key, "the bottom"] = round((y + size[1] - rect[1] - rect[3]) * 1080 / rect[3])
        text = -int(wins["main"].small.cget("size")) * 96 / ppi
        print(f"{shape:28} text {text:4.1f} at 96 dpi  ", "; ".join(f"{key} over {part} {n}" for (key, part), n in bad.items()) or "nothing covered",
              flush=True)
        for w in wins.values():
            w.root.destroy()


if __name__ == "__main__":
    main()
