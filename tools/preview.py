#!/usr/bin/env python3
"""Screenshots of every overlay window at chosen moments of a fixture game, for UI work.

Replays a fixture through the real Session and draws each panel with the real Overlay
(tkinter) class, then captures each window with ImageMagick's `import`. Run under an X
display (WSLg works). Chinese text uses Microsoft YaHei from the Windows fonts folder when it
is there, at 125% scaling (a common 1080p desktop setting), so sizes match the real overlay:
  python3 tools/preview.py OUT_DIR [--guides DIR] [--pick COMP] [--advisor NET] [--readme]
The README's picture: python3 tools/preview.py OUT_DIR --guides guides --pick 圣盾机械 --advisor NET --readme
--advisor: the advice of a network (ai/tcai/export.py) from the built bgsim at each shop moment.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WIN_FONTS = Path("/mnt/c/Windows/Fonts")
FONTS_CONF = """<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include><dir>{dir}</dir>
<match target="font"><edit name="embeddedbitmap" mode="assign"><bool>false</bool></edit>
<edit name="antialias" mode="assign"><bool>true</bool></edit></match></fontconfig>
"""


def use_windows_fonts(tmp: Path):
    """This process only: let fontconfig see the Windows fonts (Microsoft YaHei)."""
    if WIN_FONTS.is_dir():
        conf = tmp / "fonts.conf"
        conf.write_text(FONTS_CONF.format(dir=WIN_FONTS), encoding="utf-8")
        os.environ["FONTCONFIG_FILE"] = str(conf)


def moments(lines, g2):
    """(name, index into lines to feed up to, extra setup) for game 2 of the two-game fixture."""
    def at(text, start=g2, after=0):
        return next(i for i in range(start, len(lines)) if text in lines[i]) + after
    hero = at("DebugPrintEntityChoices") + 8
    return [("1-hero-choice", hero), ("2-turn1", at("tag=TURN value=1 ", hero, 200)),
            ("3-turn4-shop", at("tag=TURN value=7 ", hero, 3000)), ("4-turn9-shop", at("tag=TURN value=17 ", hero, 3000)),
            ("5-end", len(lines))]


def label_font(size: int):
    """A font with Chinese for the outline labels: Microsoft YaHei, else what fontconfig offers."""
    from PIL import ImageFont
    candidates = [WIN_FONTS / "msyh.ttc"]
    try:
        found = subprocess.run(["fc-match", "-f", "%{file}", ":lang=zh"], capture_output=True, text=True).stdout
        candidates.append(Path(found))
    except OSError:
        pass
    for f in candidates:
        if f.is_file():
            return ImageFont.truetype(str(f), size)
    return ImageFont.load_default()


def screen(path: Path, shots: dict, marks=()):
    """The windows where layout.spot puts them on a 1920x1080 game, over outlines of the game's own
    parts (from HDT's geometry), and the labels put on shop cards: any overlap shows."""
    from PIL import Image, ImageDraw

    from taverncompass import layout
    rect = (0, 0, 1920, 1080)
    img = Image.new("RGB", (1920, 1080), "#2b2f36")
    d = ImageDraw.Draw(img)
    x0, x1 = layout.play_area(rect)
    d.rectangle([x0, 0, x1, 1079], outline="#555b66")
    for i in range(8):  # leaderboard portraits
        y = 162 + 93.15 * i
        d.rectangle([240, y, 333, y + 92], outline="#8a6d3b", width=2)
    for k in range(7):  # shop row and our board, 7 slots
        x = 960 - 69 * 7 + 138 * k
        d.rectangle([x + 4, 300, x + 134, 491], outline="#3b6e8a", width=2)
        d.rectangle([x + 4, 508, x + 134, 678], outline="#3b8a5a", width=2)
    d.rectangle([620, 920, 1225, 1079], outline="#6a5a8a", width=2)  # hand
    d.rectangle([1003, 680, 1291, 972], outline="#8a3b6e", width=2)  # hero power zone
    d.rectangle([1536, 356, 1676, 464], outline="#8a8a3b", width=2)  # anomaly icon
    font = label_font(22)
    for text, xy, color in (("排行榜", (244, 128), "#8a6d3b"), ("酒馆", (490, 266), "#3b6e8a"),
                            ("你的随从", (490, 682), "#3b8a5a"), ("手牌", (630, 886), "#6a5a8a"),
                            ("英雄和技能", (1013, 688), "#8a3b6e"), ("规则", (1546, 322), "#8a8a3b"),
                            ("游戏画面（4:3）", (x0 + 12, 1040), "#555b66")):
        d.text(xy, text, fill=color, font=font)
    placed = {}
    for key in ("main", "guide", "banner", "lobby", "tiers"):
        if key not in shots:
            continue
        im = Image.open(shots[key])
        below = {"lobby": placed.get("main"), "tiers": placed.get("guide")}.get(key)
        x, y = layout.spot(key, rect, im.size, below)
        img.paste(im, (x, y))
        placed[key] = (x, y, *im.size)
    from taverncompass.overlay import CHIP, COLORS
    small = label_font(15)
    for kind, i, n, text in marks:
        if kind != "shop":
            continue
        cx, y = layout.shop_slot(rect, i, n)
        y += 26
        w, h = d.textlength(text, font=small) + 10, 22
        d.rectangle([cx - w / 2, y - h, cx + w / 2, y], fill=CHIP["hot"][1])
        d.text((cx - w / 2 + 5, y - h + 2), text, fill=COLORS["hot"], font=small)
    img.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--guides", help="a guides folder to show comps from")
    ap.add_argument("--pick", metavar="COMP", help="the guide the player has picked, by name, from turn 4 on")
    ap.add_argument("--readme", action="store_true", help="also write docs/images/overlay.png (the turn-9 screen)")
    ap.add_argument("--advisor", help="the advisor's network (safetensors) for the built sim/target/release/bgsim")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    use_windows_fonts(tmp)

    import tkinter as tk

    from taverncompass.session import Session
    from taverncompass.panels import lobby
    from taverncompass.guides import GuideBook
    from taverncompass.overlay import Overlay
    from taverncompass.stats import JsonFileStats
    from taverncompass.store import Store
    from tests.helpers import fixture_bytes

    lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
    g2 = [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
    store = Store(tmp / "games.sqlite")
    guides = GuideBook(Path(args.guides)) if args.guides else None
    advisor = None
    if args.advisor:
        from taverncompass.sim import AdviceWorker, Simulator
        advisor = AdviceWorker(Simulator(ROOT / "sim/target/release/bgsim"), Path(args.advisor).resolve())
    s = Session(store, JsonFileStats(tmp / "none.json"), guides=guides, advisor=advisor)
    s.set_log_path("Hearthstone_2026_12_14_11_13_03")
    s.feed(lines[:g2])  # game 1: recorded, so game 2 has history to show

    root = tk.Tk()
    root.tk.call("tk", "scaling", 120 / 72)  # 125% (120 dpi)
    cfg = {"alpha": 1.0}
    wins = {"main": Overlay(root, cfg, default_pos=(20, 20)),
            "guide": Overlay(tk.Toplevel(root), cfg, key="guide_", default_pos=(520, 300)),
            "banner": Overlay(tk.Toplevel(root), cfg, key="banner_", default_pos=(900, 300)),
            "lobby": Overlay(tk.Toplevel(root), cfg, key="lobby_", default_pos=(520, 20)),
            "tiers": Overlay(tk.Toplevel(root), cfg, key="tiers_", default_pos=(20, 560)),
            "hover": Overlay(tk.Toplevel(root), cfg, key="hover_", default_pos=(900, 20))}
    from taverncompass import layout
    fed = g2
    for name, upto in moments(lines, g2):
        s.feed(lines[fed:upto])
        fed = upto
        if args.pick and name.startswith("3"):
            s.action("guide:pick:" + next(c.key for c in guides.comps if c.name == args.pick))
        if advisor is not None:  # what the live overlay asks once it has caught up with the log
            import time
            s.live = True
            s.set_advise(True)
            while advisor.pending():
                time.sleep(0.01)
            s.tick()
            s.live = False
        g = s.tracker.game
        seat = lobby.seat_at(g, 1) if g is not None else None
        panels = {"main": s.panel, "guide": s.guide_panel, "banner": s.banner_panel, "lobby": s.lobby_panel,
                  "tiers": s.tiers_panel, "hover": lobby.seat_card(g, seat) if seat is not None else None}
        shots, placed = {}, {}
        for key, panel in panels.items():
            if panel is None:
                continue
            w = wins[key]
            w.root.deiconify()
            below = placed.get({"lobby": "main", "tiers": "guide"}.get(key, ""))
            if key in ("lobby", "tiers"):  # as window.place: the room left in the strip
                _, y = layout.spot(key, (0, 0, 1920, 1080), (0, 0), below)
                w.set_max_height(int(layout.strip_bottom(key, (0, 0, 1920, 1080)) - y))
            w.render(panel)
            w.root.lift()  # a window over it would leave a black hole in its picture
            root.update()
            root.after(150)
            root.update()
            png = out / f"{name}-{key}.png"
            subprocess.run(["import", "-silent", "-window", w.root.wm_frame(), str(png)], check=True)  # -silent: no bell per shot
            shots[key] = png
            if key != "hover":
                size = (w.root.winfo_reqwidth(), w.root.winfo_reqheight())
                placed[key] = (*layout.spot(key, (0, 0, 1920, 1080), size, below), *size)
            print(png)
        screen(out / f"{name}-screen.png", shots, s.marks)
    root.destroy()
    store.close()
    if args.readme:
        from PIL import Image
        img = Image.open(out / "4-turn9-shop-screen.png").resize((1280, 720), Image.LANCZOS)
        dest = ROOT / "docs" / "images" / "overlay.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, optimize=True)
        print(dest)


if __name__ == "__main__":
    main()
