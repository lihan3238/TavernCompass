"""Reading Hearthstone's memory (memory.py) against a fake process memory laid out as Mono lays
out its structures, and the session's use of the readings."""
import bisect
import struct
import tempfile
import time
import unittest
from pathlib import Path

from taverncompass import memory
from taverncompass.memory import Hearthstone, Mono, Reading, root_domain_function
from taverncompass.store import Store

from .helpers import FOLDER, fixture_bytes


class FakeMemory:
    def __init__(self):
        self.bases, self.blocks = [], {}
        self.top = 0x7FF600000000

    def alloc(self, n: int) -> int:
        a = self.top
        self.top += (n + 0x2F) // 16 * 16
        self.bases.append(a)
        self.blocks[a] = bytearray(n)
        return a

    def _block(self, a: int, n: int):
        i = bisect.bisect_right(self.bases, a) - 1
        if i < 0 or a + n > self.bases[i] + len(self.blocks[self.bases[i]]):
            raise OSError("unreadable %#x" % a)
        return self.bases[i]

    def put(self, a: int, data: bytes):
        b = self._block(a, len(data))
        self.blocks[b][a - b:a - b + len(data)] = data

    def read(self, a: int, n: int) -> bytes:
        b = self._block(a, n)
        return bytes(self.blocks[b][a - b:a - b + n])

    def cstr(self, s: str) -> int:
        a = self.alloc(len(s.encode()) + 1)
        self.put(a, s.encode() + b"\0")
        return a


def P(v):
    return struct.pack("<Q", v)


def I(v):
    return struct.pack("<i", v)


def build(races=(18, 17, 23, 20, 24), rating=(103, 4603), has_rating=True, instance=True, other_mode=False):
    """A Mono module, its root domain with mscorlib and Assembly-CSharp, and a GameState whose
    instance has the lobby's tribes and a game entity with the rating change. Returns
    (memory, module address, GameState instance)."""
    m = FakeMemory()
    mod = m.alloc(0x1000)  # the module's export table: mono_jit_init, then mono_get_root_domain
    m.put(mod + 0x3C, I(0x80))
    m.put(mod + 0x80, b"PE\0\0")
    m.put(mod + 0x80 + 24, b"\x0b\x02")
    m.put(mod + 0x80 + 24 + 112, I(0x200))
    m.put(mod + 0x200 + 24, struct.pack("<IIII", 2, 0x300, 0x320, 0x340))
    m.put(mod + 0x360, b"mono_jit_init\0")
    m.put(mod + 0x380, b"mono_get_root_domain\0")
    m.put(mod + 0x320, struct.pack("<II", 0x360, 0x380))
    m.put(mod + 0x340, struct.pack("<HH", 1, 0))  # name 1 -> function 0
    m.put(mod + 0x300, struct.pack("<II", 0x400, 0x480))
    m.put(mod + 0x400, b"\x48\x8b\x05" + I(0x800 - 0x407) + b"\xc3")  # mov rax, [rip + disp]; ret
    domain = m.alloc(0x200)
    m.put(mod + 0x800, P(domain))

    def assembly(name, image=0):
        a = m.alloc(0x80)
        m.put(a + 16, P(m.cstr(name)))
        m.put(a + 96, P(image))
        return a
    image = m.alloc(1300)
    node2, node1 = m.alloc(16), m.alloc(16)
    m.put(node1, P(assembly("mscorlib")) + P(node2))
    m.put(node2, P(assembly("Assembly-CSharp", image)) + P(0))
    m.put(domain + 160, P(node1))

    def klass(name, ns="", fields=(), parent=0, kind=1, vtable_size=0):
        k = m.alloc(280)
        m.put(k + 27, bytes([kind]))
        m.put(k + 48, P(parent))
        m.put(k + 72, P(m.cstr(name)) + P(m.cstr(ns) if ns else 0))
        m.put(k + 92, I(vtable_size))
        if fields:
            arr = m.alloc(32 * len(fields))
            for i, (fname, off, static) in enumerate(fields):
                typ = m.alloc(16)
                m.put(typ + 8, struct.pack("<I", 0x10 if static else 0))
                m.put(arr + 32 * i, P(typ) + P(m.cstr(fname)) + P(k) + I(off))
            m.put(k + 152, P(arr))
            m.put(k + 256, I(len(fields)))
        return k

    def obj(k, size=64):
        vt = m.alloc(80)
        m.put(vt, P(k))
        o = m.alloc(size)
        m.put(o, P(vt))
        return o

    gs_class = klass("GameState", fields=[("m_gameEntity", 0x28, False), ("s_instance", 8, True),
                                          ("m_availableRacesInBattlegroundsExcludingAmalgam", 0x20, False)],
                     vtable_size=3)
    entity = klass("Entity", fields=[] if other_mode else [("<RatingChangeData>k__BackingField", 0x30, False)])
    game_entity = klass("GameEntity", fields=[("m_other", 0x18, False)], parent=entity)
    change_class = klass("BattlegroundsRatingChange", ns="PegasusShared", fields=[
        ("HasNewRating", 16, False), ("_NewRating", 20, False), ("HasRatingChange", 24, False), ("_RatingChange", 28, False)])
    list_def = klass("List`1", ns="System.Collections.Generic", kind=2,
                     fields=[("_items", 16, False), ("_size", 24, False)])
    list_int = klass("List`1", kind=3)  # a generic instance: its fields are the definition's
    generic = m.alloc(16)
    m.put(generic, P(list_def))
    m.put(list_int + 240, P(generic))
    m.put(gs_class + 264, P(game_entity))  # a hash chain
    table = m.alloc(24)
    m.put(table, P(gs_class) + P(list_def) + P(0))
    m.put(image + 1232 + 24, struct.pack("<I", 3))
    m.put(image + 1232 + 32, P(table))

    gs = obj(gs_class)
    lst = obj(list_int)
    items = m.alloc(32 + 4 * len(races))
    m.put(items + 24, P(len(races)))
    m.put(items + 32, struct.pack("<%di" % len(races), *races))
    m.put(lst + 16, P(items) + I(len(races)))
    ge = obj(game_entity)
    change = obj(change_class)
    m.put(change + 16, bytes([has_rating]) + b"\0\0\0" + I(rating[1]) + b"\x01\0\0\0" + I(rating[0]))
    m.put(ge + 0x30, P(change))
    m.put(gs + 0x20, P(lst))
    m.put(gs + 0x28, P(ge))
    info, vt, statics = m.alloc(16), m.alloc(72 + 3 * 8 + 8), m.alloc(16)
    m.put(gs_class + 208, P(info))
    m.put(info + 8, P(vt))
    m.put(vt + 72 + 3 * 8, P(statics))
    m.put(statics + 8, P(gs if instance else 0))
    return m, mod, gs


