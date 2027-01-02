"""The community commons: signatures, items, the signed logs, copying them, and the overlay's part."""
import contextlib
import gzip
import ipaddress
import itertools
import json
import lzma
import os
import random
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import unittest.mock
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from taverncompass import cards, ratings
from taverncompass import events as ev
from taverncompass.commons import chain, ed25519
from taverncompass.commons import items as it
from taverncompass.commons import logs as lg
from taverncompass.commons import store as st
from taverncompass.commons import sync
from taverncompass.commons.logs import Logs
from taverncompass.commons.store import ItemStore, OverlayStore, latest
from taverncompass.config import LOGS_DIR
from taverncompass.gamelog import Keeper
from taverncompass.guides import ID, GuideBook
from taverncompass import share
from taverncompass.share import BEHIND, LISTED_EVERY, Sync
from taverncompass.session import Session
from taverncompass.stats import JsonFileStats
from taverncompass.store import Store

from .helpers import FIXTURE, FOLDER, fixture_bytes, replay
from .test_guides import ALIKE

GUIDE = "作者：测试\n许可：CC0 1.0\n流派：机械圣盾\n种族：机械\n核心：拔线机、偏折机器人、明光生成机\n"
_lobby = itertools.count(1)


def day(ago: int) -> str:
    return (date.today() - timedelta(days=ago)).isoformat()


def guide_text(n: int) -> str:
    return GUIDE.replace("机械圣盾", f"机械圣盾{n}")


def guide(n: int, who: it.Identity | None = None, on: str | None = None) -> bytes:
    return it.make_post(who or it.Identity.new(), "guide", guide_text(n), on)


def record(lobby="0123456789abcdef", hero="TB_BaconShop_HERO_35", place=3, day=None):
    return {"v": 1, "build": "258741", "day": day or date.today().isoformat(), "mode": "solo", "lobby": lobby,
            "hero": hero, "hero_options": [hero], "hero_locked": [], "place": place, "tribes": ["MECHANICAL"], "anomaly": None,
            "turns": 9, "tier_turns": {"2": 2}, "comp": "MECHANICAL", "final_board": [["BG_GVG_085", 3, 4]], "my_boards": {"8": ["BG_GVG_085"]},
            "picks": [{"turn": 1, "category": "HERO", "source": "", "options": [hero], "picked": [hero]}],
            "lobby_heroes": [{"hero": "TB_BaconShop_HERO_36", "place": 1, "tier": 6, "triples": 2, "dead_turn": None, "boards": {"8": ["BG_GVG_085"]}}],
            "turn_log": [{"turn": 1, "tier": 1, "gold": 3, "unspent": 0, "rerolls": 0, "freezes": 0, "result": "W", "taken": 0, "dealt": 3, "health": 30}]}


def game(on=None) -> bytes:
    return it.canonical(record(lobby=f"{next(_lobby):016x}", day=on))


def games(n: int, on=None) -> list[bytes]:
    return [game(on) for _ in range(n)]


def lobbies(store) -> set[str]:
    return {it.read(x)["lobby"] for x in store.lines("game")}


