"""What the overlay asks macOS for: whether Hearthstone is in front and where it draws, the mouse, and windows that
lie over the game, in its full-screen space too, without ever taking the keyboard from it. Everything goes through
ctypes (AppKit, CoreGraphics, libproc), and none of it needs a permission the player would have to give: the list of
windows gives their owners and bounds to anyone, only titles and pictures are guarded, and we read neither.

Coordinates are points from the main screen's top left, as Tk's are. Only Tk's thread may call what takes or returns
a window. NSApplication's object must be made by Tk (a class of its own): asking for it earlier makes Tk crash.
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import c_bool, c_char_p, c_double, c_int, c_long, c_uint32, c_ulong, c_void_p
from functools import lru_cache

IS_MAC = sys.platform == "darwin"
GAME = "/Contents/MacOS/Hearthstone"  # how the path of the game's program ends
MENU_BAR = 24  # the window level of the menu bar (kCGMainMenuWindowLevel)
TITLE_BAR = 28  # points, of a game played in a window
LEVEL = 3  # of our lowest window (NSFloatingWindowLevel): over the game, under the Dock and the menu bar
# canJoinAllSpaces, ignoresCycle, fullScreenAuxiliary: in every space, the game's full-screen one too. Not stationary
# (1 << 4): when a full-screen space ends while such a window is hidden, it is out of all the others for good.
EVERYWHERE = 1 << 0 | 1 << 6 | 1 << 8
PROHIBITED = 2  # NSApplicationActivationPolicyProhibited: no Dock icon, and no start or window makes it the active program


class Point(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class Rect(ctypes.Structure):
    _fields_ = [("x", c_double), ("y", c_double), ("w", c_double), ("h", c_double)]


if IS_MAC:
    _frameworks = "/System/Library/Frameworks/{0}.framework/{0}"
    _objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    ctypes.CDLL(_frameworks.format("AppKit"))
    _cg = ctypes.CDLL(_frameworks.format("CoreGraphics"))
    _cf = ctypes.CDLL(_frameworks.format("CoreFoundation"))
    _proc = ctypes.CDLL("/usr/lib/libproc.dylib")
    _objc.objc_getClass.restype = _objc.sel_registerName.restype = c_void_p
    _objc.objc_getClass.argtypes = _objc.sel_registerName.argtypes = [c_char_p]
    _objc.class_replaceMethod.restype = c_void_p
    _objc.class_replaceMethod.argtypes = [c_void_p, c_void_p, c_void_p, c_char_p]
    _cg.CGWindowListCopyWindowInfo.restype = c_void_p
    _cg.CGWindowListCopyWindowInfo.argtypes = [c_uint32, c_uint32]
    _cg.CGRectMakeWithDictionaryRepresentation.argtypes = [c_void_p, ctypes.POINTER(Rect)]
    _cg.CGGetActiveDisplayList.argtypes = [c_uint32, ctypes.POINTER(c_uint32), ctypes.POINTER(c_uint32)]
    _cg.CGDisplayBounds.restype, _cg.CGDisplayBounds.argtypes = Rect, [c_uint32]
    _cg.CGEventCreate.restype, _cg.CGEventCreate.argtypes = c_void_p, [c_void_p]
    _cg.CGEventGetLocation.restype, _cg.CGEventGetLocation.argtypes = Point, [c_void_p]
    _cf.CFRelease.argtypes = [c_void_p]
    _proc.proc_listpids.argtypes = [c_uint32, c_uint32, c_void_p, c_int]
    _proc.proc_pidpath.argtypes = [c_int, c_void_p, c_uint32]
    _send = ctypes.cast(_objc.objc_msgSend, c_void_p).value


@lru_cache(None)
def _signature(ret, types):
    return ctypes.CFUNCTYPE(ret, c_void_p, c_void_p, *types)(_send)


@lru_cache(None)
def _sel(name: str):
    return _objc.sel_registerName(name.encode())


@lru_cache(None)
def _class(name: str):
    return _objc.objc_getClass(name.encode())


def _msg(obj, name: str, *args, ret=c_void_p, types=()):
    return _signature(ret, types)(obj, _sel(name), *args)


@lru_cache(None)
def _key(text: str):
    """An NSString kept for good: the name of a field of the window list."""
    return _msg(_msg(_class("NSString"), "stringWithUTF8String:", text.encode(), types=(c_char_p,)), "retain")


def _text(ns) -> str:
    return (_msg(ns, "UTF8String", ret=c_char_p) or b"").decode() if ns else ""


def _each(array):
    for i in range(_msg(array, "count", ret=c_long) if array else 0):
        yield _msg(array, "objectAtIndex:", i, types=(c_long,))


# --- the game ---

def game_path(pid: int) -> str | None:
    """The program's file, if this process is Hearthstone."""
    buf = ctypes.create_string_buffer(4096)  # PROC_PIDPATHINFO_MAXSIZE
    n = _proc.proc_pidpath(pid, buf, len(buf))
    return os.fsdecode(buf.raw[:n]) if n > 0 and buf.raw[:n].endswith(GAME.encode()) else None


