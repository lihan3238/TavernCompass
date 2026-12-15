"""Community node: signed items pushed by overlays, statistics, guides and their revisions,
likes, replication between nodes. Run from the repository root:
PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node"""
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "node")]
os.environ["COMPASSNODE_NO_PULL"] = "1"  # tests pull by hand

from fastapi.testclient import TestClient  # noqa: E402

from taverncompass import events as ev  # noqa: E402
from taverncompass.commons import items as it  # noqa: E402
from taverncompass.commons import sync  # noqa: E402
from taverncompass.commons.sync import API  # noqa: E402
from taverncompass.events import base_hero_id  # noqa: E402
from taverncompass.share import game_record, lobby_id  # noqa: E402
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
        store.set_rating("1474019145", 4569, 4500)
        rows = store.unshared(settled_before=1e12)
        out = [game_record(r) for r in rows]
        store.close()
    return out


def node(path):
    """A node of its own: a separate instance of the app module on its own database."""
    os.environ["COMPASSNODE_DB"] = str(path)
    spec = importlib.util.find_spec("compassnode.app")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def publish(client, text=GUIDE, author="测试", license="CC0 1.0"):
    r = client.post("/guides", data={"author": author, "text": text, "license": license, "agree": "yes"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"].rsplit("/", 1)[1]


class ClientPeer(sync.Peer):
    """A node reached through a test client instead of the network."""

    def __init__(self, client, url):
        super().__init__(url)
        self.client = client

    def _call(self, path, body=None):
        r = self.client.post(API + path, json=body) if body is not None else self.client.get(API + path)
        r.raise_for_status()
        return r.json()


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
        return (client or self.client).post("/api/v2/items", json={"items": items})

    def test_record_is_anonymous(self):
        r = self.records[0]
        self.assertEqual(r["lobby"], lobby_id("1474019145"))
        self.assertEqual((r["day"], r["rating_band"], r["place"], r["mode"]), ("2026-12-14", 4000, 8, "solo"))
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
        s = self.client.get("/api/v2/stats/heroes").json()
        heroes = s["heroes"]
        for hero, place in {self.records[0]["hero"]: 8.0, self.records[1]["hero"]: 1.0}.items():
            self.assertEqual(heroes[base_hero_id(hero)]["games"], 1)
            self.assertEqual(heroes[base_hero_id(hero)]["avg_place"], place)
        self.assertIn("社区统计 · 2 局", s["source"])
        picked = heroes[base_hero_id(self.records[1]["hero"])]
        self.assertEqual((picked["pick_rate"], picked["offered"]), (1.0, 1))
        page = self.client.get("/").text
        self.assertIn("厨师曲奇", page)
        self.assertIn("1.00", page)

    def test_bad_items(self):
        good = self.items()[0]
        me = it.Identity.new()
        bad = [dict(good, b={**good["b"], "place": 1}),  # changed after signing
               {"h": good["h"], "b": good["b"], "s": "0" * 128}, "not an item"]
        for change in ({"place": 9}, {"hero": "NOPE"}, {"lobby": "1474019145"}, {"rating_band": 4321}, {"build": "x"}):
            try:
                bad.append(it.make(me, "game", {**self.records[0], **change}, day=self.records[0]["day"]))
                self.fail(change)
            except it.Rejected:
                pass
        r = self.push(bad).json()
        self.assertEqual((r["new"], r["invalid"]), (0, 3))
        self.assertEqual(len(r["errors"]), 3)
        self.assertEqual(self.push([good] * 101).status_code, 422)

    def test_guides_publish_like_rank(self):
        gid = publish(self.client)
        page = self.client.get(f"/guides/{gid}").text
        self.assertIn("机械圣盾", page)
        self.assertIn("赞 0", page)
        self.assertIn("基于此修改", page)
        self.client.post(f"/guides/{gid}/like")
        self.client.post(f"/guides/{gid}/like")  # once per visitor
        self.assertIn("已赞 1", self.client.get(f"/guides/{gid}").text)
        text = self.client.get(f"/guides/{gid}.txt").text
        self.assertTrue(text.startswith("作者：测试\n许可：CC0 1.0\n流派：机械圣盾"))  # author and license travel in it
        from taverncompass.guides import parse
        self.assertEqual(parse(text)[0].id, gid)  # its name is its text's hash, the same everywhere
        g = self.client.get("/api/v2/guides").json()["guides"][0]
        self.assertEqual((g["name"], g["likes"], g["expired"], g["text"]), ("机械圣盾", 1, False, text))
        # game 2 ended on a mech board holding these core cards: it counts for the guide
        self.push(self.items())
        self.push(self.items())  # a second player sends the same games
        g = self.client.get("/api/v2/guides").json()["guides"][0]
        self.assertEqual((g["final_games"], g["final_avg"]), (1, 1.0))
        self.assertGreaterEqual(g["games"], 1)  # followed it at a landmark turn
        self.assertIsNone(g["tier"])  # far too few games for a tier
        self.assertIn("机械圣盾", self.client.get("/guides?tribe=MECHANICAL").text)
        self.assertNotIn("机械圣盾", self.client.get("/guides?tribe=UNDEAD").text)
        self.assertIn("机械圣盾", self.client.get("/guides?q=偏折").text)
        self.assertNotIn("机械圣盾", self.client.get("/guides?q=鱼人").text)

    def test_guide_rules(self):
        cases = [({"author": "x", "text": GUIDE, "license": "CC0 1.0"}, "请确认"),
                 ({"author": "", "text": GUIDE, "license": "CC0 1.0", "agree": "yes"}, "作者"),
                 ({"author": "x", "text": GUIDE, "license": "随便", "agree": "yes"}, "许可"),
                 ({"author": "x", "text": GUIDE.replace("拔线机", "不存在的卡"), "license": "CC0 1.0", "agree": "yes"},
                  "不存在的卡"),
                 ({"author": "x", "text": GUIDE + "\n" + GUIDE.replace("机械圣盾", "二"), "license": "CC0 1.0",
                   "agree": "yes"}, "一个流派")]
        for data, msg in cases:
            r = self.client.post("/guides", data=data)
            self.assertEqual(r.status_code, 422, msg)
            self.assertIn(msg, r.text)
        publish(self.client)
        r = self.client.post("/guides", data={"author": "测试", "text": GUIDE, "license": "CC0 1.0", "agree": "yes"})
        self.assertIn("一模一样", r.text)

    def test_revisions_form_one_line(self):
        first = publish(self.client, author="甲")
        form = self.client.get(f"/guides/new?base={first}").text
        self.assertIn(f"基于：{first}", form)
        self.assertNotIn("作者：甲", form)  # the reviser signs their own
        better = publish(self.client, GUIDE.replace("要点：保圣盾", "要点：保圣盾，先拿偏折") + f"基于：{first}\n", author="乙")
        self.assertEqual(len(self.client.get("/api/v2/guides").json()["guides"]), 1)  # overlays get one per line
        lines = {g["id"]: g for g in self.app.db.guides()}
        self.assertEqual((lines[better]["root"], lines[better]["versions"], lines[better]["parent"]), (first, 2, first))
        page = self.client.get(f"/guides/{better}").text
        self.assertIn("基于 <a href", page)
        self.assertIn("2 个版本", page)
        self.client.post(f"/guides/{better}/like")
        self.assertEqual(self.client.get("/api/v2/guides").json()["guides"][0]["id"], better)  # the liked one leads
        self.assertIn("显示同一流派的所有版本", self.client.get("/guides").text)
        self.assertEqual(self.client.get("/guides?all=1").text.count("机械圣盾"), 2)

    def test_owner_imports_a_whole_file(self):
        many = "作者：甲\n许可：CC0 1.0\n\n" + "".join(GUIDE.replace("机械圣盾", f"变体{i}") for i in range(12))
        many += "流派：只有一张\n核心：拔线机\n"
        out = self.app.db.import_guides("匿名", many)
        self.assertEqual([n for n, _ in out], [f"变体{i}" for i in range(12)] + ["只有一张"])
        self.assertTrue(all(len(r) == 12 for _, r in out[:12]))
        self.assertIn("至少", out[12][1])
        self.assertIn("许可：CC0 1.0", self.client.get(f"/guides/{out[0][1]}.txt").text)  # the file's lines go with each
        self.assertEqual({x["license"] for x in self.client.get("/api/v2/guides").json()["guides"]}, {"CC0 1.0"})
        self.assertEqual({g["key"] for g in self.app.db.guides()}, {self.app.db.owner().public})

    def test_shell_changes_reach_the_running_node(self):
        from compassnode.db import Db
        self.assertEqual(self.client.get("/api/v2/guides").json()["guides"], [])  # the node caches the list
        shell = Db(os.environ["COMPASSNODE_DB"])  # python -m compassnode import, another process
        gid = shell.import_guides("匿名", "许可：CC0 1.0\n" + GUIDE)[0][1]
        self.assertEqual(len(self.client.get("/api/v2/guides").json()["guides"]), 1)
        shell.hide_guide(gid)
        self.assertEqual(self.client.get("/api/v2/guides").json()["guides"], [])
        self.assertEqual(self.client.get("/api/v2/buckets").json()["buckets"], {})  # hidden: not passed on either
        shell.close()

    def test_expired_guide_goes_last(self):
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
            self.assertEqual([(g["name"], g["expired"]) for g in gs], [("机械圣盾", False), ("旧流派", True)])
            self.assertEqual(gs[1]["gone"], ["拔线机"])
            self.assertEqual([g["name"] for g in self.client.get("/api/v2/guides").json()["guides"]], ["机械圣盾"])
        finally:
            st.cards.pool = real
            db._cache.clear()

    def test_check_and_cards(self):
        d = self.client.post("/api/v2/check", json={"text": GUIDE, "author": "x", "license": "CC0 1.0"}).json()
        self.assertEqual((d["error"], d["name"], d["tribes"]), ("", "机械圣盾", ["机械"]))
        self.assertEqual(d["core"][0], ["拔线机", 1])
        self.assertEqual(d["completeness"], 30)  # core cards only: the rest is hinted
        self.assertEqual(len(d["hints"]), 4)
        bad = self.client.post("/api/v2/check", json={"text": GUIDE.replace("拔线机", "拔线鸡"), "author": "x",
                                                      "license": "CC0 1.0"}).json()
        self.assertEqual(bad["unknown"], ["拔线鸡"])
        self.assertIn("对不上", bad["error"])
        self.assertIn("还没有对局数据", self.client.get("/cards").text)
        publish(self.client)
        self.push(self.items())
        page = self.client.get("/cards").text
        self.assertIn("统计 2 局", page)
        self.assertIn("/cards/偏折机器人", page)
        one = self.client.get("/cards/偏折机器人").text
        self.assertIn("常一起出现", one)
        self.assertIn("机械圣盾", one)  # the guide that uses it
        self.assertEqual(self.client.get("/cards/没有这张").status_code, 404)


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
        self.ca.post("/api/v2/items", json={"items": [
            it.make(player.for_game(r["lobby"]), "game", r, day=r["day"]) for r in self.records]})
        gid = publish(self.ca)
        self.ca.post(f"/guides/{gid}/like")
        a = ClientPeer(self.ca, "http://a")
        got = sync.pull(self.b.db, a)
        self.assertEqual(got, {"new": 4})
        self.assertEqual(sync.pull(self.b.db, a), {})  # nothing new since
        self.assertEqual(self.cb.get("/api/v2/stats/heroes").json()["source"], "社区统计 · 2 局")
        g = self.cb.get("/api/v2/guides").json()["guides"][0]
        self.assertEqual((g["id"], g["likes"], g["final_games"]), (gid, 1, 1))
        self.assertEqual(self.cb.get("/api/v2/buckets").json(), self.ca.get("/api/v2/buckets").json())

        # a like made on B reaches A too
        self.cb.post(f"/guides/{gid}/like")
        self.assertEqual(sync.pull(self.a.db, ClientPeer(self.cb, "http://b")), {"new": 1})
        self.assertEqual(self.ca.get("/api/v2/guides").json()["guides"][0]["likes"], 2)

        self.b.db.add_peer("http://a")
        self.assertEqual(self.cb.get("/api/v2/node").json()["peers"], ["http://a"])
        self.assertEqual(self.b.db.forget_peer("http://a"), 4)
        self.assertEqual(self.b.db.totals()["games"], 0)
        self.assertEqual(self.cb.get("/api/v2/guides").json()["guides"], [])


class SyncEndToEndTest(LowWork):
    """The overlay's sync thread against a real node on a local port, after a dead one."""

    def test_upload_stats_and_guides(self):
        import socket
        import threading
        import time as _time

        import uvicorn

        from taverncompass.commons.store import ItemStore
        from taverncompass.share import Sync
        from taverncompass.stats import ChainStats, JsonFileStats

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
                sync_ = Sync(d, [f"http://127.0.0.1:{dead}", live], d / "community_stats.json",
                             enabled=lambda: enabled["on"], guides_dir=d / "guides" / "社区", log=lambda m: None)
                later = 2e9  # long after the games: no rating is coming any more
                sync_.round(store, commons, ident, now=later)
                self.assertEqual(app.db.totals()["games"], 0)  # uploading is off: nothing sent
                self.assertTrue((d / "community_stats.json").exists())  # stats and guides still come down
                self.assertEqual(sorted(p.name for p in (d / "guides" / "社区").iterdir()), [f"{gid}.txt"])

                enabled["on"] = True
                sync_.round(store, commons, ident, now=later)
                self.assertEqual(app.db.totals()["games"], 2)
                self.assertEqual(store.unshared(later), [])
                self.assertEqual(commons.unpushed(live), [])
                sync_.round(store, commons, ident, now=later + 1)  # nothing is sent twice
                self.assertEqual(app.db.totals()["games"], 2)

                stats = ChainStats([JsonFileStats(d / "hero_stats.json"), JsonFileStats(d / "community_stats.json")])
                self.assertIn("社区统计 · 2 局", stats.status())

                from taverncompass.guides import GuideBook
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
