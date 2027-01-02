#!/usr/bin/env python3
"""Do the overlay's windows work on this Mac? Run after a change to taverncompass/mac.py or overlay.py and with a new Tk, by
the app's own Python, from a copy of the tree (nothing is installed; over ssh too, while somebody is logged in there):

  tar czf - taverncompass tools/mactry.py | ssh MAC 'mkdir /tmp/try && cd /tmp/try && tar xzf - &&
    /Applications/TavernCompass.app/Contents/MacOS/TavernCompass tools/mactry.py; rm -rf /tmp/try'

It makes the real windows, wholly transparent and out of the mouse's way, and gives Tk clicks where the pointer is, each
with the window put under it: leave the mouse alone for the few seconds. Whether a click of the mouse itself would make the
program the active one is read off the window server's mark of each window, as no program may click without a permission.
"""
import os
import sys
import time
from ctypes import c_bool, c_double, c_float, c_int, c_long, c_uint32, c_ulong, c_void_p
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tkinter as tk  # noqa: E402

from taverncompass import mac, overlay  # noqa: E402
from taverncompass.panels.base import Cell, Panel  # noqa: E402

PREVENTS = 1 << 16  # the window server's tag: a click does not activate the program
STATIONARY = 1 << 4  # NSWindowCollectionBehaviorStationary (docs/overlay.md, "Mac")
failed = []


def say(what: str, ok: bool, more=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {what}  {more}".rstrip(), flush=True)
    if not ok:
        failed.append(what)


def number(win) -> int:
    return mac._msg(win, "windowNumber", ret=c_long)


def tags(win) -> int:
    cg, out = mac._cg, (c_uint32 * 2)()
    cg.CGSMainConnectionID.restype = c_int
    return out[0] if cg.CGSGetWindowTags(cg.CGSMainConnectionID(), c_int(number(win)), out, 64) == 0 else 0


def click(win):
    """A click in the program's own queue, for the window."""
    app = mac._msg(mac._class("NSApplication"), "sharedApplication")
    for kind in (1, 2):  # NSEventType: left button down, up
        e = mac._msg(mac._class("NSEvent"), "mouseEventWithType:location:modifierFlags:timestamp:windowNumber:context:eventNumber:"
                     "clickCount:pressure:", kind, mac.Point(9, 9), 0, time.monotonic(), number(win), None, 1, 1, 1.0,
                     types=(c_ulong, mac.Point, c_ulong, c_double, c_long, c_void_p, c_long, c_long, c_float))
        mac._msg(app, "postEvent:atStart:", e, False, ret=None, types=(c_void_p, c_bool))


def main() -> int:
    mac.before_tk()
    root = tk.Tk()
    mac.after_tk()
    root.withdraw()
    cfg, did = {"alpha": 0.0}, []
    popup = overlay.PopupMenu(tk.Toplevel(root))
    ov = overlay.Overlay(tk.Toplevel(root), cfg, on_action=did.append, popup=popup, buttons=lambda: [("button", False, "button")],
                         menu=lambda: [("row", None, lambda: did.append("row"))], on_move=lambda w: did.append("moved"))
    guide = overlay.Overlay(tk.Toplevel(root), cfg, key="guide_", on_action=did.append, popup=popup)
    marker, card = overlay.Marker(tk.Toplevel(root), cfg), overlay.CardPopup(tk.Toplevel(root))
    windows = {"main": ov, "guide": guide, "menu": popup, "mark": marker, "card": card}
    for w in windows.values():
        w.root.attributes("-alpha", 0.0)

    def run(seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            root.update()
            time.sleep(0.01)

    def at(w, widget, want) -> bool:
        """A click with this widget of the window under the pointer: did it do that?"""
        for _ in range(40):  # again if somebody moves the mouse
            x, y = mac.cursor()
            w.root.geometry(f"+{x - widget.winfo_rootx() + w.root.winfo_rootx() - widget.winfo_width() // 2}"
                            f"+{y - widget.winfo_rooty() + w.root.winfo_rooty() - widget.winfo_height() // 2}")
            run(0.05)
            if mac.cursor() != (x, y):
                continue
            click(w.hwnd)
            run(0.1)
            if want():
                return True
            if mac.cursor() == (x, y):
                return False
        return False

    run(0.2)  # the windows get their styles 50 ms after they are made
    for w in windows.values():
        mac.click_through(w.hwnd)
    for w in (ov, guide):
        w.render(Panel("guide", "title", rows=[[Cell("guide", "gold", "guide:pick:x")]], compact=True))
    for w in windows.values():
        w.set_visible(False)
    overlay.restack(list(windows.values()))
    for w in (ov, guide):  # one at a time, as they all come under the pointer
        w.set_visible(True)
        w.root.update_idletasks()
        name = "main" if w is ov else "guide"
        label = next(c for c in w.body.winfo_children() if isinstance(c, tk.Label) and c.cget("text") == "guide")
        did.clear()
        say(f"{name}: a click on a guide chooses it", at(w, label, lambda: "guide:pick:x" in did))
        say(f"{name}: a click on the title folds it", at(w, w.header, lambda: w.collapsed))
        if w is ov:
            say("main: a click on a button", at(w, w.buttonbar.winfo_children()[0], lambda: "button" in did))
            w.header.event_generate("<ButtonPress-3>")  # Tk's own: of an event made here the button's number is lost
            say("main: a right click opens the menu", popup.shown())
            popup._watch = lambda: None  # it would close as the pointer leaves it
            row = next(c for f in popup.body.winfo_children() for c in f.winfo_children() if c.cget("text") == "row")
            say("menu: a click on a row", popup.shown() and at(popup, row, lambda: "row" in did))
        w.set_visible(False)
    for name, w in windows.items():
        w.set_visible(True)
        run(0.05)
        style, spaces = mac._msg(w.hwnd, "styleMask", ret=c_ulong), mac._msg(w.hwnd, "collectionBehavior", ret=c_ulong)
        say(f"{name}: a click leaves the game in front", bool(tags(w.hwnd) & PREVENTS), f"tags {tags(w.hwnd):#x}")
        say(f"{name}: no title bar, in every space", style == 0 and spaces == mac.EVERYWHERE and not spaces & STATIONARY)
        w.set_visible(False)
    say("the overlay is not the program in front", mac.front_pid() != os.getpid())
    root.destroy()
    print(f"{len(failed)} failed" if failed else "all ok")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
