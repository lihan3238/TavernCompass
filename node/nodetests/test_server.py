"""Community node: items pushed by overlays into its log, statistics, guides and their revisions,
likes, the web app's data and pages, replication between nodes. Run from the repository root:
PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node"""
import contextlib
import http.server
import importlib
import importlib.util
import json
import lzma
import re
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
from starlette.datastructures import Headers  # noqa: E402

from taverncompass import events as ev  # noqa: E402
from taverncompass import share  # noqa: E402
from compassnode import peers as finder_module  # noqa: E402
from taverncompass.commons import chain  # noqa: E402
from taverncompass.commons import items as it  # noqa: E402
from taverncompass.commons import sync  # noqa: E402
from taverncompass.commons.sync import API  # noqa: E402
from taverncompass.cards import base_hero_id  # noqa: E402
from taverncompass.gamelog import lobby_id  # noqa: E402
from taverncompass.guides import ID, SHORT  # noqa: E402
from taverncompass.share import game_record  # noqa: E402
from taverncompass.store import Store  # noqa: E402
from tests.helpers import replay  # noqa: E402
from tests.test_guides import ALIKE  # noqa: E402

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
    r = client.post("/api/web/guides", json={"author": author, "text": text, "license": license, "agree": True})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def push(client, lines, stream="game"):
    return client.post(f"{API}/push/{stream}", content=it.pack(lines))


def about(client):
    return client.get(API + "/node.bin").json()


def like(client, gid):
    return client.post(f"/api/web/guides/{gid}/like", json={})


def guide(client, gid):
    return client.get(f"/api/web/guides/{gid}").json()


def listed(client, status="active"):
    """The guides on the page's list with this status (None: all), as it orders them."""
    return [g for g in client.get("/api/web/guides").json()["guides"] if status in (None, g["status"])]


class ClientPeer(sync.Peer):
    """A node reached through a test client instead of the network."""

    def __init__(self, client, url):
        super().__init__(url)
        self.client = client

    def _call(self, path, data=None, kind="", limit=0):
        r = self.client.get(API + path) if data is None else self.client.post(API + path, content=data)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.content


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


class NodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = records()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = node(Path(self.tmp.name) / "s.sqlite")
        self.client = TestClient(self.app.app)

    def tearDown(self):
        self.app.db.close()
        self.tmp.cleanup()

    def items(self, **change):
        """The fixture games as an overlay sends them."""
        return [it.canonical({**r, **change}) for r in self.records]

    def push(self, lines, stream="game"):
        return push(self.client, lines, stream).json()["results"]

    def test_health(self):
        r = self.client.get("/healthz")
        self.assertEqual((r.status_code, r.headers["cache-control"], set(r.json())), (200, "no-store", {"version"}))

    def test_release_mirror(self):
        from unittest import mock
        from taverncompass import update
        from tests.test_update import KEY, full_zip, manifest, net_zip, release_zip
        net, said = net_zip(b"network")

        def release(v):
            import hashlib
            data, full, mac, app = release_zip(v), full_zip(v, "3.14.11-abc"), release_zip(v, {"bgsim": "mac"}), b"the app"
            one = lambda name, z: {"file": f"TavernCompass-{v}-{name}.zip", "size": len(z), "sha256": hashlib.sha256(z).hexdigest()}
            said_mac = {**one("mac-update", mac), "full": one("mac", app)}
            return {"latest.json": json.dumps(manifest(v, data, full=full, rid="3.14.11-abc", net=said, mac=said_mac)).encode(),
                    f"TavernCompass-{v}-mac-update.zip": mac, f"TavernCompass-{v}-mac.zip": app,
                    f"TavernCompass-{v}-update.zip": data, f"TavernCompass-{v}.zip": full, said["file"]: net}
        upstream = release("20261217.0100")
        fetched = []

        def fetch(url, limit, v):
            fetched.append(url.rsplit("/", 1)[1])
            return upstream[url.rsplit("/", 1)[1]]
        self.assertEqual(self.client.get("/release/latest.json").status_code, 404)
        with mock.patch.object(update, "fetch", fetch), mock.patch.object(update, "RELEASE_KEYS", (KEY,)):
            self.assertEqual(self.app.mirror.refresh(), "20261217.0100")
            self.assertIsNone(self.app.mirror.refresh())  # already here
            self.assertEqual(fetched.count("TavernCompass-20261217.0100.zip"), 1)
            for name, data in upstream.items():  # the manifest, the update and the full download for new players
                r = self.client.get(f"/release/{name}")
                self.assertEqual(r.content, data)
                self.assertEqual(r.headers["cache-control"],  # a zip's name has the version: it never changes
                                 self.app.MANIFEST if name == "latest.json" else self.app.FOREVER)
            (self.app.mirror.dir / "TavernCompass-20261217.0100.zip").unlink()  # lost: fetched again
            self.assertEqual(self.client.get("/release/TavernCompass-20261217.0100.zip").status_code, 404)
            self.assertEqual(self.app.mirror.refresh(), "20261217.0100")
            upstream = release("20261218.0100")
            self.assertEqual(self.app.mirror.refresh(), "20261218.0100")
            self.assertEqual(fetched.count(said["file"]), 1)  # both releases go with the same network
        self.assertEqual(sorted(p.name for p in self.app.mirror.dir.iterdir()),
                         sorted(["latest.json", said["file"], *(f"TavernCompass-20261218.0100{kind}.zip"
                                                                for kind in ("", "-update", "-mac", "-mac-update"))]))
        self.assertEqual(self.client.get("/release/TavernCompass-20261217.0100.zip").status_code, 404)
        self.assertEqual(self.client.get("/release/app.py").status_code, 404)

    def test_version_checks(self):
        """Overlays asking for the newest release are counted by day and version, nobody else is."""
        from taverncompass import update
        db, today = self.app.db, date.today()
        manifest = Path(self.app.DB_PATH).parent / "manifest.json"
        manifest.write_text("{}")

        def ask(agent, name="latest.json"):
            self.assertEqual(self.client.get(f"/release/{name}", headers={"User-Agent": agent}).status_code, 200)
        with mock.patch.object(self.app.mirror, "file", lambda name: manifest), running(self.app.app) as port:
            update.fetch(f"http://127.0.0.1:{port}/release/latest.json", 100, "20261224.1942")  # as the overlay asks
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
        for path in [API + "/node.bin", "/api/web/site", "/api/web/guides", "/api/web/heroes",
                     f"/api/web/guides/{gid}/draft", "/api/web/cards", "/", f"/guides/{gid}"]:
            self.assertEqual(self.client.get(path).headers["cache-control"], self.app.SHORT, path)
        self.assertEqual(self.client.get(f"/api/web/guides/{gid}").headers["cache-control"], self.app.PRIVATE)  # "liked"
        self.push(self.items())
        self.push([it.canonical({"lobby": f"{i:016x}", "trace": {"v": 99}}) for i in range(it.TILE["trace"])], "trace")
        key = about(self.client)["key"]
        for part in ("items/{}/game/0/0-2", "items/{}/game/0/1-2", "items/{}/trace/0/0-64", "chain/{}/trace/0-1"):  # what never changes
            self.assertEqual(self.client.get(f"{API}/{part.format(key)}.bin").headers["cache-control"], self.app.DAY)
        for part in ("items/{}/game/0/0-3", "items/{}/game/1/0-1", "items/{}/game/0/1-1", "items/{}/game/0/2-1", "items/{}/x/0/0-1", "items/x/game/0/0-1",
                     "chain/{}/trace/0-2", "chain/{}/trace/0-0", "chain/{}/game/0-1", "chain/{}/trace/1-1", "items/{}/game/0/0-99999999999999999999"):
            r = self.client.get(f"{API}/{part.format(key)}.bin")
            self.assertEqual((r.status_code, r.headers["cache-control"]), (404, "no-store"), part)
        for r in [push(self.client, []), like(self.client, gid), self.client.get("/api/web/guides/ffffffffffff"),
                  self.client.get("/guides/ffffffffffff")]:
            self.assertEqual(r.headers["cache-control"], "no-store")

    def test_a_page_opened_again(self):
        """The browser's own copy opens at once (node/web/src/service-worker): it must know which app the node has."""
        r = self.client.get("/service-worker.js")
        self.assertEqual((r.status_code, r.headers["cache-control"], r.headers["content-type"].split(";")[0]),
                         (200, "no-cache", "text/javascript"))
        version = self.client.get("/_app/version.json").json()["version"]
        self.assertIn(version, r.text)
        shell = self.client.get("/").text
        self.assertTrue(any(f in shell for f in re.findall(r"_app/immutable/[\w./-]+", r.text)))
        self.assertEqual(self.client.get("/api/web/guides").headers["x-web-version"], version)
        self.assertNotIn("x-web-version", self.client.get("/guides").headers)

    def test_english(self):
        """An English reader gets reasons and hints in English and may write in it; names stay Chinese, the keys of
        every answer, with a table for the pages. What caches keep does not depend on who asked first."""
        zh, en = {"accept-language": "zh-CN,zh;q=0.9"}, {"accept-language": "en-US,en;q=0.9"}
        text = "Comp: Shields\nTribes: Mechs\nCore: Deflect-o-Bot, Divine Sparkbot\nTiming: Tier 6, around turn 9\nTips: Keep the shields.\n"
        body = {"author": "Ann", "license": "CC0 1.0", "text": text, "agree": True}
        self.assertIn("this is not a card", self.client.post("/api/web/check", json={**body, "text": text + "Support: this is not a card\n"}, headers=en).text)
        r = self.client.post("/api/web/guides", json={**body, "license": "none"}, headers=en)
        self.assertEqual(r.status_code // 100, 4)
        self.assertNotRegex(r.text, "[\u4e00-\u9fff]")
        self.assertRegex(self.client.post("/api/web/guides", json={**body, "license": "none"}, headers=zh).text, "[\u4e00-\u9fff]")
        gid = self.client.post("/api/web/guides", json=body, headers=en).json()["id"]
        g = self.client.get(f"/api/web/guides/{gid}", headers=en).json()
        self.assertIn("偏折机器人", str(g["core"]))
        names = self.client.get("/api/web/names").json()
        self.assertEqual((names["cards"]["偏折机器人"], names["cards"]["机械"]), ("Deflect-o-Bot", "Mech"))
        for path in ("heroes", "guides", "cards", "pool", "names", f"guides/{gid}/draft"):
            a, b = (self.client.get(f"/api/web/{path}", headers=h) for h in (zh, en))
            self.assertEqual((a.status_code, a.json()), (200, b.json()), path)

    def test_bodies(self):
        """What is posted is bounded, and what is no body of this interface is said to be none."""
        for path, limit in {f"{API}/push/game": self.app.MAX_PUSH, API + "/announce": self.app.MAX_JSON, "/api/web/check": self.app.MAX_JSON}.items():
            self.assertEqual(self.client.post(path, content=b" " * (limit + 1)).status_code, 413, path)
        for body in (b"{", b"[]", b"\xff", b"[" * 5000):  # not JSON, or no object
            self.assertEqual(self.client.post(API + "/announce", content=body).status_code, 422)
        bomb = lzma.compress(b" " * (1 << 28), lzma.FORMAT_RAW, filters=it.LZMA)
        for body in (b"", b"junk", bomb, it.pack([b"{}"] * (it.TILE["game"] + 1))):
            self.assertEqual(self.client.post(f"{API}/push/game", content=body).status_code, 422)
        self.assertEqual(self.client.post(f"{API}/push/nothing", content=it.pack([])).status_code, 404)

    def test_results_stand_a_while_on_a_busy_node(self):
        """A running node makes its statistics again at most every FRESH seconds, however often
        items arrive; what a visitor does on its pages shows at once."""
        self.app.db.fresh_for = self.app.FRESH
        self.assertEqual(about(self.client)["games"], 0)
        self.push(self.items())
        self.assertEqual(about(self.client)["games"], 0)
        gid = publish(self.client)
        self.assertEqual(guide(self.client, gid)["id"], gid)
        self.assertEqual(about(self.client)["games"], 2)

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

    def test_a_guide_hidden_from_the_shell_is_gone_at_once(self):
        """The list may be some minutes old; its page and its draft are not made from nothing."""
        db = self.app.db
        db.fresh_for = self.app.FRESH
        gid = publish(self.client)
        self.assertEqual(guide(self.client, gid)["id"], gid)
        shell = type(db)(Path(self.tmp.name) / "s.sqlite")
        shell.hide_guide(gid)
        shell.close()
        self.assertEqual([self.client.get(f"/api/web/guides/{gid}{page}").status_code for page in ("", "/draft")], [404, 404])

    def test_a_name_is_listed_once(self):
        """Some heroes have several ids of one name."""
        text = GUIDE + "英雄：瓦丝琪女士\n"
        for heroes in (guide(self.client, publish(self.client, text))["heroes"], self.client.post("/api/web/check", json={"text": text}).json()["heroes"]):
            self.assertEqual(heroes.count("瓦丝琪女士"), 1)

    def test_readers_do_not_keep_games_out(self):
        """However many ask for items at once, a game that is sent comes in."""
        go, asked = threading.Event(), threading.Semaphore(0)

        def items(*_):
            asked.release()
            go.wait(20)
        with mock.patch.object(self.app.db, "items", items), running(self.app.app) as port:
            node_ = sync.Peer(f"http://127.0.0.1:{port}")
            readers = [threading.Thread(target=node_.items, args=("a" * 64, "game", 0, 0, 1), daemon=True) for _ in range(6)]
            for r in readers:
                r.start()
            for _ in range(self.app.HEAVY):
                self.assertTrue(asked.acquire(timeout=10))
            try:
                sent = node_.push("game", [it.canonical(r) for r in self.records])
            finally:
                go.set()
            self.assertEqual(set(sent), {"new"})
            for r in readers:
                r.join(10)

    def test_trace_policy(self):
        """keep: traces like games; relay: RELAY_DAYS of them; drop: none. The node says which."""
        from datetime import date, timedelta
        db = self.app.db
        today = date.today()

        def traces(ago):
            return db.append("trace", [it.canonical({"lobby": f"{ago:08x}{i:08x}", "trace": {"v": it.TRACE_FROM}}) for i in range(it.TILE["trace"])],
                             (today - timedelta(days=ago)).isoformat())

        self.assertEqual({*traces(30), *traces(1)}, {"new"})
        self.push([it.canonical({"lobby": "f" * 16, "trace": {"v": 99}})], "trace")
        self.assertEqual(db.prune(), 0)
        db.traces = "relay"
        self.assertEqual(db.prune(), 1)  # the tile from 30 days ago
        self.assertEqual(len(list(db.lines("trace"))), it.TILE["trace"] + 1)
        self.assertEqual(about(self.client)["traces"], "relay")
        db.traces = "drop"
        self.assertEqual(self.push([it.canonical({"lobby": "e" * 16, "trace": {"v": 99}})], "trace"), ["refused"])
        self.assertEqual(db.prune(), 1)
        self.assertEqual((db.wants("trace"), len(list(db.lines("trace")))), ([], 1))  # not fetched from peers either; the open tile of its own log stays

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
        self.assertEqual(self.push(self.items()), ["new", "new"])
        self.assertEqual(self.push(self.items()), ["known", "known"])
        # a second player in the same lobby sends what they saw of it: it counts once
        self.assertEqual(self.push(self.items(comp="另一个")[:1]), ["new"])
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
        web = self.client.get("/api/web/heroes").json()
        rows = {h["name"]: h for h in web["heroes"]}
        cookie = rows["厨师曲奇"]
        self.assertEqual((cookie["games"], cookie["avg_place"], cookie["places"]), (1, 1.0, [1, 0, 0, 0, 0, 0, 0, 0]))
        lo, hi = cookie["interval"]
        self.assertTrue(lo < 1.0 < hi)  # one game says little: the interval is wide
        self.assertEqual(web["games"], 2)
        self.assertEqual(self.client.get("/api/web/nodes").json()["totals"]["games"], 3)  # records

    def test_bad_items(self):
        good = self.items()[0]
        bad = [it.canonical({**self.records[0], **change}) for change in ({"place": 9}, {"hero": ""}, {"lobby": "1474019145"}, {"build": "x"})]
        got = self.push([*bad, b"{}", good + b" ", b"0" * 64, good])
        self.assertEqual((len(got), got[-1], {"new", "known", "refused"} & set(got[:-1])), (8, "new", set()))
        self.assertEqual(self.push([it.canonical({"text": "x"})], "post"), ["unknown post"])
        self.assertEqual(self.push([it.make_post(it.Identity.new(), "like", "0" * ID)] * 2, "post"), ["new", "known"])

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
        text = guide(self.client, gid)["text"]
        self.assertTrue(text.startswith("作者：测试\n许可：CC0 1.0\n流派：机械圣盾"))  # author and license travel in it
        from taverncompass.guides import parse
        self.assertEqual(parse(text)[0].id, gid)  # its name is its text's hash, the same everywhere
        g = listed(self.client)[0]
        self.assertEqual((g["name"], g["likes"]), ("机械圣盾", 1))
        self.push(self.items())
        self.push(self.items(comp="另一个"))  # a second player sends the same games
        g = listed(self.client)[0]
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
            r = self.client.post("/api/web/guides", json=data)
            self.assertEqual(r.status_code, 422, msg)
            self.assertIn(msg, r.json()["error"])
        publish(self.client)
        r = self.client.post("/api/web/guides",
                             json={"author": "测试", "text": GUIDE, "license": "CC0 1.0", "agree": True})
        self.assertIn("一模一样", r.json()["error"])
        # another site's plain form cannot post for a visitor: only JSON is taken
        form = {"author": "x", "text": GUIDE, "license": "CC0 1.0", "agree": "true"}
        self.assertEqual(self.client.post("/api/web/guides", data=form).status_code, 415)
        gid = self.app.db.guides()[0]["id"]
        self.assertEqual(self.client.post(f"/api/web/guides/{gid}/like", content=b"{}",
                                          headers={"content-type": "text/plain"}).status_code, 415)
        self.assertEqual(like(self.client, "nope").status_code, 404)

    def test_parallel_requests(self):
        """The app asks for several things at once; the store's one SQLite connection must not mix them up."""
        from concurrent.futures import ThreadPoolExecutor
        publish(self.client)
        self.push(self.items())
        paths = ["/api/web/site", "/api/web/heroes", "/api/web/guides", "/api/web/cards",
                 API + "/node.bin", "/api/web/nodes"] * 8
        with ThreadPoolExecutor(12) as pool:
            codes = list(pool.map(lambda path: TestClient(self.app.app).get(path).status_code, paths))
        self.assertEqual(set(codes), {200})

    def test_pages_are_encoded_once(self):
        """What all visitors get alike has an ETag and is sent compressed; made again when its data changed."""
        self.push(self.items())
        r = self.client.get("/api/web/heroes")
        self.assertEqual((r.headers["content-encoding"], r.headers["vary"]), ("gzip", "Accept-Encoding"))
        plain = self.client.get("/api/web/heroes", headers={"accept-encoding": "identity"})
        self.assertNotIn("content-encoding", plain.headers)
        self.assertEqual(plain.json(), r.json())
        known = {"if-none-match": "W/" + r.headers["etag"]}  # a CDN makes a tag weak
        self.assertEqual(self.client.get("/api/web/heroes", headers=known).status_code, 304)
        publish(self.client)  # no hero's business
        self.assertEqual(self.client.get("/api/web/heroes", headers=known).status_code, 304)
        self.assertEqual(len(listed(self.client)), 1)
        self.push(self.items(lobby="ab" * 8)[:1])
        self.assertEqual(self.client.get("/api/web/heroes", headers=known).status_code, 200)

    def test_connections_of_ended_threads_are_closed(self):
        """Requests run in threads that come and go; each has its own connection to the database."""
        import threading
        for _ in range(20):
            t = threading.Thread(target=self.app.db.peers)
            t.start()
            t.join()
        self.assertLess(len(self.app.db._conns), 5)

    def test_who_sent_it(self):
        """The address a proxy names counts when the proxy is on this machine or network, not when a sender
        on the internet writes the header itself."""
        def sender(peer, *forwarded, **headers):
            headers = [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()] + [(b"x-forwarded-for", x.encode()) for x in forwarded]
            return self.app._sender(mock.Mock(client=mock.Mock(host=peer), headers=Headers(raw=headers)))
        self.assertEqual(sender("127.0.0.1", "8.8.4.4"), "8.8.4.4")
        self.assertEqual(sender("172.17.0.1", "1.1.1.1, 8.8.4.4"), "8.8.4.4")
        self.assertEqual(sender("172.17.0.1", "1.1.1.1", "8.8.4.4"), "8.8.4.4")  # a proxy that adds a line of its own
        self.assertEqual(sender("9.9.9.9", "8.8.4.4"), "9.9.9.9")
        self.assertEqual(sender("127.0.0.1", "8.8.4.4", cf_connecting_ip="1.1.1.1"), "8.8.4.4")  # nginx passes it on as it came
        self.assertEqual(sender("192.168.1.5"), "192.168.1.5")
        self.assertEqual(sender("127.0.0.1", "nonsense"), "127.0.0.1")
        self.assertEqual({sender("127.0.0.1", x) for x in ("2606:4700:1:2::1", "2606:4700:1:2:ffff::9")}, {"2606:4700:1:2::/64"})
        self.assertEqual(sender("::ffff:8.8.4.4"), "8.8.4.4")

    def test_a_node_that_has_not_asked_yet(self):
        """Its file may come from a backup: until a peer has said how long its log is, it neither adds to it nor shows it."""
        db = self.app.db
        gid = publish(self.client)
        db.doubt()
        try:
            self.assertEqual(self.push([it.canonical(self.records[0])]), ["later"])
            self.assertEqual(self.client.get(API + "/node.bin").json()["logs"], [])
            self.assertEqual(like(self.client, gid).status_code, 503)
            self.assertIn("正在核对", like(self.client, gid).json()["detail"])

            rounds = iter((sqlite3.OperationalError("busy"), None, True))

            def one():
                if isinstance(x := next(rounds), Exception):  # a round that fails ends nothing
                    raise x
                if x:  # a peer the owner chose has shown our log
                    db.decide(sure=True)
            with mock.patch.object(self.app.finder, "round", one), mock.patch.object(self.app.traceback, "print_exc"), \
                    mock.patch.object(self.app._told, "wait", side_effect=[None, None, InterruptedError]) as slept:
                with self.assertRaises(InterruptedError):
                    self.app._pull_loop()
            self.assertEqual([c.args[0] for c in slept.call_args_list], [self.app.FRESH, self.app.FRESH, self.app.PULL_EVERY])
            self.assertTrue(db.ready)
            self.assertTrue(db.alive(self.app.ALIVE))
        finally:
            db.ready = True
        self.assertEqual(self.push([it.canonical(self.records[0])]), ["new"])

    def test_a_node_is_told_what_it_has_lost(self):
        """Whoever has more of its log says so with the head this node signed itself; nobody else's word counts."""
        db, tell = self.app.db, lambda head: self.client.post(API + "/announce", json={"head": head})
        self.push([it.canonical(self.records[0])])
        now = db.own_head()
        ident, streams = db._own(), {s: now[s] for s in it.TILE}
        more = chain.sign_head(ident, streams | {"game": [now["game"][0] + 1, now["game"][1], now["game"][2], "0" * 64]})
        for harmless in (now, {**more, "sig": "0" * 128}, chain.sign_head(it.Identity.new(), streams), {"key": db.key}, {}, 5, [now]):
            self.assertEqual(tell(harmless).status_code, 200, harmless)
            self.assertEqual((db.ready, db.key), (True, now["key"]))
        with mock.patch.object(self.app, "_pulls", True):
            tell(more)
        self.assertEqual((db.ready, self.app._told.is_set()), (False, True))
        self.assertEqual(self.push([it.canonical({**self.records[0], "lobby": "0" * 16})]), ["later"])
        db.decide(wait=0)  # nobody has it to give
        info = self.client.get(API + "/node.bin").json()
        self.assertEqual((db.ready, info["was"], info["games"]), (True, [now["key"]], 1))
        self.assertNotEqual(info["key"], now["key"])

    def test_a_file_from_a_backup(self):
        """A node that ran a moment ago goes on at once, one whose file is older asks first."""
        db = self.app.db
        self.assertTrue(db.alive(self.app.ALIVE))  # just made: its log is new to everybody
        db.alive()
        self.assertTrue(db.alive(self.app.ALIVE))
        with mock.patch.object(time, "time", return_value=time.time() + self.app.ALIVE + 5):
            self.assertFalse(db.alive(self.app.ALIVE))
        with mock.patch.object(time, "time", return_value=time.time() - 60):  # the clock went back
            self.assertFalse(db.alive(self.app.ALIVE))

    def test_junk_costs_its_sender(self):
        junk = [b'{"a":%d}' % i for i in range(3)]
        with mock.patch.dict(self.app.PER_ADDRESS_DAY, {"game": 2, "push": 2}):
            self.assertEqual(self.push(junk)[-1], "later")
            self.push(junk)
            self.assertEqual(self.client.post(f"{API}/push/game", content=it.pack(junk)).status_code, 429)
        line = b"a" * it.MAX_LINE["trace"]
        self.app._counts.clear()
        self.assertEqual(self.client.post(f"{API}/push/trace", content=it.pack([line] * 9)).status_code, 422)  # small packed, large unpacked

    def test_rate_limits(self):
        limits = dict(self.app.PER_ADDRESS_DAY)
        self.app.PER_ADDRESS_DAY.update(guide=2, like=1, game=2)
        try:
            gid = publish(self.client)
            publish(self.client, GUIDE.replace("机械圣盾", "二"))
            r = self.client.post("/api/web/guides", json={"author": "x", "text": GUIDE.replace("机械圣盾", "三"),
                                                              "license": "CC0 1.0", "agree": True})
            self.assertEqual((r.status_code, r.json()["detail"]), (429, "今天发得太多了，明天再来"))
            self.assertEqual(like(self.client, gid).status_code, 200)
            self.assertEqual(like(TestClient(self.app.app), gid).status_code, 429)  # a new visitor, same address
            self.assertEqual(len(self.app.db.guides()), 2)
            many = [it.canonical({**self.records[0], "lobby": f"{i:016x}"}) for i in range(3)]
            self.assertEqual(self.push([many[0], many[0], *many[1:]]), ["new", "known", "new", "later"])  # what is known costs nothing
            with mock.patch.object(self.app, "MAX_COUNTS", 40):  # so many senders that not all are kept in mind: who came last still is
                for i in range(100):
                    self.app._take(f"sender{i}", "game", 2)
                self.assertFalse(self.app._take("sender99", "game"))
                self.assertTrue(self.app._take("sender0", "game"))
                self.assertLessEqual(len(self.app._counts), 42)
        finally:
            self.app.PER_ADDRESS_DAY.update(limits)

    def test_pages_are_the_app(self):
        """Every page path serves the app's shell; the app reads its data from /api/web/."""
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
        self.assertEqual([(r.status_code, r.text == shell) for r in map(self.client.get, ["/somewhere", API + "/somewhere"])],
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
        form = self.client.get(f"/api/web/guides/{first}/draft").json()["text"]
        self.assertIn(f"基于：{first}", form)
        self.assertNotIn("作者：甲", form)  # the reviser signs their own
        self.assertNotIn("许可", form)
        self.assertIn(f"Based on: {first}", self.client.get(f"/api/web/guides/{first}/draft").json()["en"])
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

    def test_the_beginning_of_an_id_leads_to_its_guide(self):
        """An address or a command may give the first digits alone, as long as one guide's id begins so."""
        gid = publish(self.client)
        short, db = gid[:SHORT], self.app.db
        self.assertEqual((guide(self.client, short)["id"], self.client.get(f"/guides/{short}").status_code), (gid, 200))
        self.assertEqual(like(self.client, short).json(), {"likes": 1, "liked": True})
        self.assertTrue(guide(self.client, short)["liked"])
        self.assertEqual((db.which(short), db.which(gid), db.which(short[:-1]), db.which("f" * ID)), (gid, gid, "", "f" * ID))
        db.hide_guide(gid)
        self.assertEqual((db.which(short), self.client.get(f"/guides/{short}").status_code), (gid, 404))
        db.hide_guide(gid, False)
        self.assertEqual(self.client.request("DELETE", f"/api/web/guides/{short}").json(), {"id": gid})
        a, b = (publish(self.client, x, "", "CC0 1.0") for x in ALIKE)
        self.assertEqual((self.client.get(f"/guides/{a[:SHORT]}").status_code, guide(self.client, a)["id"], guide(self.client, b)["id"]), (404, a, b))

    def test_owner_imports_a_whole_file(self):
        many = "作者：甲\n许可：CC0 1.0\n\n" + "".join(GUIDE.replace("机械圣盾", f"变体{i}") for i in range(12))
        many += "流派：只有一张\n核心：拔线机\n"
        out = self.app.db.import_guides("匿名", many)
        self.assertEqual([n for n, _ in out], [f"变体{i}" for i in range(12)] + ["只有一张"])
        self.assertTrue(all(len(r) == ID for _, r in out[:12]))
        self.assertIn("至少", out[12][1])
        self.assertIn("许可：CC0 1.0", guide(self.client, out[0][1])["text"])  # the file's lines go with each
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
        lines = it.unpack(self.client.get(f"{API}/items/{about(self.client)['key']}/post/0/0-1.bin").content, "post")
        self.assertEqual(list(map(it.is_hole, lines)), [True])  # hidden: not passed on either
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
        d = self.client.post("/api/web/check", json={"text": GUIDE, "author": "x", "license": "CC0 1.0"}).json()
        self.assertEqual((d["error"], d["name"], d["tribes"]), ("", "机械圣盾", ["机械"]))
        self.assertEqual(d["core"][0], ["拔线机", 1])
        self.assertEqual(len(d["hints"]), 4)  # core cards only
        odd = self.client.post("/api/web/check", json={"text": "流派：甲\n核心：拔线机、偏折机器人\n", "author": "x",
                                                      "license": "CC0 1.0"}).json()
        self.assertEqual(odd["error"], "")  # a hint, not a refusal
        self.assertIn("没写的种族", odd["hints"][0])
        bad = self.client.post("/api/web/check", json={"text": GUIDE.replace("拔线机", "拔线鸡"), "author": "x",
                                                      "license": "CC0 1.0"}).json()
        self.assertEqual(bad["unknown"], ["拔线鸡"])
        self.assertIn("对不上", bad["error"])
        self.assertEqual(self.client.get("/api/web/cards").json(), {"games": 0, "builds": [], "cards": []})
        publish(self.client)
        self.push(self.items())
        web = self.client.get("/api/web/cards").json()
        self.assertEqual(web["games"], 2)
        rows = {c["name"]: c for c in web["cards"]}
        self.assertEqual((rows["偏折机器人"]["games"], rows["偏折机器人"]["places"][0]), (1, 1))
        one = self.client.get("/api/web/cards/偏折机器人").json()
        self.assertEqual((one["tier"], one["tribes"]), (3, [{"key": "MECHANICAL", "zh": "机械"}]))
        self.assertTrue(one["together"])
        self.assertEqual([(g["name"], g["role"]) for g in one["guides"]], [("机械圣盾", "core")])  # the guide that uses it
        self.assertEqual(self.client.get("/api/web/cards/没有这张").status_code, 404)
        spell, warp = (self.client.get(f"/api/web/cards/{n}").json() for n in ("意外之果", "时空扭曲深海融合怪"))
        self.assertEqual([(c["spell"], c["tier"], c["usage"]) for c in (spell, warp)], [(True, 1, None), (False, 3, None)])
        pool = self.client.get("/api/web/pool").json()
        self.assertIn(["偏折机器人", 3, ["机械"]], pool["cards"])
        self.assertIn("厨师曲奇", pool["heroes"])
        self.assertEqual(self.client.get("/api/web/nodes").json()["peers"], [])


class ReplicationTest(unittest.TestCase):
    """Two nodes: B copies from A; what reaches B is checked again, and B passes it on."""

    def setUp(self):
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

    def test_pull_and_forget(self):
        push(self.ca, [it.canonical(r) for r in self.records])
        gid = publish(self.ca)
        like(self.ca, gid)
        a = ClientPeer(self.ca, "http://a")
        self.assertEqual(sync.pull(self.b.db, a), {"new": 4})
        self.assertEqual(sync.pull(self.b.db, a), {})  # nothing new since
        self.assertEqual(self.b.db.stats_file()["source"], "社区统计 2 局")
        g = listed(self.cb)[0]
        self.assertEqual((g["id"], g["likes"], g["games"] > 0), (gid, 1, True))
        self.assertEqual(about(self.cb)["logs"], about(self.ca)["logs"])  # it passes the log on as it is

        # a like made on B reaches A too, in B's log
        like(self.cb, gid)
        self.assertEqual(sync.pull(self.a.db, ClientPeer(self.cb, "http://b")), {"new": 1})
        self.assertEqual(listed(self.ca)[0]["likes"], 2)
        own, other = self.a.db.own_head(), next(h for h in self.a.db.heads() if h["key"] != self.a.db.key)
        self.assertEqual([(h["game"][0], h["post"][0]) for h in (own, other)], [(2, 2), (0, 1)])
        self.assertIn(other["key"], self.a.db.vouched())

        self.b.db.add_peer("https://c.example")
        self.b.db.peer_checked("https://c.example", None)
        # others see only the public nodes that answer
        self.assertEqual(about(self.cb)["peers"], ["https://c.example"])
        self.assertEqual([p["url"] for p in self.cb.get("/api/web/nodes").json()["peers"]], ["https://c.example"])
        key = about(self.ca)["key"]
        self.assertEqual(about(self.cb)["vouches"], [key])
        self.b.db.unfollow("http://a")
        self.assertEqual(self.b.db.drop_log(key), 4)
        self.assertEqual(about(self.cb)["games"], 0)
        self.assertEqual(listed(self.cb), [])

    def test_its_author_takes_a_guide_back(self):
        gid, other = publish(self.ca), TestClient(self.a.app)
        self.assertEqual((guide(self.ca, gid)["mine"], guide(other, gid)["mine"]), (True, False))
        sync.pull(self.b.db, ClientPeer(self.ca, "http://a"))
        self.assertEqual(other.delete(f"/api/web/guides/{gid}").status_code, 403)
        self.assertEqual(len(listed(self.ca)), 1)
        self.assertEqual(self.ca.delete(f"/api/web/guides/{gid}").status_code, 200)
        self.assertEqual((listed(self.ca, None), self.ca.get(f"/api/web/guides/{gid}").status_code), ([], 404))
        r = self.ca.post("/api/web/guides", json={"author": "测试", "text": GUIDE, "license": "CC0 1.0", "agree": True})
        self.assertIn("撤回过", r.json()["error"])
        sync.pull(self.b.db, ClientPeer(self.ca, "http://a"))
        self.assertEqual(listed(self.cb, None), [])  # nor does any other node show it


    def test_convert(self):
        """The format before had the first 12 digits of each id: what it holds is what this program would have read from the same logs,
        what was hidden or taken back stays away, and likes that say no more than these digits count nowhere."""
        from compassnode.convert import convert
        db, old, new, again = self.a.db, *(Path(self.tmp.name) / f"{x}.sqlite" for x in ("a", "new", "again"))
        me, fan = it.Identity.new(), it.Identity.new()
        texts = [*ALIKE, *(it.with_header(GUIDE.replace("机械圣盾", x), "测试", "CC0 1.0") for x in ("下架", "撤回"))]
        posts = [it.make_post(me, "guide", x) for x in texts]
        good, bad, hidden, gone = (it.read_post(x).subject for x in posts)
        db.append("game", [it.canonical(r) for r in self.records])
        db.append("post", [*posts, it.make_post(fan, "like", good)])  # the like of a node that runs this program
        owner = db.owner().public
        with db.write():
            db.db.execute("DELETE FROM posts WHERE kind = 'like' OR subject = ?", (bad,))  # it could not read that, nor tell the two apart
            db.db.execute("UPDATE posts SET subject = substr(subject, 1, 12)")
            for i, (kind, who, gid) in enumerate([("like", fan, hidden), ("retract", me, gone)]):
                db.db.execute("INSERT INTO posts (id, log, place, kind, author, day, subject, body) VALUES (?, 1, ?, ?, ?, '2026-12-27', ?, '')",
                              (i, 90 + i, kind, who.public, gid[:12]))
            db.db.executemany("INSERT INTO hidden VALUES (?)", [(hidden[:12],), ("f" * 12,)])
            db.db.execute("PRAGMA user_version = 4")
        self.assertRaises(ValueError, type(db), old)
        self.assertEqual(convert(old, new), {"guides": 4, "hidden": 2, "likes left behind": 1, "numbers hidden left behind": 1})
        self.assertEqual(convert(new, again), {"guides": 4, "hidden": 2, "likes left behind": 0, "numbers hidden left behind": 0})  # nothing more to do
        for path in (new, again):
            with contextlib.closing(type(db)(path)) as made:
                self.assertEqual({g["id"]: g["likes"] for g in made.guides()}, {good: 1, bad: 0})
                self.assertEqual({i for i, in made.db.execute("SELECT guide FROM hidden")}, {hidden, gone})
                self.assertEqual((made.key, made.owner().public, made.totals()["games"]), (db.key, owner, 2))
                self.assertEqual(made.heads(), db.heads())


class AnnounceTest(unittest.TestCase):
    """Nodes find each other: nodes and overlays tell the nodes they talk to of the nodes they
    know, a node also of its own public address; every address is checked before it is followed
    and listed, and only so many a day, an hour, a sender."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.b = node(Path(self.tmp.name) / "b.sqlite")
        self.cb = TestClient(self.b.app)
        self.checked = []  # addresses checked (they were asked what they are) while nodes are faked
        self.bad = set()  # of those, the ones that do not answer

    def tearDown(self):
        sync.ALLOW_LOCAL = False
        self.b.db.close()
        self.tmp.cleanup()

    def announce(self, url=None, peers=None, **kw):
        body = ({"url": url} if url is not None else {}) | ({"peers": peers} if peers is not None else {})
        return self.cb.post(API + "/announce", json=body, **kw).json()

    def fake_nodes(self):
        """Every address answers as a node with no peers (but those in self.bad), off the network."""
        def about(peer, probe=None):
            if probe:  # a check, not a pull's look at its peer
                self.checked.append(peer.url)
            if peer.url in self.bad:
                raise OSError("down")
            return {"software": sync.USER_AGENT, "peers": []}
        return mock.patch.object(sync.Peer, "about", about)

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
            self.assertEqual(self.cb.post(API + "/announce", json=body).status_code, 422, body)
        big = b'{"peers": [' + b" " * self.b.MAX_JSON + b'"https://a.example.com"]}'
        self.assertEqual(self.cb.post(API + "/announce", content=big).status_code, 413)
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

        said = {"software": sync.USER_AGENT, "url": own, "peers": [own, other]}

        def info(peer, probe=None):
            if peer.url in self.bad:
                raise OSError("down")
            return said

        def pulled():
            peer = sync.Peer(other, guarded=True)
            peer.said = said
            self.b.finder.after_pull(peer)

        def followed():
            return [p["url"] for p in self.b.db.peers()]
        with mock.patch.object(sync.Peer, "about", info), mock.patch.object(sync, "announce", lambda *a: None):
            self.announce(peers=[other])
            self.assertEqual(followed(), [own])
            self.b.db.unfollow(own)
            self.bad = {own}
            self.announce(peers=[other])
            self.assertEqual(followed(), [other])
            pulled()
            self.assertEqual(followed(), [other])
            self.bad = set()
            self.b.finder._refused.clear()  # the next day
            pulled()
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
                # A tells only its address (no list): B checks it and, from its answer, learns C
                self.assertEqual(self.announce(own), {"url": "added", "peers": self.counts(added=1)})
                self.assertEqual([(p["url"], p["auto"]) for p in self.b.db.peers()], sorted([(own, True), (cu, True)]))
                self.assertEqual(about(self.cb)["peers"], sorted([own, cu]))  # and lists both
                self.assertEqual(self.announce(own, [cu]), {"url": "known", "peers": self.counts(known=1)})
                publish(TestClient(a.app))
                self.assertEqual(sync.sync_with(self.b.db, sync.Peer(own, guarded=True)), {"new": 1})

                b = ClientPeer(self.cb, "http://b")  # A pulls from B, then tells B the same once a day
                told = []
                b.announce = lambda url, peers, head: told.append((url, peers)) or {}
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
                def announce(self, url, peers, head):
                    told.append((url, peers))
                    return super().announce(url, peers, head)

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
                elsewhere = {"X-Forwarded-For": "203.0.113.9"}  # another sender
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
                # no more than MAX_PEERS found ones: one that says itself where it is gets the place of one that does not answer
                with mock.patch.object(sync, "MAX_PEERS", 9):
                    self.assertEqual(self.announce(peers=["https://n11.example.com"], headers=elsewhere), {"peers": self.counts(refused=1)})
                    down = self.b.db.peers()[4]["url"]
                    self.b.db.peer_checked(down, "OSError: down")
                    self.assertEqual(self.announce(url="https://n10.example.com", headers=elsewhere), {"url": "added", "peers": self.counts()})
                    now = {p["url"] for p in self.b.db.peers()}
                    self.assertEqual(("https://n10.example.com" in now, down in now), (True, False))
        self.assertEqual(len(self.b.db.peers()), 9)

    def test_never_itself(self):
        """A node told its own address (it need not know it) finds out when it checks it."""
        sync.ALLOW_LOCAL = True
        with running(self.b.app) as port:
            me = f"http://127.0.0.1:{port}"
            self.assertEqual(self.announce(me), {"url": "that is this node", "peers": self.counts()})
            self.assertEqual(self.announce(peers=[me]), {"peers": self.counts(refused=1)})
        self.assertEqual(self.b.db.peers(), [])


class SyncEndToEndTest(unittest.TestCase):
    """The overlay's sync thread against a real node on a local port, after a dead one."""

    def test_upload_stats_and_guides(self):
        import socket
        import threading
        import time as _time

        import uvicorn

        from taverncompass.commons.store import OverlayStore
        from taverncompass.share import Sync
        from taverncompass.guides import GuideBook

        with tempfile.TemporaryDirectory() as d, mock.patch.object(share, "SEND_WITHIN", 1e9):  # the fixture games are of a fixed day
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
                commons = OverlayStore(d / "commons.sqlite")
                enabled = {"on": False}
                live = f"http://127.0.0.1:{port}"
                sync_ = Sync(d, lambda: [f"http://127.0.0.1:{dead}", live], d / "community_stats.json",
                             lambda: enabled["on"], d / "guides" / "社区",
                             GuideBook(d / "guides", ratings_path=d / "ratings.json"), log=lambda m: None)
                later = time.time()
                sync_.round(store, commons, now=later)
                self.assertEqual(app.db.totals()["games"], 0)  # uploading is off: nothing sent
                self.assertTrue((d / "community_stats.json").exists())  # stats and guides still come down
                self.assertEqual(sorted(p.name for p in (d / "guides" / "社区").iterdir()), [f"{gid}.txt"])

                enabled["on"] = True
                for i in range(2):  # one game at a time
                    sync_.round(store, commons, now=later + i * share.SEND_EVERY)
                self.assertEqual(app.db.totals()["games"], 2)
                self.assertEqual(store.unshared(), [])
                self.assertEqual(commons.unsent(live), {})
                sync_.round(store, commons, now=later + 3 * share.SEND_EVERY)  # nothing is sent twice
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
