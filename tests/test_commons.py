"""The community commons: signatures, items, the store's merge rules, sync and bundles."""
import gzip
import lzma
import os
import random
import tempfile
import time
import unittest
import unittest.mock
from datetime import date, datetime, timedelta
from pathlib import Path

from taverncompass import events as ev
from taverncompass.commons import ed25519
from taverncompass.commons import items as it
from taverncompass.commons import store as st
from taverncompass.commons import sync
from taverncompass.commons.store import ItemStore, OverlayStore
from taverncompass.config import LOGS_DIR
from taverncompass.guides import GuideBook
from taverncompass.share import LISTED_EVERY, WHOLE_EVERY, Sync, game_item, unshared_traces
from taverncompass.store import Store

from .helpers import FIXTURE, replay

GUIDE = "作者：测试\n许可：CC0 1.0\n流派：机械圣盾\n种族：机械\n核心：拔线机、偏折机器人、明光生成机\n"
_saved = {}


def setUpModule():  # cheap work: the rules are the same at any difficulty
    _saved.update(it.DIFFICULTY)
    it.DIFFICULTY.update(dict.fromkeys(it.KINDS, 4))


def tearDownModule():
    it.DIFFICULTY.update(_saved)


def guide_text(n: int) -> str:
    return GUIDE.replace("机械圣盾", f"机械圣盾{n}")


def record(lobby="0123456789abcdef", hero="TB_BaconShop_HERO_35", place=3, day=None):
    return {"v": 1, "build": "258741", "day": day or date.today().isoformat(), "mode": "solo", "lobby": lobby,
            "hero": hero, "hero_options": [hero], "hero_locked": [], "place": place,
            "final_board": [["BG_GVG_085", 3, 4]]}


def ending_in(tail: str, kind: str, body: dict, day=None) -> dict:
    """An item (signed by a new key) whose id ends in `tail`: the proof of work searches on."""
    real = it.mine

    def mine(header, bits):
        h = dict(header, nonce=0)
        while not (it.zero_bits(iid := it.sha256_hex(it.canonical(h))) >= bits and iid.endswith(tail)):
            h["nonce"] += 1
        return h
    it.mine = mine
    try:
        return it.make(it.Identity.new().for_game(body["lobby"]), kind, body, day=day)
    finally:
        it.mine = real


def shorts(*items) -> list[str]:
    return sorted(it.check(i).short for i in items)


def held(store, kind: str) -> set[str]:
    return {it.digits(r[0]) for r in store.db.execute("SELECT short FROM items WHERE kind = ?", (kind,))}


def signers(store, kind: str) -> set[str]:
    return {it.unpack(p)["h"]["author"] for p in store.packed((kind,))}


