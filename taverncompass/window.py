"""The overlay windows (tkinter): draw the session's panels, follow the game's foreground state,
and watch the mouse over the game's leaderboard."""
from __future__ import annotations

from . import layout
from .config import save_config
from .logwatch import Tail
from .panels.lobby import leaderboard_slot, slot_top
from .session import Session


# The windows' keys in config.json (position: key + "x", "y", "bottom"); "" is the main window.
WINDOW_KEYS = ("", "lobby_", "tiers_", "banner_", "guide_", "hover_")
LAYOUT = 2  # windows placed by layout.spot; positions saved before it belong to another design


def run_window(session: Session, tail: Tail | None, cfg: dict, updater=None, leave=None):
    """`leave`: a follow.Leave when this overlay follows Hearthstone (quits once it has closed)."""
    import tkinter as tk

    from . import cardart, follow, memory
    from .config import APP_DIR, nodes
    from .overlay import CardPopup, ForegroundWatch, Marker, Overlay, char_at, enable_dpi_awareness, restack

    enable_dpi_awareness()
    def forget_positions():
        for key in WINDOW_KEYS:
            for k in ("x", "y", "bottom"):
                cfg.pop(key + k, None)

    if cfg.get("layout") != LAYOUT:  # a new layout: windows go to their new places
        forget_positions()
        cfg["layout"] = LAYOUT
        save_config(cfg)
    root = tk.Tk()
    # Windows is shutting down (Tk turns WM_QUERYENDSESSION into this): end as the menu's 退出 does, so
    # a version on trial is not taken for one that crashed and never fetched again.
    root.protocol("WM_SAVE_YOURSELF", root.quit)

    def on_move(pos: dict):
        cfg.update(pos)
        save_config(cfg)

    def toggle_lobby():
        cfg["show_lobby"] = not cfg.get("show_lobby", False)
        save_config(cfg)

    def toggle_tiers():
        cfg["show_tiers"] = not cfg.get("show_tiers", False)
        save_config(cfg)

    def toggle_hover():
        cfg["hover_boards"] = not cfg.get("hover_boards", True)
        save_config(cfg)

    def toggle_art():
        cfg["card_art"] = not cfg.get("card_art", True)
        save_config(cfg)

    def toggle_memory():
        cfg["read_memory"] = not cfg.get("read_memory", True)
        save_config(cfg)
        if session.memory is not None:
            session.memory.close()
            session.memory = None
        elif cfg["read_memory"] and memory.IS_WIN:
            session.memory = memory.Watcher().start()

    def toggle_fight():
        cfg["show_fight"] = not cfg.get("show_fight", True)
        save_config(cfg)
        session.odds_strip = cfg["show_fight"]
        session.refresh()

    def toggle_advice():
        cfg["advise"] = not cfg.get("advise", True)
        save_config(cfg)
        session.set_advise(cfg["advise"])

    def toggle_plan():
        cfg["plan"] = not cfg.get("plan", True)
        save_config(cfg)
        session.set_plan(cfg["plan"])

    def reset_positions():
        """A window dragged by mistake: forget every saved position and put the windows back."""
        forget_positions()
        save_config(cfg)
        for w in (ov, lobby_win, tiers_win, banner_win, guide_win):
            w.target = None
        place_all()

    def toggle_share():
        cfg["share_enabled"] = not cfg.get("share_enabled", True)
        save_config(cfg)

    def toggle_community():
        """Off keeps a list of the player's own in nodes_off; on brings it back, or the public node."""
        if nodes(cfg):
            if "nodes" in cfg:
                cfg["nodes_off"] = cfg["nodes"]
            cfg["nodes"] = []
        else:
            cfg.pop("nodes", None)
            if cfg.get("nodes_off"):
                cfg["nodes"] = cfg["nodes_off"]
            cfg.pop("nodes_off", None)
        save_config(cfg)

    def toggle_update():
        cfg["auto_update"] = not cfg.get("auto_update", True)
        save_config(cfg)

    def toggle_follow():
        """Off: the waiter removes the logon start and ends, this overlay stays. On: a waiter again."""
        cfg[follow.FOLLOW] = not cfg.get(follow.FOLLOW, True)
        save_config(cfg)
        if cfg[follow.FOLLOW] and not follow.waiter_running():
            follow.start_waiter()

    def menu():
        items = [("对局中隐藏全体对手" if cfg.get("show_lobby", False) else "对局中显示全体对手", toggle_lobby),
                 ("隐藏战斗模拟" if cfg.get("show_fight", True) else "显示战斗模拟", toggle_fight),
                 *([("关闭出牌建议" if cfg.get("advise", True) else "打开出牌建议", toggle_advice)]
                   if session.advisor is not None else []),
                 *([("用攻略代替推演" if cfg.get("plan", True) else "用推演代替攻略", toggle_plan)]
                   if session.planner is not None else []),
                 ("隐藏随从表" if cfg.get("show_tiers", False) else "显示随从表", toggle_tiers),
                 ("鼠标指着排行榜头像时不显示阵容" if cfg.get("hover_boards", True) else "鼠标指着排行榜头像时显示阵容",
                  toggle_hover),
                 ("鼠标指着卡名时不显示卡图" if cfg.get("card_art", True) else "鼠标指着卡名时显示卡图", toggle_art),
                 ("不读游戏内存（种族改为手动点选）" if cfg.get("read_memory", True) else "从游戏内存读种族和分数",
                  toggle_memory)]
        items.append(("断开社区站" if nodes(cfg) else "连接社区站（攻略、统计、更新）", toggle_community))
        if nodes(cfg):
            items.append(("停止上传我的对局" if cfg.get("share_enabled", True) else "匿名上传我的对局", toggle_share))
        if updater is not None and not (updater.root / ".git").exists():
            items.append(("关闭自动更新" if cfg.get("auto_update", True) else "打开自动更新", toggle_update))
        if leave is not None:
            items.append(("不随炉石自动开关" if cfg.get(follow.FOLLOW, True) else "随炉石自动开关", toggle_follow))
        items.append(("把所有浮窗放回原位", reset_positions))
        return items

    toggles = {"win:lobby": toggle_lobby, "win:tiers": toggle_tiers, "win:fight": toggle_fight}

    def buttons():
        """The main window's title strip: open and close the other windows with a click."""
        return [("对手", cfg.get("show_lobby", False), "win:lobby"), ("随从", cfg.get("show_tiers", False), "win:tiers"),
                ("模拟", cfg.get("show_fight", True), "win:fight")]

    def on_action(name: str):
        if name in toggles:
            toggles[name]()
            ov.draw_buttons()
        else:
            session.action(name)

    session.odds_strip = cfg.get("show_fight", True)
    session.set_advise(cfg.get("advise", True))
    session.set_plan(cfg.get("plan", True))
    ov = Overlay(root, cfg, on_move=on_move, menu=menu, on_action=on_action, buttons=buttons)
    # Made now, not when a game starts: a new window could take focus from the game.
    lobby_win = Overlay(tk.Toplevel(root), cfg, key="lobby_", on_move=on_move, menu=menu, on_action=session.action)
    tiers_win = Overlay(tk.Toplevel(root), cfg, key="tiers_", on_move=on_move, menu=menu, on_action=session.action)
    hover_win = Overlay(tk.Toplevel(root), cfg, key="hover_", menu=menu)  # placed by the hovered portrait
    banner_win = Overlay(tk.Toplevel(root), cfg, key="banner_", on_move=on_move, menu=menu)  # top centre of the game
    guide_win = Overlay(tk.Toplevel(root), cfg, key="guide_", on_move=on_move, menu=menu, on_action=session.action)
    markers = [Marker(tk.Toplevel(root), cfg) for _ in range(7)]  # a shop row holds at most 7 cards
    for m in markers:
        m.set_visible(False)
    hover_win.set_visible(False)
    card_win = CardPopup(tk.Toplevel(root))  # the picture of a card named where the mouse is
    card_win.set_visible(False)
    art = cardart.ArtCache(APP_DIR / "cards")
    fg = ForegroundWatch()
    hover_at = {"slot": None}
    scaled = {"by": 1.0}

    def rescale():
        """Text in proportion to the game (a 4K screen at 150% draws the game twice as high as the
        design's 1080 at 125%, our fonts only 1.2 times as large)."""
        rect = fg.hearthstone_rect()
        if rect is None:  # not in front: the windows are hidden, keep their size
            return
        f = layout.text_scale(rect, root.winfo_fpixels("1i"))
        if f != scaled["by"]:
            scaled["by"] = f
            for w in (ov, lobby_win, tiers_win, hover_win, banner_win, guide_win, *markers):
                w.scale(f)
            place_all()

    def tick():
        delay = 250
        try:
            delay = step()
        except Exception:  # keep the overlay alive on a bug; the error goes to error.log
            import traceback
            traceback.print_exc()
        root.after(delay, tick)

    def step() -> int:
        """Read the log, redraw what changed; returns ms to the next step."""
        delay = 250
        if tail is not None:
            lines, switched = tail.poll()
            if switched:
                session.set_log_path(tail.path)
            session.feed(lines)
            if tail.behind:
                delay = 1  # catching up: keep reading, but let Tk breathe between chunks
            else:
                session.caught_up()
                session.tick()
                if any(w is not None and w.pending() for w in (session.odds, session.advisor)):
                    delay = 25  # the answer takes milliseconds: show it then, not a tick later
        rescale()
        drawn = False
        if session.live or tail is None:  # replaying the log at start: draw once caught up
            for win, name in ((ov, ""), (lobby_win, "lobby_"), (tiers_win, "tiers_"), (banner_win, "banner_"),
                              (guide_win, "guide_")):
                if getattr(session, name + "dirty"):
                    panel = getattr(session, name + "panel")
                    if panel is not None:
                        win.render(panel)
                    setattr(session, name + "dirty", False)
                    drawn = True
        if drawn:
            place_all()
        if session.marks_dirty:
            session.marks_dirty = False
            show_marks(fg.hearthstone_rect() is not None and not session.away())
        return delay

    def place(win, key: str, cfg_key: str, below=None):
        """A window never dragged sits where the game draws nothing (layout.spot), following the
        game's window."""
        if cfg_key + "x" in cfg:
            win.set_max_height(None)  # dragged: the player's place, at most a screen high
            return
        if win.dragging:  # being dragged right now: do not pull it back
            return
        rect = fg.hearthstone_rect()
        if rect is None:
            return
        win.root.update_idletasks()
        under = None
        if below is not None and below.shown():
            under = (*below.pos, below.root.winfo_reqwidth(), below.root.winfo_reqheight())
        x, y = layout.spot(key, rect, (win.root.winfo_reqwidth(), win.root.winfo_reqheight()), under)
        if below is not None:  # stacked under another window: only the room left in the strip
            win.set_max_height(int(layout.strip_bottom(key, rect) - y))
        if (x, y) != win.target:  # not win.pos: keeping it on screen can shift that, and it would bounce
            win.target = (x, y)
            win.move_to(x, y)

    def show_marks(front: bool):
        """Labels on the game: over shop cards the guide needs, over heroes a guide recommends."""
        rect = fg.hearthstone_rect() if front else None
        marks = session.marks if rect is not None and (session.live or tail is None) else []
        changed = False
        for m, mark in zip(markers, marks):
            kind, i, n, text = mark
            if kind == "shop":  # on the card's top edge: over the art, not its attack and health
                cx, y = layout.shop_slot(rect, i, n)
                y += 26 * rect[3] / 1080
            else:  # just above the hero's portrait
                cx, y = layout.hero_option(rect, i)
                y -= 4
            changed |= m.show(text, cx, y)
        for m in markers[len(marks):]:
            changed |= m.set_visible(False)
        if changed:
            stack()

    def stack():
        restack([lobby_win, tiers_win, guide_win, ov, banner_win, *markers, hover_win, card_win])

    def place_all():
        place(ov, "main", "")
        place(guide_win, "guide", "guide_")
        place(banner_win, "banner", "banner_")
        place(lobby_win, "lobby", "lobby_", below=ov)
        place(tiers_win, "tiers", "tiers_", below=guide_win)

    shown_at = {"rect": None}

    def visibility():
        try:
            show_windows()
            if leave is not None and leave.due():  # Hearthstone has closed: the waiter starts this with the next one
                root.quit()  # as the menu's 退出 does
                return
            # A new version waits: restart into it while nobody looks (no game, Hearthstone not in front).
            # A log whose last game never ended (the client was closed mid-game) looks like a game going
            # on until the client starts again: with no Hearthstone running there is none. An overlay
            # that follows Hearthstone then quits instead, and its next start applies the update.
            if updater is not None and updater.ready and updater.enabled and fg.hearthstone_rect() is None:
                running = not memory.IS_WIN or memory.find_pid() is not None
                if session.idle() and running or not running and not (leave is not None and leave.following()):
                    updater.restart()
                    root.destroy()
                    return
        except Exception:  # keep the loop alive; the error goes to error.log
            import traceback
            traceback.print_exc()
        root.after(500, visibility)

    def show_windows():
        front = not session.away() and (cfg.get("always_show", False) or fg.hearthstone_in_front(
            ov.hwnd, lobby_win.hwnd, tiers_win.hwnd, banner_win.hwnd, guide_win.hwnd))
        changed = ov.set_visible(front)
        # In a game the window would cover the board (hovering a leaderboard portrait shows the same
        # boards); the review after a game shows anyway.
        changed |= lobby_win.set_visible(front and session.lobby_panel is not None
                                         and (cfg.get("show_lobby", False) or session.lobby_panel.kind == "review"))
        changed |= tiers_win.set_visible(front and session.tiers_panel is not None and cfg.get("show_tiers", False))
        changed |= banner_win.set_visible(front and session.banner_panel is not None)
        changed |= guide_win.set_visible(front and session.guide_panel is not None)
        rect = fg.hearthstone_rect()
        if changed or rect != shown_at["rect"]:  # the game window moved, or a window came or went
            shown_at["rect"] = rect
            place_all()
            show_marks(front)
            if changed:
                stack()

    def hover_poll():
        """Which leaderboard portrait the mouse is on, ten times a second while the game is in front."""
        try:
            show_hover()
            show_card()
        except Exception:  # keep polling; the error goes to error.log
            import traceback
            traceback.print_exc()
        root.after(100 if fg.hearthstone_rect() is not None else 500, hover_poll)

    def show_hover():
        rect = fg.hearthstone_rect() if cfg.get("hover_boards", True) and not session.away() else None
        slot = None
        if rect is not None:
            left, top, w, h = rect
            cx, cy = fg.cursor()
            slot = leaderboard_slot(w, h, cx - left, cy - top)
        session.hover(slot)
        if not session.hover_dirty and slot == hover_at["slot"]:
            return
        hover_at["slot"], session.hover_dirty = slot, False
        if session.hover_panel is None or rect is None:
            hover_win.set_visible(False)
            dim_others(False)
            return
        shown = not hover_win.shown()
        hover_win.render(session.hover_panel)
        left, top, w, h = rect
        game_left = left + w * (1 - (4 / 3) / (w / h)) / 2  # the game draws in a centred 4:3 area
        hover_win.move_to(int(game_left + h * 0.69 / 8 * 1.15), int(top + slot_top(h, slot)))
        hover_win.set_visible(True)
        dim_others(True)
        if shown:
            stack()

    def show_card():
        """The picture of the card whose name the mouse rests on, in any of our windows."""
        x, y = root.winfo_pointerxy()
        w = root.winfo_containing(x, y) if cfg.get("card_art", True) else None
        win = next((o for o in (ov, lobby_win, tiers_win, guide_win, banner_win, hover_win)
                    if w is not None and str(w).startswith(str(o.body) + ".")), None)
        card = cardart.card_at(w.cget("text"), char_at(w, x)) if win is not None and isinstance(w, tk.Label) else None
        size = 256 if scaled["by"] < 1.4 else 512  # the game's own card is about 390 pixels high at 1080
        path = art.get(card, size) if card else None
        if path is None:
            if card_win.shown():
                card_win.hide()
            return
        top = win.root
        rect = fg.hearthstone_rect()
        area = (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]) if rect else win._work_area()
        try:
            if card_win.show((card, size), path, (top.winfo_rootx(), top.winfo_rootx() + top.winfo_width()), y, area):
                stack()
        except tk.TclError:  # not a picture Tk can read
            art.bad(card, size)
            card_win.hide()

    def dim_others(dim: bool):
        for w in (ov, lobby_win, tiers_win, banner_win, guide_win, *markers):
            w.set_dim(dim)

    tick()
    visibility()
    hover_poll()
    root.mainloop()
