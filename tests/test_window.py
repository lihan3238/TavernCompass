"""The window loop (taverncompass.window) on a fake Tk: what the session changes is drawn, and no step of the
loop fails. It keeps the overlay alive after an error by writing it to error.log, so nothing else shows one: for
half a day of 2026-12-25 every step failed on a flag that a clean-up had removed, and no test ran this code."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taverncompass import overlay
from taverncompass.guides import GuideBook
from taverncompass.session import Session
from taverncompass.stats import JsonFileStats
from taverncompass.store import Store
from taverncompass.window import WINDOW_KEYS, run_window

from .helpers import FOLDER, fixture_bytes

GUIDES = Path(__file__).resolve().parent.parent / "guides"


REAL = overlay.Overlay


class Tail:
    """The fixture's log in pieces, as logwatch.Tail reads one that grows."""

    def __init__(self, pieces: list):
        self.pieces, self.path, self.first = pieces, FOLDER, True
        self.behind = False

    def poll(self):
        first, self.first = self.first, False
        return (self.pieces.pop(0) if self.pieces else []), first


class Root(mock.MagicMock):
    """Tk's timers: mainloop runs them in turn until the log has been read, and a few times more."""

    def after(self, ms, fn, *args):
        self.queue.append(lambda: fn(*args))

    def mainloop(self):
        rest = 30
        while self.queue and rest:
            self.queue.pop(0)()
            rest -= not self.tail.pieces


class WindowTest(unittest.TestCase):
    def run_it(self, lines: list, cursor, cfg: dict) -> tuple:
        """The windows by their key, what each drew, and what was printed as an error."""
        windows, drew, errors = {}, {}, []

        def window(win, cfg, key="", **kw):
            w = mock.MagicMock(spec=REAL)  # a method the real one lacks fails here too
            w.root, w.body, w.hwnd, w.target, w.pos, w.dragging = mock.MagicMock(), f".{key}body", key, None, (0, 0), False
            w.root.winfo_reqwidth.return_value, w.root.winfo_reqheight.return_value = 200, 300
            up = {"on": False}

            def set_visible(on):
                was, up["on"] = up["on"], on
                return was != on
            w.set_visible.side_effect, w.shown.side_effect = set_visible, lambda: up["on"]
            w.render.side_effect = lambda panel: drew.setdefault(key, []).append(panel)
            windows[key] = w
            return w
        step = 400
        tail = Tail([[], *(lines[i:i + step] for i in range(0, len(lines), step))])
        root = Root(name="root")
        root.queue, root.tail = [], tail
        root.winfo_pointerxy.return_value, root.winfo_containing.return_value = (0, 0), None
        root.winfo_fpixels.return_value = 120.0
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("tkinter.Tk", return_value=root), mock.patch("tkinter.Toplevel"), \
                mock.patch.multiple(overlay, Overlay=window, Marker=mock.MagicMock(), CardPopup=mock.MagicMock(),
                                    PopupMenu=mock.MagicMock(), restack=mock.MagicMock(), enable_dpi_awareness=mock.MagicMock()), \
                mock.patch.object(overlay.ForegroundWatch, "hearthstone_rect", lambda self: (0, 0, 1920, 1080)), \
                mock.patch.object(overlay.ForegroundWatch, "hearthstone_in_front", lambda self, *own: True), \
                mock.patch.object(overlay.ForegroundWatch, "cursor", staticmethod(lambda: cursor)), \
                mock.patch("taverncompass.cardart.ArtCache"), mock.patch("taverncompass.window.save_config"), \
                mock.patch("traceback.print_exc", lambda: errors.append(repr(sys.exc_info()[1]))):
            overlay.PopupMenu.return_value.shown.return_value = False
            session = Session(Store(Path(d) / "g.sqlite"), JsonFileStats(Path(d) / "none.json"), guides=GuideBook(GUIDES))
            run_window(session, tail, cfg)
            return session, windows, drew, errors

    def test_what_changes_is_drawn(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        session, windows, drew, errors = self.run_it(lines, (300, 400), {"show_lobby": True, "show_tiers": True})
        self.assertEqual(errors, [])
        self.assertEqual(set(windows), set(WINDOW_KEYS))
        kinds = {key: {p.kind for p in panels} for key, panels in drew.items()}
        self.assertLessEqual({"waiting", "heroes", "ingame", "end"}, kinds[""])
        self.assertEqual(set(kinds), set(WINDOW_KEYS))
        self.assertIs(drew[""][-1], session.panel)
        for key, panels in drew.items():  # once for each change
            self.assertTrue(all(a is not b for a, b in zip(panels, panels[1:])) or key == "hover_", key)

    def test_closed_windows_are_not_drawn(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        _, _, drew, errors = self.run_it(lines, (300, 400), {})
        self.assertEqual(errors, [])
        self.assertNotIn("tiers_", drew)
        self.assertEqual({p.kind for p in drew["lobby_"]}, {"review"})  # after a game it shows anyway


if __name__ == "__main__":
    unittest.main()
