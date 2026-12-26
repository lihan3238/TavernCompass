"""Community node: signed items pushed by overlays, statistics, guides and their revisions,
likes, the web app's data and pages, replication between nodes. Run from the repository root:
PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node"""
import contextlib
import gzip
import http.server
import importlib
import importlib.util
import io
import json
import socket
import sqlite3
import threading
import time
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "node")]
os.environ["COMPASSNODE_NO_PULL"] = "1"  # tests pull by hand
os.environ["COMPASSNODE_PEERS"] = ""  # not the public node

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from taverncompass import events as ev  # noqa: E402
from compassnode import peers as finder_module  # noqa: E402
from taverncompass.commons import items as it  # noqa: E402
from taverncompass.commons import sync  # noqa: E402
from taverncompass.commons.sync import API  # noqa: E402
from taverncompass.events import base_hero_id  # noqa: E402
from taverncompass.gamelog import lobby_id  # noqa: E402
from taverncompass.share import game_record  # noqa: E402
from taverncompass.store import Store  # noqa: E402
from tests.helpers import replay  # noqa: E402

GUIDE = """流派：机械圣盾
赛季：37.2
种族：机械
核心：拔线机、偏折机器人、明光生成机、防御机械体
要点：保圣盾
"""


def records():
    """Anonymous records of the two fixture games, as the overlay would send them."""
    _, events = replay()
    with tempfile.TemporaryDirectory() as d:
        store = Store(Path(d) / "g.sqlite")
        for g in [e.game for e in events if isinstance(e, ev.GameEnded)]:
            store.record(g)
        out = [game_record(r) for r in store.unshared()]
        store.close()
    return out


def node(path):
    """A node of its own: a separate instance of the app module on its own database. Its results
    are made again whenever the data changes (a running node keeps them FRESH seconds)."""
    os.environ["COMPASSNODE_DB"] = str(path)
    spec = importlib.util.find_spec("compassnode.app")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.db.fresh_for = 0
    return mod


