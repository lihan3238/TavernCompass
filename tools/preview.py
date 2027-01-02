#!/usr/bin/env python3
"""Screenshots of every overlay window at chosen moments of a fixture game, for UI work.

Replays a fixture through the real Session and draws each panel with the real Overlay
(tkinter) class, then captures each window with ImageMagick's `import`. Run under an X
display (WSLg works). Chinese text uses Microsoft YaHei from the Windows fonts folder when it
is there, at 125% scaling (a common 1080p desktop setting), so sizes match the real overlay:
  python3 tools/preview.py OUT_DIR [--guides DIR] [--ratings FILE] [--pick COMP] [--advisor NET] [--readme] [--duos]
      [--game 1280x720+320+180 --screen 1920x1040 --ppi 120]   # a game in a window; --game 1920x1200: a 16:10 screen
tools/shapes.py measures what the windows cover on games of many shapes.
The README's picture: python3 tools/preview.py OUT_DIR --ratings FILE --pick 圣盾机械 --advisor NET --readme
(in English: --lang en --pick "Shield Mechs").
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


def duos_moments(lines):
    """The same of the Duos fixture."""
    def turn(n):
        return next(i for i, line in enumerate(lines) if line.rstrip().endswith(f"tag=TURN value={2 * n - 1}"))
    return [("1-turn4-shop", turn(4) + 1500), ("2-turn12-shop", turn(12) + 1500), ("3-end", len(lines))]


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


def buttons():
    """The main window's, as window.buttons makes them."""
    from taverncompass.i18n import t
    return [(t(text), True, "-") for text in ("对手|title", "随从", "模拟")]


def game_parts(rect) -> dict:
    """Where the game draws what our windows must not cover (left, top, right, bottom), from HDT's geometry."""
    from taverncompass import layout
    x0, x1 = layout.play_area(rect)
    top, k, mid = rect[1], rect[3] / 1080, (x0 + x1) / 2
    boxes = {"leaderboard": (x0, 162, x0 + 93 * k, 907), "shop": (mid - 483 * k, 300, mid + 483 * k, 491),
             "board": (mid - 483 * k, 508, mid + 483 * k, 678), "hand": (x0 + 380 * k, 920, x0 + 985 * k, 1079),
             "power": (x0 + 763 * k, 680, x0 + 1051 * k, 972), "anomaly": (x1 - 144 * k, 356, x1 - 4 * k, 464)}
    return {name: (a, top + b * k, c, top + e * k) for name, (a, b, c, e) in boxes.items()}