def game(tail: str = "", day=None) -> dict:
    lobby = os.urandom(8).hex()
    return ending_in(tail, "game", record(lobby=lobby, day=day), day=day)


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

    def test_round_trip_and_tampering(self):
        item = it.make(self.me, "guide", {"text": GUIDE})
        c = it.check(item)
        self.assertEqual((c.kind, c.author), ("guide", self.me.public))
        self.assertGreaterEqual(it.zero_bits(c.id), it.DIFFICULTY["guide"])
        cases = {
            "body does not match its hash": dict(item, b={"text": GUIDE + "要点：改过\n"}),
            "bad signature": dict(item, s=it.make(it.Identity.new(), "guide", {"text": GUIDE})["s"]),
            "unknown item version": dict(item, h={**item["h"], "v": 1}),
            "day out of range": dict(item, h={**item["h"], "day": "2099-01-01"}),
        }
        for message, bad in cases.items():
            with self.assertRaisesRegex(it.Rejected, message):
                it.check(bad)
        it.DIFFICULTY["guide"] = 30
        try:
            with self.assertRaisesRegex(it.Rejected, "not enough work"):
                it.check(item)
        finally:
            it.DIFFICULTY["guide"] = 4

    def test_body_rules(self):
        with self.assertRaisesRegex(it.Rejected, "请写作者名"):
            it.make(self.me, "guide", {"text": GUIDE.replace("作者：测试\n", "")})
        with self.assertRaisesRegex(it.Rejected, "unknown hero"):
            it.make(self.me, "game", record(hero="BG_GVG_085"))
        with self.assertRaisesRegex(it.Rejected, "record day"):
            it.make(self.me, "game", record(day="2026-01-01"), day=date.today().isoformat())

    def test_game_keys_are_per_lobby(self):
        a, b = self.me.for_game("0123456789abcdef"), self.me.for_game("fedcba9876543210")
        self.assertNotEqual(a.public, b.public)
        self.assertNotEqual(a.public, self.me.public)
        self.assertEqual(a.public, self.me.for_game("0123456789abcdef").public)

    def test_identity_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "identity.json"
            first = it.Identity.load(path)
            self.assertEqual(it.Identity.load(path).public, first.public)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.n = 0

    def tearDown(self):
        self.dir.cleanup()

    def store(self) -> ItemStore:
        self.n += 1
        return ItemStore(Path(self.dir.name) / f"s{self.n}.sqlite")

    def test_merge_is_order_independent(self):
        """Duplicates, caps and retractions settle the same way whatever order items arrive in."""
        me, other = it.Identity.new(), it.Identity.new()
        items = [it.make(me, "guide", {"text": GUIDE}) for _ in range(1)]
        items += [it.make(other, "guide", {"text": GUIDE})]  # the same text from another key
        items += [it.make(me, "like", {"guide": "c7493a3f771d"}), it.make(other, "like", {"guide": "c7493a3f771d"})]
        g = me.for_game("0123456789abcdef")
        items += [it.make(g, "game", record(place=3)), it.make(g, "game", record(place=4))]  # one lobby, twice
        extra = it.make(me, "guide", {"text": guide_text(2)})
        items += [extra, it.make(me, "retract", {"item": it.check(extra).id})]
        a, b = self.store(), self.store()
        a.add_many(items)
        b.add_many(reversed(items))
        self.assertEqual(a.buckets(), b.buckets())
        self.assertEqual(a.totals(), b.totals())
        self.assertEqual(a.totals()["games"], 1)
        self.assertEqual(a.totals()["guides"], 1)
        self.assertEqual(a.guides()[0]["likes"], 0)  # likes name the comp id, not this one
        cid = a.guides()[0]["id"]
        like = it.make(me, "like", {"guide": cid})
        a.add(like)
        self.assertEqual(a.guides()[0]["likes"], 1)
        self.assertEqual(a.add(like)[1], "known")

    def test_daily_cap_keeps_smallest_ids(self):
        me = it.Identity.new()
        s = self.store()
        cap = st.CAPS["guide"]
        made = [it.make(me, "guide", {"text": guide_text(i)}) for i in range(cap + 3)]
        got = s.add_many(made)
        self.assertEqual(got["new"] + got["refused"], cap + 3)
        self.assertEqual(sorted(held(s, "guide")), shorts(*made)[:cap])

    def test_block_hide_and_prune(self):
        me, spammer = it.Identity.new(), it.Identity.new()
        s = self.store()
        s.add(it.make(me, "guide", {"text": GUIDE}))
        s.add(it.make(spammer, "guide", {"text": guide_text(9)}))
        self.assertEqual(s.block(spammer.public), 1)
        self.assertEqual(s.add(it.make(spammer, "guide", {"text": guide_text(8)}))[1], "refused")
        cid = s.guides()[0]["id"]
        self.assertEqual(s.hide_guide(cid), 1)
        self.assertEqual(s.guides(), [])
        self.assertEqual(s.add(it.make(it.Identity.new(), "guide", {"text": GUIDE}))[1], "new")  # another copy
        old = (date.today() - timedelta(days=st.GAME_DAYS + 5)).isoformat()
        self.assertEqual(s.add(it.make(me.for_game("a" * 16), "game", record(lobby="a" * 16, day=old), day=old))[1],
                         "refused")


    def test_buckets_split_by_the_ids_last_digit(self):
        """Games and traces: 16 buckets a day, by the id's last hex digit; asked for, a whole day or
        a 256th of it is served too."""
        s, today = self.store(), date.today().isoformat()
        made = [game(t) for t in ("00", "10", "0", "a", "")]
        s.add_many(made)
        s.add(it.make(it.Identity.new(), "guide", {"text": GUIDE}))
        ids = shorts(*made)
        self.assertEqual(sorted(s.buckets()), sorted({f"game/{today}/{i[-1]}" for i in ids} | {f"guide/{today}"}))
        self.assertEqual(s.bucket_ids(f"game/{today}"), ids)
        self.assertEqual(sorted(i for x in "0123456789abcdef" for i in s.bucket_ids(f"game/{today}/{x}")), ids)
        self.assertEqual(s.bucket_ids(f"game/{today}/10"), [i for i in ids if i.endswith("10")])
        self.assertEqual(s.settled_hash(f"game/{today}/a"), s.buckets()[f"game/{today}/a"][1])
        for bad in (f"guide/{today}/a", f"game/{today}/abc", f"game/{today}/A", "game/2026-W50-1", f"game/{today}/0/0", 7):
            self.assertIsNone(st.parse_key(bad))
            self.assertEqual(s.bucket_ids(bad), [])


