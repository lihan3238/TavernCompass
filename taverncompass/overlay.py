"""Always-on-top, non-activating tkinter windows that draw a panels.base.Panel over Hearthstone."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont

from . import layout, mac, memory
from .i18n import t
from .mac import IS_MAC
from .panels.base import SEP, Panel

COLORS = {"": "#e8e6e3", "bold": "#e8e6e3", "dim": "#8b93a1", "gold": "#e0b252", "good": "#6fcf97", "bad": "#eb6f6f",
          "hot": "#f2c45a", "alert": "#ff8a80", "win": "#7ee2a8"}
# Styles drawn on a chip, and the brighter shade a new one blinks with: things to act on now.
CHIP = {"hot": ("#3a3426", "#5c4d24"), "alert": ("#40252a", "#6b2e35"), "win": ("#1f3a2a", "#2b5a3d")}
BLINKS = 6  # half-periods of the blink of a chip that was not on screen before
FOLD = "__fold__"  # the action of a click on a window's title
PAGE = "__page__"  # the action of a click on the row that turns a long window's page
SWIPE = 20  # points two fingers must go to turn a page
DRAG = 8  # points (1/72 in) a press must travel before the window follows it: a slipped click is not a drag
BG = "#161a21"
HEADER_BG = "#1f242d"  # the title strip
BORDER = "#343c4a"  # a 1-pixel frame that separates the window from the game behind it
CHIP_BG = {"gold": "#3a3426", "": "#2a303a", "dim": "#1e232b"}  # tabs: chosen or known, likely, unlikely

IS_WIN = sys.platform == "win32"
FONT = "Microsoft YaHei UI" if IS_WIN else "PingFang SC" if IS_MAC else "Noto Sans CJK SC"
FONT_SIZE = 10
DIM_ALPHA = 0.3  # the other windows while the hover card is up (HDT fades its panels the same way)
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_NOACTIVATE = 0x80, 0x8, 0x08000000
    WS_EX_TRANSPARENT = 0x20  # the mouse goes through to what is under it
    SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
    HWND_TOPMOST = -1
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    # Untyped, HWND_TOPMOST would go as a 32-bit -1, which Windows rejects as a window handle (error
    # 1400): every call fails, and windows stack in the order they were made.
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.MonitorFromPoint.argtypes, user32.MonitorFromPoint.restype = [wintypes.POINT, wintypes.DWORD], wintypes.HMONITOR

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]


def screen_at(x: float, y: float, whole: bool = False) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the screen nearest to this point, without the taskbar unless `whole`; None where
    nobody tells (neither Windows nor a Mac)."""
    if IS_WIN:
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
        if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcMonitor if whole else mi.rcWork
            return r.left, r.top, r.right, r.bottom
    if IS_MAC:  # the whole of it: a game in full screen has neither menu bar nor Dock
        away = lambda s: max(s[0] - x, x - s[0] - s[2], 0) + max(s[1] - y, y - s[1] - s[3], 0)
        screens = mac.displays()
        if screens:
            left, top, w, h = min(screens, key=away)
            return int(left), int(top), int(left + w), int(top + h)
    return None


def dpi_at(x: float, y: float) -> float:
    """Pixels an inch the screen nearest to this point is set to: 96 is 100%. Tk knows only what the main screen was
    set to as the program started."""
    if IS_WIN:
        dpi = wintypes.UINT()
        mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
        try:
            if ctypes.windll.shcore.GetDpiForMonitor(wintypes.HMONITOR(mon), 0, ctypes.byref(dpi), ctypes.byref(wintypes.UINT())) == 0:
                return dpi.value
        except (AttributeError, OSError):
            pass
    return 96


def enable_dpi_awareness():
    """Call before creating Tk: without it Windows bitmap-stretches the window at 125%/150% scaling."""
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except (AttributeError, OSError):
        try:
            user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def new_window(root) -> tk.Toplevel:
    """A window for one of the classes below; on a Mac one that a click leaves in the background (mac.as_panel)."""
    if not IS_MAC:
        return tk.Toplevel(root)
    name = f"w{len(root.winfo_children())}"
    mac.as_panel(root.tk, f".{name}")
    return tk.Toplevel(root, name=name)