class Ed25519Test(unittest.TestCase):
    VECTORS = [  # RFC 8032 section 7.1, tests 1 and 2
        ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
         "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    ]

    def test_rfc_vectors(self):
        for sk, pk, msg, sig in self.VECTORS:
            sk, pk, msg, sig = map(bytes.fromhex, (sk, pk, msg, sig))
            self.assertEqual(ed25519.public_key(sk), pk)
            self.assertEqual(ed25519.sign(sk, msg), sig)
            self.assertTrue(ed25519.verify(pk, msg, sig))
            self.assertFalse(ed25519.verify(pk, msg + b"!", sig))
            self.assertFalse(ed25519.verify(pk, msg, sig[:32] + (int.from_bytes(sig[32:], "little") + ed25519.L)
                                            .to_bytes(32, "little")))  # S >= L: malleated

    def test_same_as_cryptography(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
        except ImportError:
            self.skipTest("cryptography not installed")
        for i in range(10):
            sk, msg = os.urandom(32), os.urandom(i * 13)
            theirs = Ed25519PrivateKey.from_private_bytes(sk)
            self.assertEqual(ed25519.sign(sk, msg), theirs.sign(msg))
            Ed25519PublicKey.from_public_bytes(ed25519.public_key(sk)).verify(ed25519.sign(sk, msg), msg)


class ItemTest(unittest.TestCase):
    def setUp(self):
        self.me = it.Identity.new()

    def test_posts_say_who(self):
        line = guide(1, self.me)
        p = it.read_post(line)
        self.assertEqual((p.kind, p.author, p.body), ("guide", self.me.public, guide_text(1)))
        x = it.read(line)
        other = it.Identity.new()
        cases = {
            "bad signature": {**x, "body": guide_text(2)},
            "bad signature$": {**x, "author": other.public},
            "unknown post": {**x, "v": 2},
            "bad day": {**x, "day": "2099-01-01"},
            "bad like": it.read(it.make_post(self.me, "like", "0" * 12)),  # the beginning of an id only
        }
        for message, bad in cases.items():
            with self.subTest(message), self.assertRaisesRegex(it.Rejected, message):
                it.read_post(it.canonical({**bad, "sig": bad["sig"]}) if message != "bad like" else self.resigned(bad))

    def resigned(self, x: dict) -> bytes:
        x = {k: v for k, v in x.items() if k != "sig"}
        return it.canonical(x | {"sig": ed25519.sign(self.me.secret, it.SIGNED + it.canonical(x)).hex()})

    def test_a_signature_is_for_what_it_was_made_for(self):
        """The bytes of a head signed as a post, or the other way round, are neither."""
        head = {"key": self.me.public, "time": 1, "game": [0, "0" * 64, "", "0" * 64]}
        with self.assertRaises(it.Rejected):
            it.read_post(self.resigned(head))
        real = chain.sign_head(self.me, {k: [0, "0" * 64, "", "0" * 64] for k in it.TILE})
        self.assertEqual(chain.check_head(real), real)
        for bad in ({**real, "time": 1}, {**real, "game": [1, "0" * 64, "", "0" * 64]}, {**real, "more": 1}, {**real, "game": [-1, "", "", ""]},
                    {k: v for k, v in real.items() if k != "post"}, None, []):
            with self.assertRaises(it.Rejected):
                chain.check_head(bad)

    def test_what_a_node_takes(self):
        with self.assertRaisesRegex(it.Rejected, "请写作者名"):
            it.make_post(self.me, "guide", GUIDE.replace("作者：测试\n", ""))
        for bad in (b"{", b"[]", b"1", b'{"v": 1}', b'{"v":1}', game()[:-1], game() + b" ", b"[" * 5000, b"a" * 64, b"\xff",
                    b'{"a":"\\ud800"}', b'{"a":NaN}', b'{"b":1,"a":1}', it.canonical(record(place=9)), it.canonical(record(day="2099-01-01"))):
            for stream in it.TILE:
                with self.subTest(bad[:40], stream=stream), self.assertRaises(it.Rejected):
                    it.check(stream, bad)
        it.check("trace", it.canonical({"lobby": "0" * 16, "trace": {"v": it.TRACE_FROM}}))
        for bad in ({"lobby": "0" * 16, "trace": {"v": it.TRACE_FROM - 1}}, {"lobby": "0" * 16, "trace": []}, {"lobby": "x", "trace": {"v": 99}},
                    {"lobby": "0" * 16, "trace": {"v": True}}):
            with self.assertRaisesRegex(it.Rejected, "bad trace"):
                it.check("trace", it.canonical(bad))

    def test_a_record_that_would_stop_the_statistics_is_refused(self):
        """A board of {} instead of a card id would end the card statistics of every store that reads it."""
        good = record()
        it.check_record(good)
        places = [(good, k) for k in it.RECORD] + [(good["final_board"], 0), (good["final_board"][0], 0), (good["final_board"][0], 1),
                  (good["my_boards"], "8"), (good["my_boards"]["8"], 0), (good["lobby_heroes"], 0), (good["picks"][0], "options"),
                  *((good["lobby_heroes"][0], k) for k in it.RECORD["lobby_heroes"][0]), (good["turn_log"][0], "taken")]
        for at, k in places:
            was = at[k]
            for odd in ({"a": 1}, [{}], [[None]], True, 1.5):
                at[k] = odd
                with self.subTest(at=k, odd=odd), self.assertRaisesRegex(it.Rejected, "bad "):
                    it.check_record(good)
            at[k] = was
        for k in it.RECORD:
            with self.subTest(without=k), self.assertRaisesRegex(it.Rejected, "bad " + k):
                it.check_record({x: v for x, v in good.items() if x != k})
        for turn in ("⁸", "1" * 5000, "", "-1"):  # what int() does not read
            with self.assertRaisesRegex(it.Rejected, "bad my_boards"):
                it.check_record(good | {"my_boards": {turn: []}})
        for bad, change in (("build", {"build": "1" * 5000}), ("lobby", {"lobby_heroes": good["lobby_heroes"] * 8}),
                            ("turns", {"turns": 1 << 60}), ("day", {"day": day(0).replace("-", "")})):
            with self.assertRaisesRegex(it.Rejected, "bad.*" + bad):
                it.check_record(good | change)

    def test_a_field_nobody_wrote_down_is_not_taken_in(self):
        """It would stand in public logs: the rating overlays once sent told a player's games from the others'. Records that hold
        one already are still read."""
        good = record()
        it.check("game", it.canonical(good))
        for at in (good, good["picks"][0], good["lobby_heroes"][0], good["turn_log"][0]):
            at["rating_band"] = 5000
            with self.assertRaisesRegex(it.Rejected, "a field no record has"):
                it.check("game", it.canonical(good))
            it.check_record(good)
            del at["rating_band"]
        it.check("game", it.canonical(good))

    def test_half_a_character_is_no_text(self):
        """Bytes that json reads and no file takes."""
        line = it.canonical(record(hero="X?")).replace(b"?", b"\xed\xa0\x80")
        with self.assertRaises(it.Rejected):
            it.read(line, logged=True)

    def test_a_guide_of_every_card(self):
        """Rating a guide takes every three of its core cards."""
        names = sorted(cards.tier_by_name())
        for n, ok in ((it.MAX_CORE, True), (it.MAX_CORE + 1, False), (len(names), False)):
            text = f"作者：测试\n许可：CC0 1.0\n流派：很多\n核心：{'、'.join(names[:n])}\n"
            with self.subTest(n), contextlib.nullcontext() if ok else self.assertRaisesRegex(it.Rejected, "核心卡最多"):
                it.check_guide(text)
            line = it.canonical({"v": it.VERSION, "kind": "guide", "author": self.me.public, "day": day(0), "body": text})
            line = self.resigned(it.read(line))
            with self.subTest(n), contextlib.nullcontext() if ok else self.assertRaisesRegex(it.Rejected, "bad guide"):
                it.read_post(line)  # nor does it count in a log that took it

    def test_a_head_of_no_day(self):
        empty = [0, "0" * 64, "", "0" * 64]
        for on, ok in ((day(0), True), (day(-1), True), (day(-3), False), ("zzzz", False), ("", False), (day(0).replace("-", ""), False)):
            head = chain.sign_head(self.me, {k: empty for k in it.TILE} | {"game": [1, "0" * 64, on, "0" * 64]})
            with self.subTest(on), contextlib.nullcontext() if ok else self.assertRaises(it.Rejected):
                chain.check_head(head)

    def test_packed(self):
        lines = [*games(3), "ab" * 32]
        lines[3] = lines[3].encode()
        self.assertEqual(it.unpack(it.pack(lines), "game"), lines)
        self.assertEqual(it.unpack(it.pack([]), "game"), [])
        self.assertEqual(it.line_id(lines[3]).hex(), "ab" * 32)
        packed = it.pack(lines)
        big = it.pack([b"x" * (it.MAX_LINE["post"] + 1)])
        bomb = it.pack([b" " * (30 << 20)])
        for bad in (b"", b"junk", packed[:-5], big, bomb, it.pack([b"g" * 64]), it.pack([b"{}"] * (it.TILE["post"] + 1))):
            with self.assertRaisesRegex(it.Rejected, "not packed items"):
                it.unpack(bad, "post")


class StorePeer(sync.Peer):
    """A node served straight from a store, counting what was asked and noting what it was told."""
    LINES = 1  # in the order they are asked

    def __init__(self, store: ItemStore, url="http://peer.test", guarded=False):
        super().__init__(url, guarded=guarded)
        self.store, self.asks, self.down, self.told, self.peers = store, [], False, [], []
        self.change = lambda path, data: data  # what a peer that lies answers

    @property
    def pulls(self) -> int:
        return sum(p == "/node.bin" for p in self.asks)

    def _call(self, path, data=None, kind="", limit=0):
        if self.down:
            raise OSError("down")
        self.asks.append(path)
        return self.change(path, self.answer(path, data))

    def answer(self, path, data):
        _, what, *at = path.removesuffix(".bin").split("/")
        if what == "node":
            return json.dumps({"software": sync.USER_AGENT, "key": self.store.key, "vouches": self.store.vouches(), "was": self.store.former(), "peers": self.peers,
                               "logs": self.store.heads()}).encode()
        if what == "push":
            return json.dumps({"results": self.store.append(at[0], it.unpack(data, at[0]))}).encode()
        if what == "announce":
            told = json.loads(data)
            self.told.append((told.get("url"), sorted(told["peers"])))
            if told.get("head"):
                self.store.witness(chain.check_head(told["head"]))
            return b"{}"
        key, stream, *at = at
        a, b = map(int, at[-1].split("-"))
        return self.store.links(key, stream, a, b) if what == "chain" else self.store.items(key, stream, int(at[0]), a, b)


class Stores(unittest.TestCase):
    """Small tiles: the rules are the same at any size."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.d = Path(self.dir.name)
        self.made = []
        self.patches = [unittest.mock.patch.dict(it.TILE, {"game": 4, "trace": 2, "post": 4}), unittest.mock.patch.object(sync, "PAGE", 3),
                        unittest.mock.patch.object(chain, "PAGE", 3)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for s in self.made:
            s.close()
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    def store(self, make=ItemStore) -> ItemStore:
        self.made.append(make(self.d / f"s{len(self.made)}.sqlite"))
        return self.made[-1]

    def again(self, store: ItemStore, copy: Path | None = None) -> ItemStore:
        """The store as another process opens it, or as the file `copy` was."""
        store.close()
        if copy is not None:
            for end in ("-wal", "-shm"):
                Path(store.path + end).unlink(missing_ok=True)
            Path(store.path).write_bytes(copy.read_bytes())
        self.made.append(type(store)(store.path))
        return self.made[-1]

    def visit(self, store: ItemStore, other: ItemStore, url: str, chosen: bool = True, wait: float = lg.WAIT):
        """What a node does with one of its peers in a round (compassnode.app)."""
        store.add_peer(url, auto=not chosen)
        peer = StorePeer(other, url, guarded=not chosen)
        got = sync.pull(store, peer)["new"]
        if peer.astray:
            sync.announce(store, peer)
        store.decide(sure=peer.ours and chosen, wait=wait)
        return got

    def backup(self, store: ItemStore) -> Path:
        store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        out = self.d / f"backup{next(_lobby)}"
        out.write_bytes(Path(store.path).read_bytes())
        return out


class LogTest(Stores):
    def test_a_copy_is_the_log(self):
        """Whatever its length, a copy gets the same items, and only what is new the next time."""
        a, b = self.store(), self.store()
        peer = StorePeer(a)
        for n in (0, 1, 2, 1, 3, 9, 4, 30, 0):
            self.assertEqual(a.append("game", games(n)), ["new"] * n)
            peer.asks.clear()
            self.assertEqual(sync.pull(b, peer).get("new", 0), n)
            self.assertEqual(lobbies(b), lobbies(a))
            self.assertEqual(b.heads(), a.heads())
            if n == 0:
                self.assertEqual(peer.asks, ["/node.bin"])
        a.append("post", [guide(1), guide(2)])
        a.append("trace", [it.canonical({"lobby": f"{i:016x}", "trace": {"v": 99}}) for i in range(5)])
        self.assertEqual(sync.pull(b, peer)["new"], 7)
        self.assertEqual({g["id"] for g in b.guides()}, {g["id"] for g in a.guides()})
        self.assertEqual(b.totals(), {"games": 50, "traces": 5, "guides": 2})
        c = self.store()
        self.assertEqual(sync.pull(c, StorePeer(b, "http://b.test"))["new"], 57)  # a copy of a copy is as good
        self.assertEqual((c.heads(), lobbies(c)), (a.heads(), lobbies(a)))

    def test_an_item_comes_into_a_log_once(self):
        a, b = self.store(), self.store()
        one, two = game(), game()
        self.assertEqual(a.append("game", [one, one, two, b"{}"]), ["new", "known", "new", "bad record version, build or mode"])
        sync.pull(b, StorePeer(a))
        self.assertEqual(b.append("game", [one, game()]), ["known", "new"])  # another log it carries has it
        me = it.Identity.new()
        self.assertEqual(a.append("post", [guide(1, me), guide(1, me, day(1)), guide(1)]), ["new", "known", "new"])

    def test_a_game_sent_again_comes_into_a_log_only_with_something_new(self):
        a = self.store()
        r = record()
        took = lambda x, on=None: a.append("game", [it.canonical(x)], on)[0]
        self.assertEqual(took(r), "new")
        for again in ({**r, "comp": None}, {**r, "picks": []}, {**r, "my_boards": {}}):  # another version of the overlay left something out
            self.assertEqual(took(again), "known")
        more = {**r, "my_boards": {**r["my_boards"], "9": ["BG_GVG_085"] * 2}}
        self.assertEqual([took(more), took(r), took(more)], ["new", "known", "known"])
        self.assertEqual([took({**r, "place": 4}), took({**r, "hero": "TB_BaconShop_HERO_36"})], ["new", "new"])  # what it says is another thing; another player
        self.assertEqual([took({**r, "mode": "duos", "lobby": "f" * 16}), took({**r, "lobby": "f" * 16})], ["new", "new"])
        a.append("game", games(it.TILE["game"]))  # its tile is full by now
        self.assertEqual([took({**more, "comp": None}), took({**more, "turns": 10})], ["known", "new"])
        boards, = {len(b) for b, _ in a.boards()} - {2}  # the copies of one player's game put together: the fights of each
        self.assertGreater(boards, 2)
        a.prune(date.today() + timedelta(days=200))
        self.assertEqual(a.db.execute("SELECT COUNT(*) FROM known").fetchone(), (0,))

    def test_a_peer_cannot_change_or_make_up_anything(self):
        a = self.store()
        a.append("game", games(9))
        a.append("post", [guide(i) for i in range(5)])
        mine, fake = it.Identity.new(), it.pack(games(4))

        def head(path, data):  # the log says it is longer, or shorter, than its node signed
            said = json.loads(data)
            said["logs"][0]["game"][0] += 1
            return json.dumps(said).encode()

        def resigned(path, data):  # another's name on a head of one's own
            said = json.loads(data)
            h = said["logs"][0]
            said["logs"][0] = chain.sign_head(mine, {k: h[k] for k in it.TILE}) | {"key": h["key"]}
            return json.dumps(said).encode()
        lies = {
            "a head altered": ("/node.bin", head), "a head signed by another": ("/node.bin", resigned),
            "a chain altered": ("/chain/", lambda p, d: d[:40] + bytes([d[40] ^ 1]) + d[41:]),
            "a chain cut short": ("/chain/", lambda p, d: d[:-34]),
            "items made up": ("/items/", lambda p, d: fake if "game" in p and p.endswith("0-4.bin") else d),
            "junk": ("/items/", lambda p, d: b"junk"),
        }
        for what, (at, lie) in lies.items():
            b, peer = self.store(), StorePeer(a)
            peer.change = lambda path, data, at=at, lie=lie: lie(path, data) if path.startswith(at) else data
            with self.subTest(what):
                try:
                    sync.sync_with(b, peer)
                except ValueError:
                    pass
                self.assertLessEqual(lobbies(b), lobbies(a))
                self.assertLessEqual({g["id"] for g in b.guides()}, {g["id"] for g in a.guides()})
                self.assertEqual(b.forks(), [])  # a lying peer is no lying node
                peer.change = lambda path, data: data  # nor did anything go in that is in the way of the truth
                sync.pull(b, peer)
                self.assertEqual((lobbies(b), len(b.guides())), (lobbies(a), 5))

    def test_what_is_kept_back_comes_from_another_peer(self):
        """A node that lacks tiles (a trace policy) or keeps something back still says how much there is."""
        a, b = self.store(), self.store()
        a.append("game", games(11))
        lame = StorePeer(a, "http://lame.test")
        lame.change = lambda path, data: None if path.startswith("/items/") else data
        self.assertEqual(sync.pull(b, lame), {})
        self.assertEqual((b.totals()["games"], lobbies(b)), (0, set()))
        lame.asks.clear()
        sync.pull(b, lame)
        self.assertEqual([p for p in lame.asks if "/0-4" in p], [])  # not asked again for the same today
        self.assertEqual(sync.pull(b, StorePeer(a, "http://good.test"))["new"], 11)
        self.assertEqual(lobbies(b), lobbies(a))

    def test_a_head_without_its_items_hides_nothing(self):
        """A node back at a backup goes on in another history. Who shows its heads and keeps a part back must not make what others hold
        look like that history: the node would never learn that there are two."""
        rng = random.Random(5)
        for i in range(50):
            a, b, liar = self.store(), self.store(), self.store()

            def more(most):
                a.append("game", games(rng.randrange(most)))
                a.append("post", [guide(next(_lobby)) for _ in range(rng.randrange(most))])

            def hears_of_it():
                sync.pull(liar, StorePeer(a))
                peer = StorePeer(liar, "http://liar.test")
                peer.change = lambda path, data: None if not path.startswith("/node") and rng.random() < 0.6 else data
                sync.pull(b, peer)
            a.append("game", games(1))
            more(12)
            copy = self.backup(a)
            sync.pull(b, StorePeer(a))
            for _ in range(rng.randrange(4)):
                more(6)
                rng.choice((hears_of_it, lambda: sync.pull(b, StorePeer(a))))()
            held, old = lobbies(b) | {g["id"] for g in b.guides()}, a.key
            a = self.again(a, copy)
            lost = held - lobbies(a) - {g["id"] for g in a.guides()}
            liar = self.store()
            for _ in range(rng.randrange(4)):
                more(6)
                hears_of_it()
            more(3)
            for _ in range(3):
                b._asked[1].clear()  # another day
                sync.pull(b, peer := StorePeer(a))
                sync.announce(b, peer)
                a.decide(wait=0)
                sync.pull(a, StorePeer(b, "http://b.test"))
            with self.subTest(i, lost=len(lost), new=a.key != old):
                self.assertTrue(lobbies(b) >= lobbies(a))
                self.assertGreaterEqual({g["id"] for g in b.guides()}, {g["id"] for g in a.guides()})
                self.assertGreaterEqual(lobbies(b) | {g["id"] for g in b.guides()}, held)
            for s in (a, b, liar):
                s.close()

    def test_a_full_tile_is_packed_outside_the_write(self):
        """64 traces take a second or two, and every other write would wait."""
        s, pack, inside = self.store(), it.pack, []
        traces = [it.canonical({"lobby": f"{i:016x}", "trace": {"v": it.TRACE_FROM}}) for i in range(it.TILE["trace"])]

        def packing(lines, how=it.LZMA):
            inside.append(s.db.in_transaction)
            return pack(lines, how)

        with unittest.mock.patch.object(it, "pack", packing):
            self.assertEqual([s.append("trace", [t]) for t in traces], [["new"]] * len(traces))
            self.assertEqual(s.append("trace", [b"junk"])[0] in ("new", "known"), False)
        self.assertEqual((inside, list(s.lines("trace"))), ([False], traces))

    def test_half_a_tile_stays_until_the_rest_is_here(self):
        """A tile is known to be full before its items are here. When the line breaks between, and its node goes back to a backup,
        what others have of it is all there is."""
        a, b = self.store(), self.store()
        a.append("game", games(6))
        sync.pull(b, StorePeer(a))
        half = lobbies(b)
        a.append("game", games(2))
        cut = StorePeer(a)
        cut.change = lambda path, data: (_ for _ in ()).throw(OSError("cut")) if path.startswith("/items/") else data
        with unittest.mock.patch.object(sync, "_whole", return_value=None), self.assertRaises(OSError):  # the first look at it fails as well
            a.append("game", games(1))
            sync.pull(b, cut)
        self.assertEqual(b.full_tiles(a.key, "game")[0], 2)
        b.prune()
        self.assertEqual(lobbies(b), half)
        self.assertEqual(sync.pull(b, StorePeer(a))["new"], 3)
        self.assertEqual(lobbies(b), lobbies(a))
        b.prune()
        self.assertEqual(b.db.execute("SELECT COUNT(*) FROM tail").fetchone()[0], 1)

    def rot(self, store, tile: int) -> None:
        with store.write():
            store.db.execute("UPDATE tiles SET data = ? WHERE stream = 'game' AND tile = ?", (it.pack(games(4)), tile))

    def test_a_tile_gone_bad_holds_up_nothing_else(self):
        """The only node there is has a bad tile on its disk: everything else of it still comes, and the tile once somebody has it."""
        a, other, b, c = self.store(), self.store(), self.store(), self.store()
        other.append("game", games(5))
        a.append("game", games(14))
        a.append("post", [guide(1)])
        sync.pull(a, StorePeer(other, "http://other.test"))
        sync.pull(c, StorePeer(a))
        self.rot(a, 1)
        peer = StorePeer(a)
        self.assertEqual(sync.pull(b, peer)["new"], 14 - 4 + 5 + 1)
        self.assertIn("items that are not what their log says", *peer.wrong)
        a.append("game", games(3))  # and what comes after it
        self.assertEqual(sync.pull(b, StorePeer(a))["new"], 3)
        self.assertEqual(sync.pull(b, StorePeer(c, "http://c.test"))["new"], 4)
        stranger = StorePeer(a, "https://stranger.test", guarded=True)  # of a node found others are asked instead
        with self.assertRaisesRegex(ValueError, "not so"):
            sync.pull(self.follower(a), stranger)
        # The node finds out itself, and has the tile again from who copied it.
        self.assertEqual(a.verify() + a.verify(), 1)  # it begins anywhere, and goes round
        self.assertEqual(len(a.records()), 14 + 3 + 5 - 4)
        self.assertEqual(sync.pull(a, StorePeer(c, "http://c.test"))["new"], 4)
        self.assertEqual(lobbies(a), lobbies(b))

    def follower(self, node) -> ItemStore:
        """A store whose owner chose `node`, and that has nothing of it yet."""
        s = self.store()
        s.add_peer("http://chosen.test")
        s.meet("http://chosen.test", node.key, [], [])
        return s

    def test_statistics_go_on_without_a_bad_tile(self):
        a = self.store()
        a.append("game", games(9))
        with a.write():
            a.db.execute("UPDATE tiles SET data = x'6A756E6B' WHERE tile = 1")
        self.assertEqual(len(a.records()), 5)
        self.assertEqual(a.db.execute("SELECT COUNT(*) FROM tiles WHERE data IS NULL").fetchone()[0], 1)

    def test_a_backup_with_a_bad_tile_goes_on(self):
        """Everything that reads what is stored takes a bad tile for one that is not there."""
        a, b = self.store(), self.store()
        a.append("game", games(9))
        a.append("post", [guide(i) for i in range(5)])
        copy = self.backup(a)
        a.append("game", games(8))
        sync.pull(b, StorePeer(a))
        a = self.again(a, copy)
        a.append("game", games(5))
        for stream in ("game", "post"):
            with a.write():
                a.db.execute("UPDATE tiles SET data = ? WHERE stream = ? AND tile = 1 - (? = 'post')", (it.pack(games(4)), stream, stream))
        old = a.key
        self.assertFalse(a.witness(b.head(old)))
        a.decide(wait=0)
        self.assertNotEqual(a.key, old)
        self.assertEqual((len(lobbies(a)), len(a.records())), (9 + 5 - 4, 9 + 5 - 4))
        self.assertIsNone(a.items(old, "post", 0, 0, 4))
        sync.pull(b, StorePeer(a))
        self.visit(a, b, "http://b.test")
        self.assertEqual((len(lobbies(a)), len(lobbies(b))), (22, 22))
        self.assertEqual({g["id"] for g in a.guides()}, {g["id"] for g in b.guides()})
        self.assertGreater(a.drop_log(old), 0)

    def test_a_node_that_signs_two_histories_is_found_out(self):
        for n, more in ((5, 1), (6, 6), (9, 0), (4, 4), (1, 0), (1, 1), (1, 9)):  # they part in the open tile, or in one full since
            a = self.store()
            a.append("game", games(n))
            copy = self.backup(a)
            b = self.store()
            a.append("game", games(2))
            sync.pull(b, StorePeer(a))
            self.assertIn(a.key, b.vouched())
            other = ItemStore(copy)
            self.made.append(other)
            other.append("game", games(2 + more))
            with self.subTest(n=n, more=more):
                had = lobbies(b)
                sync.pull(b, StorePeer(other))
                self.assertEqual(b.forks(), [a.key])
                self.assertEqual((lobbies(b), b.heads()), (had, a.heads()))  # it keeps to the one it has seen
                self.assertEqual({r["lobby"] for r in b.records()}, had)
                a.append("game", games(2))
                self.assertEqual(sync.pull(b, StorePeer(a))["new"], 2)

    def test_a_node_back_from_a_backup_goes_on(self):
        """It takes what the others have of its own log; when it has taken in something else meanwhile, it starts another log."""
        a, b = self.store(), self.store()
        a.append("game", games(6))
        old = self.backup(a)
        a.append("game", games(5))
        sync.pull(b, StorePeer(a))
        key, all_of_it = a.key, lobbies(a)
        a = self.again(a, old)
        self.assertEqual(self.visit(a, b, "http://b.test"), 5)
        self.assertEqual((a.key, lobbies(a)), (key, all_of_it))
        self.assertEqual(a.append("game", games(1)), ["new"])
        self.assertEqual(sync.pull(b, StorePeer(a))["new"], 1)
        self.assertEqual(b.forks(), [])

        a = self.again(a, old)
        late = games(1)
        a.append("game", late)
        a.append("post", [guide(3)])
        sync.pull(a, StorePeer(b, "http://b.test"))
        self.assertNotEqual(a.key, key)
        self.assertGreater(sync.pull(b, StorePeer(a))["new"], 0)
        self.assertEqual(b.forks(), [])
        self.assertTrue({it.read(late[0])["lobby"]} | all_of_it <= lobbies(b))
        self.assertEqual(len(b.guides()), 1)

    def test_a_node_back_from_a_backup_that_sealed_a_tile(self):
        """All it took in since goes into its new log, and it stands behind the old one."""
        for since in (1, 2, 7, 12):
            a, b, c = self.store(), self.store(), self.store()
            b.choose(["http://a.test"])
            c.choose(["http://b.test"])
            a.append("game", games(6))
            old = self.backup(a)
            a.append("game", games(9))
            sync.pull(b, StorePeer(a, "http://a.test"))
            key, all_of_it = a.key, lobbies(a)
            a = self.again(a, old)
            late = games(since)
            a.append("game", late)
            with self.subTest(since):
                for _ in range(2):  # the pull that finds it out, and the next
                    sync.pull(a, StorePeer(b, "http://b.test"))
                self.assertNotEqual(a.key, key)
                self.assertEqual(lobbies(a), all_of_it | {it.read(x)["lobby"] for x in late})
                self.assertEqual({r["lobby"] for r in a.records()}, lobbies(a))
                sync.pull(b, StorePeer(a, "http://a.test"))
                sync.pull(c, StorePeer(b, "http://b.test"))
                for s in (b, c):
                    self.assertEqual((s.forks(), {r["lobby"] for r in s.records()}), ([], lobbies(a)))
                    self.assertLessEqual({key, a.key}, s.vouched())

    def test_a_node_waits_until_it_has_all_of_its_log(self):
        """Neither an answer from somebody who has none of it, nor half of a pull, is a reason to go on."""
        a, b, stranger, reader = (self.store() for _ in range(4))
        a.append("game", games(6))
        old = self.backup(a)
        a.append("game", games(9))
        sync.pull(b, StorePeer(a, "http://a.test"))
        key, all_of_it = a.key, lobbies(a)
        a = self.again(a, old)
        a.doubt()
        self.visit(a, stranger, "https://stranger.test", chosen=False)
        self.visit(a, reader, "http://reader.test")
        self.assertEqual((a.ready, a.heads(), a.append("game", games(1))), (False, [], ["later"]))
        with unittest.mock.patch.object(sync, "_open_tile", lambda *a: 0):  # out of time before the end
            self.visit(a, b, "http://b.test")
        self.assertEqual((a.ready, a.append("game", games(1))), (False, ["later"]))
        self.visit(a, b, "http://b.test")
        self.assertEqual((a.ready, a.key, lobbies(a)), (True, key, all_of_it))
        a.doubt()
        self.assertFalse(a.decide())
        self.assertTrue(a.decide(wait=0))  # nobody comes up with more

    def test_a_node_is_told_what_it_has_lost(self):
        """Whoever copies it may be nobody it can ask (a node without an address): that one tells it. It goes on in another
        log, and everything of both counts everywhere, whoever looks first and wherever the two histories part."""
        for before, lost, since, first in itertools.product((6, 8), (1, 2, 7), (0, 1, 3, 9), ("a", "b")):
            with self.subTest(before=before, lost=lost, since=since, first=first):
                a, b, c = self.store(), self.store(), self.store()
                a.append("game", games(before))
                old = self.backup(a)
                a.append("game", games(lost))
                self.visit(b, a, "http://a.test")
                key, every = a.key, lobbies(a)
                a = self.again(a, old)
                late = games(since)
                a.append("game", late)
                every |= {it.read(x)["lobby"] for x in late}
                for turn in range(4):
                    if first == "b" or turn:
                        self.visit(b, a, "http://a.test")
                    a.decide(wait=0 if turn else lg.WAIT)  # it cannot ask b
                self.assertTrue(a.ready)
                self.assertNotEqual(a.key, key)
                self.assertEqual((lobbies(b), {r["lobby"] for r in b.records()}), (every, every))
                self.visit(c, b, "http://b.test")
                self.visit(a, b, "http://b.test")  # once it can
                self.assertEqual((lobbies(c), lobbies(a)), (every, every))

    def test_a_healthy_node_is_not_told_off(self):
        """An older head of its log, or one of a peer that is behind, is no reason to wait."""
        a, b = self.store(), self.store()
        a.append("game", games(5))
        head = a.own_head()
        self.visit(b, a, "http://a.test")
        a.append("game", games(6))
        self.assertTrue(a.witness(head))
        self.visit(a, b, "http://b.test")
        self.visit(b, a, "http://a.test")
        self.assertTrue(a.witness(b.head(a.key)))
        self.assertEqual((a.ready, a.key), (True, head["key"]))
        self.assertEqual((a.agreed()["game"], self.again(a).agreed()["game"]), (0, 2))  # what was so when the file was opened

    def test_a_newcomer_vouches_for_no_second_history(self):
        """A restored node goes on, somebody new copies that and says so; then comes who has the lost end. Nothing is left out."""
        a, old_friend, newcomer = self.store(), self.store(), self.store()
        a.append("game", games(5))
        saved = self.backup(a)
        a.append("game", games(3))
        self.visit(old_friend, a, "http://a.test")
        every = lobbies(a)
        a = self.again(a, saved)
        a.append("game", games(9))
        every |= lobbies(a)
        self.visit(newcomer, a, "http://a.test")
        self.assertTrue(a.witness(newcomer.head(a.key)))
        for _ in range(2):
            self.visit(old_friend, a, "http://a.test")
            a.decide(wait=0)
        self.visit(old_friend, a, "http://a.test")
        self.assertEqual({r["lobby"] for r in old_friend.records()}, every)

    def test_a_node_that_lost_everything(self):
        """Its followers keep its old log, and count it, though it does not know of it; and it can say so again (renew)."""
        a, b, c = self.store(), self.store(), self.store()
        for ago in (2, 1):
            a.append("game", games(20, day(ago)), day(ago))
        self.visit(b, a, "http://a.test")
        old, every = a.key, lobbies(a)
        a = self.store()
        for turn in range(3):
            self.visit(b, a, "http://a.test")
            b.prune()
            self.assertEqual({r["lobby"] for r in b.records()} | lobbies(b), every | lobbies(a))
            if turn == 0:
                a.new_log(dict.fromkeys(it.TILE, 0), [old])
                self.assertEqual((a.key, a.former()), (None, [old]))
            a.append("game", games(2))
        self.visit(a, b, "http://b.test")
        self.assertLessEqual(every, lobbies(a))
        self.visit(c, b, "http://b.test")
        self.assertIn(old, c.vouched())

    def test_a_head_is_signed_with_the_key_of_its_log(self):
        """The log may be left for another by the owner's command, beside the running node."""
        a = self.store()
        a.append("game", games(6))
        old, beside = a.key, ItemStore(a.path)
        self.made.append(beside)
        real = Logs.write

        def late(self):
            Logs.write = real
            beside.new_log(dict.fromkeys(it.TILE, 1))
            return real(self)
        with unittest.mock.patch.object(Logs, "write", late):
            head = a.own_head()
        self.assertEqual((head["key"], head["game"][0]), (a.key, 2))
        self.assertNotEqual(a.key, old)
        for h in a.heads():
            chain.check_head(h)
        self.assertEqual([h["game"][0] for h in a.heads()], [2, 4])

    def test_a_node_that_keeps_no_traces_any_more(self):
        """Its own log is as long as it was."""
        a, b = self.store(), self.store()
        a.append("trace", [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99}}) for _ in range(5)])
        self.visit(b, a, "http://a.test")
        with unittest.mock.patch.object(a, "keep_days", lambda stream: 0 if stream == "trace" else 180):
            a.prune()
            self.assertTrue(a.covers(b.head(a.key)))

    def test_a_database_copied_to_another_node(self):
        """Two nodes that sign with one key leave it both, each for its own."""
        a, b = self.store(), self.store()
        a.append("game", games(6))
        self.visit(b, a, "http://a.test")
        twin = ItemStore(self.backup(a))
        self.made.append(twin)
        twin.new_log({s: (twin.full_tiles(twin.key, s) or (0,))[0] for s in it.TILE}, ["f" * 64])  # what `renew` does
        self.assertEqual(twin.former(), ["f" * 64, a.key])
        twin.append("game", games(3))
        a.append("game", games(3))
        for _ in range(2):
            self.visit(b, twin, "http://twin.test")
            self.visit(b, a, "http://a.test")
        self.assertEqual(lobbies(b), lobbies(a) | lobbies(twin))

    def test_two_processes_write_one_log(self):
        """The owner's commands beside the running node: each write is whole, and a head is of one moment."""
        a, b = self.store(), self.store()
        other = ItemStore(a.path)
        self.made.append(other)
        with ThreadPoolExecutor(3) as pool:
            done = [pool.submit(lambda s=s: [s.append("game", [x])[0] for x in games(60)]) for s in (a, other)]
            while not all(f.done() for f in done):
                sync.pull(b, StorePeer(a))
                self.assertEqual(b.forks(), [])
        self.assertEqual([set(f.result()) for f in done], [{"new"}, {"new"}])
        sync.pull(b, StorePeer(other))
        self.assertEqual((b.forks(), len(lobbies(b)), a.own_head()["game"][0]), ([], 120, 120))
        with unittest.mock.patch.object(a, "_place", lambda *_: (0, 0, None)), unittest.mock.patch.object(a, "_seal", side_effect=OSError("disk full")), \
                self.assertRaises(sqlite3.IntegrityError), a.write():
            a.append("trace", [it.canonical({"lobby": "0" * 16, "trace": {"v": 99}})])
            a.append("trace", [it.canonical({"lobby": "1" * 16, "trace": {"v": 99}})])
        self.assertFalse(a.db.in_transaction)
        self.assertEqual(list(other.lines("trace")), [])  # nothing of what failed stays
        self.assertEqual(other.append("game", games(1)), ["new"])

    def test_a_day_the_clock_was_wrong(self):
        """Its games are not counted, the others' are; and the log goes on."""
        a, b = self.store(), self.store()
        a.append("game", games(8))
        with unittest.mock.patch.object(it, "tomorrow", lambda: "2030-01-02"):
            a.append("game", games(5), "2030-01-01")
        self.assertEqual(sync.pull(b, StorePeer(a)), {})  # a head of 2030
        a.append("game", games(8))
        sync.pull(b, StorePeer(a))
        for s in (a, b):
            self.assertEqual(len(s.records()), 17)  # of 21: a tile was full that day
        self.assertEqual((a.append("game", games(1), "1970-01-01"), b.prune()), (["later"], 0))

    def test_a_copy_that_begins_late(self):
        """A node that keeps traces takes the last ones from a node that keeps only those; an overlay's bundle has none."""
        def traces(n):
            return [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99}}) for _ in range(n)]

        class Relay(ItemStore):
            def keep_days(self, stream):
                return 3 if stream == "trace" else super().keep_days(stream)
        a, relay, new, over = self.store(), self.store(Relay), self.store(), self.store(OverlayStore)
        for ago in range(40, -1, -1):
            a.append("trace", traces(2), day(ago))
            a.append("game", games(1, day(ago)), day(ago))
        sync.pull(relay, StorePeer(a, "http://a.test"))
        sync.pull(over, StorePeer(a, "http://a.test"))
        self.assertEqual(sync.pull(new, StorePeer(relay, "http://relay.test"))["new"], 41 + 2 * 4)
        self.assertEqual((lobbies(new), new.forks()), (lobbies(a), []))
        a.append("trace", traces(4))
        self.assertGreater(sync.pull(new, StorePeer(a, "http://a.test"))["new"], 60)  # what the relay had not kept, too
        self.assertEqual(set(new.lines("trace")), set(a.lines("trace")))
        self.assertEqual(sync.pull(new, relayed := StorePeer(relay, "http://relay.test")), {})
        self.assertEqual(relayed.asks, ["/node.bin"])
        sync.export_bundle(over, self.d / "over.zip")
        third = self.store()
        self.assertGreater(sync.import_bundle(third, self.d / "over.zip")["new"], 20)
        sync.pull(third, StorePeer(a, "http://a.test"))
        for stream in it.TILE:
            self.assertEqual(set(third.lines(stream)), set(a.lines(stream)))
            self.assertEqual(third.links(a.key, stream, 0, 3), a.links(a.key, stream, 0, 3))

    def test_holes_in_the_open_tile_are_filled(self):
        """A found node gives an honest log's newest items as holes: the next peer is asked for them."""
        def holes(path, data):
            if path.startswith("/items/") and data:
                stream = path.split("/")[3]
                return it.pack([it.line_id(x).hex().encode() for x in it.unpack(data, stream)])
            return data
        a, mirror, me = self.store(), self.store(), self.store()
        a.append("post", [guide(i) for i in range(5)])
        sync.pull(me, StorePeer(a, "http://a.test"))
        a.append("post", [guide(i) for i in range(5, 7)])
        sync.pull(mirror, StorePeer(a, "http://a.test"))
        evil = StorePeer(mirror, "https://evil.test", guarded=True)
        evil.change = holes
        sync.pull(me, evil)
        self.assertEqual(len(me.guides()), 5)
        peer = StorePeer(a, "http://a.test")
        for _ in range(2):
            sync.pull(me, peer)
            self.assertEqual({g["id"] for g in me.guides()}, {g["id"] for g in a.guides()})
        self.assertEqual(sum("/items/" in x for x in peer.asks), 1)  # once is enough

    def test_what_was_taken_out_of_a_log_is_not_counted(self):
        """Games and traces that were wrong leave holes: a node that takes the log counts the others."""
        def two_gone(path, data):
            if path.startswith("/items/") and data:
                return it.pack([it.line_id(x).hex().encode() if x in gone else x for x in it.unpack(data, "game")])
            return data
        a, b, all_games = self.store(), self.store(), games(6)
        a.append("game", all_games)
        gone, peer = all_games[:2], StorePeer(a)
        peer.change = two_gone
        sync.pull(b, peer)
        self.assertEqual((len(lobbies(b)), b.totals()["games"]), (4, 4))

    def test_a_pull_out_of_time_goes_on_the_next_time(self):
        class Slow(StorePeer):
            def spent(self):
                return len(self.asks) >= 4

        a, b = self.store(), self.store()
        a.append("game", games(30))
        got = [sync.pull(b, Slow(a)).get("new", 0) for _ in range(5)]
        self.assertEqual((sum(got), lobbies(b)), (30, lobbies(a)))
        self.assertGreater(sum(x > 0 for x in got), 2)

    def test_block_hide_and_take_back(self):
        """Local moderation is about what is shown and passed on: the log stays whole for those who copy it."""
        a, me, spammer = self.store(), it.Identity.new(), it.Identity.new()
        a.append("post", [guide(1, me), guide(2, me), guide(3, spammer), guide(4, spammer), guide(5)])
        ids = {g["name"]: g["id"] for g in a.guides()}
        self.assertEqual(a.block(spammer.public), 2)
        self.assertEqual(a.hide_guide(ids["机械圣盾1"]), 1)
        a.append("post", [it.make_post(me, "retract", ids["机械圣盾2"]), it.make_post(me, "retract", ids["机械圣盾5"])])  # not theirs
        self.assertEqual([g["name"] for g in a.guides()], ["机械圣盾5"])
        b = self.store()
        sync.pull(b, StorePeer(a))
        self.assertEqual([g["name"] for g in b.guides()], ["机械圣盾5"])
        self.assertEqual(sum(map(it.is_hole, it.unpack(b.items(a.key, "post", 0, 0, 4), "post"))), 4)
        self.assertEqual(a.block(spammer.public, False), 2)
        self.assertEqual(a.hide_guide(ids["机械圣盾1"], False), 1)
        self.assertEqual(sync.pull(b, StorePeer(a, "http://again.test")).get("new"), 4)  # holes are asked for again
        self.assertEqual({g["name"] for g in b.guides()}, {f"机械圣盾{i}" for i in (1, 3, 4, 5)})

    def test_old_games_go(self):
        a = self.store()
        a.append("game", games(8, day(lg.KEEP_DAYS + 1)), day(lg.KEEP_DAYS + 1))
        a.append("game", games(9))
        a.append("post", [guide(1, on=day(300))], day(300))
        self.assertEqual(a.prune(), 2)
        self.assertEqual((len(lobbies(a)), len(a.guides()), a.prune()), (9, 1, 0))
        b = self.store()
        self.assertEqual(sync.pull(b, StorePeer(a))["new"], 10)  # the chain proves the rest without them
        self.assertEqual(b.heads(), a.heads())

    def test_bundle_round_trip(self):
        """The files a node would answer, in a zip: read back, and checked like a node's answers."""
        a, b, over = self.store(), self.store(), self.store(OverlayStore)
        a.append("game", games(11, day(1)), day(1))
        a.append("post", [guide(i) for i in range(5)])
        path = self.d / "all.zip"
        self.assertEqual(sync.export_bundle(a, path), 16)
        self.assertEqual(sync.import_bundle(b, path)["new"], 16)
        self.assertEqual((b.heads(), lobbies(b), b.peers()), (a.heads(), lobbies(a), []))
        with zipfile.ZipFile(path) as z:
            self.assertEqual(json.loads(z.read("api/v4/node.bin"))["vouches"], [a.key])
        self.assertEqual(sync.import_bundle(over, path)["new"], 16)
        self.assertEqual(sync.export_bundle(over, path), 16)  # from an overlay's copy too
        a.append("game", games(2))
        sync.export_bundle(a, path)
        self.assertEqual(sync.import_bundle(b, path)["new"], 2)  # a static copy has only the whole of an open tile
        with zipfile.ZipFile(path) as z:
            self.assertIn("api/v4/node.bin", z.namelist())

    def test_a_made_up_build_is_not_the_latest(self):
        """Whoever uploads a game writes its build: the statistics stay those of the build the players are on."""
        def played(i, build):
            return record(lobby=f"{i:016x}") | {"build": build}
        real = [played(i, "260263") for i in range(400)]
        games_, builds = latest([*real, *(played(1000 + i, "999999") for i in range(100))])
        self.assertEqual((builds, len(games_)), (["260263"], 500))

    def test_a_bundle_asks_for_what_is_here(self):
        """Not for as much as a head says there is: anyone can sign one that says anything."""
        a = self.store()
        a.append("game", games(3))
        head, asked = a.heads()[0], []
        with unittest.mock.patch.object(a, "heads", lambda: [head | {"trace": [1 << 40, *head["trace"][1:]]}]), \
                unittest.mock.patch.object(a, "links", lambda *at: asked.append(at)), unittest.mock.patch.object(a, "items", lambda *at: asked.append(at)):
            sync.export_bundle(a, self.d / "all.zip")
        self.assertLess(len(asked), 5)