class FakePeer(sync.Peer):
    """A node served straight from a store, counting what was fetched and noting what it was told."""

    def __init__(self, store: ItemStore, url="http://peer.test"):
        super().__init__(url)
        self.store, self.fetched, self.tamper, self.down, self.pulls = store, 0, False, False, 0
        self.listed = 0  # ids sent
        self.told = []  # (url, peers) of each announcement

    def info(self, probe=None):
        return {"peers": ["https://other.test", "http://plain.test", "https://10.1.2.3", "https://nas.local",
                          "https://a.test/path", "ftp://nope", self.url]}

    def buckets(self, since=None):
        if self.down:
            raise OSError("down")
        self.pulls += 1
        return {k: v for k, v in self.store.buckets().items() if k.split("/")[1] >= (since or "")}

    def ids(self, after):
        out = {k: self.store.bucket_ids(k, c) for k, c in after.items()}
        self.listed += sum(map(len, out.values()))
        return self.store.cursor(), out

    def get(self, ids):
        out = self.store.get(ids)
        self.fetched += len(out)
        if self.tamper:
            out = [it.pack(dict(i, b={"text": i["b"]["text"] + "要点：被改过\n"})) if "text" in i["b"] else p
                   for p in out for i in [it.unpack(p)]]
        return out

    def push(self, items):
        return dict(self.store.add_many(items))

    def announce(self, url, peers):
        self.told.append((url, sorted(peers)))
        return {"peers": {}}


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.src = ItemStore(Path(self.dir.name) / "src.sqlite")
        self.dst = ItemStore(Path(self.dir.name) / "dst.sqlite")
        self.me = it.Identity.new()
        self.src.add_many([it.make(self.me, "guide", {"text": guide_text(i)}) for i in range(3)])
        self.src.add(it.make(self.me.for_game("b" * 16), "game", record(lobby="b" * 16)))

    def tearDown(self):
        self.dir.cleanup()

    def test_pull_fetches_only_what_is_missing(self):
        peer = FakePeer(self.src)
        self.assertEqual(sync.pull(self.dst, peer)["new"], 4)
        self.assertEqual(self.dst.buckets(), self.src.buckets())
        self.assertEqual(sync.pull(self.dst, peer), {})  # unchanged buckets are skipped
        self.src.add(it.make(self.me, "guide", {"text": guide_text(7)}))
        self.assertEqual(sync.pull(self.dst, peer)["new"], 1)
        self.assertEqual((peer.fetched, peer.listed), (5, 5))  # of the grown bucket, only what is new was listed
        self.assertEqual(sync.learn_peers(self.dst, peer), ["https://other.test"])  # public https nodes only
        self.assertEqual([(p["url"], p["auto"]) for p in self.dst.peers()],
                         [("http://peer.test", False), ("https://other.test", True)])

    def test_a_pull_out_of_time_goes_on_the_next_time(self):
        class Slow(FakePeer):
            def spent(self):
                return self.fetched >= 4

        self.src.add_many([game() for _ in range(6)])
        with unittest.mock.patch.object(sync, "ITEMS_PER_CALL", 2):
            got = [sync.pull(self.dst, Slow(self.src)).get("new", 0) for _ in range(4)]
        self.assertEqual((got, self.dst.buckets()), ([4, 4, 2, 0], self.src.buckets()))

    def test_a_peer_with_a_new_database_lists_all(self):
        """A cursor is good for the file it came from: after a peer started over, everything is listed."""
        peer = FakePeer(self.src)
        sync.pull(self.dst, peer)
        peer.store = ItemStore(Path(self.dir.name) / "again.sqlite")
        peer.store.add_many(self.src.packed())
        peer.store.add(it.make(self.me, "guide", {"text": guide_text(7)}))
        peer.listed = 0
        self.assertEqual(sync.pull(self.dst, peer), {"new": 1})
        self.assertEqual(peer.listed, 4)  # the guides' bucket, all of it
        peer.store.close()

    def test_a_new_card_table_asks_again(self):
        """What was invalid by the old card table (a hero it did not know) is listed again with a new one."""
        with unittest.mock.patch.object(it, "_is_hero", lambda c: False):
            self.assertEqual(sync.pull(self.dst, FakePeer(self.src)), {"new": 3, "invalid": 1})
            self.assertEqual(sync.pull(self.dst, FakePeer(self.src)), {})
        self.assertEqual(sync.pull(self.dst, FakePeer(self.src)), {})
        self.dst.db.execute("UPDATE meta SET value = 'older' WHERE key = 'rules'")
        self.dst.db.commit()
        self.dst.close()
        self.dst = ItemStore(self.dst.path)
        self.assertEqual(sync.pull(self.dst, FakePeer(self.src)), {"new": 1})

    def test_stores_holding_different_games_converge(self):
        self.src.add_many([game() for _ in range(6)])
        self.dst.add_many([game() for _ in range(6)])
        a, b = FakePeer(self.src, "http://a.test"), FakePeer(self.dst, "http://b.test")
        sync.pull(self.dst, a)
        sync.pull(self.src, b)
        self.assertEqual(self.dst.buckets(), self.src.buckets())
        self.assertEqual(self.src.totals()["games"], 13)
        self.assertEqual((sync.pull(self.dst, a), sync.pull(self.src, b)), ({}, {}))
        self.assertEqual(a.fetched + b.fetched, 6 + 4 + 6)

    def test_found_nodes_that_stay_down_are_forgotten(self):
        self.dst.add_peer("https://mine.test")
        self.dst.add_peer("https://found.test", auto=True)
        self.dst.peer_checked("https://found.test", "URLError: down")
        self.dst.peer_checked("https://mine.test", "URLError: down")
        self.assertEqual(self.dst.prune_peers(date.today() + timedelta(days=st.PEER_DAYS - 1)), [])
        self.assertEqual(self.dst.prune_peers(date.today() + timedelta(days=st.PEER_DAYS + 1)), ["https://found.test"])
        self.assertEqual([p["url"] for p in self.dst.peers()], ["https://mine.test"])  # the owner's stay

    def test_altered_items_are_refused(self):
        peer = FakePeer(self.src)
        peer.tamper = True
        got = sync.pull(self.dst, peer)
        self.assertEqual((got["invalid"], self.dst.totals()["guides"]), (3, 0))

    def test_bundle_round_trip(self):
        path = Path(self.dir.name) / "all.items"
        self.assertEqual(sync.export_bundle(self.src, path), 4)
        self.assertEqual(sync.import_bundle(self.dst, path)["new"], 4)
        self.assertEqual(self.dst.buckets(), self.src.buckets())