class ForegroundWatch:
    """Is Hearthstone the foreground window? Caches the answer per process id."""

    def __init__(self):
        self._pid_is_hs: dict[int, bool] = {}

    def hearthstone_in_front(self, *own_hwnds) -> bool:
        if IS_MAC:  # never one of our windows: this program cannot be the active one
            return self.hearthstone_rect() is not None
        if not IS_WIN:
            return True
        hwnd = user32.GetForegroundWindow()
        if hwnd and hwnd in own_hwnds:  # one of our windows, e.g. while dragging it
            return True
        return self.hearthstone_rect() is not None

    def _hearthstone_hwnd(self):
        """The foreground window if it belongs to Hearthstone, else None."""
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        known = self._pid_is_hs.get(pid.value)
        if known is None:
            known = self._pid_is_hs[pid.value] = memory.game_path(pid.value) is not None
        return hwnd if known else None

    def hearthstone_rect(self):
        """(left, top, width, height) of Hearthstone's client area on screen while it is the
        foreground window, else None."""
        rect = self._client_rect()
        return rect if rect and rect[2] >= 400 and rect[3] >= 300 else None  # else a message of its, or it is being minimized

    @staticmethod
    def area(rect) -> tuple[int, int, int, int]:
        """What we may use of the screen the game is on (layout's `area`): all of it under a game in full screen."""
        left, top, w, h = rect
        whole = screen_at(left + w / 2, top + h / 2, whole=True) or (left, top, left + w, top + h)
        if w >= whole[2] - whole[0] and h >= whole[3] - whole[1]:
            return whole
        return screen_at(left + w / 2, top + h / 2) or whole

    def _client_rect(self):
        if IS_MAC:
            pid = mac.front_pid()
            return mac.game_rect(pid) if mac.is_game(pid) else None
        hwnd = self._hearthstone_hwnd() if IS_WIN else None
        if hwnd is None:
            return None
        r, origin = wintypes.RECT(), wintypes.POINT(0, 0)
        if not user32.GetClientRect(hwnd, ctypes.byref(r)) or not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
            return None
        return origin.x, origin.y, r.right - r.left, r.bottom - r.top

    @staticmethod
    def cursor() -> tuple[int, int]:
        if IS_MAC:
            return mac.cursor()
        if not IS_WIN:
            return -1, -1
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y


def set_pixels(sizes, factor: float):
    """Give each (font, its size in points) that size at `factor` pixels to a point: whole points are up to 7% off."""
    for font, points in sizes:
        font.configure(size=-max(1, round(points * factor)))