def find_pid() -> int | None:
    """The running Hearthstone of this user."""
    pids = (c_int * 4096)()
    n = _proc.proc_listpids(4, os.getuid(), pids, ctypes.sizeof(pids))  # PROC_UID_ONLY
    return next((p for p in pids[:max(0, n) // ctypes.sizeof(c_int)] if p and game_path(p)), None)


@lru_cache(256)
def is_game(pid: int) -> bool:
    return game_path(pid) is not None


def front_pid() -> int:
    """The process of the program in front (0: none)."""
    app = _msg(_msg(_class("NSWorkspace"), "sharedWorkspace"), "frontmostApplication")
    return _msg(app, "processIdentifier", ret=c_int) if app else 0


def windows() -> list[tuple[int, int, tuple]]:
    """(process, level, (left, top, width, height)) of every window on screen, the front one first."""
    listed = _cg.CGWindowListCopyWindowInfo(1 | 1 << 4, 0)  # on screen only, without the desktop
    if not listed:
        return []
    out = []
    try:
        for w in _each(listed):
            r = Rect()
            field = lambda name: _msg(w, "objectForKey:", _key(name), types=(c_void_p,))
            if _cg.CGRectMakeWithDictionaryRepresentation(field("kCGWindowBounds"), ctypes.byref(r)):
                out.append((_msg(field("kCGWindowOwnerPID"), "intValue", ret=c_int),
                            _msg(field("kCGWindowLayer"), "intValue", ret=c_int), (r.x, r.y, r.w, r.h)))
    finally:
        _cf.CFRelease(listed)
    return out


def displays() -> list[tuple]:
    ids, n = (c_uint32 * 16)(), c_uint32()
    _cg.CGGetActiveDisplayList(16, ids, ctypes.byref(n))
    return [(r.x, r.y, r.w, r.h) for r in (_cg.CGDisplayBounds(i) for i in ids[:n.value])]


def drawn_in(pid: int, listed: list, screens: list) -> tuple[int, int, int, int] | None:
    """Where process `pid` draws: its largest window, without the title bar when it has one. In full screen it has
    none: the window is the whole screen, or all of it below the camera's notch, and no menu bar is above it."""
    own = [r for p, level, r in listed if p == pid and level == 0]
    if not own:
        return None
    x, y, w, h = max(own, key=lambda r: r[2] * r[3])
    screen = next((s for s in screens if s[0] == x and s[2] == w and s[1] + s[3] == y + h), None)
    bar = screen and any(level == MENU_BAR and r[0] == x and r[1] == screen[1] for _, level, r in listed)
    if screen is None or bar and y > screen[1]:
        y, h = y + TITLE_BAR, h - TITLE_BAR
    return int(x), int(y), int(w), int(h)


def game_rect(pid: int) -> tuple[int, int, int, int] | None:
    return drawn_in(pid, windows(), displays())


def cursor() -> tuple[int, int]:
    e = _cg.CGEventCreate(None)
    p = _cg.CGEventGetLocation(e)
    _cf.CFRelease(e)
    return int(p.x), int(p.y)


def language() -> str:
    """The first of the player's languages, like "zh-Hans-CN"."""
    return _text(next(_each(_msg(_class("NSLocale"), "preferredLanguages")), None))


# --- our windows ---

_kept = []  # functions the Objective-C runtime calls: they must outlive it


def before_tk():
    """Tk makes its program an ordinary one, with a Dock icon, and the active one each time it shows a window: the
    game would lose the keyboard. Take both away from it; call before tk.Tk(). A click would still make it the
    active one: see window."""
    app = _class("NSApplication")
    for name, ret in (("setActivationPolicy:", c_bool), ("activateIgnoringOtherApps:", None)):
        nothing = ctypes.CFUNCTYPE(ret, c_void_p, c_void_p, c_long)(lambda obj, sel, value, ret=ret: True if ret else None)
        old = _objc.class_replaceMethod(app, _sel(name), ctypes.cast(nothing, c_void_p), b"B@:q" if ret else b"v@:B")
        _kept.append((nothing, old))
    _kept.append(ctypes.CFUNCTYPE(c_bool, c_void_p, c_void_p, c_long)(_kept[-2][1]))  # what setActivationPolicy: was


def after_tk():
    _kept[-1](_msg(_class("NSApplication"), "sharedApplication"), _sel("setActivationPolicy:"), PROHIBITED)


def window(title: str) -> int | None:
    """Tk's window with this title, made to lie over the game (Tk gives no handle of its own)."""
    app = _msg(_class("NSApplication"), "sharedApplication")
    w = next((w for w in _each(_msg(app, "windows")) if _text(_msg(w, "title")) == title), None)
    if w is not None:
        # Borderless for good: Tk leaves the title bar's bit in and hides it with another one, which AppKit takes
        # away as the window is shown again.
        _msg(w, "setStyleMask:", 0, ret=None, types=(c_ulong,))
        # A click on a window makes its program the active one, whatever its policy, unless the window server is told
        # otherwise. AppKit tells it for panels of one style only, and Tk loses the clicks on a panel (it looks for the
        # window in orderedWindows, which leaves panels out): so the call AppKit makes for those, which has no name in public.
        if _msg(w, "respondsToSelector:", _sel("_setPreventsActivation:"), ret=c_bool, types=(c_void_p,)):
            _msg(w, "_setPreventsActivation:", True, ret=None, types=(c_bool,))
        _msg(w, "setCollectionBehavior:", EVERYWHERE, ret=None, types=(c_ulong,))
        _msg(w, "setHidesOnDeactivate:", False, ret=None, types=(c_bool,))
        _msg(w, "setHasShadow:", False, ret=None, types=(c_bool,))
        _msg(w, "setLevel:", LEVEL, ret=None, types=(c_long,))  # Tk made it an ordinary one as it showed it
    return w


def click_through(win: int):
    _msg(win, "setIgnoresMouseEvents:", True, ret=None, types=(c_bool,))


def cut_out(win: int, picture: str, width: int, height: int):
    """Show only the part of a window its picture (a file) covers. Tk 9.0 draws on a canvas without transparency, so
    what a picture leaves free is black whatever -transparent says. The mask is the window frame's: the content
    view's own leaves the frame's backdrop, dark too, behind it."""
    image = _msg(_msg(_class("NSImage"), "alloc"), "initWithContentsOfFile:", _msg(_class("NSString"), "stringWithUTF8String:",
                 picture.encode(), types=(c_char_p,)), types=(c_void_p,))
    mask = _msg(_class("CALayer"), "layer")
    _msg(mask, "setFrame:", Rect(0, 0, width, height), ret=None, types=(Rect,))
    _msg(mask, "setContents:", image, ret=None, types=(c_void_p,))
    _msg(_msg(_msg(_msg(win, "contentView"), "superview"), "layer"), "setMask:", mask, ret=None, types=(c_void_p,))
    _msg(image, "release", ret=None)


def show(win: int, visible: bool):
    if visible:
        _msg(win, "orderFrontRegardless", ret=None)
    else:
        _msg(win, "orderOut:", None, ret=None, types=(c_void_p,))


def stack(wins):
    """Our windows in this order, the last on top: a level each, which showing one again does not change."""
    for i, w in enumerate(wins):
        _msg(w, "setLevel:", LEVEL + i, ret=None, types=(c_long,))