class SampleTest(unittest.TestCase):
    """An overlay keeps every guide but only SAMPLE_DAYS days of games, and of a busy day the games
    below the day's share, which every overlay works out the same way from the same games."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.node, self.node2 = ItemStore(d / "node.sqlite"), ItemStore(d / "node2.sqlite")
        self.overlay = OverlayStore(d / "overlay.sqlite")
        self.saved = st.SAMPLE_GAMES
        st.SAMPLE_GAMES = 6  # two games in slot 0 make a day busy: share 2 (slots 0 and 1)
        self.today = date.today().isoformat()
        old = (date.today() - timedelta(days=st.SAMPLE_DAYS + 2)).isoformat()
        self.games = {t: game(t) for t in ("00", "10", "20", "01", "a7")}
        self.games["00b"] = game("00")
        self.games["old"] = game("00", day=old)
        self.node.add_many(self.games.values())
        self.node.add(it.make(it.Identity.new(), "guide", {"text": GUIDE}))

    def tearDown(self):
        st.SAMPLE_GAMES = self.saved
        for s in (self.node, self.node2, self.overlay):
            s.close()
        self.dir.cleanup()

    def ids(self, *names) -> set:
        return {it.check(self.games[n]).short for n in names}

    def held(self, store) -> set:
        return held(store, "game")

    def test_overlay_fetches_only_its_sample(self):
        peer = FakePeer(self.node)
        self.assertEqual(self.overlay.share(self.today), 256)
        sync.pull(self.overlay, peer)
        self.assertEqual(self.overlay.share(self.today), 2)
        self.assertEqual(self.held(self.overlay), self.ids("00", "00b", "10"))
        self.assertEqual(peer.fetched, 4)  # those three and the guide: nothing to throw away
        self.assertEqual(self.overlay.totals()["guides"], 1)
        self.assertEqual(sync.pull(self.overlay, peer), {})
        self.assertEqual(len(self.held(self.node)), 7)  # the node keeps them all

        self.games["00c"], self.games["00d"] = game("00"), game("00")  # busier: share 1
        self.node.add_many([self.games["00c"], self.games["00d"]])
        self.assertEqual(sync.pull(self.overlay, peer)["new"], 2)
        self.assertEqual(self.overlay.prune(), 1)
        held = self.held(self.overlay)
        self.assertEqual(held, self.ids("00", "00b", "00c", "00d"))

        other = OverlayStore(Path(self.dir.name) / "other.sqlite")  # the same games, another way round
        self.node2.add_many(reversed(list(self.node.packed())))
        sync.pull(other, FakePeer(self.node2, "http://two.test"))
        other.prune()
        self.assertEqual(self.held(other), held)
        self.assertEqual(other.buckets(), self.overlay.buckets())
        other.close()

    def test_own_games_stay_until_sent(self):
        mine = [game("00"), game("a7"), game("00", day=(date.today() - timedelta(days=st.SAMPLE_DAYS + 2)).isoformat())]
        self.overlay.add_many(mine)
        self.assertEqual(self.overlay.totals()["games"], 3)  # our own: kept whatever the sample
        sync.pull(self.overlay, FakePeer(self.node))
        self.assertEqual(self.overlay.share(self.today), 2)
        self.assertEqual(self.overlay.prune(), 0)
        self.assertEqual(sync.push(self.overlay, FakePeer(self.node2, "http://node.test")), {"new": 3})
        self.assertEqual(self.overlay.unpushed("http://node.test"), [])
        self.assertEqual(self.overlay.prune(), 2)  # sent: one is out of the sample, one out of the window
        self.assertEqual(self.held(self.overlay), self.ids("00", "00b", "10") | {it.check(mine[0]).short})


    def test_ratings_read_a_smaller_share(self):
        """The guide ratings read the games below the day's RATE_GAMES share, and only of the
        SAMPLE_DAYS days up to the newest game: the node and the overlays holding them read the same."""
        with unittest.mock.patch.object(st, "RATE_GAMES", 3):  # two games in slot 0: share 1 (slot 0)
            rated = {r["lobby"] for r in self.node.records()}
            self.assertEqual(rated, {self.games[n]["b"]["lobby"] for n in ("00", "00b")})
            sync.pull(self.overlay, FakePeer(self.node))
            self.assertEqual({r["lobby"] for r in self.overlay.records()}, rated)


class OverlaySyncTest(unittest.TestCase):
    """The overlay signs its finished games, sends them, and writes the community outputs from its
    own copy of the commons."""

    @unittest.mock.patch.object(st, "SAMPLE_DAYS", st.GAME_DAYS)  # the fixture games are of a fixed day
    def test_round(self):
        _, events = replay()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            games = Store(d / "games.sqlite")
            for e in events:
                if isinstance(e, ev.GameEnded):
                    games.record(e.game)
            row = games.unshared()[0]
            (d / LOGS_DIR).mkdir()
            with gzip.open(FIXTURE) as f:  # a kept log: anonymized GameState lines
                (d / LOGS_DIR / "kept.log.xz").write_bytes(lzma.compress(f.read(), preset=0))
            node = ItemStore(d / "node.sqlite")
            node.add(it.make(it.Identity.new(), "guide", {"text": GUIDE}))
            commons, ident = OverlayStore(d / "commons.sqlite"), it.Identity.load(d / "identity.json")
            s = Sync(d, lambda: ["http://node.test"], d / "community_stats.json", lambda: True, d / "社区",
                     GuideBook(d / "guides", ratings_path=d / "ratings.json"), log=lambda m: None)
            peer = FakePeer(node, "http://node.test")
            real = sync.Peer
            sync.Peer = lambda url, **kw: peer
            try:
                s.round(games, commons, ident, now=time.time())
            finally:
                sync.Peer = real
            self.assertEqual(node.totals()["games"], 2)  # both fixture games reached the node
            self.assertEqual(commons.totals()["games"], 2)
            self.assertEqual(games.unshared(), [])
            authors = signers(node, "game")
            self.assertEqual(len(authors), 2)  # one key per game
            self.assertNotIn(ident.public, authors)
            # each game's decision trace, signed with the same one-time key as its record
            self.assertEqual(signers(node, "trace"), authors)
            self.assertEqual(list(unshared_traces(games, d / LOGS_DIR)), [])  # the log is done with
            self.assertEqual(held(commons, "trace"), set())  # only the trainer's: once sent, not kept here too
            self.assertEqual([p.name for p in (d / "社区").glob("*.txt")], [node.guides()[0]["id"] + ".txt"])
            self.assertIn("社区统计 2 局", (d / "community_stats.json").read_text(encoding="utf-8"))
            self.assertEqual(game_item(ident, row), game_item(ident, row))  # signing again gives the same item
            games.close()


class OverlayPeersTest(unittest.TestCase):
    """Which nodes an overlay pulls from (spread over the nodes it learned of) and sends to (only
    the nodes in config.json)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.nodes, self.tried = {}, []
        for name in ("listed", "a", "b"):
            store = ItemStore(d / f"{name}.sqlite")
            store.add(it.make(it.Identity.new(), "guide", {"text": guide_text(len(self.nodes))}))
            self.nodes[f"https://{name}.test"] = FakePeer(store, f"https://{name}.test")
        self.commons = OverlayStore(d / "commons.sqlite")
        self.commons.add(it.make(it.Identity.new(), "guide", {"text": guide_text(9)}))  # our own: to send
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
            self.nodes[url] = FakePeer(ItemStore(Path(self.dir.name) / "empty.sqlite"), url)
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
        for p in self.nodes.values():
            p.info = lambda: {"peers": []}
        now = time.time()
        self.sync._listed_at = now  # the listed node answered a moment ago
        self.sync.exchange(self.commons, now)
        (first,) = self.pulls()
        self.assertIn(first, ("https://a.test", "https://b.test"))
        self.assertEqual(self.nodes["https://listed.test"].store.totals()["guides"], 2)  # our item went there
        self.assertEqual(self.nodes[first].store.totals()["guides"], 1)  # and nowhere else
        self.assertEqual(self.commons.totals()["guides"], 2)  # what the learned node has came down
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
        old = (date.today() - timedelta(days=5)).isoformat()
        self.nodes["https://b.test"].store.close()
        self.nodes["https://b.test"].store = ItemStore(Path(self.dir.name) / "old.sqlite")
        self.nodes["https://b.test"].store.add(it.make(it.Identity.new(), "guide", {"text": guide_text(5)}, day=old))
        self.sync.exchange(self.commons, now)
        self.sync.exchange(self.commons, now + 1)
        self.assertEqual(self.pulls().get("https://listed.test"), 2)  # neither learned node would do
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

    def test_most_pulls_list_two_days(self):
        for p in self.nodes.values():
            p.info = lambda: {"peers": []}
        now = time.time()
        self.sync._listed_at = now
        self.sync.exchange(self.commons, now)
        late = (date.today() - timedelta(days=3)).isoformat()  # arrives late on both learned nodes
        for url in ("https://a.test", "https://b.test"):
            self.nodes[url].store.add(it.make(it.Identity.new(), "guide", {"text": guide_text(7)}, day=late))
        def got_late():
            return self.commons.db.execute("SELECT COUNT(*) FROM items WHERE day = ?", (late,)).fetchone()[0]
        self.sync.exchange(self.commons, now + 1)
        self.assertEqual(got_late(), 0)  # not listed yet
        self.sync.exchange(self.commons, now + WHOLE_EVERY)
        self.assertEqual(got_late(), 1)

    def test_tells_listed_nodes_of_the_others(self):
        """The nodes in config.json learn of each other and of the nodes the overlay learned:
        public https addresses that answered, once a day; a node picked at random is told nothing;
        with uploads off, nobody is told anything."""
        self.sync.enabled = lambda: True
        for p in self.nodes.values():
            p.info = lambda: {"peers": []}
        local = "http://127.0.0.1:8000"  # a player's own node on this machine: told, never told of
        self.nodes["https://x.test"] = FakePeer(ItemStore(Path(self.dir.name) / "x.sqlite"), "https://x.test")
        self.nodes[local] = FakePeer(ItemStore(Path(self.dir.name) / "local.sqlite"), local)
        self.nodes["https://x.test"].info = self.nodes[local].info = lambda: {"peers": []}
        self.sync._nodes = lambda: ["https://listed.test", "https://x.test", local]
        self.commons.add_peer("https://nas.local")  # not a public address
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
        self.sync.round(games, self.commons, it.Identity.new(), now=time.time())
        self.assertEqual(self.tried, [])
        games.close()


if __name__ == "__main__":
    unittest.main()