class Overlay:
    """One panel window: the root Tk window, or a tk.Toplevel for further panels.

    `key` tells it apart ("" for the main window). `area`: the part of the screen it must stay on, while window.place
    chooses its place; None for one the player put somewhere: the screen it is on then.
    """

    def __init__(self, win, config: dict, key: str = "", on_move=None, menu=None, default_pos=None, on_action=None,
                 buttons=None, popup=None, through: bool = False):
        self.root = win
        self.through = through  # the mouse goes through to the game
        self.popup = popup  # the PopupMenu a right click opens
        self.on_action = on_action  # called with Cell.action when a clickable cell is clicked
        self.key = key
        self.on_move = on_move
        self.menu_items = menu  # () -> PopupMenu rows, shown first in the right-click menu
        self.collapsed = False
        self._seen: set = set()  # (style, text) of the chips on screen
        self._now_seen: set = set()
        # The body's widgets, kept from one render to the next (making a Label costs about a
        # millisecond; a panel of 50 cells redrawn whole stalled every window): grid (row, column)
        # or (row, "gap") -> [what it shows, the widget, its grid options].
        self._slots: dict = {}
        self._columns = 1  # grid columns of the panel shown
        self._used: set = set()  # slots placed by the render under way
        self._spare: list = []  # labels off the grid, for the next cell that needs one
        self._hidden: set = set()  # grid rows the last render put off its page
        self._tab_sig = None  # what the tab bar shows
        self.hwnd = None
        self._drag = None
        self._press = None
        self._moved = False  # the press went past DRAG: the window follows the pointer
        self._shown = True
        self._dim = False
        self.alpha = config.get("alpha", 0.92)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", self.alpha)
        win.configure(bg=BG, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        x, y = default_pos or (8, int(win.winfo_screenheight() * 0.755))  # until window.place puts it beside the game
        self.area = None
        self.bottom = None  # anchored bottom edge, or None
        self.pos = (x, y)  # where we put it: winfo_x() is 0 until the window is mapped
        win.geometry(f"+{x}+{y}")
        self.font = tkfont.Font(family=FONT, size=FONT_SIZE)
        self.bold = tkfont.Font(family=FONT, size=FONT_SIZE, weight="bold")
        self.small = tkfont.Font(family=FONT, size=FONT_SIZE - 2)
        self.small_bold = tkfont.Font(family=FONT, size=FONT_SIZE - 2, weight="bold")
        self._sizes = [(f, f.cget("size")) for f in (self.font, self.bold, self.small, self.small_bold)]
        self._scale, self._room = None, layout.STRIP * layout.DESIGN_HEIGHT  # see scale
        # Title strip: the title (a click folds the window, a drag moves it) and, on the right,
        # buttons that open and close the other windows (buttons() -> [(text, on, action)]).
        self.buttons = buttons
        self.titlebar = tk.Frame(win, bg=HEADER_BG)
        self.titlebar.pack(fill="x")
        self.header = tk.Label(self.titlebar, text=t("酒馆罗盘"), bg=HEADER_BG, fg=COLORS["gold"], font=self.bold,
                               anchor="w")
        self.header.pack(side="left", fill="x", expand=True)
        self.buttonbar = tk.Frame(self.titlebar, bg=HEADER_BG)
        self.buttonbar.pack(side="right")
        self._under = False  # the buttons are under the title
        self._bind(self.titlebar)
        self._bind(self.header, FOLD)
        self.draw_buttons()
        self.tabbar = tk.Frame(win, bg=BG)  # packed only for a panel with tabs
        self.body = tk.Frame(win, bg=BG)
        self._margins()
        self.max_height: int | None = None  # see set_max_height
        self.target: tuple | None = None  # the spot window.place last put it at (before keeping it on screen)
        self._panel: Panel | None = None
        self._page, self._pages = 0, 1
        win.bind("<MouseWheel>", self._wheel)
        if IS_MAC:
            self._swiped, self._swipe_end = 0, 0  # points of the swipe under way, and when its last event came (ms)
            win.bind("<TouchpadScroll>", self._swipe)
        self.body.pack(fill="both")
        for w in (win, self.header, self.tabbar, self.body):
            self._bind(w)
        win.after(50, self._apply_win_styles)

    def dropped(self) -> tuple[int, int, int | None]:
        """Where the player let go of it: x, y, and its bottom edge when it is in the lower half of the screen, which it
        then keeps as the panel grows."""
        x, y = self.pos
        self.area = None
        _, top, _, bottom = self._work_area()
        h = self.root.winfo_height()
        self.bottom = y + h if y + h / 2 > (top + bottom) / 2 else None
        return x, y, self.bottom

    def _work_area(self):
        """(left, top, right, bottom) it must stay in (see `area`)."""
        if self.area is not None:
            return self.area
        x, y = self.pos[0] + self.root.winfo_reqwidth() / 2, self.pos[1] + 10
        return screen_at(x, y) or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())

    def move_to(self, x: int, y: int):
        """Put the top-left corner here (kept on screen)."""
        self.pos, self.bottom = (x, y), None
        self.root.geometry(f"+{x}+{y}")
        self._fit()

    def put(self, x: int, y: int, bottom: int | None):
        """Put it at (x, y), or with `bottom` its bottom edge there as the panel grows (a saved place)."""
        self.pos, self.bottom = (x, y), bottom
        self.root.geometry(f"+{x}+{y}")
        self._fit()

    def scale(self, factor: float, room: float):
        """Text at `factor` pixels to a point, the title strip at most `room` pixels wide (layout.scales). Tk re-lays out
        every label that uses these fonts."""
        if (factor, room) == (self._scale, self._room):
            return
        self._scale, self._room = factor, room
        set_pixels(self._sizes, factor)
        self._margins()
        self.draw_buttons()
        self._tab_sig = None
        if self._panel is not None:  # other pages, another title strip
            self.render(self._panel)
        else:
            self._fit()

    def _fit(self):
        """After the content changed: keep the anchored edge, and the whole window on screen."""
        self.root.update_idletasks()
        self._fold_title()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        x, y = self.pos
        if self.bottom is not None:
            y = self.bottom - h
        left, top, right, bottom = self._work_area()
        x, y = max(left, min(x, right - w)), max(top, min(y, bottom - h))
        if (x, y) != self.pos:
            self.pos = (x, y)
            self.root.geometry(f"+{x}+{y}")
            self.root.update_idletasks()  # before a restack can lose the move (Marker.show)

    # --- window behaviour -------------------------------------------------------------
    def _px(self, n: int) -> int:
        """Pixels of a margin that is n at the design's text size."""
        return max(1, round(n * (self._scale or self.root.winfo_fpixels("1p")) * 72 / layout.DESIGN_PPI))

    def _margins(self):
        self.header.configure(padx=self._px(10), pady=self._px(4))
        self.buttonbar.configure(padx=self._px(6))
        self.tabbar.configure(padx=self._px(10), pady=self._px(4))
        self.body.configure(padx=self._px(10), pady=self._px(6))

    def _title(self, text: str) -> str:
        """A hero's long name, cut to what the strip holds."""
        room = self._room - 2 * int(self.header.cget("padx"))
        if self.bold.measure(text) <= room:
            return text
        while text and self.bold.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def _fold_title(self):
        """The buttons beside the title, or under it where the two are wider than the strip beside the game."""
        under = self.header.winfo_reqwidth() + self.buttonbar.winfo_reqwidth() > self._room
        if under == self._under:
            return
        self._under = under
        self.header.pack_forget()
        self.buttonbar.pack_forget()
        self.buttonbar.pack(side="bottom" if under else "right", anchor="w")
        self.header.pack(side="left", fill="x", expand=True)
        self.root.update_idletasks()

    def _bind(self, w, action: str = ""):
        w.tc_action = action  # read on release: a reused label changes it without binding again
        w.bind("<ButtonPress-1>", self._start_drag)
        w.bind("<B1-Motion>", self._do_drag)
        # Tk 9.0 on Windows once called this with no event while the panel was being redrawn (no click):
        # tkinter then passes no argument, and that release is simply dropped
        w.bind("<ButtonRelease-1>", lambda e=None, w=w: self._end_drag(e, w.tc_action))
        w.bind("<Button-3>", self._menu)

    def _apply_win_styles(self):
        if IS_MAC and self.hwnd is None:
            self.root.title(f"TavernCompass {self.root}")  # what tells our windows apart for mac.window
            self.root.update_idletasks()
            self.hwnd = mac.window(self.root.title())
        if IS_MAC and self.through:
            mac.click_through(self.hwnd)
        if not IS_WIN:
            return
        self.root.update_idletasks()
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        self.hwnd = hwnd
        style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
                                 | (WS_EX_TRANSPARENT if self.through else 0))

    def _start_drag(self, e):
        self._drag = (e.x_root - self.pos[0], e.y_root - self.pos[1])
        self._press = (e.x_root, e.y_root)
        self._moved = False

    def _do_drag(self, e):
        """Follow the pointer once it has gone DRAG points from the press: a click on a button or a
        page that slips a little in a hurried turn would move the window and save it there, and a saved
        window no longer stacks under the one above it."""
        if not self._drag:
            return
        if not self._moved:
            far = DRAG * self.root.winfo_fpixels("1i") / 72
            if abs(e.x_root - self._press[0]) + abs(e.y_root - self._press[1]) < far:
                return
            self._moved = True
        self.pos = (e.x_root - self._drag[0], e.y_root - self._drag[1])
        self.root.geometry(f"+{self.pos[0]}+{self.pos[1]}")

    def _end_drag(self, e, action: str = ""):
        self._drag = None
        if e is None:
            return
        moved, self._moved = self._moved, False
        if action and not moved:  # a click, not a drag
            if action == FOLD:
                self._toggle()
            elif action == PAGE:
                self._turn_page(1, wrap=True)
            elif self.on_action:
                self.on_action(action)
            return
        if self.on_move and moved:
            self.on_move(self)

    def draw_buttons(self):
        for w in self.buttonbar.winfo_children():
            w.destroy()
        for text, on, action in (self.buttons() if self.buttons else []):
            lab = tk.Label(self.buttonbar, text=text, bg=CHIP_BG["gold" if on else "dim"],
                           fg=COLORS["gold" if on else "dim"], font=self.small, padx=self._px(5), pady=0, cursor="hand2")
            lab.pack(side="left", padx=(self._px(4), 0), pady=self._px(3))
            self._bind(lab, action)

    def _menu(self, e):
        """Right-click menu: the window has no title bar, so this is the way to fold or quit."""
        if self.popup is None:
            return
        self.popup.open(e.x_root, e.y_root, lambda: [
            *(self.menu_items() if self.menu_items else []),
            (t("展开") if self.collapsed else t("折叠"), None, self._toggle), None,
            (t("退出酒馆罗盘"), None, self.root.quit)])

    def _toggle(self):
        self.collapsed = not self.collapsed
        self._show_body()
        self._fit()

    def _show_body(self):
        """The title alone when the window is folded, or there is nothing under it."""
        if self.collapsed or self._panel is not None and not (self._panel.rows or self._panel.footer):
            self.body.pack_forget()
        else:
            self.body.pack(fill="both")

    def shown(self) -> bool:
        return self._shown

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def set_dim(self, dim: bool) -> bool:
        """Fade (while the hover card is up, so it stands out) or come back; True if it changed."""
        if dim == self._dim:
            return False
        self._dim = dim
        self.root.attributes("-alpha", DIM_ALPHA if dim else self.alpha)
        return True

    def set_visible(self, visible: bool) -> bool:
        """Show or hide without taking focus; True if that changed anything (see restack)."""
        if visible == self._shown:
            return False
        self._shown = visible
        if IS_WIN and self.hwnd:
            # Tk's deiconify can activate the window and take keyboard focus from the game.
            if visible:
                # Tk moves a window when idle, and showing it first makes Tk take the old place as
                # the one asked for: the move is lost, and a shop mark shown again sits where the last
                # one was, a card off. So the move asked for while hidden is made now.
                self.root.update_idletasks()
                user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
                user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            else:
                user32.ShowWindow(self.hwnd, SW_HIDE)
        elif IS_MAC:  # Tk keeps it mapped, so that it draws what changes while hidden
            Overlay._apply_win_styles(self)
            self.root.update_idletasks()
            mac.show(self.hwnd, visible)
        elif visible:
            self.root.deiconify()
        else:
            self.root.withdraw()
        return True

    # --- content ------------------------------------------------------------------------
    def _place(self, key, shows, grid: dict, make, update=None):
        """Put the body's widget for `key` (see _slots): the one already there if it shows the
        same, or changed in place by update(widget) when it can be, else a new one from make()."""
        self._used.add(key)
        old = self._slots.get(key)
        if old is not None and old[0] == shows:
            w = old[1]
        elif old is not None and update is not None and old[0][0] == shows[0]:
            w = old[1]
            update(w)
        else:
            if old is not None:
                self._drop(old)
            if update is not None and self._spare:
                w = self._spare.pop()
                update(w)
            else:
                w = make()
            old = None
        if old is None or old[2] != grid or grid["row"] in self._hidden:
            w.grid(**grid)
        self._slots[key] = [shows, w, grid]

    def _cell(self, text, style, row, col, font, columnspan=1, action="", parts=()):
        pad = (0, 0 if col + columnspan >= self._columns else self._px(10))  # a gap between columns, none after the last
        if parts:  # one line in pieces styled apart (a card in the shop lit up among the others)
            for p in parts:
                if p.style in CHIP:
                    self._now_seen.add((p.style, p.text))

            def make():
                box = tk.Frame(self.body, bg=BG)
                self._bind(box, action)
                gap = font.measure(SEP)
                for i, p in enumerate(parts):
                    self._label(box, p.text, p.style, font, action).pack(
                        side="left", padx=(gap if i else 0, 0), pady=1 if p.style in CHIP else 0)
                return box
            self._place((row, col), ("parts", tuple((p.text, p.style) for p in parts), str(font), action),
                        dict(row=row, column=col, columnspan=columnspan, sticky="w", padx=pad, pady=0), make)
            return
        if style in CHIP:
            self._now_seen.add((style, text))
        self._place((row, col), ("label", text, style, str(font), action),
                    dict(row=row, column=col, columnspan=columnspan, sticky="w", padx=pad,
                         pady=1 if style in CHIP else 0),
                    lambda: self._label(self.body, text, style, font, action),
                    lambda lab: self._restyle(lab, text, style, font, action))

    def _drop(self, slot):
        """A widget no longer shown: a label waits off the grid for another cell (see _spare)."""
        if slot[0][0] == "label":
            slot[1].grid_remove()
            slot[1].tc_blink = None
            self._spare.append(slot[1])
        else:
            slot[1].destroy()

    def _gap(self, row, width):
        """An empty strip between two sections."""
        high = self._px(6)
        self._place((row, "gap"), ("gap", high), dict(row=row, column=0, columnspan=width),
                    lambda: tk.Frame(self.body, bg=BG, height=high))

    def _label(self, parent, text, style, font, action) -> tk.Label:
        lab = tk.Label(parent, anchor="w")
        self._bind(lab, action)
        self._restyle(lab, text, style, font, action)
        return lab

    def _restyle(self, lab, text, style, font, action):
        chip = CHIP.get(style)
        lab.configure(text=text, bg=chip[0] if chip else BG, fg=COLORS.get(style, COLORS[""]), font=font,
                      padx=4 if chip else 0, cursor="hand2" if action else "")
        lab.tc_action = action
        lab.tc_blink = None  # stops a blink still going from what it showed before
        if chip and (style, text) not in self._seen:  # new on the screen: blink to catch the eye
            lab.tc_blink = object()
            self._blink(lab, chip, BLINKS, lab.tc_blink)

    def _blink(self, lab, chip, left, token):
        if left <= 0 or getattr(lab, "tc_blink", None) is not token:
            return
        try:
            lab.configure(bg=chip[left % 2])
        except tk.TclError:  # gone meanwhile
            return
        lab.after(220, lambda: self._blink(lab, chip, left - 1, token))

    def _tabs(self, tabs, compact: bool = False):
        shows = (tuple((c.text, c.style, c.action) for c in tabs or ()), compact)
        if shows == self._tab_sig:
            return
        same_shape = self._tab_sig is not None and (len(self._tab_sig[0]), *self._tab_sig[1:]) == \
            (len(shows[0]), compact)
        self._tab_sig = shows
        if not same_shape:  # another set of tabs: made anew; the same set restyled in place
            for w in self.tabbar.winfo_children():
                w.destroy()
        if not tabs:
            self.tabbar.pack_forget()
            return
        labels = self.tabbar.grid_slaves()[::-1] if same_shape else []  # grid_slaves lists the last first
        for i, cell in enumerate(tabs):
            if same_shape:
                lab = labels[i]
            else:
                lab = tk.Label(self.tabbar, padx=self._px(6), pady=1)
                lab.grid(row=0, column=i, sticky="we", padx=(0, self._px(4)), pady=(0, self._px(4)))
                self._bind(lab, cell.action)
            lab.configure(text=cell.text, bg=CHIP_BG.get(cell.style, CHIP_BG[""]), fg=COLORS.get(cell.style, COLORS[""]),
                          font=(self.small_bold if cell.style == "gold" else self.small) if compact
                          else (self.bold if cell.style == "gold" else self.font),
                          cursor="hand2" if cell.action else "")
            lab.tc_action = cell.action
        self.tabbar.pack(fill="x", after=self.titlebar)

    def set_max_height(self, h: int | None):
        """The most this window may take (a stacked window: the room left in its strip). Rows past
        it go on pages."""
        if h == self.max_height:
            return
        self.max_height = h
        if self._panel is not None and (self._pages > 1 or (h and self.root.winfo_reqheight() > h)):
            self.render(self._panel)

    def _turn_page(self, step: int, wrap: bool = False):
        if self._pages < 2 or self._panel is None:
            return
        page = self._page + step
        self._page = page % self._pages if wrap else max(0, min(self._pages - 1, page))
        self.render(self._panel)

    def _wheel(self, e):
        self._turn_page(-1 if e.delta > 0 else 1)

    def _swipe(self, e):
        """Two fingers on a trackpad: one page for each swipe, however far it goes."""
        dy = (e.delta & 0xFFFF ^ 0x8000) - 0x8000  # the low half, signed (Tk packs both directions into one number)
        if e.time - self._swipe_end > 200:
            self._swiped = 0
        self._swipe_end = e.time
        before, self._swiped = self._swiped, self._swiped + dy
        if abs(before) < SWIPE <= abs(self._swiped):
            self._turn_page(-1 if dy > 0 else 1)

    def _paginate(self, rows, r: int, width: int):
        """Past the height limit, show one page of the rows (rows: (grid row, is a gap, starts a
        section)) and, under them, a row that turns the page."""
        self._pages = 1
        self.root.update_idletasks()
        _, top, _, bottom = self._work_area()
        limit = min(self.max_height or bottom - top, bottom - top)
        if self.root.winfo_reqheight() <= limit or len(rows) < 2:
            return
        heights = [(self.body.grid_bbox(0, g, width - 1, g) or (0, 0, 0, 0))[3] for g, _, _ in rows]
        room = limit - (self.root.winfo_reqheight() - sum(heights)) - self.small.metrics("linespace") - 4
        pages, i, n = [], 0, len(rows)
        while i < n:
            while i < n and rows[i][1]:  # a page does not start with a gap
                i += 1
            cur, used, j = [], 0, i
            while j < n and (not cur or used + heights[j] <= room):
                cur.append(j)
                used += heights[j]
                j += 1
            if j < n:  # full: end at the last section start (a gap, or a row with a label) if most stays
                starts = [k for k in cur[1:] if rows[k][1] or rows[k][2]]
                if starts and sum(heights[i:starts[-1]]) >= 0.6 * room:
                    cur, j = [k for k in cur if k < starts[-1]], starts[-1]
            if cur:
                pages.append(cur)
            i = j
        if len(pages) < 2:
            return
        self._pages, self._page = len(pages), min(self._page, len(pages) - 1)
        keep = set(pages[self._page])
        for i, (g, _, _) in enumerate(rows):
            if i not in keep:
                self._hidden.add(g)
                for w in self.body.grid_slaves(row=g):
                    w.grid_remove()
        arrow = "▼" if self._page < self._pages - 1 else "▲"
        self._cell(f"{arrow} {t('第 {a}/{b} 页  点击翻页', a=self._page + 1, b=self._pages)}", "dim", r, 0, self.small, width, PAGE)

    def render(self, panel: Panel):
        if self._panel is None or panel.title != self._panel.title:
            self._page = 0  # another table: from its first page
        self._panel = panel
        self._now_seen = set()  # chips drawn this time; the ones not drawn last time blink
        self.header.configure(text=self._title(panel.title))
        self._tabs(panel.tabs, panel.compact)
        self._used = set()
        width = self._columns = max([len(panel.header)] + [len(r) for r in panel.rows] + [1])
        r = 0
        if panel.header:
            for c, name in enumerate(panel.header):
                self._cell(name, "dim", r, c, self.small)
            r += 1
        body_rows = []  # (grid row, is a gap, starts a section): what pages take
        for row in panel.rows:
            body_rows.append((r, not row, bool(row) and bool(row[0].text)))
            if not row:  # a gap between two sections
                self._gap(r, width)
                r += 1
                continue
            for c, cell in enumerate(row):
                if panel.compact:
                    font = self.small_bold if cell.style == "bold" else self.small
                else:
                    font = self.bold if cell.style == "bold" else self.font
                span = width - c if c == len(row) - 1 else 1  # last cell takes the remaining columns
                self._cell(cell.text, cell.style, r, c, font, span, cell.action, cell.parts)
            r += 1
        for cell in panel.footer:
            self._cell(cell.text, cell.style, r, 0, self.small, width)
            r += 1
        for key in [k for k in self._slots if k not in self._used]:
            self._drop(self._slots.pop(key))
        self._hidden = set()  # every row placed above is on the grid again (see _place)
        self._paginate(body_rows, r, width)
        self._seen = self._now_seen
        self._show_body()
        self._fit()