class MonoTest(unittest.TestCase):
    def test_reading(self):
        m, mod, gs = build()
        fn = root_domain_function(m.read, mod)
        self.assertEqual(fn, mod + 0x400)
        mono = Mono(m.read, fn)
        self.assertTrue(mono.find_class("GameState"))
        self.assertTrue(mono.find_class("System.Collections.Generic.List`1"))
        self.assertTrue(mono.find_class("GameEntity"))  # further down a hash chain
        self.assertEqual(mono.find_class("Nothing"), 0)
        r = Hearthstone(mono).reading()
        self.assertEqual(r, Reading(gs, ("BEAST", "DRAGON", "ELEMENTAL", "MECHANICAL", "PIRATE"), (4500, 4603)))

    def test_partial_readings(self):
        m, mod, gs = build(races=(18, 17, 23), has_rating=False)  # still filling in; the game not over
        self.assertEqual(Hearthstone(Mono(m.read, root_domain_function(m.read, mod))).reading(), Reading(gs))
        m, mod, _ = build(instance=False)  # no game
        self.assertIsNone(Hearthstone(Mono(m.read, root_domain_function(m.read, mod))).reading())
        # Another mode's game entity (Hearthstone's own Duos, 2026-12-17) has no rating: not a failure,
        # which would make the reader wait longer and longer and miss the next lobby's tribes.
        m, mod, gs = build(races=(), other_mode=True)
        self.assertEqual(Hearthstone(Mono(m.read, root_domain_function(m.read, mod))).reading(), Reading(gs))

    def test_not_the_code_expected(self):
        m, mod, _ = build()
        m.put(mod + 0x400, b"\x90\x90\x90")
        with self.assertRaises(OSError):
            Mono(m.read, root_domain_function(m.read, mod))


