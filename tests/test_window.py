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

from .helpers import FOLDER, GUIDES, fixture_bytes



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
    def run_it(self, lines: list, cursor, cfg: dict, rects=((0, 0, 1920, 1080),)) -> tuple:
        """The windows by their key, what each drew, and what was printed as an error."""
        windows, drew, errors = {}, {}, []
        seen = iter(rects)  # where the game's window is, one after another as the log is read
        now = [next(seen)]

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

            def move(x, y, *bottom):
                w.pos = (x, y)
            w.move_to.side_effect = w.put.side_effect = move
            w.on_move = kw.get("on_move")
            windows[key] = w
            return w
        step = 400
        tail = Tail([[], *(lines[i:i + step] for i in range(0, len(lines), step))])
        poll = tail.poll

        def polled():
            now[0] = next(seen, now[0])
            return poll()
        tail.poll = polled
        root = Root(name="root")
        root.queue, root.tail = [], tail
        root.winfo_pointerxy.return_value, root.winfo_containing.return_value = (0, 0), None
        root.winfo_fpixels.return_value = 120.0
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("tkinter.Tk", return_value=root), mock.patch("tkinter.Toplevel"), \
                mock.patch.multiple(overlay, Overlay=window, Marker=mock.MagicMock(), CardPopup=mock.MagicMock(),
                                    PopupMenu=mock.MagicMock(), restack=mock.MagicMock(), enable_dpi_awareness=mock.MagicMock()), \
                mock.patch.object(overlay, "screen_at", lambda x, y, whole=False: (0, 0, 1920, 1080) if x < 1920 else (1920, 0, 3840, 1080)), \
                mock.patch.object(overlay.ForegroundWatch, "hearthstone_rect", lambda self: now[0]), \
                mock.patch.object(overlay.ForegroundWatch, "hearthstone_in_front", lambda self, *own: True), \
                mock.patch.object(overlay.ForegroundWatch, "cursor", staticmethod(lambda: cursor)), \
                mock.patch("taverncompass.cardart.ArtCache"), mock.patch("taverncompass.window.save_config"), \
                mock.patch("traceback.print_exc", lambda: errors.append(repr(sys.exc_info()[1]))):
            overlay.PopupMenu.return_value.shown.return_value = False
            session = Session(Store(Path(d) / "g.sqlite"), JsonFileStats(Path(d) / "none.json"), guides=GuideBook(GUIDES))
            run_window(session, tail, cfg)
            return session, windows, drew, errors

    def test_a_click_on_the_title_folds_the_window(self):
        from taverncompass import overlay
        win = mock.MagicMock()
        win.winfo_fpixels.return_value = 1.0
        made = lambda *a, **kw: mock.MagicMock()
        with mock.patch.multiple(overlay.tk, Frame=made, Label=made), mock.patch.object(overlay.tkfont, "Font", made):
            w = overlay.Overlay(win, {}, default_pos=(0, 0))
        with mock.patch.object(w, "_fit"):
            w._end_drag(mock.Mock(), w.header.tc_action)
        self.assertTrue(w.collapsed)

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


    def test_the_windows_follow_the_game(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        window = (320, 180, 1280, 720)
        cfg = {"show_lobby": True, "show_tiers": True, "guide_at": {"of": "game", "edge": "top", "at": [0.5, 0.1]},
               "tiers_at": {"of": "screen", "edge": "top", "at": [2000, 300]}}
        _, windows, _, errors = self.run_it(lines, (300, 400), cfg, [(0, 0, 1920, 1080)] * 20 + [None, (0, 0, 1920, 1080), window])
        self.assertEqual(errors, [])
        self.assertEqual(windows[""].pos[0], 480 - 6 - 200)  # beside the leaderboard, out of the game's window
        self.assertEqual(windows[""].area, (0, 0, 1920, 1080))
        self.assertEqual(windows["guide_"].pos, (480 + 360, 180 + 72))  # dragged: at the same part of the game's picture
        self.assertEqual(windows["tiers_"].pos, (2000, 300))  # put on another screen: left there
        by = [w.scale.call_args.args for w in (windows[""], windows["lobby_"], windows["hover_"])]
        self.assertEqual(len(set(by)), 1)
        self.assertEqual(windows[""].scale.call_count, 2)  # once for each size of the game

    def test_a_dropped_window_is_kept_on_the_picture(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        cfg = {}
        _, windows, _, _ = self.run_it(lines, (300, 400), cfg)
        w = windows["guide_"]
        w.root.winfo_width.return_value = 200
        w.key = "guide_"
        for dropped, kept in (((2100, 300, None), {"of": "screen", "edge": "top", "at": [2100, 300]}),
                              ((780, 108, None), {"of": "game", "edge": "top", "at": [0.5, 0.1]}),
                              ((780, 700, 972), {"of": "game", "edge": "bottom", "at": [0.5, 0.9]})):
            w.dropped.return_value = dropped
            with mock.patch("taverncompass.window.save_config"), \
                    mock.patch.object(overlay.ForegroundWatch, "hearthstone_rect", lambda self: (0, 0, 1920, 1080)):
                w.on_move(w)
            self.assertEqual(cfg["guide_at"], kept)


class ForegroundTest(unittest.TestCase):
    def test_a_small_window_of_its_is_not_the_game(self):
        fg = overlay.ForegroundWatch()
        for rect, game in (((0, 0, 1920, 1080), True), ((-32000, -32000, 0, 0), False), ((700, 400, 420, 180), False), (None, False)):
            with mock.patch.object(fg, "_client_rect", lambda: rect):
                self.assertEqual(fg.hearthstone_rect(), rect if game else None)

    def test_the_screen_it_is_on(self):
        whole, work = (1920, 0, 3840, 1080), (1920, 0, 3840, 1040)
        with mock.patch.object(overlay, "screen_at", lambda x, y, whole=False: (1920, 0, 3840, 1080) if whole else (1920, 0, 3840, 1040)):
            self.assertEqual(overlay.ForegroundWatch.area((1920, 0, 1920, 1080)), whole)  # full screen: over the taskbar too
            self.assertEqual(overlay.ForegroundWatch.area((2000, 100, 1280, 720)), work)


if __name__ == "__main__":
    unittest.main()