class Marker:
    """A small label put on a part of the game (a shop card, a hero offered): no title, not
    draggable, never takes focus. Made at start and shown or hidden as needed."""

    through = False

    def __init__(self, win, config: dict):
        self.root = win
        self.hwnd = None
        self._shown = True
        self._where = None
        self._dim = False
        self.alpha = config.get("alpha", 0.92)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", self.alpha)
        self.font = tkfont.Font(family=FONT, size=FONT_SIZE - 2, weight="bold")
        self._sizes, self._scale = [(self.font, self.font.cget("size"))], None
        self.label = tk.Label(win, text="", font=self.font, padx=5, pady=1, bg=CHIP["hot"][1], fg=COLORS["hot"])
        self.label.pack()
        win.configure(bg=CHIP["hot"][1])
        win.after(50, lambda: Overlay._apply_win_styles(self))

    def scale(self, factor: float, room: float):
        if factor != self._scale:
            self._scale = factor
            set_pixels(self._sizes, factor)

    def show(self, text: str, cx: float, y_bottom: float) -> bool:
        """Centred on cx, its bottom edge at y_bottom; True if it was hidden."""
        if self.label.cget("text") != text:
            self.label.configure(text=text)
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        where = (int(cx - w / 2), int(y_bottom - h))
        if where != self._where or (self.root.winfo_x(), self.root.winfo_y()) != where:
            self._where = where
            self.root.geometry(f"+{where[0]}+{where[1]}")
            # Move it now: a restack before Tk is idle makes Tk take the old place as the one asked for
            # (see Overlay.set_visible), and the mark of a card stays a slot off.
            self.root.update_idletasks()
        return self.set_visible(True)

    def set_dim(self, dim: bool) -> bool:
        """Fade (while the hover card is up, so it stands out) or come back; True if it changed."""
        if dim == self._dim:
            return False
        self._dim = dim
        self.root.attributes("-alpha", DIM_ALPHA if dim else self.alpha)
        return True

    def set_visible(self, visible: bool) -> bool:
        return Overlay.set_visible(self, visible)

    def shown(self) -> bool:
        return self._shown


