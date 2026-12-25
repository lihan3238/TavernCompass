"""The database of the format before, written anew (compassnode/convert.py)."""
import json
import sqlite3
import tempfile
import unittest
import zlib
from pathlib import Path

from compassnode.convert import convert
from compassnode.db import Db
from taverncompass.commons import items as it

from nodetests.test_server import records

OLD = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE items (id TEXT PRIMARY KEY, kind TEXT NOT NULL, author TEXT NOT NULL, day TEXT NOT NULL,
    data TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '');
CREATE TABLE refused (id TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL, author TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE blocked (author TEXT PRIMARY KEY);
CREATE TABLE peers (url TEXT PRIMARY KEY, checked TEXT, error TEXT, ok TEXT, auto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE version_checks (day TEXT NOT NULL, version TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (day, version));
"""


class ConvertTest(unittest.TestCase):
    def test_everything_still_valid_is_taken_over(self):
        me, spammer = it.Identity.new(), it.Identity.new()
        items = [it.make(me.for_game(r["lobby"]), "game", r, day=r["day"]) for r in records()]
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d) / "old.sqlite", Path(d) / "new.sqlite"
            with sqlite3.connect(old) as c:
                c.executescript(OLD)
                c.execute("INSERT INTO meta VALUES ('owner_secret', 'the owner''s key')")
                for n, i in enumerate(items, 1):
                    c.execute("INSERT INTO items VALUES (?, 'game', ?, ?, ?, '')",
                              (str(n), i["h"]["author"], i["h"]["day"], zlib.compress(json.dumps(i).encode())))
                broken = json.loads(json.dumps(items[0]))
                broken["b"]["place"] = 9
                c.execute("INSERT INTO items VALUES ('0', 'game', '', '', ?, '')", (json.dumps(broken),))
                c.execute("INSERT INTO blocked VALUES (?)", (spammer.public,))
                c.execute("INSERT INTO peers (url, auto) VALUES ('https://a.example.org', 1)")
                c.execute("INSERT INTO version_checks VALUES ('2026-12-24', '20261224.1942', 3)")
                c.execute("INSERT INTO refused VALUES (?, 'guide', '2026-12-24', ?, 'hidden: by the owner')", ("ab" * 32, me.public))
            c.close()
            self.assertEqual(sum(convert(str(old), str(new)).values()), 1, "the broken one")
            db = Db(str(new))
            self.addCleanup(db.close)
            self.assertEqual(db.totals()["games"], len(items))
            self.assertEqual(db.meta("owner_secret"), "the owner's key")
            self.assertEqual([p["url"] for p in db.peers()], ["https://a.example.org"])
            self.assertEqual(db.db.execute("SELECT version, n FROM version_checks").fetchall(), [("20261224.1942", 3)])
            self.assertEqual(db.db.execute("SELECT COUNT(*) FROM blocked").fetchone(), (1,))
            self.assertEqual(db.db.execute("SELECT reason FROM refused").fetchall(), [("hidden: by the owner",)])
            with self.assertRaises(ValueError):
                convert(str(new), str(Path(d) / "again.sqlite"))


if __name__ == "__main__":
    unittest.main()