class TrustTest(Stores):
    """A key costs nothing, nor does a node: what the logs nobody vouches for hold counts up to a share."""

    def follow(self, store, other, url, chosen=False):
        store.add_peer(url, auto=not chosen)
        return sync.pull(store, StorePeer(other, url, guarded=not chosen))

    def test_whom_the_owner_stands_behind(self):
        me, friend, theirs, stranger, far = (self.store() for _ in range(5))
        for s in (friend, theirs, stranger, far):
            s.append("game", games(1))
        self.follow(theirs, far, "http://far.test", True)
        self.follow(friend, theirs, "http://theirs.test", True)
        self.follow(friend, stranger, "https://stranger.test")
        self.follow(me, friend, "http://friend.test", True)
        self.assertEqual(me.vouched(), {friend.key, theirs.key})  # one step: not whom theirs stands behind
        self.assertEqual({h["key"] for h in me.heads()}, {s.key for s in (friend, theirs, stranger, far)})  # all are carried
        me.choose(["http://other.test"])
        self.assertEqual(me.vouched(), set())

    def test_a_found_node_brings_only_its_own_log(self):
        me, found, more = (self.store() for _ in range(3))
        for s in (found, more):
            s.append("game", games(1))
        self.follow(found, more, "http://more.test", True)
        self.follow(me, found, "https://found.test")
        self.assertEqual([h["key"] for h in me.heads()], [found.key])
        with unittest.mock.patch.object(lg, "MAX_LOGS", 1):
            self.follow(me, more, "https://more.test")
            self.assertEqual([h["key"] for h in me.heads()], [found.key])

    def test_strangers_count_up_to_a_share(self):
        me, friend = self.store(), self.store()
        real = games(12)
        friend.append("game", real)
        self.follow(me, friend, "http://friend.test", True)
        self.assertEqual(len(me.records()), 12)
        for i in range(5):
            stranger = self.store()
            stranger.append("game", games(30))
            stranger.append("post", [it.make_post(it.Identity.new(), "like", "0" * ID) for _ in range(9)])
            self.follow(me, stranger, f"https://stranger{i}.test")
        self.assertEqual(sum(1 for _ in me.lines("game")), 12 + 5 * (lg.UNVOUCHED * 4 + 2))  # of a day of each: two tiles, and the open one
        self.assertEqual(sum(1 for _ in me.lines("game", vouched=True)), 12)
        read = {r["lobby"] for r in me.records()}
        self.assertEqual(len(read), 12 + 12 // st.REST)
        self.assertLessEqual({it.read(x)["lobby"] for x in real}, read)
        self.assertEqual(me._likes(), {})
        liar = self.store()  # says otherwise of the lobbies that count: that would void them
        liar.append("game", [it.canonical(record(lobby=it.read(x)["lobby"], place=5)) for x in real])
        self.follow(me, liar, "https://liar.test")
        self.assertEqual(sum(r["lobby"] in {it.read(x)["lobby"] for x in real} for r in me.records()), 12)
        other = self.store()  # what one holds of the same logs is what the other reads
        for i, s in enumerate(self.made[1:7]):
            self.follow(other, s, "http://friend.test" if s is friend else f"https://s{i}.test", s is friend)
        self.assertEqual({r["lobby"] for r in other.records()}, read)

    def test_who_published_a_guide_first(self):
        """Signed again until its id is the smaller one, a copy is still the copy."""
        author, thief, a, b = it.Identity.new(), it.Identity.new(), self.store(), self.store()
        first = guide(1, author)
        a.append("post", [first])
        again = guide(1, thief)
        while it.line_id(again) > it.line_id(first):
            thief = it.Identity.new()
            again = guide(1, thief)
        stranger = self.store()
        stranger.append("post", [again])
        self.follow(b, stranger, "https://stranger.test")
        self.follow(b, a, "http://a.test", True)
        a.append("post", [again])
        for s in (a, b):
            self.assertEqual([g["key"] for g in s.guides()], [author.public])
        self.follow(b, a, "http://a.test", True)
        self.assertEqual([g["key"] for g in b.guides()], [author.public])

    def test_a_contradiction_changes_nothing(self):
        """Whoever reads a game in a log can make up another of the same lobby."""
        a = self.store()
        real = games(9)
        a.append("game", real)
        had = ratings.heroes(a.records())
        a.append("game", [it.canonical(record(lobby=it.read(x)["lobby"], place=5)) for x in real])
        self.assertEqual(ratings.heroes(a.records()), had)

    def test_strangers_cannot_fill_the_guide_list(self):
        me, honest = self.store(), self.store()
        honest.append("post", [guide(0)])
        self.follow(me, honest, "https://honest.test")
        flood = self.store()
        with unittest.mock.patch.object(st, "MAX_FOUND_GUIDES", 6), unittest.mock.patch.object(lg, "MAX_POSTS", 3000):
            flood.append("post", [guide(i) for i in range(1, 30)])
            self.follow(me, flood, "https://flood.test")
            self.assertEqual(len(me.guides()), 1 + 3)
            self.assertLess(me.db.execute("SELECT COUNT(*) FROM posts").fetchone()[0], 12)
            self.follow(me, flood, "https://flood.test", True)  # its owner is somebody after all
        self.assertEqual(len(me.guides()), 30)

    def test_too_large_a_tile_of_a_stranger(self):
        me, stranger = self.store(), self.store()
        stranger.append("trace", [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99, "x": "a" * 5000}}) for _ in range(2)])
        stranger.append("game", games(5))
        with unittest.mock.patch.object(sync, "MAX_RAW", 6000):
            self.follow(me, stranger, "https://stranger.test")
        self.assertEqual((len(lobbies(me)), list(me.lines("trace"))), (5, []))

    def test_a_strangers_log_too_large_for_us_stops_no_other(self):
        """A node that copied it bit by bit passes it on: whoever follows that node gets the rest all the same."""
        node, stranger, me = self.store(), self.store(), self.store()
        node.append("game", games(5))
        node.append("post", [guide(1)])
        for i in range(3):  # each part is small enough, the open tile as a whole is not
            stranger.append("game", [it.canonical(record(lobby=f"{next(_lobby):016x}") | {"comp": os.urandom(900).hex()})])
            with unittest.mock.patch.object(sync, "MAX_RAW", 3500):
                self.follow(node, stranger, "https://stranger.test")
        with unittest.mock.patch.object(sync, "MAX_RAW", 3500):
            peer = StorePeer(node, "http://node.test")
            sync.pull(me, peer)
            self.assertEqual((lobbies(me), len(me.guides())), ({it.read(x)["lobby"] for x in node.lines("game", vouched=True)}, 1))
            asked = len(peer.asks)
            sync.pull(me, peer)
            self.assertEqual(len(peer.asks), asked + 1)  # nor is it asked for at every pull

    def test_strangers_cannot_fill_the_disk(self):
        """However many nodes somebody runs, what is kept of all of them together has a limit; the newest stays."""
        me, big = self.store(), 40_000
        me.append("game", games(1))

        def held():
            return me.db.execute("SELECT (SELECT TOTAL(LENGTH(data)) FROM tiles) + (SELECT TOTAL(LENGTH(line)) FROM tail)").fetchone()[0]
        with unittest.mock.patch.object(lg, "MAX_FOUND", 4 * big), unittest.mock.patch.object(lg, "MAX_PART", 10_000):
            for i in range(12):
                stranger = self.store()
                for ago in (2, 1, 0):
                    stranger.append("trace", [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99, "x": os.urandom(4000).hex()}})
                                              for _ in range(3)], day(ago))
                self.follow(me, stranger, f"https://stranger{i}.test")
                me.prune()
                self.assertLess(held(), 2 * big + 40_000)
            self.assertGreater(held(), big)
            newest = me.db.execute("SELECT MIN(day) FROM tiles WHERE data IS NOT NULL").fetchone()[0]
            self.assertEqual(newest, day(0))
        with unittest.mock.patch.object(lg, "MAX_TILES", 2), unittest.mock.patch.object(sync, "MAX_TILES", 2):  # nor with a long list of hashes
            stranger = self.store()
            for n in (14, 3, 4, 2):
                stranger.append("trace", [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99}}) for i in range(n)])
                self.follow(me, stranger, "https://long.test")
                me.prune()
                self.assertLessEqual(me.db.execute("SELECT COUNT(*) FROM tiles WHERE log = ?", (me._find(stranger.key),)).fetchone()[0], 3)
                self.assertEqual(me.full_tiles(stranger.key, "trace"), stranger.full_tiles(stranger.key, "trace"))
            stranger.append("trace", [it.canonical({"lobby": os.urandom(8).hex(), "trace": {"v": 99}}) for i in range(8)])
            self.follow(me, stranger, "https://long.test")  # four tiles more at once: it begins anew
            self.assertEqual(me.full_tiles(stranger.key, "trace"), stranger.full_tiles(stranger.key, "trace"))
            me.prune()
            self.assertLessEqual(me.db.execute("SELECT COUNT(*) FROM tiles WHERE log = ?", (me._find(stranger.key),)).fetchone()[0], 3)

    def test_strangers_do_not_take_every_place(self):
        """A node with a new key at every pull has one log here; of nodes that are gone the oldest goes for a new one."""
        me, honest = self.store(), self.store()
        honest.append("game", games(3))
        self.follow(me, honest, "https://honest.test")
        logs = lambda: {k for (k,) in me.db.execute("SELECT key FROM logs")}  # noqa: E731
        for _ in range(5):
            stranger = self.store()
            stranger.append("game", games(1))
            self.follow(me, stranger, "https://new-key.test")
            self.assertEqual(logs(), {honest.key, stranger.key})
        with unittest.mock.patch.object(lg, "MAX_LOGS", 3):
            for i in range(4):
                stranger = self.store()
                stranger.append("game", games(1))
                url = f"https://gone{i}.test"
                self.follow(me, stranger, url)
                me.unfollow(url)
                self.assertLessEqual(len(logs()), 3)
            self.assertIn(honest.key, logs())
            self.assertIn(stranger.key, logs())
            crowd = [self.store() for _ in range(9)]  # all at once, from a node the owner chose
            relay = self.store()
            for i, s in enumerate(crowd):
                s.append("game", games(1))
                with unittest.mock.patch.object(lg, "MAX_LOGS", 99):
                    self.follow(relay, s, f"https://crowd{i}.test")
            me.add_peer("https://relay.test")
            sync.pull(me, StorePeer(relay, "https://relay.test"))
            self.assertLessEqual(len(logs() - me.vouched()), 3)
        self.assertEqual(me.forget("https://honest.test"), 3)
        self.assertNotIn(honest.key, logs())

    def test_nobody_can_say_a_nodes_own_log_away(self):
        me, liar = self.store(), self.store()
        me.append("game", games(5))
        old = me.key
        me.new_log(dict.fromkeys(it.TILE, 1))
        me.append("game", games(5))
        for key in (me.key, old):
            for said in (key, liar.key):
                peer = StorePeer(liar, "https://liar.test", guarded=True)
                peer.change = lambda path, data, said=said: json.dumps(json.loads(data) | {"key": said}).encode() if path == "/node.bin" else data
                sync.pull(me, peer)
        self.assertEqual((len(lobbies(me)), me.forget(me.key), me.forget(old)), (10, 0, 0))

    def test_a_log_gives_way_in_one_change(self):
        """What is written afterwards is written, and by anyone."""
        me = self.store()
        with unittest.mock.patch.object(lg, "MAX_LOGS", 1):
            for i in range(3):
                stranger = self.store()
                stranger.append("game", games(5))
                self.follow(me, stranger, f"https://gone{i}.test")
                self.assertFalse(me.db.in_transaction)
                me.unfollow(f"https://gone{i}.test")
            with contextlib.closing(sqlite3.connect(me.path, timeout=1)) as other:
                self.assertEqual(other.execute("SELECT key FROM logs").fetchall(), [(stranger.key,)])
                other.execute("BEGIN IMMEDIATE")
                other.rollback()

    def test_a_found_node_has_one_log(self):
        """However many it says it wrote before."""
        me, stranger = self.store(), self.store()
        with unittest.mock.patch.object(lg, "MAX_LOGS", 3):
            for _ in range(6):
                stranger.append("game", games(5))
                self.follow(me, stranger, "https://stranger.test")
                stranger.new_log(dict.fromkeys(it.TILE, 1))
            honest = self.store()
            honest.append("game", games(1))
            self.follow(me, honest, "https://honest.test")
        self.assertEqual({k for (k,) in me.db.execute("SELECT key FROM logs")}, {stranger.former()[-1], honest.key})

    def test_to_drop_a_log_reads_no_other(self):
        me, friend, stranger = self.store(), self.store(), self.store()
        friend.append("post", [guide(i) for i in range(9)])
        stranger.append("post", [guide(i) for i in range(9)])
        self.follow(me, friend, "http://friend.test", True)
        self.follow(me, stranger, "https://stranger.test")
        with me.write(), unittest.mock.patch.object(it, "read_post", side_effect=AssertionError):
            me._drop(stranger.key)
        self.assertEqual(len(me.guides()), 9)

    def test_hashes_without_items_take_no_room(self):
        """Tiles nobody can give do not push out what others gave."""
        me, honest, empty = self.store(), self.store(), self.store()
        with unittest.mock.patch.object(lg, "MAX_FOUND", 4 * 100_000), unittest.mock.patch.object(lg, "MAX_PART", 30_000):
            honest.append("game", games(4, day(2)), day(2))
            self.follow(me, honest, "https://honest.test")
            for ago in (1, 0):
                empty.append("game", games(8, day(ago)), day(ago))
            peer = StorePeer(empty, "https://empty.test", guarded=True)
            peer.change = lambda path, data: None if path.startswith("/items/") else data
            me.add_peer(peer.url, auto=True)
            for _ in range(2):
                sync.pull(me, peer)
                me.prune()
            self.assertEqual(lobbies(me), lobbies(honest))
            honest.append("game", games(4, day(2)), day(2))
            self.follow(me, honest, "https://honest.test")
            self.assertEqual(lobbies(me), lobbies(honest))

    def test_two_stores_with_the_same_logs_say_the_same(self):
        """However they came by them: of two records of a lobby the same one stands."""
        a, b, often, once = (self.store() for _ in range(4))
        x = game(day(3))
        a.append("game", [x], day(3))
        for s in (often,):
            self.follow(s, a, "http://a.test", True)
        b.append("game", [it.canonical({**it.read(x), "place": 7})], day(2))
        a._signed = (None, 0.0, None)
        a.append("game", games(1))
        for s in (often, once):
            self.follow(s, a, "http://a.test", True)
            self.follow(s, b, "http://b.test", True)
        self.assertEqual(often.heads(), once.heads())
        self.assertEqual(ratings.heroes(often.records()), ratings.heroes(once.records()))

    def test_who_counts_changes(self):
        """The likes and guides follow at once: what one log has is not hidden by a copy in another."""
        friend, copier, me = self.store(), self.store(), self.store()
        posts = [guide(1)]
        posts += [it.make_post(it.Identity.new(), "like", it.read_post(posts[0]).subject) for _ in range(2)]
        for s in (copier, friend):
            s.append("post", posts)
        self.follow(me, copier, "https://copier.test")
        self.follow(me, friend, "https://friend.test")
        self.assertEqual([g["likes"] for g in me.guides()], [0])
        me.choose(["https://friend.test"])
        self.assertEqual([g["likes"] for g in me.guides()], [2])
        me.choose(["https://friend.test", "https://copier.test"])
        self.assertEqual([g["likes"] for g in me.guides()], [2])  # each once
        me.choose([])
        self.assertEqual([g["likes"] for g in me.guides()], [0])

    def test_two_players_of_a_lobby_told_of_one_game(self):
        me, r = self.store(), record(lobby="a" * 16) | {"my_boards": {"8": ["BGS_071"]}}
        other = {**r, "hero": "TB_BaconShop_HERO_36", "place": 1, "lobby_heroes": [{**r["lobby_heroes"][0], "hero": r["hero"], "place": 3, "dead_turn": 9}]}
        self.assertEqual(me.append("game", [it.canonical(x) for x in (r, other, {**other, "comp": None})]), ["new", "new", "known"])
        self.assertEqual((me.stats_file()["games"], len(me.boards()), me.card_usage()[0]["games"]), (1, 2, 2))  # two boards of one game
        self.assertEqual(sum(h["games"] for h in me.stats_file()["heroes"].values()), 2)

    def test_a_contradiction_is_not_looked_at(self):
        """Neither its place, nor what it picked, nor its board."""
        real = record(lobby="a" * 16)
        real["lobby_heroes"][0] |= {"place": 5, "dead_turn": 7}
        made_up = {**real, "place": 2, "hero": "TB_BaconShop_HERO_36", "hero_options": ["TB_BaconShop_HERO_35", "TB_BaconShop_HERO_36"], "lobby_heroes": []}
        self.assertEqual(ratings.heroes([real, made_up]), ratings.heroes([real]))
        self.assertEqual(ratings.boards([real, made_up]), ratings.boards([real]))

    def test_a_card_sold_on_the_way_was_played(self):
        """A game counts for every minion that stood on the board in some fight, not for those of the final board alone."""
        me = self.store()
        mech, sold, warp, token = "BGS_071", "BGS_119", "BG37_Giant_911_G", "BG_CFM_315t"
        for i, (place, mine, final) in enumerate([(2, {"1": [sold], "4": [sold, mech], "9": [mech, warp, token]}, [mech, warp]), (7, {"2": [sold]}, [])]):
            me.append("game", [it.canonical(record(lobby=f"{i:016x}", place=place) | {"my_boards": mine, "final_board": [[c, 1, 1] for c in final]})])
        name = cards.name_of
        rows = me.card_usage()
        self.assertEqual({r["name"]: (r["games"], r["avg_place"], r["top4"], r["tier"]) for r in rows},
                         {name(sold): (2, 4.5, 0.5, 1), name(mech): (1, 2, 1, 3), name(warp): (1, 2, 1, 3)})
        self.assertEqual(rows[0]["places"], [0, 1, 0, 0, 0, 0, 1, 0])
        self.assertEqual(me.card_together(name(mech)), sorted([(name(sold), 1.0), (name(warp), 1.0)]))
        self.assertEqual(me.card_together(name(sold)), [(name(mech), 0.5)])  # never beside the Timewarp's

    def test_a_key_said_by_two_nodes(self):
        """Anyone can say of a log that it is theirs: to stop following them does not drop it."""
        me, a = self.store(), self.store()
        a.append("game", games(5))
        self.follow(me, a, "http://a.test", True)
        self.follow(me, a, "https://liar.test")
        self.assertEqual(me.forget("https://liar.test"), 0)
        self.assertEqual(lobbies(me), lobbies(a))
        self.assertEqual(me.forget("http://a.test"), 5)

    def test_dropping_a_log_gets_over_a_damaged_tile(self):
        """What both had is still known from this one's; what the disk failed is not read."""
        me, a = self.store(), self.store()
        both = games(4)
        self.follow(me, a, "http://a.test", True)
        a.append("game", both)
        self.follow(me, a, "http://a.test", True)
        me.append("game", games(4, day(1)), day(1))
        with me.write():
            me.db.execute("UPDATE tiles SET data = x'00' WHERE log = (SELECT n FROM logs WHERE key = ?)", (me.key,))
        self.assertEqual(me.forget("http://a.test"), 4)
        self.assertEqual(me.append("game", both), ["new"] * 4)

    def test_what_is_forgotten_during_a_round_stays_forgotten(self):
        me, a = self.store(), self.store()
        a.append("game", games(3))
        peer = StorePeer(a, "http://a.test")
        self.assertEqual(sync.sync_with(me, peer, follow=False), {})
        self.assertEqual((me.peers(), me.heads()), ([], []))
        me.add_peer(peer.url)
        self.assertEqual(sync.sync_with(me, peer, follow=False), {"new": 3})

    def signed(self, change: dict) -> bytes:
        """A post with an odd field, signed as if it were none."""
        me = it.Identity.new()
        x = {"v": it.VERSION, "kind": "guide", "author": me.public, "day": day(0), "body": guide_text(2)} | change
        return it.canonical(x | {"sig": ed25519.sign(me.secret, it.SIGNED + it.canonical(x)).hex()})

    def test_a_like_counts_if_a_log_that_counts_has_it(self):
        a, stranger, me = self.store(), self.store(), self.store()
        post = guide(1)
        like = it.make_post(it.Identity.new(), "like", it.read_post(post).subject)
        for s in (stranger, a):
            s.append("post", [post, like])
        self.follow(me, stranger, "https://stranger.test")
        self.assertEqual([g["likes"] for g in me.guides()], [0])
        self.follow(me, a, "http://a.test", True)
        self.assertEqual([g["likes"] for g in me.guides()], [1])

    def test_a_guide_made_to_look_like_another_gets_none_of_its_likes(self):
        a, me = self.store(), it.Identity.new()
        posts = [it.make_post(me, "guide", x) for x in ALIKE]
        good, bad = (it.read_post(x).subject for x in posts)
        fans = [it.make_post(it.Identity.new(), "like", good) for _ in range(3)]
        self.assertEqual(a.append("post", [*posts, *fans]), ["new"] * 5)
        self.assertEqual({g["id"]: g["likes"] for g in a.guides()}, {good: 3, bad: 0})
        a.append("post", [it.make_post(me, "retract", bad)])
        self.assertEqual([(g["id"], g["likes"]) for g in a.guides()], [(good, 3)])

    def test_junk_in_a_log_stops_nobody(self):
        """A node that takes in anything: whoever copies its log keeps the hashes right and reads what is sound."""
        node, me = self.store(), self.store()
        bad = [b"{}", b"[1]", it.canonical(record(hero="BG_GVG_085")), it.canonical({**record(), "final_board": [{}]}),
               it.canonical(record(day=day(-9))), b'{"v":1, "x":2}']
        with unittest.mock.patch.object(it, "check", lambda *a: None):
            node.append("game", [*bad, *games(3)])
            node.append("post", [guide(1)])
        shapes = [{"body": []}, {"kind": {}}, {"day": 1}, {"body": ""}, {"author": [1]}, {"kind": "like", "body": 2 ** 70}, {"v": None}]
        with unittest.mock.patch.object(it, "check", lambda *a: None), unittest.mock.patch.object(
                it, "read_post", lambda line, signed=True: it.Post("like", line.hex(), day(0), "", "")):
            node.append("post", [self.signed(x) for x in shapes])
        self.follow(me, node, "http://node.test", True)
        self.assertEqual(len(me.guides()), 1)
        got = it.unpack(me.items(node.key, "post", 0, 0, 4), "post")
        self.assertEqual([it.is_hole(x) for x in got], [False, True, True, True])  # nor does it pass on what is no post
        self.assertEqual((len(me.records()), me.stats_file()["games"], len(me.guides())), (3, 3, 1))


