"""The overlay windows (tkinter): draw the session's panels, follow the game's foreground state,
and watch the mouse over the game's leaderboard."""
from __future__ import annotations

from . import layout
from .config import save_config
from .i18n import EN, ZH, language, t
from .logwatch import Tail
from .panels.lobby import leaderboard_slot, slot_top
from .session import Session


OTHER = {ZH: "English", EN: "中文"}  # the menu's row for the other language, in it

# The windows' keys in config.json (position: key + "at"); "" is the main window.
WINDOW_KEYS = ("", "lobby_", "tiers_", "banner_", "guide_", "hover_")


def run_window(session: Session, tail: Tail | None, cfg: dict, updater=None, leave=None):
    """`leave`: a follow.Leave when this overlay follows Hearthstone (quits once it has closed)."""
    import tkinter as tk

    from . import cardart, follow, mac, memory
    from .config import APP_DIR
    from .update import restart
    from .overlay import (CardPopup, ForegroundWatch, Marker, Overlay, PopupMenu, char_at, enable_dpi_awareness,
                          new_window, restack, screen_at, dpi_at)

    enable_dpi_awareness()
    if mac.IS_MAC:
        mac.before_tk()
    root = main = tk.Tk()
    # The computer is shutting down (Tk turns Windows' WM_QUERYENDSESSION and macOS' quit into these): end as
    # the menu's 退出 does, so a version on trial is not taken for one that crashed and never fetched again.
    root.protocol("WM_SAVE_YOURSELF", root.quit)
    if mac.IS_MAC:
        mac.after_tk()
        root.createcommand("::tk::mac::Quit", root.quit)
        root.withdraw()  # made with a title bar, and it keeps it: the main window is another one
        main = new_window(root)

    def on_move(win):
        """A window the player dropped keeps its place on the game's picture, or on the other screen it was put on."""
        x, y, bottom = win.dropped()
        rect = fg.hearthstone_rect()
        edge = y if bottom is None else bottom
        on_game = rect is not None and screen_at(x + win.root.winfo_width() / 2, y + 10) == screen_at(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        cfg[win.key + "at"] = {"of": "game" if on_game else "screen", "edge": "top" if bottom is None else "bottom",
                               "at": layout.pin(rect, x, edge) if on_game else [x, edge]}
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
        elif cfg["read_memory"]:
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

    def reset_positions():
        """A window dragged by mistake: forget every saved position and put the windows back."""
        for key in WINDOW_KEYS:
            cfg.pop(key + "at", None)
        save_config(cfg)
        for w in (ov, lobby_win, tiers_win, banner_win, guide_win):
            w.target = None
        place_all()

    def toggle_follow():
        """Off: the waiter removes the logon start and ends, this overlay stays. On: a waiter again."""
        cfg[follow.FOLLOW] = not cfg.get(follow.FOLLOW, True)
        save_config(cfg)
        if cfg[follow.FOLLOW] and not follow.waiter_running():
            follow.start_waiter()

    def change_language():
        """Names are read in one language from the start on (i18n.py): start again in the other."""
        cfg["language"] = ZH if language() == EN else EN
        save_config(cfg)
        restart()
        root.quit()

    def switch(toggle):
        """A switch of the menu: the main window's buttons show the same switches."""
        def flip():
            toggle()
            ov.draw_buttons()
        return flip

    def menu():
        """The switches and actions of the right-click menu (PopupMenu rows). Connecting to nodes,
        uploading and updating are set in config.json (nodes, share_enabled, auto_update)."""
        rows = [(t("全体对手"), cfg.get("show_lobby", False), toggle_lobby),
                (t("战斗模拟"), cfg.get("show_fight", True), toggle_fight),
                (t("随从表"), cfg.get("show_tiers", False), toggle_tiers)]
        if session.advisor is not None:
            rows.append((t("出牌建议"), cfg.get("advise", True), toggle_advice))
        rows += [(t("指头像看阵容"), cfg.get("hover_boards", True), toggle_hover),
                 (t("指卡名看卡图"), cfg.get("card_art", True), toggle_art)]
        if memory.IS_WIN:
            rows.append((t("自动识别种族"), cfg.get("read_memory", True), toggle_memory))
        if leave is not None:
            rows.append((t("随炉石自动开关"), cfg.get(follow.FOLLOW, True), toggle_follow))
        rows = [(label, on, switch(toggle)) for label, on, toggle in rows]
        rows += [None, (t("浮窗放回原位"), None, reset_positions)]
        return rows + [(OTHER[language()], None, change_language)]

    toggles = {"win:lobby": toggle_lobby, "win:tiers": toggle_tiers, "win:fight": toggle_fight}

    def buttons():
        """The main window's title strip: open and close the other windows with a click."""
        return [(t("对手|title"), cfg.get("show_lobby", False), "win:lobby"),
                (t("随从"), cfg.get("show_tiers", False), "win:tiers"),
                (t("模拟"), cfg.get("show_fight", True), "win:fight")]

    def on_action(name: str):
        if name in toggles:
            toggles[name]()
            ov.draw_buttons()
        else:
            session.action(name)

    session.odds_strip = cfg.get("show_fight", True)
    session.set_advise(cfg.get("advise", True))
    popup = PopupMenu(new_window(root))  # the right-click menu, one for every window
    ov = Overlay(main, cfg, on_move=on_move, menu=menu, on_action=on_action, buttons=buttons, popup=popup)
    # Made now, not when a game starts: a new window could take focus from the game.
    lobby_win = Overlay(new_window(root), cfg, key="lobby_", on_move=on_move, menu=menu, on_action=session.action,
                        popup=popup)
    tiers_win = Overlay(new_window(root), cfg, key="tiers_", on_move=on_move, menu=menu, on_action=session.action,
                        popup=popup)
    hover_win = Overlay(new_window(root), cfg, key="hover_", through=True)  # placed by the hovered portrait, which it may reach over
    banner_win = Overlay(new_window(root), cfg, key="banner_", on_move=on_move, menu=menu,
                         popup=popup)  # top centre of the game
    guide_win = Overlay(new_window(root), cfg, key="guide_", on_move=on_move, menu=menu, on_action=session.action,
                        popup=popup)
    markers = [Marker(new_window(root), cfg) for _ in range(7)]  # a shop row holds at most 7 cards
    for m in markers:
        m.set_visible(False)
    hover_win.set_visible(False)
    card_win = CardPopup(new_window(root))  # the picture of a card named where the mouse is
    card_win.set_visible(False)
    popup.set_visible(False)
    art = cardart.ArtCache(APP_DIR / cardart.FOLDER[language()])
    fg = ForegroundWatch()
    hover_at = {"slot": None, "panel": None}
    drawn: dict = {}  # what each window shows: the panel object it drew last
    at = {"rect": None, "area": None}  # the game's place the windows are laid out for
    size = {"was": None}

    def follow_game(rect, now: bool = True) -> bool:
        """The game's window moved, grew or came to another screen: text in proportion to it, and every window to its
        place. True if so. Not `now`: once it has stopped growing, as all text laid out anew takes a third of a second."""
        if rect is None or rect == at["rect"]:  # None: not in front, and the windows are hidden
            return False
        growing, size["was"] = rect[2:] != size["was"], rect[2:]
        if growing and not now:
            return False
        at.update(rect=rect, area=fg.area(rect))
        by = layout.scales(rect, at["area"], dpi_at(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2))
        for key, w in (("main", ov), ("lobby", lobby_win), ("hover", hover_win), ("guide", guide_win), ("tiers", tiers_win),
                       *(("banner", w) for w in (banner_win, *markers, popup))):
            w.scale(*by[key])
        place_all()
        return True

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
        if draw():
            place_all()
        if session.marks is not drawn.get("marks"):
            drawn["marks"] = session.marks
            show_marks(fg.hearthstone_rect() is not None and not session.away())
        return delay

    def lobby_open() -> bool:
        """In a game the window would cover the board (hovering a leaderboard portrait shows the same
        boards) unless the player opened it; the review after a game shows anyway."""
        p = session.lobby_panel
        return p is not None and (cfg.get("show_lobby", False) or p.kind == "review")

    def tiers_open() -> bool:
        return session.tiers_panel is not None and cfg.get("show_tiers", False)

    def draw() -> bool:
        """Bring the open windows' content up to date; True if anything was drawn."""
        if not session.live and tail is not None:  # replaying the log at start: draw once caught up
            return False
        now = {ov: session.panel, banner_win: session.banner_panel, guide_win: session.guide_panel}
        if lobby_open():
            now[lobby_win] = session.lobby_panel
        if tiers_open():
            now[tiers_win] = session.tiers_panel
        changed = [win for win, panel in now.items() if panel is not drawn.get(win)]
        for win in changed:
            drawn[win] = now[win]
            if now[win] is not None:
                win.render(now[win])
        return bool(changed)

    def place(win, key: str, cfg_key: str, below=None):
        """A window never dragged sits where the game draws nothing (layout.spot), a dragged one where it was put on the
        game's picture. Both follow the game's window."""
        rect = at["rect"]
        if win.dragging or rect is None:  # being dragged right now: do not pull it back
            return
        put = cfg.get(cfg_key + "at")
        if put is not None:
            win.area = None
            win.set_max_height(None)  # the player's place: at most a screen high
            if below is None or not below.dragging:
                keep(win, put, below)
            return
        win.area = at["area"]
        win.root.update_idletasks()
        under = None
        if below is not None and below.shown():
            under = (*below.pos, below.root.winfo_reqwidth(), below.root.winfo_reqheight())
        if key != "banner":  # only the room left in the strip; its pages are not all as wide
            win.set_max_height(max(1, int(layout.strip_bottom(key, rect) - layout.spot(key, rect, at["area"], (0, 0), under)[1])))
        x, y = layout.spot(key, rect, at["area"], (win.root.winfo_reqwidth(), win.root.winfo_reqheight()), under)
        if (x, y) != win.target:  # not win.pos: keeping it on screen can shift that, and it would bounce
            win.target = (x, y)
            win.move_to(x, y)

    def keep(win, put: dict, below):
        """A dragged window stays where the player put it, unless it stacks under another (the opponents under the main
        window, the minion table under the guide) that has grown over it: then it sits just under that one until
        there is room again (not saved)."""
        x, y = layout.unpin(at["rect"], put["at"]) if put["of"] == "game" else put["at"]
        bottom = y if put["edge"] == "bottom" else None
        w, h = win.root.winfo_reqwidth(), win.root.winfo_reqheight()
        top = bottom - h if bottom is not None else y
        spot = (x, y, bottom)
        if below is not None and below.shown():
            bx, by = below.pos
            floor = by + below.root.winfo_reqheight() + layout.GAP
            if x < bx + below.root.winfo_reqwidth() and bx < x + w and top < floor and top + h > by:
                spot = (x, floor, None)
        if spot != win.target:
            win.target = spot
            win.put(*spot)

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
        restack([lobby_win, tiers_win, guide_win, ov, banner_win, *markers, hover_win, card_win, popup])

    if mac.IS_MAC:
        stack()

    def place_all():
        place(ov, "main", "")
        place(guide_win, "guide", "guide_")
        place(banner_win, "banner", "banner_")
        place(lobby_win, "lobby", "lobby_", below=ov)
        place(tiers_win, "tiers", "tiers_", below=guide_win)

    def visibility():
        try:
            show_windows()
            # Hearthstone has closed: the waiter starts this with the next one
            if leave is not None and leave.due(waits=updater is not None and updater.due()):
                root.quit()  # as the menu's 退出 does
                return
            # A new version waits: restart into it while nobody looks (no game, Hearthstone not in front).
            # A log whose last game never ended (the client was closed mid-game) looks like a game going
            # on until the client starts again: with no Hearthstone running there is none. An overlay
            # that follows Hearthstone then quits instead, and its next start applies the update.
            if updater is not None and updater.due() and fg.hearthstone_rect() is None:
                running = follow.game_running()
                if session.idle() and running or not running and not (leave is not None and leave.following()):
                    updater.restart()
                    root.destroy()
                    return
        except Exception:  # keep the loop alive; the error goes to error.log
            import traceback
            traceback.print_exc()
        root.after(500, visibility)

    def show_windows():
        front = not session.away() and fg.hearthstone_in_front(
            ov.hwnd, lobby_win.hwnd, tiers_win.hwnd, banner_win.hwnd, guide_win.hwnd)
        drew = draw()  # a window just opened has not been drawn yet
        follow_game(fg.hearthstone_rect())  # in place before they show
        changed = ov.set_visible(front)
        if not front and popup.shown():  # hidden with the windows it was opened from
            popup.close()
        changed |= lobby_win.set_visible(front and lobby_open())
        changed |= tiers_win.set_visible(front and tiers_open())
        changed |= banner_win.set_visible(front and session.banner_panel is not None)
        changed |= guide_win.set_visible(front and session.guide_panel is not None)
        if changed or drew:  # a window came or went
            place_all()
            show_marks(front)
            if changed:
                stack()

    def hover_poll():
        """Which leaderboard portrait the mouse is on, ten times a second while the game is in front."""
        try:
            if follow_game(fg.hearthstone_rect(), now=False):
                hover_at["slot"] = None  # its card too
                show_marks(not session.away())
            show_hover()
            show_card()
        except Exception:  # keep polling; the error goes to error.log
            import traceback
            traceback.print_exc()
        root.after(100 if fg.hearthstone_rect() is not None else 500, hover_poll)

    def show_hover():
        # The menu opened from the main window reaches over the leaderboard: going down its rows
        # must not bring up the boards over it.
        rect = fg.hearthstone_rect() if cfg.get("hover_boards", True) and not session.away() \
            and not popup.shown() else None
        slot = None
        if rect is not None:
            left, top, w, h = rect
            cx, cy = fg.cursor()
            slot = leaderboard_slot(w, h, cx - left, cy - top)
        session.hover(slot)
        if session.hover_panel is hover_at["panel"] and slot == hover_at["slot"]:
            return
        hover_at.update(slot=slot, panel=session.hover_panel)
        if session.hover_panel is None or rect is None:
            hover_win.set_visible(False)
            dim_others(False)
            return
        shown = not hover_win.shown()
        hover_win.render(session.hover_panel)
        hover_win.root.update_idletasks()
        hover_win.area = at["area"]
        hover_win.move_to(*layout.beside_portrait(rect, at["area"], rect[1] + slot_top(rect[3], slot),
                                                  (hover_win.root.winfo_reqwidth(), hover_win.root.winfo_reqheight())))
        hover_win.set_visible(True)
        dim_others(True)
        if shown:
            stack()

    def show_card():
        """The picture of the card whose name the mouse rests on, in any of our windows."""
        x, y = root.winfo_pointerxy()
        w = root.winfo_containing(x, y) if cfg.get("card_art", True) and not popup.shown() else None
        win = next((o for o in (ov, lobby_win, tiers_win, guide_win, banner_win)
                    if w is not None and str(w).startswith(str(o.body) + ".")), None)
        card = cardart.card_at(w.cget("text"), char_at(w, x)) if win is not None and isinstance(w, tk.Label) else None
        rect = at["rect"]
        big = 256 if rect is None or rect[3] < 1500 else 512  # 390 or 780 pixels high: the game's own card is about 390 at 1080
        path = art.get(card, big) if card else None
        if path is None:
            if card_win.shown():
                card_win.hide()
            return
        top = win.root
        area = (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]) if rect else win._work_area()
        try:
            if card_win.show((card, big), path, (top.winfo_rootx(), top.winfo_rootx() + top.winfo_width()), y, area):
                stack()
        except tk.TclError:  # not a picture Tk can read
            art.bad(card, big)
            card_win.hide()

    def dim_others(dim: bool):
        for w in (ov, lobby_win, tiers_win, banner_win, guide_win, *markers):
            w.set_dim(dim)

    tick()
    visibility()
    hover_poll()
    root.mainloop()