class WatcherTest(unittest.TestCase):
    def wait(self, cond):
        end = time.monotonic() + 5
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        return cond()

    def test_readings_and_problems(self):
        class Proc:
            closed = 0
            pid = 7

            def close(self):
                Proc.closed += 1

        class Hs:
            fail = False

            def reading(self):
                if Hs.fail:
                    raise OSError("no field m_gameEntity")
                return Reading(1, ("BEAST",) * 5)
        attached = []

        def attach():
            attached.append(1)
            return Proc(), Hs()
        w = memory.Watcher(period=0.01, attach=attach, running=lambda pid: pid == 7).start()
        try:
            self.assertTrue(self.wait(lambda: w.latest() is not None))
            Hs.fail = True  # e.g. a new build moved a field: given up after three in a row, and said once
            self.assertTrue(self.wait(lambda: w.problem is not None))
            self.assertEqual(w.problem, "OSError: no field m_gameEntity")
            self.assertIsNone(w.latest())
            self.assertEqual((len(attached), Proc.closed), (1, 1))
        finally:
            w.close()

    def test_quit_while_reading(self):
        """Hearthstone quitting makes reads fail: that is not a problem to report."""
        class Proc:
            pid, closed = 7, 0

            def close(self):
                Proc.closed += 1

        class Hs:
            def reading(self):
                raise OSError("cannot read 8 bytes at 0x252f1f220d0")
        gone = []
        w = memory.Watcher(period=0.01, attach=lambda: None if gone else (Proc(), Hs()),
                           running=lambda pid: bool(gone.append(1))).start()  # gone from now on
        try:
            self.assertTrue(self.wait(lambda: Proc.closed >= 1))
            time.sleep(0.1)
            self.assertIsNone(w.problem)
            self.assertIsNone(w.latest())
        finally:
            w.close()

    def test_not_running(self):
        w = memory.Watcher(period=0.01, attach=lambda: None).start()
        try:
            time.sleep(0.1)
            self.assertIsNone(w.latest())
            self.assertIsNone(w.problem)
        finally:
            w.close()


class SessionTest(unittest.TestCase):
    """The session takes the tribes read while a game is live, unless the cards rule them out,
    and a finished game's rating; a GameState seen in one game is not taken for the next."""

    def test_tribes_and_rating(self):
        from taverncompass.session import Session
        from taverncompass.stats import JsonFileStats

        class FakeWatcher:
            problem = None
            reading = None

            def latest(self):
                return self.reading
        w = FakeWatcher()
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        game2 = next(i for i, l in enumerate(lines) if "CREATE_GAME" in l and i > 1)
        choice2 = next(i for i in range(game2, len(lines)) if "DebugPrintEntityChoices" in lines[i]) + 8
        first = ("BEAST", "DRAGON", "MECHANICAL", "QUILBOAR", "UNDEAD")  # game 1's five
        second = ("BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR")
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / "g.sqlite")
            s = Session(store, JsonFileStats(Path(d) / "none.json"), memory=w)
            s.set_log_path(FOLDER)
            s.caught_up()
            s.feed(lines[:game2 // 2])
            w.reading = Reading(0x100, first)
            s.tick()
            g1 = s.tracker.game
            self.assertEqual(g1.confirmed_races, set(first))
            s.feed(lines[game2 // 2:game2])
            w.reading = Reading(0x100, first, None)  # game 1 over; its rating never came
            s.feed(lines[game2:choice2])
            s.tick()
            g2 = s.tracker.game
            self.assertIsNot(g2, g1)
            self.assertNotEqual(g2.confirmed_races, set(first))  # game 1's GameState: not this game's
            self.assertEqual(s.panel.kind, "heroes")
            self.assertTrue(s.panel.tabs)  # tribes to click in
            s.feed(lines[choice2:choice2 + 3000])
            known = set(g2.confirmed_races)
            self.assertTrue({"PIRATE", "QUILBOAR"} <= known)  # from cards
            w.reading = Reading(0x200, ("ABERRATION", "DEMON", "MURLOC", "NAGA", "PIRATE"))
            s.tick()
            self.assertEqual(g2.confirmed_races, known)  # QUILBOAR is not among them: not taken
            w.reading = Reading(0x300, second)
            s.tick()
            self.assertEqual(g2.confirmed_races, set(second))
            self.assertEqual(s.panel.tabs, [])  # nothing left to click
            s.feed(lines[choice2 + 3000:])
            self.assertEqual(s.panel.kind, "end")
            self.assertEqual(store.rating_of(g2.game_seed), (None, None))
            w.reading = Reading(0x300, second, (4500, 4603))
            s.tick()
            self.assertEqual(store.rating_of(g2.game_seed), (4500, 4603))
            self.assertIn("4500 → 4603  +103", s.panel.text())
            self.assertEqual(store.rating_of(g1.game_seed), (None, None))
            store.close()


if __name__ == "__main__":
    unittest.main()