def publish(client, text=GUIDE, author="测试", license="CC0 1.0"):
    r = client.post("/api/v3/web/guides", json={"author": author, "text": text, "license": license, "agree": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def post_items(client, items):
    return client.post("/api/v3/items", content=it.joined(map(it.pack, items)))


def like(client, gid):
    return client.post(f"/api/v3/web/guides/{gid}/like", json={})


def guide(client, gid):
    return client.get(f"/api/v3/web/guides/{gid}").json()


def listed(client, status="active"):
    """The guides on the page's list with this status (None: all), as it orders them."""
    return [g for g in client.get("/api/v3/web/guides").json()["guides"] if status in (None, g["status"])]


class ClientPeer(sync.Peer):
    """A node reached through a test client instead of the network."""

    def __init__(self, client, url):
        super().__init__(url)
        self.client = client

    def _call(self, path, body=None):
        r = (self.client.get(API + path) if body is None else self.client.post(API + path, content=body)
             if isinstance(body, bytes) else self.client.post(API + path, json=body))
        r.raise_for_status()
        return r.content if r.headers["content-type"] == sync.PACKED else r.json()


@contextlib.contextmanager
def running(app):
    """An ASGI app served over HTTP on a free local port; yields the port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    try:
        yield port
    finally:
        server.should_exit = True


class LowWork(unittest.TestCase):
    def setUp(self):
        self._difficulty = dict(it.DIFFICULTY)
        it.DIFFICULTY.update(dict.fromkeys(it.KINDS, 4))

    def tearDown(self):
        it.DIFFICULTY.update(self._difficulty)


class NodeTest(LowWork):
    @classmethod
    def setUpClass(cls):
        cls.records = records()

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.app = node(Path(self.tmp.name) / "s.sqlite")
        self.client = TestClient(self.app.app)

    def tearDown(self):
        self.app.db.close()
        self.tmp.cleanup()
        super().tearDown()

    def items(self, player=None):
        """The fixture games as one player's overlay signs them (a key per game)."""
        player = player or it.Identity.new()
        return [it.make(player.for_game(r["lobby"]), "game", r, day=r["day"]) for r in self.records]

    def push(self, items, client=None):
        return post_items(client or self.client, items)

    def test_health(self):
        r = self.client.get("/healthz")
        self.assertEqual((r.status_code, r.headers["cache-control"], set(r.json())), (200, "no-store", {"version"}))

    def test_release_mirror(self):
        from unittest import mock
        from taverncompass import update
        from tests.test_update import KEY, full_zip, manifest, release_zip

        def release(v):
            data, full = release_zip(v), full_zip(v, "3.14.11-abc")
            return {"latest.json": json.dumps(manifest(v, data, full=full, rid="3.14.11-abc")).encode(),
                    f"TavernCompass-{v}-update.zip": data, f"TavernCompass-{v}.zip": full}
        upstream = release("20261217.0100")
        fetched = []

        def fetch(url, limit, v):
            fetched.append(url.rsplit("/", 1)[1])
            return upstream[url.rsplit("/", 1)[1]]
        self.assertEqual(self.client.get("/api/v2/release/latest.json").status_code, 404)
        with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
            self.assertEqual(self.app.mirror.refresh(), "20261217.0100")
            self.assertIsNone(self.app.mirror.refresh())  # already here
            self.assertEqual(fetched.count("TavernCompass-20261217.0100.zip"), 1)
            for name, data in upstream.items():  # the manifest, the update and the full download for new players
                r = self.client.get(f"/api/v2/release/{name}")
                self.assertEqual(r.content, data)
                self.assertEqual(r.headers["cache-control"],  # a zip's name has the version: it never changes
                                 self.app.MANIFEST if name == "latest.json" else self.app.FOREVER)
            (self.app.mirror.dir / "TavernCompass-20261217.0100.zip").unlink()  # mirrored before there was one
            self.assertEqual(self.app.mirror.refresh(), "20261217.0100")
            upstream = release("20261218.0100")
            self.assertEqual(self.app.mirror.refresh(), "20261218.0100")
        self.assertEqual(sorted(p.name for p in self.app.mirror.dir.iterdir()),
                         ["TavernCompass-20261218.0100-update.zip", "TavernCompass-20261218.0100.zip", "latest.json"])
        self.assertEqual(self.client.get("/api/v2/release/TavernCompass-20261217.0100.zip").status_code, 404)
        self.assertEqual(self.client.get("/api/v2/release/app.py").status_code, 404)

    def test_version_checks(self):
        """Overlays asking for the newest release are counted by day and version, nobody else is."""
        from taverncompass import update
        db, today = self.app.db, date.today()
        manifest = Path(self.app.DB_PATH).parent / "manifest.json"
        manifest.write_text("{}")

        def ask(agent, name="latest.json"):
            self.assertEqual(self.client.get(f"/api/v2/release/{name}", headers={"User-Agent": agent}).status_code, 200)
        with mock.patch.object(self.app.mirror, "file", lambda name: manifest), running(self.app.app) as port:
            update.fetch(f"http://127.0.0.1:{port}/api/v2/release/latest.json", 100, "20261224.1942")  # as the overlay asks
            ask("TavernCompass/20261224.1942")
            ask("TavernCompass/20261223.1125")
            ask("TavernCompass/0")  # a source download
            ask("TavernCompass/20261224.1942", "TavernCompass-20261224.1942.zip")  # the download that follows
            for agent in ("TavernCompass/2", "TavernCompass/node", "Mozilla/5.0", "TavernCompass/20261224.1942 x"):
                ask(agent)
            day = today.isoformat()
            counted = [(day, "20261224.1942", 2), (day, "20261223.1125", 1), (day, "0", 1)]
            self.assertEqual(db.version_checks(1), counted)
            with mock.patch.object(db, "count_check", side_effect=sqlite3.OperationalError("database is locked")):
                ask("TavernCompass/20261224.1942")  # served all the same
        with mock.patch("compassnode.db.DAY_VERSIONS", 3):
            db.count_check("20990101.0000")  # made up, one too many
            db.count_check("0")
        self.assertEqual(db.version_checks(1), counted[:2] + [(day, "0", 2)])
        db.count_check("20261218.1717", today - timedelta(days=1))
        db.count_check("20261218.1717", today - timedelta(days=200))
        self.assertEqual(len(db.version_checks(1)), 3)
        self.assertEqual(db.version_checks(2)[-1], ((today - timedelta(days=1)).isoformat(), "20261218.1717", 1))
        db.prune()
        self.assertEqual(len(db.version_checks(365)), 4)

    def test_cache_headers(self):
        """Public reads may be kept FRESH seconds by browsers and CDNs; what depends on the visitor
        or changes something is never kept."""
        gid = publish(self.client)
        for path in ["/api/v3/node", "/api/v3/buckets", "/api/v3/web/site", "/api/v3/web/guides", "/api/v3/web/heroes",
                     f"/api/v3/web/guides/{gid}/draft", "/api/v3/web/cards", "/", f"/guides/{gid}"]:
            self.assertEqual(self.client.get(path).headers["cache-control"], self.app.SHORT, path)
        self.assertEqual(self.client.get(f"/api/v3/web/guides/{gid}").headers["cache-control"], self.app.PRIVATE)  # "liked"
        for r in [self.push([]), like(self.client, gid), self.client.get("/api/v3/web/guides/ffffffffffff"),
                  self.client.get("/guides/ffffffffffff")]:
            self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/api/v3/node").headers["accept-encoding"], "gzip")  # RFC 7694

    def test_gzip_bodies(self):
        """Overlays and nodes send large bodies compressed once the node has said it takes them."""
        self.push(self.items())
        listing = self.client.get("/api/v3/buckets").json()["buckets"]
        body = gzip.compress(json.dumps({"buckets": dict.fromkeys(listing, "")}).encode())
        r = self.client.post("/api/v3/ids", content=body,
                             headers={"content-type": "application/json", "content-encoding": "gzip"})
        self.assertEqual({k: len(v) // it.SHORT for k, v in r.json()["buckets"].items()}, {k: n for k, (n, _) in listing.items()})
        for path, limit in {"/api/v3/items": self.app.MAX_PUSH, "/api/v3/ids": self.app.MAX_JSON,
                            "/api/v3/web/check": self.app.MAX_JSON}.items():
            bomb = gzip.compress(b"[" + b" " * (limit + 10) + b"]")
            r = self.client.post(path, content=bomb, headers={"content-encoding": "gzip"})
            self.assertEqual(r.status_code, 413, path)
        for body in (b"{", b"[]", b"\xff", b"[" * 5000):  # not JSON, or no object
            self.assertEqual(self.client.post("/api/v3/ids", content=body).status_code, 422)
        sent = []

        class Answer(io.BytesIO):
            headers = {"Accept-Encoding": "gzip"}

        class Opener:
            def open(self, req, timeout):
                sent.append(req)
                return Answer(b'{"cursor": "", "buckets": {}, "new": 2}')

        peer = sync.Peer("http://node")
        with mock.patch.object(sync, "_OPENER", Opener()):
            peer.info()  # the node says it takes gzip bodies
            peer.ids(dict.fromkeys((f"game/2026-12-{d}/{x}" for d in (15, 16) for x in "0123456789abcdef"), "0123abcd:123"))
            packed = [it.pack(i) for i in self.items()]
            peer.push(packed)
        self.assertEqual([r.get_header("Content-encoding") for r in sent], [None, "gzip", None])  # items are as they are
        self.assertEqual(len(json.loads(gzip.decompress(sent[1].data))["buckets"]), 32)
        self.assertEqual(it.split(sent[2].data), packed)

    def test_results_stand_a_while_on_a_busy_node(self):
        """A running node makes its statistics again at most every FRESH seconds, however often
        items arrive; what a visitor does on its pages shows at once."""
        self.app.db.fresh_for = self.app.FRESH
        self.assertEqual(self.client.get("/api/v3/node").json()["games"], 0)
        self.push(self.items())
        self.assertEqual(self.client.get("/api/v3/node").json()["games"], 0)
        gid = publish(self.client)
        self.assertEqual(guide(self.client, gid)["id"], gid)
        self.assertEqual(self.client.get("/api/v3/node").json()["games"], 2)

    def test_a_guide_from_the_shell_shows(self):
        """`python -m compassnode import` writes from another process: the list is made again from the guides
        as they are then, not from the parsed ones of before (a list called up to date without the guide)."""
        db = self.app.db
        db.fresh_for = self.app.FRESH
        self.assertEqual(db.guides(), [])
        shell = type(db)(Path(self.tmp.name) / "s.sqlite")
        shell.import_guides("测试", "许可：CC0 1.0\n" + GUIDE)
        shell.close()
        for name, (state, at, *rest) in list(db._cache.items()):
            db._cache[name] = (state, at - 3600, *rest)  # an hour later
        db.guides()  # this visitor still sees the old list; it is made again meanwhile
        for _ in range(100):
            if db.guides():
                break
            time.sleep(0.02)
        self.assertEqual([g["name"] for g in db.guides()], ["机械圣盾"])

    def test_trace_policy(self):
        """keep: traces like games; relay: RELAY_DAYS of them; drop: none. The node says which."""
        from datetime import date, timedelta
        db = self.app.db
        today = date.today()

        def trace(days_ago):
            lobby, day = "%016x" % days_ago, (today - timedelta(days=days_ago)).isoformat()
            return it.make(it.Identity.new().for_game(lobby), "trace", {"lobby": lobby, "trace": {"v": it.TRACE_FROM}}, day=day)

        self.assertEqual(self.push([trace(0), trace(30)]).json()["new"], 2)
        db.traces = "relay"
        self.assertEqual(self.push([trace(1), trace(31)]).json()["new"], 1)  # older than RELAY_DAYS: not taken
        self.assertEqual(db.prune(), 1)  # the one from 30 days ago
        self.assertEqual(sorted(k.rsplit("/", 1)[0] for k in db.buckets() if k.startswith("trace/")),
                         [f"trace/{today - timedelta(days=1)}", f"trace/{today}"])
        self.assertEqual(self.client.get("/api/v3/node").json()["traces"], "relay")
        db.traces = "drop"
        self.assertEqual(self.push([trace(2)]).json()["new"], 0)
        self.assertEqual(db.prune(), 2)
        self.assertFalse(db.keeps("trace", today.isoformat()))  # not fetched from peers either
        self.assertEqual(db.totals()["items"], 0)

    def test_record_is_anonymous(self):
        r = self.records[0]
        self.assertEqual(r["lobby"], lobby_id("1474019145"))
        self.assertEqual((r["day"], r["place"], r["mode"]), ("2026-12-14", 8, "solo"))
        text = json.dumps(self.records, ensure_ascii=False)
        for secret in ("1474019145", "1503672337", "Player", "#"):  # seeds, names, BattleTags
            self.assertNotIn(secret, text)
        self.assertEqual(len(r["lobby_heroes"]), 7)
        self.assertEqual(len(r["hero_options"]), 4)

    def test_push_and_hero_stats(self):
        mine = self.items()
        r = self.push(mine)
        self.assertEqual((r.status_code, r.json()["new"]), (201, 2))
        self.assertEqual(self.push(mine).json()["known"], 2)
        # a second player in the same lobby sends the same game result: it counts once
        self.assertEqual(self.push(self.items()[:1]).json()["new"], 1)
        s = self.app.db.stats_file()
        heroes = s["heroes"]
        for hero, place in {self.records[0]["hero"]: 8.0, self.records[1]["hero"]: 1.0}.items():
            self.assertEqual(heroes[base_hero_id(hero)]["games"], 1)
            self.assertEqual(heroes[base_hero_id(hero)]["avg_place"], place)
        self.assertIn("社区统计 2 局", s["source"])
        # every player of both lobbies has a place, of those still playing at the end one of what is left
        self.assertEqual(sum(h["games"] for h in heroes.values()), 16)
        self.assertEqual(round(sum(h["avg_place"] * h["games"] for h in heroes.values() if h["games"])), 72)
        picked = heroes[base_hero_id(self.records[1]["hero"])]
        self.assertEqual((picked["pick_rate"], picked["offered"]), (1.0, 1))
        web = self.client.get("/api/v3/web/heroes").json()
        rows = {h["name"]: h for h in web["heroes"]}
        cookie = rows["厨师曲奇"]
        self.assertEqual((cookie["games"], cookie["avg_place"], cookie["places"]), (1, 1.0, [1, 0, 0, 0, 0, 0, 0, 0]))
        lo, hi = cookie["interval"]
        self.assertTrue(lo < 1.0 < hi)  # one game says little: the interval is wide
        self.assertEqual(web["games"], 2)
        self.assertEqual(self.client.get("/api/v3/web/site").json()["totals"]["games"], 2)

    def test_bad_items(self):
        good = self.items()[0]
        me = it.Identity.new()
        bad = [dict(good, b={**good["b"], "place": 1}),  # changed after signing
               {"h": good["h"], "b": good["b"], "s": "0" * 128}]
        for change in ({"place": 9}, {"hero": "NOPE"}, {"lobby": "1474019145"}, {"build": "x"}):
            try:
                bad.append(it.make(me, "game", {**self.records[0], **change}, day=self.records[0]["day"]))
                self.fail(change)
            except it.Rejected:
                pass
        packed = it.pack(good)
        long = it.pack(dict(good, b={**good["b"], "comp": "x" * it.MAX_BODY["game"]}))
        junk = [b"not an item", packed[:-9], bytes([99]) + packed[1:], long]
        r = self.client.post("/api/v3/items", content=it.joined([*map(it.pack, bad), *junk])).json()
        self.assertEqual((r["new"], r["invalid"]), (0, 6))
        self.assertEqual(len(r["errors"]), 6)
        self.assertEqual(self.client.post("/api/v3/items", content=it.joined([packed])[:-1]).status_code, 422)  # cut short
        self.assertEqual(self.client.post("/api/v3/items", content=it.joined([packed] * (self.app.MAX_IDS + 1))).status_code,
                         422)

    def test_guides_publish_like_rank(self):
        gid = publish(self.client)
        g = guide(self.client, gid)
        self.assertEqual((g["name"], g["likes"], g["liked"], g["author"], g["license"]),
                         ("机械圣盾", 0, False, "测试", "CC0 1.0"))
        self.assertEqual(g["core"][0], ["拔线机", 1])  # by tier
        self.assertEqual(len(g["key"]), 8)  # keys are shown short
        self.assertEqual(like(self.client, gid).json(), {"likes": 1, "liked": True})
        self.assertEqual(like(self.client, gid).json()["likes"], 1)  # once per visitor
        self.assertTrue(guide(self.client, gid)["liked"])
        self.assertFalse(guide(TestClient(self.app.app), gid)["liked"])  # another visitor
        text = self.client.get(f"/guides/{gid}.txt").text
        self.assertTrue(text.startswith("作者：测试\n许可：CC0 1.0\n流派：机械圣盾"))  # author and license travel in it
        from taverncompass.guides import parse
        self.assertEqual(parse(text)[0].id, gid)  # its name is its text's hash, the same everywhere
        g = listed(self.client)[0]
        self.assertEqual((g["name"], g["likes"]), ("机械圣盾", 1))
        # game 2 ended on a mech board holding these core cards: it counts for the guide
        self.push(self.items())
        self.push(self.items())  # a second player sends the same games
        g = listed(self.client)[0]
        self.assertEqual((g["final_games"], g["final_avg"]), (1, 1.0))
        self.assertGreaterEqual(g["games"], 1)  # followed it at a landmark turn
        self.assertIsNone(g["tier"])  # far too few games for a tier
        self.assertEqual(sum(g["places"]), g["games"])  # its followers' places
        self.assertEqual(g["tribes"], [{"key": "MECHANICAL", "zh": "机械"}])  # what the page filters by

    def test_ratings_by_turn_add_up(self):
        """The detail page splits a guide's rating by landmark turn: the parts give back the rating."""
        from taverncompass import ratings
        gid = publish(self.client)
        self.push(self.items())
        g = guide(self.client, gid)
        self.assertEqual([r["turn"] for r in g["turns"]], list(ratings.LANDMARKS))
        self.assertGreaterEqual(g["games"], 1)
        self.assertEqual(sum(r["games"] for r in g["turns"]), g["games"])
        turns = next(x for x in self.app.db.guides() if x["id"] == gid)["turns"]
        sw, swr = sum(t[1] for t in turns.values()), sum(t[3] for t in turns.values())
        self.assertAlmostEqual(swr / (sw + ratings.PRIOR), g["delta"], places=3)
        final = next(x for x in self.app.db.guides() if x["id"] == gid)["final_places"]
        self.assertEqual(sum(final), g["final_games"])
        self.assertEqual(final[0], 1)  # game 2 completed it and won
        for r in g["turns"]:
            if r["games"]:
                lo, hi = r["interval"]
                self.assertTrue(lo <= r["mean"] <= hi)

    def test_guide_rules(self):
        cases = [({"author": "x", "text": GUIDE, "license": "CC0 1.0"}, "请确认"),
                 ({"author": "x", "text": GUIDE, "license": "CC0 1.0", "agree": "yes"}, "请确认"),  # true, not truthy
                 ({"author": "", "text": GUIDE, "license": "CC0 1.0", "agree": True}, "作者"),
                 ({"author": "x", "text": GUIDE, "license": "随便", "agree": True}, "许可"),
                 ({"author": "x", "text": GUIDE.replace("拔线机", "不存在的卡"), "license": "CC0 1.0", "agree": True},
                  "不存在的卡"),
                 ({"author": "x", "text": GUIDE + "\n" + GUIDE.replace("机械圣盾", "二"), "license": "CC0 1.0",
                   "agree": True}, "一个流派")]
        for data, msg in cases:
            r = self.client.post("/api/v3/web/guides", json=data)
            self.assertEqual(r.status_code, 422, msg)
            self.assertIn(msg, r.json()["error"])
        publish(self.client)
        r = self.client.post("/api/v3/web/guides",
                             json={"author": "测试", "text": GUIDE, "license": "CC0 1.0", "agree": True})
        self.assertIn("一模一样", r.json()["error"])
        # another site's plain form cannot post for a visitor: only JSON is taken
        form = {"author": "x", "text": GUIDE, "license": "CC0 1.0", "agree": "true"}
        self.assertEqual(self.client.post("/api/v3/web/guides", data=form).status_code, 415)
        gid = self.app.db.guides()[0]["id"]
        self.assertEqual(self.client.post(f"/api/v3/web/guides/{gid}/like", content=b"{}",
                                          headers={"content-type": "text/plain"}).status_code, 415)
        self.assertEqual(like(self.client, "nope").status_code, 404)

    def test_parallel_requests(self):
        """The app asks for several things at once; the store's one SQLite connection must not mix them up."""
        from concurrent.futures import ThreadPoolExecutor
        publish(self.client)
        self.push(self.items())
        paths = ["/api/v3/web/site", "/api/v3/web/heroes", "/api/v3/web/guides", "/api/v3/web/cards",
                 "/api/v3/node", "/api/v3/buckets"] * 8
        with ThreadPoolExecutor(12) as pool:
            codes = list(pool.map(lambda path: TestClient(self.app.app).get(path).status_code, paths))
        self.assertEqual(set(codes), {200})

    def test_pages_are_encoded_once(self):
        """What all visitors get alike has an ETag and is sent compressed; made again when its data changed."""
        self.push(self.items())
        r = self.client.get("/api/v3/web/heroes")
        self.assertEqual((r.headers["content-encoding"], r.headers["vary"]), ("gzip", "Accept-Encoding"))
        plain = self.client.get("/api/v3/web/heroes", headers={"accept-encoding": "identity"})
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(plain.json(), r.json())
        known = {"if-none-match": "W/" + r.headers["etag"]}  # a CDN makes a tag weak
        self.assertEqual(self.client.get("/api/v3/web/heroes", headers=known).status_code, 304)
        publish(self.client)  # no hero's business
        self.assertEqual(self.client.get("/api/v3/web/heroes", headers=known).status_code, 304)
        self.assertEqual(len(listed(self.client)), 1)
        self.push([it.make(it.Identity.new().for_game("ab" * 8), "game", {**self.records[0], "lobby": "ab" * 8},
                           day=self.records[0]["day"])])
        self.assertEqual(self.client.get("/api/v3/web/heroes", headers=known).status_code, 200)

    def test_connections_of_ended_threads_are_closed(self):
        """Requests run in threads that come and go; each has its own connection to the database."""
        import threading
        for _ in range(20):
            t = threading.Thread(target=self.app.db.cursor)
            t.start()
            t.join()
        self.assertLess(len(self.app.db._conns), 5)

    def test_who_sent_it(self):
        """The address a proxy names counts when the proxy is on this machine or network, not when a sender
        on the internet writes the header itself."""
        def key(peer, **headers):
            return self.app._client_key(mock.Mock(client=mock.Mock(host=peer), headers=headers))
        named = {"cf-connecting-ip": "8.8.4.4"}
        self.assertEqual(key("127.0.0.1", **named), key("8.8.4.4"))
        self.assertEqual(key("172.17.0.1", **{"x-forwarded-for": "1.1.1.1, 8.8.4.4"}), key("8.8.4.4"))
        self.assertEqual(key("9.9.9.9", **named), key("9.9.9.9"))

    def test_rate_limits(self):
        limits = dict(self.app.PER_ADDRESS_DAY)
        self.app.PER_ADDRESS_DAY.update(guide=2, like=1)
        try:
            gid = publish(self.client)
            publish(self.client, GUIDE.replace("机械圣盾", "二"))
            r = self.client.post("/api/v3/web/guides", json={"author": "x", "text": GUIDE.replace("机械圣盾", "三"),
                                                              "license": "CC0 1.0", "agree": True})
            self.assertEqual((r.status_code, r.json()["detail"]), (429, "今天发得太多了，明天再来"))
            self.assertEqual(like(self.client, gid).status_code, 200)
            self.assertEqual(like(TestClient(self.app.app), gid).status_code, 429)  # a new visitor, same address
            self.assertEqual(len(self.app.db.guides()), 2)
        finally:
            self.app.PER_ADDRESS_DAY.update(limits)

    def test_pages_are_the_app(self):
        """Every page path serves the app's shell; the app reads its data from /api/v3/web/."""
        gid = publish(self.client)
        shell = (Path(self.app.STATIC) / "index.html").read_text(encoding="utf-8")
        self.assertIn("/_app/immutable/", shell)
        for path in ["/", "/guides", "/guides?tribe=MECHANICAL", "/guides/new", f"/guides/new?base={gid}",
                     f"/guides/{gid}", "/cards", "/cards?tier=3", "/cards/偏折机器人", "/nodes"]:
            r = self.client.get(path)
            self.assertEqual((r.status_code, r.text), (200, shell), path)
            self.assertEqual(r.headers["cache-control"], self.app.SHORT)
        for path in ["/guides/ffffffffffff", "/cards/没有这张"]:  # the app shows its not-found page
            r = self.client.get(path)
            self.assertEqual((r.status_code, r.text), (404, shell), path)
        self.assertEqual(self.client.get("/guides/ffffffffffff.txt").status_code, 404)
        self.assertEqual([(r.status_code, r.text == shell) for r in map(self.client.get, ["/somewhere", "/api/v3/somewhere"])],
                         [(404, True), (404, False)])
        for path in ["/", "/guides", "/guides/new", "/cards", "/nodes", f"/guides/{gid}"]:  # what a page names is there
            for link in self.client.get(path).headers["link"].split(", "):
                url = link[1:link.index(">")]
                self.assertEqual(self.client.get(url).status_code, 404 if "release" in url else 200, url)
        asset = next((Path(self.app.STATIC) / "_app" / "immutable").rglob("*.js"))
        r = self.client.get("/" + asset.relative_to(self.app.STATIC).as_posix())
        self.assertEqual(r.status_code, 200)
        self.assertIn("immutable", r.headers["cache-control"])
        self.assertEqual(self.client.get("/favicon.svg").status_code, 200)
        self.assertNotIn("http", shell.replace("http-equiv", ""))  # nothing from another site

    def test_revisions_form_one_line(self):
        first = publish(self.client, author="甲")
        form = self.client.get(f"/api/v3/web/guides/{first}/draft").json()["text"]
        self.assertIn(f"基于：{first}", form)
        self.assertNotIn("作者：甲", form)  # the reviser signs their own
        self.assertNotIn("许可", form)
        better = publish(self.client, GUIDE.replace("要点：保圣盾", "要点：保圣盾，先拿偏折") + f"基于：{first}\n", author="乙")
        # same core, no games: the revision stands in for what it revises
        self.assertEqual([g["id"] for g in listed(self.client)], [better])
        lines = {g["id"]: g for g in self.app.db.guides()}
        self.assertEqual((lines[first]["status"], lines[first]["reason"], lines[first]["by"]), ("retired", "better", better))
        self.assertEqual((lines[better]["root"], lines[better]["versions"], lines[better]["parent"]), (first, 2, first))
        g = guide(self.client, better)
        self.assertEqual(g["parent"], {"id": first, "name": "机械圣盾", "author": "甲"})
        self.assertEqual((g["versions"], [v["id"] for v in g["line"]]), (2, [first, better]))  # oldest first
        self.assertEqual(g["line"][1]["parent"], first)
        self.assertEqual(guide(self.client, first)["line"], g["line"])  # one line
        self.assertEqual([(v["status"], v["why"]) for v in g["line"]], [("retired", "同类有更好的版本"), ("active", "")])
        self.assertEqual(guide(self.client, first)["by"], {"id": better, "name": "机械圣盾", "author": "乙"})
        like(self.client, first)  # likes do not overrule a revision
        self.assertEqual([g["id"] for g in listed(self.client)], [better])
        self.assertEqual([(g["id"], g["likes"], g["seq"] > 1) for g in listed(self.client, None)],
                         [(better, 0, True), (first, 1, False)])

    def test_owner_imports_a_whole_file(self):
        many = "作者：甲\n许可：CC0 1.0\n\n" + "".join(GUIDE.replace("机械圣盾", f"变体{i}") for i in range(12))
        many += "流派：只有一张\n核心：拔线机\n"
        out = self.app.db.import_guides("匿名", many)
        self.assertEqual([n for n, _ in out], [f"变体{i}" for i in range(12)] + ["只有一张"])
        self.assertTrue(all(len(r) == 12 for _, r in out[:12]))
        self.assertIn("至少", out[12][1])
        self.assertIn("许可：CC0 1.0", self.client.get(f"/guides/{out[0][1]}.txt").text)  # the file's lines go with each
        self.assertEqual({x["license"] for x in self.app.db.guides()}, {"CC0 1.0"})
        self.assertEqual({g["key"] for g in self.app.db.guides()}, {self.app.db.owner().public})

    def test_shell_changes_reach_the_running_node(self):
        from compassnode.db import Db
        self.assertEqual(listed(self.client), [])  # the node caches the list
        shell = Db(os.environ["COMPASSNODE_DB"])  # python -m compassnode import, another process
        gid = shell.import_guides("匿名", "许可：CC0 1.0\n" + GUIDE)[0][1]
        self.assertEqual(len(listed(self.client)), 1)
        shell.hide_guide(gid)
        self.assertEqual(listed(self.client), [])
        self.assertEqual(self.client.get("/api/v3/buckets").json()["buckets"], {})  # hidden: not passed on either
        shell.close()

    def test_gone_guide_is_retired(self):
        publish(self.client, GUIDE.replace("机械圣盾", "旧流派"), author="a")
        publish(self.client, GUIDE.replace("拔线机、", ""), author="b")
        db = self.app.db
        self.assertEqual([g["name"] for g in db.guides()], ["机械圣盾", "旧流派"])  # newer first otherwise
        import taverncompass.commons.store as st
        real = st.cards.pool
        try:  # a new season takes 拔线机 out of the pool
            st.cards.pool = lambda: [r for r in real() if r[1] != "拔线机"]
            db._cache.clear()
            gs = db.guides()
            self.assertEqual([(g["name"], g["status"], g["reason"]) for g in gs],
                             [("机械圣盾", "active", ""), ("旧流派", "retired", "gone")])
            self.assertEqual(gs[1]["gone"], ["拔线机"])
            self.assertEqual(guide(self.client, gs[1]["id"])["why"], "卡牌已退环境")
            self.assertEqual([g["name"] for g in listed(self.client)], ["机械圣盾"])
        finally:
            st.cards.pool = real
            db._cache.clear()

    def test_check_and_cards(self):
        d = self.client.post("/api/v3/web/check", json={"text": GUIDE, "author": "x", "license": "CC0 1.0"}).json()
        self.assertEqual((d["error"], d["name"], d["tribes"]), ("", "机械圣盾", ["机械"]))
        self.assertEqual(d["core"][0], ["拔线机", 1])
        self.assertEqual(d["completeness"], 30)  # core cards only: the rest is hinted
        self.assertEqual(len(d["hints"]), 4)
        odd = self.client.post("/api/v3/web/check", json={"text": "流派：甲\n核心：拔线机、偏折机器人\n", "author": "x",
                                                      "license": "CC0 1.0"}).json()
        self.assertEqual(odd["error"], "")  # a hint, not a refusal
        self.assertIn("没写的种族", odd["hints"][0])
        bad = self.client.post("/api/v3/web/check", json={"text": GUIDE.replace("拔线机", "拔线鸡"), "author": "x",
                                                      "license": "CC0 1.0"}).json()
        self.assertEqual(bad["unknown"], ["拔线鸡"])
        self.assertIn("对不上", bad["error"])
        self.assertEqual(self.client.get("/api/v3/web/cards").json(), {"boards": 0, "builds": [], "cards": []})
        publish(self.client)
        self.push(self.items())
        web = self.client.get("/api/v3/web/cards").json()
        self.assertEqual(web["boards"], 2)
        rows = {c["name"]: c for c in web["cards"]}
        self.assertEqual((rows["偏折机器人"]["boards"], rows["偏折机器人"]["places"][0]), (1, 1))
        one = self.client.get("/api/v3/web/cards/偏折机器人").json()
        self.assertEqual((one["tier"], one["tribes"]), (3, [{"key": "MECHANICAL", "zh": "机械"}]))
        self.assertTrue(one["together"])
        self.assertEqual([(g["name"], g["role"]) for g in one["guides"]], [("机械圣盾", "core")])  # the guide that uses it
        self.assertEqual(self.client.get("/api/v3/web/cards/没有这张").status_code, 404)
        pool = self.client.get("/api/v3/web/pool").json()
        self.assertIn(["偏折机器人", 3, ["机械"]], pool["cards"])
        self.assertIn("厨师曲奇", pool["heroes"])
        self.assertEqual(self.client.get("/api/v3/web/nodes").json()["peers"], [])


class ReplicationTest(LowWork):
    """Two nodes: B copies from A; what reaches B is checked again, and B passes it on."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.a = node(d / "a.sqlite")
        self.ca = TestClient(self.a.app)
        self.b = node(d / "b.sqlite")
        self.cb = TestClient(self.b.app)
        self.records = records()

    def tearDown(self):
        self.a.db.close()
        self.b.db.close()
        self.tmp.cleanup()
        super().tearDown()

    def test_pull_and_forget(self):
        player = it.Identity.new()
        post_items(self.ca, [it.make(player.for_game(r["lobby"]), "game", r, day=r["day"]) for r in self.records])
        gid = publish(self.ca)
        like(self.ca, gid)
        a = ClientPeer(self.ca, "http://a")
        got = sync.pull(self.b.db, a)
        self.assertEqual(got, {"new": 4})
        self.assertEqual(sync.pull(self.b.db, a), {})  # nothing new since
        self.assertEqual(self.b.db.stats_file()["source"], "社区统计 2 局")
        g = listed(self.cb)[0]
        self.assertEqual((g["id"], g["likes"], g["final_games"]), (gid, 1, 1))
        buckets = self.cb.get("/api/v3/buckets").json()["buckets"]
        self.assertEqual(buckets, self.ca.get("/api/v3/buckets").json()["buckets"])
        day = f"game/{self.records[0]['day']}"  # games: a day in 16 buckets; a whole day is served when asked
        cursor, shards = ClientPeer(self.cb, "http://b").ids({k: "" for k in buckets if k.startswith(day + "/")})
        whole = ClientPeer(self.cb, "http://b").ids({day: ""})[1][day]
        self.assertEqual(sorted(i for ids in shards.values() for i in ids), whole)
        self.assertEqual(len(whole), 2)
        self.assertEqual(ClientPeer(self.cb, "http://b").ids({day: cursor})[1], {day: []})  # nothing came since
        since = self.cb.get("/api/v3/buckets", params={"since": self.records[0]["day"]}).json()["buckets"]
        self.assertEqual(since, {k: v for k, v in buckets.items() if k.split("/")[1] >= self.records[0]["day"]})
        self.assertIn(day + "/" + whole[0][-1], since)

        # a like made on B reaches A too
        like(self.cb, gid)
        self.assertEqual(sync.pull(self.a.db, ClientPeer(self.cb, "http://b")), {"new": 1})
        self.assertEqual(listed(self.ca)[0]["likes"], 2)

        self.b.db.add_peer("http://a")
        self.b.db.add_peer("https://c.example")
        self.b.db.peer_checked("https://c.example", None)
        # others see only the public nodes that answer
        self.assertEqual(self.cb.get("/api/v3/node").json()["peers"], ["https://c.example"])
        self.assertEqual([p["url"] for p in self.cb.get("/api/v3/web/nodes").json()["peers"]], ["https://c.example"])
        self.assertEqual(self.b.db.forget_peer("http://a"), 4)
        self.assertEqual(self.b.db.totals()["games"], 0)
        self.assertEqual(listed(self.cb), [])


class AnnounceTest(LowWork):
    """Nodes find each other: nodes and overlays tell the nodes they talk to of the nodes they
    know, a node also of its own public address; every address is checked before it is followed
    and listed, and only so many a day, an hour, a sender."""

    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.b = node(Path(self.tmp.name) / "b.sqlite")
        self.cb = TestClient(self.b.app)
        self.checked = []  # addresses checked (their /api/v3/node asked) while nodes are faked
        self.bad = set()  # of those, the ones that do not answer

    def tearDown(self):
        sync.ALLOW_LOCAL = False
        self.b.db.close()
        self.tmp.cleanup()
        super().tearDown()

    def announce(self, url=None, peers=None, **kw):
        body = ({"url": url} if url is not None else {}) | ({"peers": peers} if peers is not None else {})
        return self.cb.post("/api/v3/announce", json=body, **kw).json()

    def fake_nodes(self):
        """Every address answers as a node with no peers (but those in self.bad), off the network."""
        def info(peer, probe=None):
            if probe:  # a check, not a pull's look at its peer
                self.checked.append(peer.url)
            if peer.url in self.bad:
                raise OSError("down")
            return {"software": sync.USER_AGENT, "peers": []}
        return mock.patch.object(sync.Peer, "info", info)

    @staticmethod
    def counts(added=0, known=0, later=0, refused=0):
        return {"added": added, "known": known, "later": later, "refused": refused}

    def test_refused(self):
        bad = ["http://bg.example.com", "https://10.0.0.5", "https://[::1]:8000", "https://localhost:8000",
               "https://nas.local", "https://bg.example.com/x", "https://user@bg.example.com"]
        with self.fake_nodes():
            for url in bad:
                self.assertEqual(self.announce(url)["url"], "not the https address of a host on a public network")
            self.assertEqual(self.announce(peers=bad + [42, None]), {"peers": self.counts(refused=9)})
        self.assertEqual(self.checked, [])  # none of them was asked anything
        for body in [{}, {"url": 5}, {"peers": "https://a.example.com"}, {"peers": []},
                     {"peers": [f"https://n{i}.example.com" for i in range(sync.ANNOUNCE_PEERS + 1)]}]:
            self.assertEqual(self.cb.post("/api/v3/announce", json=body).status_code, 422, body)
        big = b'{"peers": [' + b" " * self.b.MAX_JSON + b'"https://a.example.com"]}'
        self.assertEqual(self.cb.post("/api/v3/announce", content=big).status_code, 413)
        self.assertEqual(self.cb.post("/api/v3/announce", content=gzip.compress(big),
                                      headers={"Content-Encoding": "gzip"}).status_code, 413)  # small, unpacked big
        inside = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.20", 443))]
        with mock.patch.object(sync.socket, "getaddrinfo", lambda *a, **k: inside):  # a public name that points inside
            self.assertEqual(self.announce("https://inside.example.com")["url"], "no answer: OSError")

        sync.ALLOW_LOCAL = True  # from here on, servers on this machine stand for public ones
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            dead = s.getsockname()[1]
        self.assertIn("no answer", self.announce(f"http://127.0.0.1:{dead}")["url"])

        class Other(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"software": "nginx"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        try:
            r = self.announce(f"http://127.0.0.1:{other.server_address[1]}")
        finally:
            other.shutdown()
            other.server_close()
        self.assertEqual(r["url"], "not a TavernCompass node of this protocol")
        self.assertEqual(self.b.db.peers(), [])

    def test_a_node_of_two_addresses_is_followed_once(self):
        """By the address it states, whichever one it was found at; at the other when that one does not answer."""
        own, other = "https://bg.example.com", "https://bg.example.top"

        def info(peer, probe=None):
            if peer.url in self.bad:
                raise OSError("down")
            return {"software": sync.USER_AGENT, "url": own, "peers": [own, other]}

        def followed():
            return [p["url"] for p in self.b.db.peers()]
        with mock.patch.object(sync.Peer, "info", info), mock.patch.object(sync, "announce", lambda *a: None):
            self.announce(peers=[other])
            self.assertEqual(followed(), [own])
            self.b.db.unfollow(own)
            self.bad = {own}
            self.announce(peers=[other])
            self.assertEqual(followed(), [other])
            self.b.finder.after_pull(sync.Peer(other, guarded=True))
            self.assertEqual(followed(), [other])
            self.bad = set()
            self.b.finder._refused.clear()  # the next day
            self.b.finder.after_pull(sync.Peer(other, guarded=True))
            self.assertEqual(followed(), [own])

    def test_found_listed_and_pulled(self):
        """A node that tells its address is followed, and so are the nodes it lists."""
        sync.ALLOW_LOCAL = True
        a, c = node(Path(self.tmp.name) / "a.sqlite"), node(Path(self.tmp.name) / "c.sqlite")
        try:
            with running(a.app) as pa, running(c.app) as pc:
                own = a.finder.own = f"http://127.0.0.1:{pa}"  # COMPASSNODE_URL
                cu = f"http://127.0.0.1:{pc}"
                a.db.add_peer(cu)  # A's owner follows C
                # A tells only its address (no list): B checks it and, from its /api/v3/node, learns C
                self.assertEqual(self.announce(own), {"url": "added", "peers": self.counts(added=1)})
                self.assertEqual([(p["url"], p["auto"]) for p in self.b.db.peers()], sorted([(own, True), (cu, True)]))
                self.assertEqual(self.cb.get("/api/v3/node").json()["peers"], sorted([own, cu]))  # and lists both
                self.assertEqual(self.announce(own, [cu]), {"url": "known", "peers": self.counts(known=1)})
                publish(TestClient(a.app))
                self.assertEqual(sync.sync_with(self.b.db, sync.Peer(own, guarded=True)), {"new": 1})

                b = ClientPeer(self.cb, "http://b")  # A pulls from B, then tells B the same once a day
                told = []
                b.announce = lambda url, peers: told.append((url, peers)) or {}
                sync.sync_with(a.db, b)
                a.finder.after_pull(b)
                a.finder.after_pull(b)
                self.assertEqual(told, [(own, [cu])])
        finally:
            a.db.close()
            c.db.close()

    def test_list_from_a_node_without_an_address(self):
        """A node that does not know its own address still tells of the public nodes it knows
        that answered: B follows them, and not A."""
        a = node(Path(self.tmp.name) / "a.sqlite")  # no COMPASSNODE_URL
        try:
            a.db.add_peer("https://c.example.com")
            a.db.peer_checked("https://c.example.com", None)
            a.db.add_peer("https://down.example.com", auto=True)
            a.db.peer_checked("https://down.example.com", "URLError: down")
            a.db.add_peer("http://10.0.0.5:8000")  # its owner's node inside a private network
            told = []

            class Telling(ClientPeer):
                def announce(self, url, peers):
                    told.append((url, peers))
                    return super().announce(url, peers)

            b = Telling(self.cb, "http://b")
            with self.fake_nodes():
                a.finder.after_pull(b)
                a.finder.after_pull(b)  # once a day
            self.assertEqual(told, [(None, ["https://c.example.com"])])
            self.assertEqual(self.checked, ["https://c.example.com"])
            self.assertEqual([(p["url"], p["auto"]) for p in self.b.db.peers()], [("https://c.example.com", True)])
        finally:
            a.db.close()

    def test_limits(self):
        many = [f"https://n{i}.example.com" for i in range(10)]
        with self.fake_nodes():
            # a few new addresses of a list are checked at a time, at random; the rest wait
            self.assertEqual(self.announce(peers=many + many[:2]), {"peers": self.counts(added=3, later=7)})
            self.assertEqual(self.announce(peers=many), {"peers": self.counts(added=3, known=3, later=4)})
            self.assertEqual(len(self.checked), 6)
            # what one address may have checked a day: those checks count, known addresses do not
            with mock.patch.dict(self.b.PER_ADDRESS_DAY, {"announce": 8}):
                self.assertEqual(self.announce(peers=many), {"peers": self.counts(added=2, known=6, later=2)})
                self.assertEqual(self.announce(peers=many), {"peers": self.counts(known=8, later=2)})
                elsewhere = {"CF-Connecting-IP": "203.0.113.9"}  # another sender
                # all senders together, per hour
                with mock.patch.object(finder_module, "CHECKS_PER_HOUR", 9):
                    self.assertEqual(self.announce(peers=many, headers=elsewhere),
                                     {"peers": self.counts(added=1, known=8, later=1)})
                # an address that failed today is not checked again today
                self.bad.add("https://bad.example.com")
                self.assertEqual(self.announce(peers=["https://bad.example.com"], headers=elsewhere),
                                 {"peers": self.counts(refused=1)})
                self.assertEqual(self.announce(peers=["https://bad.example.com"], headers=elsewhere),
                                 {"peers": self.counts(refused=1)})
                self.assertEqual(self.checked.count("https://bad.example.com"), 1)
                # no more than MAX_PEERS found ones
                with mock.patch.object(sync, "MAX_PEERS", 9):
                    self.assertEqual(self.announce(url="https://n10.example.com", headers=elsewhere),
                                     {"url": "this node follows as many nodes as it takes", "peers": self.counts()})
        self.assertEqual(len(self.b.db.peers()), 9)

    def test_never_itself(self):
        """A node told its own address (it need not know it) finds out when it checks it."""
        sync.ALLOW_LOCAL = True
        with running(self.b.app) as port:
            me = f"http://127.0.0.1:{port}"
            self.assertEqual(self.announce(me), {"url": "that is this node", "peers": self.counts()})
            self.assertEqual(self.announce(peers=[me]), {"peers": self.counts(refused=1)})
        self.assertEqual(self.b.db.peers(), [])


class SyncEndToEndTest(LowWork):
    """The overlay's sync thread against a real node on a local port, after a dead one."""

    def test_upload_stats_and_guides(self):
        import socket
        import threading
        import time as _time

        import uvicorn

        from taverncompass.commons.store import ItemStore
        from taverncompass.share import Sync
        from taverncompass.guides import GuideBook

        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            app = node(d / "server.sqlite")
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                dead = s.getsockname()[1]  # nothing listens here once closed
            server = uvicorn.Server(uvicorn.Config(app.app, host="127.0.0.1", port=port, log_level="warning",
                                                   access_log=False))
            threading.Thread(target=server.run, daemon=True).start()
            while not server.started:
                _time.sleep(0.05)
            try:
                gid = publish(TestClient(app.app))
                _, events = replay()
                store = Store(d / "games.sqlite")
                for g in [e.game for e in events if isinstance(e, ev.GameEnded)]:
                    store.record(g)
                commons, ident = ItemStore(d / "commons.sqlite"), it.Identity.load(d / "identity.json")
                enabled = {"on": False}
                live = f"http://127.0.0.1:{port}"
                sync_ = Sync(d, lambda: [f"http://127.0.0.1:{dead}", live], d / "community_stats.json",
                             lambda: enabled["on"], d / "guides" / "社区",
                             GuideBook(d / "guides", ratings_path=d / "ratings.json"), log=lambda m: None)
                later = 2e9  # long after the games
                sync_.round(store, commons, ident, now=later)
                self.assertEqual(app.db.totals()["games"], 0)  # uploading is off: nothing sent
                self.assertTrue((d / "community_stats.json").exists())  # stats and guides still come down
                self.assertEqual(sorted(p.name for p in (d / "guides" / "社区").iterdir()), [f"{gid}.txt"])

                enabled["on"] = True
                sync_.round(store, commons, ident, now=later)
                self.assertEqual(app.db.totals()["games"], 2)
                self.assertEqual(store.unshared(), [])
                self.assertEqual(commons.unpushed(live), [])
                sync_.round(store, commons, ident, now=later + 1)  # nothing is sent twice
                self.assertEqual(app.db.totals()["games"], 2)

                self.assertIn("社区统计 2 局", (d / "community_stats.json").read_text(encoding="utf-8"))

                (d / "guides" / "mine.txt").write_text((d / "guides" / "社区" / f"{gid}.txt").read_text(encoding="utf-8"),
                                                       encoding="utf-8")
                book = GuideBook(d / "guides")
                book.refresh()
                self.assertEqual([(c.name, c.file) for c in book.comps], [("机械圣盾", "mine.txt")])  # one copy: yours
                store.close()
            finally:
                server.should_exit = True


if __name__ == "__main__":
    unittest.main()