class SampleTest(Stores):
    """An overlay keeps every guide but only SAMPLE_DAYS days of games, and of a busy day the tiles with the
    lowest hashes, which every overlay picks the same way from the same logs."""

    def setUp(self):
        super().setUp()
        self.node, self.overlay = self.store(), self.store(OverlayStore)
        self.node.append("game", games(8, day(st.SAMPLE_DAYS + 2)), day(st.SAMPLE_DAYS + 2))
        self.node.append("game", games(40, day(1)), day(1))
        self.node.append("game", games(2))
        self.node.append("post", [guide(1)])

    def test_overlay_fetches_only_its_sample(self):
        peer = StorePeer(self.node)
        with unittest.mock.patch.object(st, "SAMPLE_GAMES", 12):
            got = sync.pull(self.overlay, peer)["new"]
            held = lobbies(self.overlay)
            self.assertEqual(got, len(held) + 1)  # nothing to throw away, and the guide
            self.assertTrue(2 <= len(held) < 2 + 40, len(held))
            self.assertEqual(self.overlay.heads(), self.node.heads())  # and still it knows the whole chain
            self.assertEqual((sync.pull(self.overlay, peer), self.overlay.prune()), ({}, 0))
            second, other = self.store(), self.store(OverlayStore)
            sync.pull(second, StorePeer(self.node))
            sync.pull(other, StorePeer(second, "http://second.test"))
            self.assertEqual(lobbies(other), held)
        with unittest.mock.patch.object(st, "SAMPLE_GAMES", 1):  # busier days: a smaller share of them, of what it had
            self.overlay.prune()
            self.assertLessEqual(lobbies(self.overlay), held)

    def test_a_busy_log_is_read_a_tile_at_a_time(self):
        """Half-hourly pulls of a tile still open would be most of what an overlay loads."""
        sync.pull(self.overlay, StorePeer(self.node))
        had = len(lobbies(self.overlay))
        self.node.append("game", games(3))
        peer = StorePeer(self.node)
        self.assertEqual(sync.pull(self.overlay, peer)["new"], 2)  # the tile that is full now, which it had half of
        self.assertEqual(sync.pull(self.overlay, peer), {})
        self.assertEqual(len(lobbies(self.overlay)), had + 2)

    def test_ratings_read_a_smaller_share(self):
        """A node and an overlay read the same games."""
        with unittest.mock.patch.object(st, "RATE_GAMES", 8):
            sync.pull(self.overlay, StorePeer(self.node))
            read = {r["lobby"] for r in self.node.records()}
            self.assertEqual({r["lobby"] for r in self.overlay.records()}, read)
            self.assertLess(len(read), 42)

    def test_share(self):
        self.assertEqual([st.share_of(n, 1000) for n in (0, 999, 1000, 1001, 2001, 10 ** 9)], [65536, 65536, 65536, 32768, 16384, 1])

    def test_own_games_wait_until_sent(self):
        mine = [game(), game(day(300))]
        self.assertEqual([self.overlay.send("game", x) for x in [*mine, mine[0]]], [True, True, False])
        self.overlay.send("trace", it.canonical({"lobby": "0" * 16, "trace": {"v": 99}}))
        self.overlay.send("game", game())
        self.overlay.prune()
        a, b = StorePeer(self.node, "http://a.test"), StorePeer(self.store(), "http://b.test")
        lobby = it.read(mine[0])["lobby"]
        self.overlay.send("trace", it.canonical({"lobby": lobby, "trace": {"v": 99}}))
        self.assertEqual(sync.push(self.overlay, a, lobby), {"new": 2})  # a game and its trace
        self.assertEqual(sync.push(self.overlay, a, lobby), {})
        self.assertEqual((len(self.overlay.unsent(a.url)), len(self.overlay.unsent(b.url))), (3, 4))
        b.change = lambda path, data: json.dumps({"results": ["later"]}).encode()  # it takes no more today
        self.assertEqual(sync.push(self.overlay, b, lobby), {"later": 1})
        self.assertIn(lobby, self.overlay.unsent(b.url))
        b.change = lambda path, data: data
        for peer in (a, b):
            for x in list(self.overlay.unsent(peer.url)):
                self.assertGreater(sync.push(self.overlay, peer, x)["new"], 0)
                self.overlay.clear_sent([a.url, b.url])
        self.assertEqual((self.overlay.unsent("http://c.test"), self.overlay.db.execute("SELECT COUNT(*) FROM sent").fetchone()[0]), ({}, 0))
        self.assertEqual({x for x in b.store.lines("game")} & set(mine), set(mine))