def screen(path: Path, shots: dict, rect, area, marks=(), slot: int | None = None):
    """The windows where layout.spot puts them on the game at `rect`, over outlines of the game's own parts, and the
    labels put on shop cards: any overlap shows. `slot`: as it is while the mouse is on that leaderboard portrait, its
    card up and the other windows faded."""
    from PIL import Image, ImageDraw

    from taverncompass import i18n, layout
    from taverncompass.overlay import CHIP, COLORS, DIM_ALPHA
    from taverncompass.panels.lobby import slot_top
    k, parts, (x0, x1) = rect[3] / 1080, game_parts(rect), layout.play_area(rect)
    img = Image.new("RGB", (int(max(area[2], rect[0] + rect[2])), int(max(area[3], rect[1] + rect[3]))), "#101216")  # the desktop
    d = ImageDraw.Draw(img)
    d.rectangle([rect[0], rect[1], rect[0] + rect[2] - 1, rect[1] + rect[3] - 1], fill="#2b2f36")
    d.rectangle([x0, rect[1], x1, rect[1] + rect[3] - 1], outline="#555b66")
    colors = {"leaderboard": "#8a6d3b", "shop": "#3b6e8a", "board": "#3b8a5a", "hand": "#6a5a8a", "power": "#8a3b6e", "anomaly": "#8a8a3b"}
    for name, (a, b, c, e) in parts.items():
        cells = [(a, b + (e - b) / 8 * i, c, b + (e - b) / 8 * (i + 1) - 1) for i in range(8)] if name == "leaderboard" else \
            [(a + 138 * k * i + 4 * k, b, a + 138 * k * (i + 1) - 4 * k, e) for i in range(7)] if name in ("shop", "board") else [(a, b, c, e)]
        for cell in cells:
            d.rectangle(cell, outline=colors[name], width=2)
    font = label_font(max(10, round(22 * k)))
    en = i18n.english()  # what the outlines are of
    for name, text, up in (("leaderboard", "Leaderboard" if en else "排行榜", 34), ("shop", "Tavern" if en else "酒馆", 34),
                           ("board", "Your minions" if en else "你的随从", -174), ("hand", "Hand" if en else "手牌", 34),
                           ("power", "Hero and power" if en else "英雄和技能", -8), ("anomaly", "Anomaly" if en else "规则", 34)):
        d.text((parts[name][0] + 9 * k, parts[name][1] - up * k), text, fill=colors[name], font=font)
    d.text((x0 + 12 * k, rect[1] + 1040 * k), "The game (4:3)" if en else "游戏画面（4:3）", fill="#555b66", font=font)
    placed = {}
    for key in ("main", "guide", "banner", "lobby", "tiers"):
        if key not in shots:
            continue
        im = Image.open(shots[key])
        below = {"lobby": placed.get("main"), "tiers": placed.get("guide")}.get(key)
        x, y = layout.spot(key, rect, area, im.size, below)
        img.paste(im, (x, y), None if slot is None else Image.new("L", im.size, int(255 * DIM_ALPHA)))
        placed[key] = (x, y, *im.size)
    if slot is not None:
        im, (a, b, c, e) = Image.open(shots["hover"]), parts["leaderboard"]
        d.rectangle([a, b + (e - b) / 8 * slot, c, b + (e - b) / 8 * (slot + 1)], outline="#ffffff", width=3)
        img.paste(im, layout.beside_portrait(rect, area, rect[1] + slot_top(rect[3], slot), im.size))
    small = label_font(max(8, round(15 * k)))
    for kind, i, n, text in marks:
        if kind != "shop":
            continue
        cx, y = layout.shop_slot(rect, i, n)
        y += 26 * k
        w, h = d.textlength(text, font=small) + 10 * k, 22 * k
        d.rectangle([cx - w / 2, y - h, cx + w / 2, y], fill=CHIP["hot"][1])
        d.text((cx - w / 2 + 5 * k, y - h + 2 * k), text, fill=COLORS["hot"], font=small)
    img.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--guides", help="a guides folder to show comps from (default: our own, tests/fixtures/guides)")
    ap.add_argument("--ratings", help="a comp_ratings.json to show their tiers by")
    ap.add_argument("--pick", metavar="COMP", help="the guide the player has picked, by name, from turn 4 on")
    ap.add_argument("--readme", action="store_true", help="also write docs/images/overlay.png (--lang en: overlay-en.png), the turn-9 screen")
    ap.add_argument("--lang", choices=("zh", "en"), default="zh")
    ap.add_argument("--duos", action="store_true", help="a Duos game instead")
    ap.add_argument("--advisor", help="the advisor's network (safetensors) for the built sim/target/release/bgsim")
    ap.add_argument("--game", default="1920x1080", help="the game's picture, WxH or WxH+X+Y on the screen")
    ap.add_argument("--screen", help="the screen it is on, WxH (default: the game fills it)")
    ap.add_argument("--ppi", type=float, default=120, help="pixels an inch the desktop is set to: 96 is 100%% (a Mac always), 120 is 125%%")
    args = ap.parse_args()
    size, _, at = args.game.partition("+")
    rect = (*map(int, at.split("+") if at else (0, 0)), *map(int, size.split("x")))
    area = (0, 0, *(map(int, args.screen.split("x")) if args.screen else (rect[0] + rect[2], rect[1] + rect[3])))
    from taverncompass import i18n
    i18n.use(args.lang)  # before any name is read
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
    from tests.helpers import DUOS_WON, FIXTURE, GUIDES, fixture_bytes

    lines = fixture_bytes(DUOS_WON if args.duos else FIXTURE).decode("utf-8").splitlines(keepends=True)
    g2 = 0 if args.duos else [i for i, line in enumerate(lines) if "CREATE_GAME" in line][1]
    store = Store(tmp / "games.sqlite")
    guides = GuideBook(Path(args.guides or GUIDES), ratings_path=args.ratings)
    advisor = None
    if args.advisor:
        from taverncompass.sim import AdviceWorker, Simulator
        advisor = AdviceWorker(Simulator(ROOT / "sim/target/release/bgsim"), Path(args.advisor).resolve())
    s = Session(store, JsonFileStats(tmp / "none.json"), guides=guides, advisor=advisor)
    s.set_log_path("Hearthstone_2026_12_14_11_13_03")
    s.feed(lines[:g2])  # game 1: recorded, so game 2 has history to show

    root = tk.Tk()
    root.tk.call("tk", "scaling", args.ppi / 72)
    cfg = {"alpha": 1.0}
    wins = {"main": Overlay(root, cfg, default_pos=(20, 20), buttons=buttons),
            "guide": Overlay(tk.Toplevel(root), cfg, key="guide_", default_pos=(520, 300)),
            "banner": Overlay(tk.Toplevel(root), cfg, key="banner_", default_pos=(900, 300)),
            "lobby": Overlay(tk.Toplevel(root), cfg, key="lobby_", default_pos=(520, 20)),
            "tiers": Overlay(tk.Toplevel(root), cfg, key="tiers_", default_pos=(20, 560)),
            "hover": Overlay(tk.Toplevel(root), cfg, key="hover_", default_pos=(900, 20))}
    from taverncompass import layout
    for key, by in layout.scales(rect, area, args.ppi).items():
        wins[key].scale(*by)
    fed = g2
    for name, upto in duos_moments(lines) if args.duos else moments(lines, g2):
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
            if key not in ("banner", "hover"):  # as window.place: the room left in the strip
                w.set_max_height(max(1, int(layout.strip_bottom(key, rect) - layout.spot(key, rect, area, (0, 0), below)[1])))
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
                placed[key] = (*layout.spot(key, rect, area, size, below), *size)
            print(png)
        screen(out / f"{name}-screen.png", shots, rect, area, s.marks)
        if "hover" in shots:
            screen(out / f"{name}-hover-screen.png", shots, rect, area, s.marks, slot=1)
    root.destroy()
    store.close()
    if args.readme:
        from PIL import Image
        img = Image.open(out / "4-turn9-shop-screen.png").resize((1280, 720), Image.LANCZOS)
        dest = ROOT / "docs" / "images" / ("overlay-en.png" if args.lang == "en" else "overlay.png")
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, optimize=True)
        print(dest)


if __name__ == "__main__":
    main()