class CardPopup:
    """A card's picture beside the window whose text names it (cardart): no title, never takes
    focus, lets the mouse through. Hidden until a picture is shown."""

    KEY = "#010203"  # the see-through colour around the card's rounded edges (Windows; macOS: mac.cut_out)
    KEEP = 40  # pictures kept loaded
    through = True

    def __init__(self, win):
        self.root = win
        self.hwnd = None
        self._shown = True
        self._dim = False
        self.alpha = 1.0
        self.shows: tuple | None = None  # (card, size) on screen
        self._images: dict = {}  # (card, size) -> tk.PhotoImage, oldest first
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        bg = BG
        if IS_WIN:
            win.attributes("-transparentcolor", self.KEY)
            bg = self.KEY
        elif IS_MAC:
            win.attributes("-transparent", True)  # and mac.cut_out
        win.configure(bg=bg)
        self.label = tk.Label(win, bg=bg, bd=0, highlightthickness=0)
        self.label.pack()
        win.after(50, lambda: Overlay._apply_win_styles(self))

    def show(self, key: tuple, path, beside: tuple, y: int, area: tuple) -> bool:
        """The picture in file `path` beside the window at `beside` (left, right: screen x),
        on the side towards the middle of `area` (left, top, right, bottom), centred on y; True
        if it was hidden."""
        img = self._images.pop(key, None) or tk.PhotoImage(file=str(path))
        self._images[key] = img
        while len(self._images) > self.KEEP:
            self._images.pop(next(iter(self._images)))
        w, h = img.width(), img.height()
        if key != self.shows:
            self.shows = key
            self.label.configure(image=img)
            if IS_MAC:
                Overlay._apply_win_styles(self)
                mac.cut_out(self.hwnd, str(path), w, h)
        left, top, right, bottom = area
        x = beside[1] + 6 if beside[0] + beside[1] < left + right else beside[0] - w - 6
        x = max(left, min(x, right - w))
        y = max(top, min(int(y - h / 2), bottom - h))
        self.root.geometry(f"+{x}+{y}")
        return self.set_visible(True)

    def hide(self):
        self.shows = None
        self.set_visible(False)

    def set_visible(self, visible: bool) -> bool:
        return Overlay.set_visible(self, visible)

    def shown(self) -> bool:
        return self._shown