class SlowPeerTest(unittest.TestCase):
    """A real connection: its time is up when it is up, however the bytes come."""

    def ask(self, *parts, chunk=b" ", budget=0.5, limit=1 << 20):
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve():
                c, _ = server.accept()
                with c, contextlib.suppress(OSError):
                    if parts and parts[0]:
                        c.recv(4096)
                    for p in parts:
                        c.sendall(p)
                    while chunk is None or chunk:
                        c.sendall(chunk or b"")
                        time.sleep(0.05)
            threading.Thread(target=serve, daemon=True).start()
            with unittest.mock.patch.object(sync, "ALLOW_LOCAL", True), unittest.mock.patch.dict(os.environ, {"no_proxy": "*"}):
                peer = sync.Peer(f"http://127.0.0.1:{server.getsockname()[1]}", guarded=True, budget=budget)
                start = time.monotonic()
                try:
                    return peer._call("/node.bin", limit=limit)
                finally:
                    self.assertLess(time.monotonic() - start, budget + 1)

    def test_a_trickle(self):
        for name, parts in {"headers": (b"HTTP/1.1 200 OK\r\nX: ",), "body": (b"HTTP/1.1 200 OK\r\nContent-Length: 60000\r\n\r\n",),
                            "no length": (b"HTTP/1.1 200 OK\r\n\r\n",), "nothing": ()}.items():
            with self.subTest(name), self.assertRaises(TimeoutError):
                self.ask(*parts, chunk=b" " if parts else None)

    def test_answers(self):
        self.assertEqual(self.ask(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}", chunk=b""), b"{}")
        self.assertIsNone(self.ask(b"HTTP/1.1 404 No\r\nContent-Length: 0\r\n\r\n", chunk=b""))
        for bad in (b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{}", b"junk\r\n\r\n", b""):
            with self.subTest(bad), self.assertRaises(OSError):
                self.ask(bad, chunk=b"")
        with self.assertRaises(sync.TooLarge):
            self.ask(b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n" + b" " * 20, chunk=b"", limit=10)

    def test_sent_on(self):
        """A node the owner chose may send on (http to https, another name), one found may not."""
        with socket.create_server(("127.0.0.1", 0)) as server:
            url = f"http://127.0.0.1:{server.getsockname()[1]}"

            def serve():
                with contextlib.suppress(OSError):
                    while True:
                        c, _ = server.accept()
                        with c:
                            moved = c.recv(4096).startswith(b"GET /api")
                            c.sendall(f"HTTP/1.1 301 Moved\r\nLocation: {url}/there\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
                                      if moved else b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            threading.Thread(target=serve, daemon=True).start()
            with unittest.mock.patch.object(sync, "ALLOW_LOCAL", True), unittest.mock.patch.dict(os.environ, {"no_proxy": "*"}):
                self.assertEqual(sync.Peer(url)._call("/node.bin"), b"{}")
                with self.assertRaises(OSError):
                    sync.Peer(url, guarded=True)._call("/node.bin")

    def test_a_connection_is_kept(self):
        """What is asked for ahead comes over a few connections, each answer to who asked for it; one the other side closed
        without a word is made again."""
        made, asked = [], []
        with socket.create_server(("127.0.0.1", 0)) as server:
            def answer(c):
                with c, contextlib.suppress(OSError):
                    while head := c.recv(4096):
                        path = head.split(b" ")[1].rpartition(b"/")[2]
                        asked.append(path)
                        body = b"" if path == b"none" else path
                        c.sendall(b"HTTP/1.1 %d X\r\nContent-Length: %d\r\n\r\n%s" % (404 if path == b"none" else 200, len(body), body))
                        if path == b"last":
                            return

            def serve():
                with contextlib.suppress(OSError):
                    while True:
                        made.append(server.accept()[0])
                        threading.Thread(target=answer, args=(made[-1],), daemon=True).start()
            threading.Thread(target=serve, daemon=True).start()
            with unittest.mock.patch.object(sync, "ALLOW_LOCAL", True), unittest.mock.patch.dict(os.environ, {"no_proxy": "*"}):
                peer = sync.Peer(f"http://127.0.0.1:{server.getsockname()[1]}", guarded=True)
                self.assertEqual([peer._call(f"/{x}") for x in ("a", "none", "b", "last")], [b"a", None, b"b", b"last"])
                self.assertEqual(len(made), 1)
                self.assertEqual(peer._call("/c"), b"c")
                self.assertEqual(len(made), 2)
                peer.ahead([(f"/{i}", 9) for i in range(40)] + [("/toolong", 3), ("/none", 9), ("/z", 9)])
                self.assertEqual([peer._get(f"/{i}", 9) for i in range(0, 40, 3)], [b"%d" % i for i in range(0, 40, 3)])  # some are not wanted after all
                self.assertEqual(peer._get("/other", 9), b"other")
                with self.assertRaises(sync.TooLarge):
                    peer._get("/toolong", 3)
                self.assertEqual((peer._get("/none", 9), peer._get("/z", 9)), (None, b"z"))
                self.assertLessEqual(len(made), 2 + 2 * sync.LINES)
                self.assertEqual(len(asked), len(set(asked)) + 1)  # nothing twice ("none" was asked for twice)
                peer.close()

    def test_public_addresses(self):
        for ip in ("64:ff9b::a00:1", "::10.0.0.1", "::ffff:10.0.0.1", "100.64.0.1", "169.254.169.254", "::1", "224.0.0.1", "::"):
            self.assertFalse(sync._public(ipaddress.ip_address(ip)), ip)
        for ip in ("8.8.8.8", "2606:4700::1", "64:ff9b::808:808"):
            self.assertTrue(sync._public(ipaddress.ip_address(ip)), ip)


class PeersTest(Stores):
    def test_found_nodes(self):
        s = self.store()
        peer = StorePeer(self.store())
        peer.peers = ["https://other.test", "http://plain.test", "https://10.1.2.3", "https://nas.local",
                      "https://a.test/path", "ftp://nope", "https://a\ud800.test", "https://节点.test", peer.url]
        sync.pull(s, peer)
        self.assertEqual(sync.learn_peers(s, peer), ["https://other.test"])  # public https nodes only
        self.assertEqual([(p["url"], p["auto"]) for p in s.peers()], [("http://peer.test", False), ("https://other.test", True)])
        for url in ("https://other.test", "http://peer.test"):
            s.peer_checked(url, "URLError: down")
        self.assertEqual(s.prune_peers(date.today() + timedelta(days=lg.PEER_DAYS - 1)), [])
        self.assertEqual(s.prune_peers(date.today() + timedelta(days=lg.PEER_DAYS + 1)), ["https://other.test"])
        self.assertEqual([p["url"] for p in s.peers()], ["http://peer.test"])  # the owner's stay

    def test_a_log_dropped(self):
        a, b, me = self.store(), self.store(), self.store()
        both, me_too = games(5), it.Identity.new()
        a.append("game", [*both, *games(5)])
        b.append("game", both)
        for s in (a, b):
            s.append("post", [guide(1, me_too)])
        a.append("post", [guide(2)])
        for name, s in (("a", a), ("b", b)):
            sync.pull(me, StorePeer(s, f"http://{name}.test"))
        self.assertEqual((len(lobbies(me)), len(me.guides())), (10, 2))
        self.assertEqual(me.drop_log(a.key), 12)
        self.assertEqual((lobbies(me), len(me.guides())), (lobbies(b), 1))  # what another log has too stays
        self.assertEqual(me.append("game", both[:1]), ["known"])


class OverlaySyncTest(unittest.TestCase):
    """The overlay sends its finished games and writes the community outputs from its own copy of the commons."""

    @unittest.mock.patch.object(st, "SAMPLE_DAYS", lg.KEEP_DAYS)  # the fixture games are of a fixed day
    @unittest.mock.patch.object(share, "SEND_WITHIN", lg.KEEP_DAYS * 86400)
    def test_round(self):
        _, events = replay()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            games = Store(d / "games.sqlite")
            for e in events:
                if isinstance(e, ev.GameEnded):
                    games.record(e.game)
            (d / LOGS_DIR).mkdir()
            with gzip.open(FIXTURE) as f:  # a kept log: anonymized GameState lines
                kept = f.read()
            (d / LOGS_DIR / "kept.log.xz").write_bytes(lzma.compress(kept, preset=0))
            node = ItemStore(d / "node.sqlite")
            node.append("post", [guide(1)])
            (d / "社区").mkdir()
            (d / "社区/0123456789ab.txt").write_text(guide_text(1), encoding="utf-8")  # as the version before named it: goes
            commons = OverlayStore(d / "commons.sqlite")
            s = Sync(d, lambda: ["http://node.test"], d / "community_stats.json", lambda: True, d / "社区",
                     GuideBook(d / "guides", ratings_path=d / "ratings.json"), log=lambda m: None)
            peer = StorePeer(node, "http://node.test")
            real = sync.Peer
            sync.Peer = lambda url, **kw: peer
            try:
                sent = []
                while not sent or commons.unsent("http://node.test"):
                    s.round(games, commons, now=time.time() + 60 * len(sent))
                    sent.append(node.totals()["games"])
                self.assertEqual((sent[0], sent[-1], set(sent)), (1, 2, {1, 2}))  # not together: side by side in the log they would be one player's
                self.assertTrue(2 <= len(sent) <= 1 + share.SEND_EVERY / 60 + 1, sent)
                s.round(games, commons, now=time.time() + 10 ** 5)
            finally:
                sync.Peer = real
            self.assertEqual(lobbies(commons), lobbies(node))  # and came back in its log
            self.assertEqual((games.unshared(), commons.unsent("http://node.test")), ([], {}))
            self.assertEqual({it.read(x)["lobby"] for x in node.lines("trace")}, lobbies(node))  # each with its decision trace
            self.assertEqual(list(share.unshared_traces(games, d / LOGS_DIR, 0)), [])  # the log is done with
            with unittest.mock.patch.object(share.trace, "REREAD", share.trace.VERSION + 1):  # until an update reads it better
                (path, found), = share.unshared_traces(games, d / LOGS_DIR, 0)
            self.assertEqual((path.name, {lobby for lobby, _ in found}), ("kept.log.xz", lobbies(node)))
            self.assertEqual(list(commons.lines("trace")), [])  # only the trainer's: not kept here too
            self.assertEqual([p.name for p in (d / "社区").glob("*.txt")], [node.guides()[0]["id"] + ".txt"])
            self.assertIn("社区统计 2 局", (d / "community_stats.json").read_text(encoding="utf-8"))
            games.unshare()  # a new copy of the commons: they are sent again, and the node has them
            commons.close()
            (d / "commons.sqlite").unlink()
            commons = OverlayStore(d / "commons.sqlite")
            with unittest.mock.patch.object(sync, "Peer", lambda url, **kw: peer):
                for i in range(3):
                    s.round(games, commons, now=time.time() + 10 ** 6 + share.SEND_EVERY * i)
            self.assertEqual((node.totals()["games"], commons.unsent("http://node.test")), (2, {}))
            # The thread itself: a file spoilt while it is in use is made anew.
            commons.close()
            (d / "commons.sqlite").write_bytes(b"\0" * 5000)
            fresh = Sync(d, s._nodes, d / "community_stats.json", lambda: True, d / "社区", s.book, log=(said := []).append)
            rounds = itertools.count()

            def sleep(_):
                n = next(rounds)
                if n == 1:  # after a round that went well
                    with sqlite3.connect(d / "commons.sqlite") as db:
                        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    db.close()
                    with open(d / "commons.sqlite", "r+b") as f:
                        f.seek(4096)
                        f.write(b"\xff" * 4096 * 6)
                if n == 4:
                    raise KeyboardInterrupt
            with unittest.mock.patch.object(sync, "Peer", lambda url, **kw: peer), unittest.mock.patch.object(fresh._woken, "wait", sleep), \
                    self.assertRaises(KeyboardInterrupt):
                fresh.run()
            with contextlib.closing(OverlayStore(d / "commons.sqlite")) as commons:
                self.assertTrue(lg.sound(commons.db))
                self.assertEqual(lobbies(commons), lobbies(node))
            self.assertTrue(any("malformed" in x or "not a database" in x for x in said), said)
            for x in (games, commons, node):
                x.close()

    def test_a_game_and_its_trace_go_together(self):
        """At once when its log has been kept, and not before: the player may close Hearthstone, and the overlay with it, after it."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            s = Sync(d, lambda: ["http://node.test"], d / "s.json", lambda: True, d, GuideBook(d / "guides", ratings_path=d / "r.json"), log=print)
            games, commons = Store(d / "games.sqlite"), OverlayStore(d / "commons.sqlite")
            session = Session(games, JsonFileStats(d / "none.json"), keeper=Keeper(d / LOGS_DIR, s.wake))
            node, got = ItemStore(d / "node.sqlite"), []
            peer = StorePeer(node, "http://node.test")
            with unittest.mock.patch.object(sync, "Peer", lambda url, **kw: peer), unittest.mock.patch.object(s.rng, "uniform", return_value=1e9), \
                    unittest.mock.patch.object(session.keeper, "_write", lambda parts, path: got.append((parts, path))):
                session.set_log_path(FOLDER)
                session.feed(fixture_bytes().decode("utf-8").splitlines()[:50000])
                while not got:
                    time.sleep(0.01)
                ended = games.rows()[-1]["ended_at"]
                s.round(games, commons, now=ended + 1)
                self.assertEqual((commons.unsent("http://node.test"), s._woken.is_set()), ({}, False))
                Keeper._write(session.keeper, *got[0])
                self.assertTrue(s._woken.is_set())
                s.round(games, commons, now=ended + 3)
            self.assertEqual([len(list(node.lines(x))) for x in ("game", "trace")], [1, 1])
            (d / LOGS_DIR / got[0][1].name).unlink()  # no log is kept: the record goes alone, a little later
            games.unshare()
            with unittest.mock.patch.object(sync, "Peer", lambda url, **kw: peer):
                s.round(games, commons, now=ended + share.LOG_WITHIN + 1)
            self.assertEqual(games.unshared(), [])
            for x in (games, commons, node):
                x.close()

    def test_a_game_just_played_goes_first(self):
        with tempfile.TemporaryDirectory() as d:
            commons = OverlayStore(Path(d) / "commons.sqlite")
            for x in games(5):
                commons.send("game", x)
            s = Sync(Path(d), lambda: ["http://node.test"], Path(d) / "s.json", lambda: True, Path(d), None)
            sent, now = [], 1e6
            with unittest.mock.patch.object(sync, "push", lambda store, peer, lobby: sent.append(lobby) or [
                    store.mark_sent(peer.url, n) for n, _ in store.unsent(peer.url)[lobby]] and {"later": 0}):
                s.deliver(commons, now)
                s.deliver(commons, now + 1)
                self.assertEqual(len(sent), 1)  # the next one of the backlog waits
                late = game()
                commons.send("game", late)
                s._now[it.read(late)["lobby"]] = now
                s.deliver(commons, now + 2)
                self.assertEqual(sent[1:], [it.read(late)["lobby"]])
                for i in range(1, 6):
                    s.deliver(commons, now + i * share.SEND_EVERY)
            self.assertEqual((len(sent), len(set(sent)), commons.unsent("http://node.test")), (6, 6, {}))
            commons.close()


    def test_an_update_of_the_format_loses_nothing_on_its_way(self):
        """The copy is made anew; what waits for the nodes is carried over, or else all games are sent again (round)."""
        with tempfile.TemporaryDirectory() as d:
            path, url = Path(d) / "commons.sqlite", "http://node.test"
            commons = OverlayStore(path)
            commons.append("post", [guide(1)])  # of the copy
            commons.meta("sends", lambda: "1")
            for x in games(3):
                commons.send("game", x)
            commons.mark_sent(url, 1)
            had, lines = commons.unsent(url), [commons.outgoing(n) for n in (1, 2, 3)]
            self.assertEqual(len(had), 2)

            def another(change="SELECT 1"):
                nonlocal commons
                commons.db.executescript(f"PRAGMA user_version = {lg.FORMAT - 1}; {change};")
                commons.close()
                commons = OverlayStore(path)
            another()
            self.assertEqual((commons.unsent(url), [commons.outgoing(n) for n in (1, 2, 3)], commons.meta("sends")), (had, lines, "1"))
            self.assertEqual(commons.guides(), [])
            for change in ("ALTER TABLE sent ADD COLUMN at TEXT; UPDATE sent SET at = ''", "DROP TABLE outbox"):  # tables of a shape nobody knows
                another(change)
                self.assertEqual((commons.unsent(url), commons.meta("sends")), ({}, None))
                commons.send("game", game())
                commons.meta("sends", lambda: "1")
                commons.mark_sent(url, 1)
            commons.close()

    def test_games_a_node_was_away_for(self):
        """They go like any backlog, not one after the other in the order they were played; and not after a month."""
        with tempfile.TemporaryDirectory() as d:
            commons = OverlayStore(Path(d) / "commons.sqlite")
            s = Sync(Path(d), lambda: ["http://node.test"], Path(d) / "s.json", lambda: True, Path(d), None, log=lambda m: None)
            now, sent, down = time.time(), [], True

            def push(store, peer, lobby):
                if down:
                    raise OSError("down")
                sent.append(now)
                for n, _ in store.unsent(peer.url)[lobby]:
                    store.mark_sent(peer.url, n)
                return {"later": 0}
            with unittest.mock.patch.object(sync, "push", push):
                for x in games(6):
                    commons.send("game", x)
                    s._now[it.read(x)["lobby"]] = now
                    s.deliver(commons, now)
                    now += 1800
                down = False
                for _ in range(200):
                    s.deliver(commons, now)
                    now += 60
            self.assertEqual(len(sent), 6)
            self.assertGreater(sum(b - a > 60 for a, b in itertools.pairwise(sent)), 1)
            commons.send("game", game())
            s._nodes = lambda: ["http://gone.test"]
            with unittest.mock.patch.object(sync, "push", side_effect=OSError("down")):
                s.deliver(commons, now)
                self.assertTrue(commons.unsent("http://gone.test"))
                s.deliver(commons, now + share.SEND_WITHIN + 2 * 86400)
            self.assertEqual(commons.unsent("http://gone.test"), {})
            commons.close()


class OverlayPeersTest(unittest.TestCase):
    """Which nodes an overlay pulls from (spread over the nodes it learned of) and sends to (only
    the nodes in config.json)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.nodes, self.tried = {}, []
        for name in ("listed", "a", "b"):
            store = ItemStore(d / f"{name}.sqlite")
            store.append("post", [guide(len(self.nodes))])
            self.nodes[f"https://{name}.test"] = StorePeer(store, f"https://{name}.test", guarded=name != "listed")
        self.commons = OverlayStore(d / "commons.sqlite")
        self.commons.send("game", game())  # our own: to send
        for url in ("https://a.test", "https://b.test"):
            self.commons.add_peer(url, auto=True)
        self.log = []
        self.sync = Sync(d, lambda: ["https://listed.test"], d / "stats.json", lambda: False, d / "社区",
                         GuideBook(d / "guides", ratings_path=d / "ratings.json"), log=self.log.append)
        self.sync.rng = random.Random(3)
        self.real = sync.Peer
        sync.Peer = self.peer

    def peer(self, url, **kw):
        self.tried.append(url)
        if url not in self.nodes:  # learned from a node's list: not up
            self.nodes[url] = StorePeer(ItemStore(Path(self.dir.name) / "empty.sqlite"), url)
            self.nodes[url].down = True
        return self.nodes[url]

    def tearDown(self):
        sync.Peer = self.real
        for p in self.nodes.values():
            p.store.close()
        self.commons.close()
        self.dir.cleanup()

    def pulls(self):
        return {u: p.pulls for u, p in self.nodes.items() if p.pulls}

    def test_pulls_spread_over_learned_nodes(self):
        now = time.time()
        self.sync._listed_at = now  # the listed node answered a moment ago
        self.sync.exchange(self.commons, now)
        self.sync.deliver(self.commons, now)
        (first,) = self.pulls()
        self.assertIn(first, ("https://a.test", "https://b.test"))
        self.assertEqual(self.nodes["https://listed.test"].store.totals()["games"], 1)  # our item went there
        self.assertEqual(self.nodes[first].store.totals()["games"], 0)  # and nowhere else
        self.assertEqual(self.commons.totals()["guides"], 1)  # what the learned node has came down
        for i in range(1, 8):
            self.sync.exchange(self.commons, now + i)
        self.assertEqual(set(self.pulls()), {"https://a.test", "https://b.test"})  # they take turns
        self.sync.exchange(self.commons, now + LISTED_EVERY)
        self.assertEqual(self.pulls()["https://listed.test"], 1)  # the listed node is still asked now and then
        self.assertEqual(self.log, [])

    def test_falls_back_when_a_learned_node_fails_or_lags(self):
        now = time.time()
        self.sync._listed_at = now
        self.nodes["https://a.test"].down = True
        listed = self.nodes["https://listed.test"].store
        with unittest.mock.patch.object(time, "time", lambda: now - BEHIND - 60):  # b copied the listed node's log a day ago
            sync.pull(self.nodes["https://b.test"].store, StorePeer(listed, "https://listed.test"))
        listed._signed = (None, 0.0, None)
        listed.append("post", [guide(8)])
        self.sync._listed_at = 0.0
        self.sync.pick_peer = lambda *a: None
        self.sync.exchange(self.commons, now)  # the first time: from the listed node
        del self.sync.pick_peer
        self.sync.exchange(self.commons, now)
        self.sync.exchange(self.commons, now + 1)
        self.assertEqual(self.pulls().get("https://listed.test"), 1 + 2)  # neither learned node would do
        self.assertEqual({p["url"]: p["error"] for p in self.commons.peers()}["https://b.test"], "behind")
        self.sync.exchange(self.commons, now + 2)
        self.assertEqual(self.tried.count("https://a.test") + self.tried.count("https://b.test"), 2)  # not again today
        self.assertEqual(self.log, [])

        for p in self.nodes.values():  # all down: said once, not every round
            p.down = True
        for i in range(3):
            self.sync.exchange(self.commons, now + 10 + i)
        self.assertEqual(len(self.log), 1)
        self.assertIn("no node answered", self.log[0])

    def test_tells_listed_nodes_of_the_others(self):
        """The nodes in config.json learn of each other and of the nodes the overlay learned:
        public https addresses that answered, once a day; a node picked at random is told nothing;
        with uploads off, nobody is told anything."""
        self.sync.enabled = lambda: True
        local = "http://127.0.0.1:8000"  # a player's own node on this machine: told, never told of
        self.nodes["https://x.test"] = StorePeer(ItemStore(Path(self.dir.name) / "x.sqlite"), "https://x.test")
        self.nodes[local] = StorePeer(ItemStore(Path(self.dir.name) / "local.sqlite"), local)
        self.sync._nodes = lambda: ["https://listed.test", "https://x.test", local]
        self.commons.add_peer("https://nas.local", auto=True)  # not a public address
        self.commons.add_peer("https://gone.test", auto=True)
        self.commons.peer_checked("https://gone.test", "URLError: down")  # did not answer
        now = datetime.combine(date.today(), datetime.min.time()).timestamp() + 12 * 3600  # noon: +6 h is the same day
        self.sync.exchange(self.commons, now)  # the listed nodes are asked: they never were
        learned = ["https://a.test", "https://b.test"]
        self.assertEqual(self.nodes["https://listed.test"].told, [(None, learned + ["https://x.test"])])
        self.assertEqual(self.nodes["https://x.test"].told, [(None, learned + ["https://listed.test"])])
        self.assertEqual(self.nodes[local].told, [(None, learned + ["https://listed.test", "https://x.test"])])
        self.assertEqual([p.told for u, p in self.nodes.items() if u in learned], [[], []])

        self.sync.exchange(self.commons, now + LISTED_EVERY)  # asked again the same day: not told again
        self.assertEqual(len(self.nodes["https://listed.test"].told), 1)
        self.sync.exchange(self.commons, now + 86400 + LISTED_EVERY)  # the next day
        self.assertEqual(len(self.nodes["https://listed.test"].told), 2)
        self.sync.enabled = lambda: False
        self.sync.exchange(self.commons, now + 2 * 86400 + LISTED_EVERY)
        self.assertEqual(len(self.nodes["https://listed.test"].told), 2)
        self.assertEqual(self.log, [])

    def test_disconnected_asks_no_node(self):
        self.sync._nodes = lambda: []
        games = Store(Path(self.dir.name) / "games.sqlite")
        self.sync.round(games, self.commons, now=time.time())
        self.assertEqual(self.tried, [])
        games.close()


if __name__ == "__main__":
    unittest.main()