class PopupMenu:
    """The right-click menu, drawn as one of our windows. Tk's own menu (TrackPopupMenu on Windows)
    closes on a click elsewhere only while its owner is the foreground window, and ours never take
    focus from the game: it would stay open over the game. This one closes when an action
    is chosen, on a right click, or once the pointer has been off it for LEAVE ms. A switch flips in
    place and the menu stays: its new state shows, and a second click puts it back.

    Rows: (label, on, command), `on` True or False for a switch and None for an action; None alone
    is a line between groups."""

    LEAVE = 500
    POLL = 100
    through = False

    def __init__(self, win):
        self.root = win
        self.hwnd = None
        self._shown = True
        self._dim = False
        self.alpha = 1.0
        self.rows = None  # () -> the rows, while open
        self._off = 0  # ms the pointer has been off the menu
        self._watching = False  # the after loop of _watch is going
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BG, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        self.font = tkfont.Font(family=FONT, size=FONT_SIZE)
        self.small = tkfont.Font(family=FONT, size=FONT_SIZE - 2, weight="bold")
        self._sizes = [(f, f.cget("size")) for f in (self.font, self.small)]
        self._scale = None
        self.body = tk.Frame(win, bg=BG)
        self.body.pack(pady=3)
        win.bind("<Button-3>", lambda e: self.close())
        win.update_idletasks()  # mapped once, as the other windows are: Windows makes its frame, whose styles are set next
        win.after(50, lambda: Overlay._apply_win_styles(self))

    def scale(self, factor: float, room: float):
        if factor != self._scale:
            self._scale = factor
            set_pixels(self._sizes, factor)

    def open(self, x: int, y: int, rows):
        """Show the menu with its corner just up and left of the pointer at (x, y), on screen."""
        self.rows, self._off = rows, 0
        self._draw()
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        left, top, right, bottom = screen_at(x, y) or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.root.geometry(f"+{max(left, min(x - 6, right - w))}+{max(top, min(y - 6, bottom - h))}")
        self.set_visible(True)
        if IS_WIN and self.hwnd:  # above every other window of ours
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        if not self._watching:
            self._watching = True
            self.root.after(self.POLL, self._watch)

    def close(self):
        self.rows = None
        self.set_visible(False)

    def _draw(self):
        for w in self.body.winfo_children():
            w.destroy()
        self._lines = []  # the widgets of each row
        for row in self.rows():
            if row is None:
                tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x", padx=6, pady=3)
                continue
            label, on, command = row
            line = tk.Frame(self.body, bg=BG, cursor="hand2")
            line.pack(fill="x")
            parts = [line, tk.Label(line, text=label, font=self.font, bg=BG, fg=COLORS[""], anchor="w", padx=10)]
            parts[1].pack(side="left", fill="x", expand=True)
            if on is not None:
                state = "gold" if on else "dim"
                parts.append(tk.Label(line, text=t("开") if on else t("关"), font=self.small, bg=CHIP_BG[state],
                                      fg=COLORS[state], padx=5))
                parts[-1].pack(side="right", padx=(12, 8))
            self._lines.append(parts)
            for w in parts:
                w.bind("<Enter>", lambda e, ws=parts: self._light(ws, HEADER_BG))
                w.bind("<Leave>", lambda e, ws=parts: self._light(ws, BG))
                w.bind("<ButtonRelease-1>", lambda e, on=on, command=command: self._choose(on, command))

    @staticmethod
    def _light(parts, bg):
        for w in parts[:2]:
            w.configure(bg=bg)

    def _choose(self, on, command):
        if on is None:
            self.close()
            command()
            return
        command()
        if self.rows is not None:
            self._draw()

    def _watch(self):
        """Close once the pointer has stayed off the menu for LEAVE ms (a click on the game, say)."""
        if self.rows is None:
            self._watching = False
            return
        try:
            x, y = self.root.winfo_pointerxy()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            inside = rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height()
            if IS_MAC:  # its windows hear of the pointer only while they have the keyboard, which ours never do
                under = str(self.root.winfo_containing(x, y))
                for parts in self._lines:
                    self._light(parts, HEADER_BG if any(under == str(w) for w in parts) else BG)
            self._off = 0 if inside else self._off + self.POLL
            if self._off >= self.LEAVE:
                self.close()
                return
        except Exception:  # an after loop that raises stops: keep it going, the error goes to error.log
            import traceback
            traceback.print_exc()
        self.root.after(self.POLL, self._watch)

    def set_visible(self, visible: bool) -> bool:
        return Overlay.set_visible(self, visible)

    def shown(self) -> bool:
        return self._shown


def char_at(label, x_root: int) -> int:
    """Index of the character of a left-aligned Label's text at screen x (-1 left of the text)."""
    text = label.cget("text")
    font = tkfont.nametofont(str(label.cget("font")))
    x = x_root - label.winfo_rootx() - int(label.cget("bd")) - int(label.cget("highlightthickness")) \
        - int(label.cget("padx"))
    if x < 0:
        return -1
    lo, hi = 0, len(text)  # the most characters whose width stays left of x
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid]) <= x:
            lo = mid
        else:
            hi = mid - 1
    return lo


def restack(windows) -> None:
    """Our windows in one fixed order (bottom first), above the game: each is put on top in turn.
    Without it the last one shown is on top, so overlapping windows swap places."""
    shown = [w.hwnd for w in windows if w.shown() and w.hwnd]  # before the platform check: tests run it too
    if IS_MAC:  # levels stay: once, at the start, does for all that follows
        for w in windows:
            Overlay._apply_win_styles(w)
        mac.stack([w.hwnd for w in windows])
    if not IS_WIN:
        return
    for w in windows:
        w.root.update_idletasks()  # a move not made yet would be lost (Marker.show)
    for hwnd in shown:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
