"""A set of items (items.py) in one SQLite file: what a node serves, and the copy an overlay
keeps to compute statistics and guide rankings itself.

The set only grows by union, like a CRDT grow-only set, so peers that have seen the same items
hold the same data whatever the order they came in. Rules that involve several items pick a
winner the same way everywhere, the smallest id:
  - one game record per author and lobby;
  - one copy of a guide per author and text; one like per author and guide;
  - at most CAPS[kind] items per author and day;
  - a retract removes its target when both have the same author.
Losers, and what this store's owner hides or blocks (moderation is local), are remembered as
refused, so syncing does not fetch them again.

Sync compares buckets (kind and day; games and traces also by the last hex digit of the id) by a
hash of their ids, then fetches only missing ids, the way BitTorrent compares piece hashes (sync.py).
An overlay keeps a sample of the games (OverlayStore); nodes keep them all.

Item bodies are kept zlib-compressed (a trace shrinks about eightfold). Derived results (stats,
rankings, the bucket listing) are cached until the data changes. A store that serves many readers
while items keep arriving (a node) sets `fresh_for`: a result then stands that many seconds (the
slow ones, rankings and card statistics, SLOW times as long) and is made again in the background
while the last one is still served.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import zlib
from collections import Counter
from datetime import date, timedelta

from .. import cards, ratings
from ..guides import parse as parse_guide
from . import items as it

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, kind TEXT NOT NULL, author TEXT NOT NULL,
    day TEXT NOT NULL, data TEXT NOT NULL, origin TEXT NOT NULL DEFAULT '');
DROP INDEX IF EXISTS items_bucket;
CREATE INDEX IF NOT EXISTS items_shard ON items(kind, day, substr(id, 64));
CREATE INDEX IF NOT EXISTS items_author ON items(author, kind, day);
CREATE TABLE IF NOT EXISTS refused (id TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL,
    author TEXT NOT NULL, reason TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS refused_bucket ON refused(kind, day);
CREATE TABLE IF NOT EXISTS games (id TEXT PRIMARY KEY, author TEXT NOT NULL, lobby TEXT NOT NULL,
    build TEXT NOT NULL, mode TEXT NOT NULL, hero TEXT NOT NULL, place INTEGER NOT NULL, board TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS games_mine ON games(author, lobby);
CREATE INDEX IF NOT EXISTS games_seat ON games(lobby, hero, place);
CREATE TABLE IF NOT EXISTS traces (id TEXT PRIMARY KEY, author TEXT NOT NULL, lobby TEXT NOT NULL, v INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS traces_mine ON traces(author, lobby, v);
CREATE TABLE IF NOT EXISTS hero_offers (game TEXT NOT NULL, hero TEXT NOT NULL, picked INTEGER NOT NULL,
    locked INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS hero_offers_game ON hero_offers(game);
CREATE TABLE IF NOT EXISTS guides (id TEXT PRIMARY KEY, cid TEXT NOT NULL, author TEXT NOT NULL,
    author_name TEXT NOT NULL, name TEXT NOT NULL, season TEXT NOT NULL, license TEXT NOT NULL,
    parent TEXT NOT NULL, text TEXT NOT NULL, day TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS guides_cid ON guides(cid);
CREATE TABLE IF NOT EXISTS likes (id TEXT PRIMARY KEY, author TEXT NOT NULL, guide TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS likes_guide ON likes(guide);
CREATE TABLE IF NOT EXISTS retracts (id TEXT PRIMARY KEY, author TEXT NOT NULL, target TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS retracts_target ON retracts(target);
CREATE TABLE IF NOT EXISTS blocked (author TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS peers (url TEXT PRIMARY KEY, checked TEXT, error TEXT, ok TEXT,
    auto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pushed (id TEXT NOT NULL, peer TEXT NOT NULL, PRIMARY KEY (id, peer));
CREATE TABLE IF NOT EXISTS peer_buckets (peer TEXT NOT NULL, bucket TEXT NOT NULL, hash TEXT NOT NULL,
    PRIMARY KEY (peer, bucket));
"""
CAPS = {"game": 60, "trace": 60, "guide": 50, "like": 300, "retract": 100}  # per author and day (a soft bound: keys are free)
GAME_DAYS = 180  # games and traces older than this are dropped: statistics follow the current seasons
PEER_DAYS = 7  # a node found automatically (auto) that has not answered for this long is forgotten
SLOW = 10  # the slow results stand this many times fresh_for
SHARDED = ("game", "trace")  # their day buckets split 16 ways by the item id's last hex digit
SAMPLE_DAYS = 28  # an overlay keeps the games of this many days (a rating weighs a 4-week-old game a quarter at most)
SAMPLE_GAMES = 2500  # and of a busy day about this many at most (OverlayStore)
RATE_GAMES = 1000  # games of a day the guide ratings read at most (records; tools/guidesim.py measured it)
MIN_GAMES = 300  # below this the latest build's stats also take in earlier builds
# One row per game seat (lobby, hero, place): two players claiming the same seat count once
SEATS = "SELECT MIN(id) FROM games GROUP BY lobby, hero, place"


def bucket_hash(ids) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()[:16]


def bucket_key(kind: str, day: str, tail: str = "") -> str:
    return f"{kind}/{day}/{tail}" if tail else f"{kind}/{day}"


def parse_key(key) -> tuple[str, str, str] | None:
    """(kind, day, tail) of a bucket key, "game/2026-12-15/a" or "guide/2026-12-15", or None when
    malformed. A tail (games and traces) of one or two hex digits: the items whose id ends in it."""
    parts = key.split("/") if isinstance(key, str) else []
    if len(parts) == 2:
        parts.append("")
    if len(parts) != 3:
        return None
    kind, day, tail = parts
    if kind not in it.KINDS or (tail and (kind not in SHARDED or len(tail) > 2 or not it.is_hex(tail, len(tail)))):
        return None
    try:
        if date.fromisoformat(day).isoformat() != day:
            return None
    except ValueError:
        return None
    return kind, day, tail


def _in_bucket(kind: str, day: str, tail: str) -> tuple[str, list]:
    """The SQL condition (and its arguments) for the items of a bucket."""
    sql, args = "kind = ? AND day = ?", [kind, day]
    if tail:
        sql += " AND substr(id, 64) = ?"
        args.append(tail[-1])
    if len(tail) == 2:
        sql += " AND substr(id, 63) = ?"
        args.append(tail)
    return sql, args


def slot(iid: str) -> int:
    """Where an item falls in an overlay's sample of a day's games, 0-255, from the id's last two hex
    digits (the last one counts most: 16 slots or more are whole buckets)."""
    return int(iid[-1], 16) * 16 + int(iid[-2], 16)


def day_share(n0: int, budget: int) -> int:
    """The largest power of two up to 256 whose slots hold about `budget` games of a day that has n0
    games in slot 0 (a 256th of the day): those with slot(id) below it."""
    m = 256
    while m > 1 and m * n0 > budget:
        m //= 2
    return m


def sample_tails(share: int) -> list[str]:
    """The tails of the slots below `share`: whole buckets ("0", "1", ...) or, below 16, parts of
    bucket "0" ("00", "10", ...)."""
    return [f"{i:x}" for i in range(share // 16)] if share >= 16 else [f"{i:x}0" for i in range(share)]


def _pack(item: dict) -> bytes:
    return zlib.compress(json.dumps(item, ensure_ascii=False, sort_keys=True).encode(), 6)


def _unpack(data) -> dict:
    """A kept item (stores before compression kept JSON text)."""
    return json.loads(zlib.decompress(data) if isinstance(data, bytes) else data)


class ItemStore:
    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self.lock = threading.RLock()  # one writer at a time; readers use their own connections
        self._cache: dict[str, tuple] = {}  # name -> (data version, monotonic time, value)
        self._making: dict[str, threading.Lock] = {}
        self._generation = 0  # invalidate() counts up: a result made before it is not kept
        self.fresh_for = 0.0  # seconds a cached result stands even if the data has changed since
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(peers)")}
        for col, decl in (("ok", "TEXT"), ("auto", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:  # a store made before the column
                self.db.execute(f"ALTER TABLE peers ADD COLUMN {col} {decl}")
        self.db.commit()
        # Changes by any connection (another thread, another process) show in this one's data_version
        self._watch = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self._watch_lock = threading.Lock()

    @property
    def db(self) -> sqlite3.Connection:
        """This thread's connection (FastAPI runs sync endpoints in a thread pool; queries that
        interleave on one connection return wrong rows)."""
        c = getattr(self._local, "db", None)
        if c is None:
            c = self._local.db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            self._conns.append(c)
        return c

    def close(self):
        for c in self._conns:
            c.close()
        self._conns.clear()
        self._local = threading.local()
        self._watch.close()

    def _version(self) -> int:
        with self._watch_lock:
            return self._watch.execute("PRAGMA data_version").fetchone()[0]

    def _cached(self, name: str, make, slow: bool = False):
        """A result that holds until the database changes (other threads and processes write
        too). With fresh_for set, it stands that long (SLOW times that when `slow`) even if the data
        has changed, and is then made again in another thread while this one is still returned."""
        version, now = self._version(), time.monotonic()
        fresh = self.fresh_for * (SLOW if slow else 1)
        hit = self._cache.get(name)
        if hit is not None and (hit[0] == version or now - hit[1] < fresh):
            return hit[2]
        lock = self._making.setdefault(name, threading.Lock())
        if hit is not None and fresh:
            if lock.acquire(blocking=False):
                threading.Thread(target=self._remake, args=(name, make, version, lock), daemon=True).start()
            return hit[2]
        with lock:
            hit = self._cache.get(name)
            if hit is not None and hit[0] == version:
                return hit[2]
            return self._keep(name, version, make)

    def _keep(self, name: str, version: int, make):
        generation = self._generation
        value = make()
        if generation == self._generation:
            self._cache[name] = (version, time.monotonic(), value)
        return value

    def _remake(self, name: str, make, version: int, lock) -> None:
        try:
            self._keep(name, version, make)
        except Exception:  # the last result keeps being served; the next request tries again
            pass
        finally:
            lock.release()
            c = getattr(self._local, "db", None)  # this thread's connection: it ends here
            if c is not None:
                c.close()
                self._local.db = None
                try:
                    self._conns.remove(c)
                except ValueError:
                    pass

    def invalidate(self) -> None:
        """Forget the cached results: what this process just changed shows at once."""
        self._generation += 1
        self._cache.clear()

    def meta(self, key: str, make=None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None and make is not None:
            with self.lock:
                self.db.execute("INSERT OR IGNORE INTO meta VALUES (?, ?)", (key, make()))
                self.db.commit()
            return self.meta(key)
        return row[0] if row else None

    # --- adding ----------------------------------------------------------------------------------
    def add(self, item, origin: str = "", today: date | None = None) -> tuple[str, str]:
        """Check and keep one item: (id, "new" | "known" | "refused"). Raises items.Rejected when the
        item itself is invalid."""
        c = it.check(item, today)
        with self.lock:
            status = self._add(c, origin)
            self.db.commit()
        return c.id, status

    def add_many(self, items, origin: str = "", today: date | None = None) -> Counter:
        got = Counter()
        for item in items:
            try:
                got[self.add(item, origin, today)[1]] += 1
            except it.Rejected:
                got["invalid"] += 1
        return got

    def _add(self, c: it.Checked, origin: str) -> str:
        q = self.db.execute
        if q("SELECT 1 FROM items WHERE id = ?", (c.id,)).fetchone():
            return "known"
        if q("SELECT 1 FROM refused WHERE id = ?", (c.id,)).fetchone():
            return "refused"
        if q("SELECT 1 FROM blocked WHERE author = ?", (c.author,)).fetchone():
            return self._refuse(c, "blocked")
        if c.kind != "retract" and q("SELECT 1 FROM retracts WHERE target = ? AND author = ?",
                                     (c.id, c.author)).fetchone():
            return self._refuse(c, "retracted")
        if not self.keeps(c.kind, c.day, c.id, own=not origin):
            if c.kind in SHARDED and c.day < (date.today() - timedelta(days=GAME_DAYS)).isoformat():
                return self._refuse(c, "old")
            return "refused"  # this store does not keep such items (a node's trace policy, an overlay's sample): not recorded
        rival = self._rival(c)
        if rival is not None:
            if rival < c.id:
                return self._refuse(c, "duplicate")
            self._evict(rival, "duplicate")
        q("INSERT INTO items (id, kind, author, day, data, origin) VALUES (?,?,?,?,?,?)",
          (c.id, c.kind, c.author, c.day, _pack(c.item), origin))
        f = c.facts
        if c.kind == "game":
            q("INSERT INTO games VALUES (?,?,?,?,?,?,?,?)", (c.id, c.author, f["lobby"], f["build"], f["mode"],
                                                             f["hero"], f["place"], json.dumps(f["board"])))
            for o in f["options"]:
                b = it.base_hero_id(o)
                q("INSERT INTO hero_offers VALUES (?,?,?,?)", (c.id, b, int(b == f["hero"]), int(o in f["locked"])))
        elif c.kind == "trace":
            q("INSERT INTO traces VALUES (?,?,?,?)", (c.id, c.author, f["lobby"], f["v"]))
        elif c.kind == "guide":
            comp = f["comp"]
            q("INSERT INTO guides VALUES (?,?,?,?,?,?,?,?,?,?)",
              (c.id, f["cid"], c.author, comp.author[:40], comp.name[:60], comp.season[:40], comp.license[:60],
               comp.parent, c.item["b"]["text"], c.day))
        elif c.kind == "like":
            q("INSERT INTO likes VALUES (?,?,?)", (c.id, c.author, f["guide"]))
        else:
            q("INSERT INTO retracts VALUES (?,?,?)", (c.id, c.author, f["item"]))
            if q("SELECT 1 FROM items WHERE id = ? AND author = ?", (f["item"], c.author)).fetchone():
                self._evict(f["item"], "retracted")
        over = q("SELECT id FROM items WHERE author = ? AND kind = ? AND day = ? ORDER BY id LIMIT -1 OFFSET ?",
                 (c.author, c.kind, c.day, CAPS[c.kind])).fetchall()
        for (iid,) in over:
            self._evict(iid, "over the daily cap")
        return "refused" if any(iid == c.id for (iid,) in over) else "new"

    def _rival(self, c: it.Checked) -> str | None:
        """The kept item that says the same thing as `c` (only one of the two may stay)."""
        f, q = c.facts, self.db.execute
        if c.kind == "game":
            row = q("SELECT id FROM games WHERE author = ? AND lobby = ?", (c.author, f["lobby"])).fetchone()
        elif c.kind == "trace":
            row = q("SELECT id FROM traces WHERE author = ? AND lobby = ? AND v = ?", (c.author, f["lobby"], f["v"])).fetchone()
        elif c.kind == "guide":
            row = q("SELECT id FROM guides WHERE author = ? AND cid = ?", (c.author, f["cid"])).fetchone()
        elif c.kind == "like":
            row = q("SELECT id FROM likes WHERE author = ? AND guide = ?", (c.author, f["guide"])).fetchone()
        else:
            row = q("SELECT id FROM retracts WHERE author = ? AND target = ?", (c.author, f["item"])).fetchone()
        return row[0] if row else None

    def _refuse(self, c: it.Checked, reason: str) -> str:
        self.db.execute("INSERT OR IGNORE INTO refused VALUES (?,?,?,?,?)", (c.id, c.kind, c.day, c.author, reason))
        return "refused"

    def _drop(self, iid: str) -> tuple | None:
        """Delete a kept item; returns its (kind, day, author), or None."""
        row = self.db.execute("SELECT kind, day, author FROM items WHERE id = ?", (iid,)).fetchone()
        if row is None:
            return None
        kind = row[0]
        self.db.execute("DELETE FROM items WHERE id = ?", (iid,))
        self.db.execute(f"DELETE FROM {kind}s WHERE id = ?", (iid,))
        if kind == "game":
            self.db.execute("DELETE FROM hero_offers WHERE game = ?", (iid,))
        self.db.execute("DELETE FROM pushed WHERE id = ?", (iid,))
        return row

    def _evict(self, iid: str, reason: str) -> None:
        row = self._drop(iid)
        if row is not None:
            self.db.execute("INSERT OR REPLACE INTO refused VALUES (?,?,?,?,?)", (iid, *row, reason))

    # --- local moderation --------------------------------------------------------------------------
    def hide_guide(self, cid: str, hidden: bool = True) -> int:
        """Take every copy of a guide off this store (or let them come back with the next sync)."""
        with self.lock:
            if hidden:
                ids = [r[0] for r in self.db.execute("SELECT id FROM guides WHERE cid = ?", (cid,))]
                for iid in ids:
                    self._evict(iid, "hidden:" + cid)
            else:
                ids = [r[0] for r in self.db.execute("SELECT id FROM refused WHERE reason = ?", ("hidden:" + cid,))]
                self.db.execute("DELETE FROM refused WHERE reason = ?", ("hidden:" + cid,))
                self.db.execute("DELETE FROM peer_buckets")  # look again everywhere
            self.db.commit()
        self.invalidate()
        return len(ids)

    def block(self, author: str, blocked: bool = True) -> int:
        """Refuse everything a key signed (spam), or stop refusing it."""
        with self.lock:
            if blocked:
                self.db.execute("INSERT OR IGNORE INTO blocked VALUES (?)", (author,))
                ids = [r[0] for r in self.db.execute("SELECT id FROM items WHERE author = ?", (author,))]
                for iid in ids:
                    self._evict(iid, "blocked")
            else:
                self.db.execute("DELETE FROM blocked WHERE author = ?", (author,))
                ids = [r[0] for r in self.db.execute("SELECT id FROM refused WHERE author = ? AND reason = 'blocked'",
                                                     (author,))]
                self.db.execute("DELETE FROM refused WHERE author = ? AND reason = 'blocked'", (author,))
                self.db.execute("DELETE FROM peer_buckets")
            self.db.commit()
        self.invalidate()
        return len(ids)

    def keep_days(self, kind: str) -> int | None:
        """How many days back this store keeps items of `kind`: None, all of them; 0, none."""
        return GAME_DAYS if kind in ("game", "trace") else None

    def _cut(self, days: int, today: date | None) -> str:
        return "9999" if days == 0 else ((today or date.today()) - timedelta(days=days)).isoformat()

    def keeps(self, kind: str, day: str, iid: str = "", own: bool = False, today: date | None = None) -> bool:
        """Whether this store keeps an item of `kind` and `day` (with the id `iid`, when known; `own`:
        made here)."""
        days = self.keep_days(kind)
        return days is None or day >= self._cut(days, today)

    def reference(self, kind: str) -> str | None:
        """The tail of the part of a day's games this store reads its share of the day from (OverlayStore):
        a pull brings it up to date first."""
        return None

    def takes(self, kind: str, day: str, tail: str = "") -> list[str] | None:
        """How much of a peer's bucket this store takes: None, all of it; else the tails of its parts
        to fetch (none, or some of OverlayStore's sample)."""
        return None

    def prune(self, today: date | None = None) -> int:
        """Drop the items older than this store keeps (and forget having refused them)."""
        n = 0
        with self.lock:
            for kind in it.KINDS:
                days = self.keep_days(kind)
                if days is None:
                    continue
                cut = self._cut(days, today)
                ids = [r[0] for r in self.db.execute("SELECT id FROM items WHERE kind = ? AND day < ?", (kind, cut))]
                for iid in ids:
                    self._drop(iid)
                self.db.execute("DELETE FROM refused WHERE kind = ? AND day < ?", (kind, cut))
                self.db.execute("DELETE FROM peer_buckets WHERE bucket > ? AND bucket < ?", (kind + "/", f"{kind}/{cut}"))
                n += len(ids)
            self.db.commit()
        return n

    # --- serving and syncing -------------------------------------------------------------------------
    def buckets(self) -> dict[str, list]:
        """{bucket key: [count, hash of the sorted ids]} of everything this store serves: "kind/day",
        and for games and traces "kind/day/x", x the last hex digit of the ids."""
        sharded = ",".join(f"'{k}'" for k in SHARDED)

        def make():
            out: dict[str, list] = {}
            for kind, day, tail, ids in self.db.execute(
                    f"SELECT kind, day, CASE WHEN kind IN ({sharded}) THEN substr(id, 64) ELSE '' END,"
                    " group_concat(id, ' ') FROM items GROUP BY 1, 2, 3"):
                ids = ids.split(" ")
                out[bucket_key(kind, day, tail)] = [len(ids), bucket_hash(ids)]
            return out
        return self._cached("buckets", make)

    def bucket_ids(self, key: str) -> list[str]:
        """The ids in a bucket, by any key parse_key reads: a whole day ("game/2026-12-15"), one of
        its 16 buckets ("game/2026-12-15/a") or a 256th of it ("game/2026-12-15/3a")."""
        p = parse_key(key)
        if p is None:
            return []
        where, args = _in_bucket(*p)
        return [r[0] for r in self.db.execute(f"SELECT id FROM items WHERE {where} ORDER BY id", args)]

    def settled_hash(self, key: str) -> str:
        """The hash of what this store has decided about a bucket (kept or refused): when a peer
        serves exactly that, there is nothing to fetch from it."""
        p = parse_key(key)
        if p is None:
            return ""
        where, args = _in_bucket(*p)
        ids = [r[0] for r in self.db.execute(f"SELECT id FROM items WHERE {where} UNION"
                                             f" SELECT id FROM refused WHERE {where}", args + args)]
        return bucket_hash(ids)

    def unknown(self, ids) -> list[str]:
        """The ids this store has neither kept nor refused."""
        out = []
        for iid in ids:
            if it.is_hex(iid, 64) and not self.db.execute(
                    "SELECT 1 FROM items WHERE id = ? UNION SELECT 1 FROM refused WHERE id = ?", (iid, iid)).fetchone():
                out.append(iid)
        return out

    def get(self, ids) -> list[dict]:
        out = []
        for iid in ids:
            row = self.db.execute("SELECT data FROM items WHERE id = ?", (iid,)).fetchone()
            if row:
                out.append(_unpack(row[0]))
        return out

    def all_items(self, kinds=it.KINDS):
        for (data,) in self.db.execute(f"SELECT data FROM items WHERE kind IN ({','.join('?' * len(kinds))})"
                                       " ORDER BY kind, day, id", kinds):
            yield _unpack(data)

    def seen_bucket(self, peer: str, key: str) -> str | None:
        row = self.db.execute("SELECT hash FROM peer_buckets WHERE peer = ? AND bucket = ?", (peer, key)).fetchone()
        return row[0] if row else None

    def mark_bucket(self, peer: str, key: str, h: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO peer_buckets VALUES (?,?,?)", (peer, key, h))
            self.db.commit()

    def newest_day(self, kinds=it.KINDS) -> str | None:
        return self.db.execute(f"SELECT MAX(day) FROM items WHERE kind IN ({','.join('?' * len(kinds))})",
                               kinds).fetchone()[0]

    def unpushed(self, peer: str) -> list[str]:
        """Items made here (not copied from anywhere) that have not been sent to `peer`."""
        return [r[0] for r in self.db.execute("SELECT id FROM items WHERE origin = '' AND id NOT IN"
                                              " (SELECT id FROM pushed WHERE peer = ?) ORDER BY id", (peer.rstrip("/"),))]

    def mark_pushed(self, peer: str, ids) -> None:
        with self.lock:
            self.db.executemany("INSERT OR IGNORE INTO pushed VALUES (?, ?)", [(i, peer.rstrip("/")) for i in ids])
            self.db.commit()

    def add_peer(self, url: str, auto: bool = False) -> None:
        """Follow a node: one the owner chose, or (auto) one found by peer exchange or announced;
        those are forgotten after PEER_DAYS without an answer."""
        with self.lock:
            self.db.execute("INSERT INTO peers (url, ok, auto) VALUES (?, ?, ?) ON CONFLICT(url) DO UPDATE"
                            " SET auto = MIN(auto, excluded.auto)", (url.rstrip("/"), date.today().isoformat(), int(auto)))
            self.db.commit()

    def peer_checked(self, url: str, error: str | None) -> None:
        today = date.today().isoformat()
        with self.lock:
            self.db.execute("UPDATE peers SET checked = ?, error = ?, ok = CASE WHEN ? IS NULL THEN ? ELSE ok END"
                            " WHERE url = ?", (today, error, error, today, url.rstrip("/")))
            self.db.commit()

    def peers(self) -> list[dict]:
        return [{"url": u, "checked": t, "error": e, "ok": ok, "auto": bool(a)}
                for u, t, e, ok, a in self.db.execute("SELECT url, checked, error, ok, auto FROM peers ORDER BY url")]

    def prune_peers(self, today: date | None = None) -> list[str]:
        """Forget the nodes found automatically that have not answered for PEER_DAYS."""
        cut = ((today or date.today()) - timedelta(days=PEER_DAYS)).isoformat()
        with self.lock:
            gone = [r[0] for r in self.db.execute("SELECT url FROM peers WHERE auto = 1 AND COALESCE(ok, '') < ?",
                                                  (cut,))]
            for url in gone:
                self.db.execute("DELETE FROM peers WHERE url = ?", (url,))
                self.db.execute("DELETE FROM peer_buckets WHERE peer = ?", (url,))
            self.db.commit()
        return gone

    def forget_peer(self, url: str) -> int:
        """Stop following a peer and drop the items that came from it."""
        url = url.rstrip("/")
        with self.lock:
            ids = [r[0] for r in self.db.execute("SELECT id FROM items WHERE origin = ?", (url,))]
            for iid in ids:
                self._evict(iid, "forgotten")
            self.db.execute("DELETE FROM refused WHERE reason = 'forgotten'")
            self.db.execute("DELETE FROM peers WHERE url = ?", (url,))
            self.db.execute("DELETE FROM peer_buckets WHERE peer = ?", (url,))
            self.db.commit()
        self.invalidate()
        return len(ids)

    # --- statistics --------------------------------------------------------------------------------
    def builds_for_stats(self, mode="solo") -> list[str]:
        """The latest build, plus earlier ones (newest first) until there are MIN_GAMES games."""
        rows = self.db.execute(f"SELECT build, COUNT(*) FROM games WHERE mode = ? AND id IN ({SEATS})"
                               " GROUP BY build ORDER BY CAST(build AS INTEGER) DESC", (mode,)).fetchall()
        out, n = [], 0
        for build, count in rows:
            out.append(build)
            n += count
            if n >= MIN_GAMES:
                break
        return out

    def hero_stats(self, builds: list[str] | None = None, mode="solo") -> dict:
        """Per base hero: games, average place, top-4 and first rates, pick rate when offered and not
        locked."""
        builds = self.builds_for_stats(mode) if builds is None else builds
        if not builds:
            return {}
        q = ",".join("?" * len(builds))
        out = {}
        for hero, n, avg, top4, first in self.db.execute(
                f"SELECT hero, COUNT(*), AVG(place), AVG(place <= 4), AVG(place = 1) FROM games"
                f" WHERE mode = ? AND build IN ({q}) AND id IN ({SEATS}) GROUP BY hero", (mode, *builds)):
            out[hero] = {"games": n, "avg_place": round(avg, 3), "top4": round(top4, 3), "first": round(first, 3)}
        for hero, offered, picked in self.db.execute(
                f"SELECT o.hero, COUNT(*), SUM(o.picked) FROM hero_offers o JOIN games g ON g.id = o.game"
                f" WHERE g.mode = ? AND g.build IN ({q}) AND g.id IN ({SEATS}) AND o.locked = 0 GROUP BY o.hero",
                (mode, *builds)):
            out.setdefault(hero, {"games": 0})["pick_rate"] = round(picked / offered, 3)
            out[hero]["offered"] = offered
        return out

    def stats_file(self) -> dict:
        """The hero statistics in the format of hero_stats.json (what the overlay reads)."""
        return self._cached("stats_file", self._stats_file)

    def _stats_file(self) -> dict:
        builds = self.builds_for_stats()
        heroes = self.hero_stats(builds)
        n = sum(h.get("games", 0) for h in heroes.values())
        more = " 含旧版本" if len(builds) > 1 else ""  # the newest build alone has too few games
        return {"source": f"社区统计 {n} 局{more}", "updated": date.today().isoformat(), "builds": builds,
                "heroes": heroes}

    def totals(self) -> dict:
        return self._cached("totals", self._totals)

    def _totals(self) -> dict:
        q = self.db.execute
        return {"games": q(f"SELECT COUNT(*) FROM games WHERE id IN ({SEATS})").fetchone()[0],
                "players": q("SELECT COUNT(DISTINCT author) FROM games").fetchone()[0],
                "guides": q("SELECT COUNT(DISTINCT cid) FROM guides").fetchone()[0],
                "items": q("SELECT COUNT(*) FROM items").fetchone()[0],
                "peers": q("SELECT COUNT(*) FROM peers").fetchone()[0]}

    # --- guides ------------------------------------------------------------------------------------
    def guide_text(self, cid: str) -> str | None:
        row = self.db.execute("SELECT text FROM guides WHERE cid = ? ORDER BY id LIMIT 1", (cid,)).fetchone()
        return row[0] if row else None

    def records(self) -> list[dict]:
        """What the guide ratings learn from (ratings.rated_part): the games of the SAMPLE_DAYS days
        up to the newest one, and of each day those below the share that keeps RATE_GAMES of them,
        chosen like an overlay's sample (OverlayStore). So a node and the overlays holding those
        games rate the same ones, and rating costs the same however many games a day the community
        plays."""
        def make():
            newest = self.db.execute("SELECT MAX(day) FROM items WHERE kind = 'game'").fetchone()[0]
            if not newest:
                return []
            cut = (date.fromisoformat(newest) - timedelta(days=SAMPLE_DAYS - 1)).isoformat()
            n0 = dict(self.db.execute("SELECT day, COUNT(*) FROM items WHERE kind = 'game' AND day >= ?"
                                      " AND substr(id, 63) = '00' GROUP BY day", (cut,)).fetchall())
            return [ratings.rated_part(_unpack(d)["b"]) for iid, day, d in self.db.execute(
                "SELECT id, day, data FROM items WHERE kind = 'game' AND day >= ?", (cut,))
                if slot(iid) < day_share(n0.get(day, 0), RATE_GAMES)]
        return self._cached("records", make, slow=True)

    def guide_comps(self) -> list:
        """Every guide, one per text (its first publisher's copy: the smallest item id), parsed, with
        the day it was published and its likes: what the ratings judge (taverncompass.ratings)."""
        return self._cached("guide_comps", self._guide_comps)

    def _guide_comps(self) -> list:
        likes = dict(self.db.execute("SELECT guide, COUNT(DISTINCT author) FROM likes GROUP BY guide").fetchall())
        out = []
        for cid, text, day in self.db.execute("SELECT cid, text, day FROM guides"
                                              " WHERE id IN (SELECT MIN(id) FROM guides GROUP BY cid)"):
            found = parse_guide(text)
            if found:
                c = found[0]
                c.id, c.day, c.likes = cid, day, likes.get(cid, 0)
                out.append(c)
        return out

    def guides(self) -> list[dict]:
        """Every guide (one row per text, its first publisher) with its likes, versions, rating and
        status (taverncompass.ratings: learned from the game records; retired with a reason); best
        first: active ones before retired ones, rated ones by their rating, then by likes, then the
        newest. A revision ("基于") is listed with the other versions of its line (`root`)."""
        return self._cached("guides", self._rank_guides, slow=True)

    def _rank_guides(self) -> list[dict]:
        rows = {r[0]: r for r in self.db.execute(
            "SELECT g.cid, g.author, g.author_name, g.license, g.parent, i.rowid"
            " FROM guides g JOIN items i ON i.id = g.id"
            " WHERE g.id IN (SELECT MIN(id) FROM guides GROUP BY cid)").fetchall()}
        comps = [c for c in self.guide_comps() if c.id in rows]
        rated = ratings.rate(self.records(), comps)
        out = []
        for c in comps:
            _cid, key, author, lic, parent, seq = rows[c.id]
            r = rated.get(c.id) or ratings.Rating(c.id)
            out.append({"id": c.id, "key": key, "author": author, "name": c.name, "season": c.season, "license": lic,
                        "day": c.day, "parent": parent if parent in rows else "", "root": r.line,
                        "tribes": c.tribes, "core": c.core, "extra": c.extra, "heroes": c.heroes,
                        "timing": c.timing, "rating": c.rating, "likes": c.likes, **r.as_dict(),
                        "turns": r.turns, "places": r.places, "final_places": r.final_places, "seq": seq})
        out.sort(key=lambda g: (g["status"] == "retired", g["tier"] is None, g["delta"] if g["tier"] else 0,
                                -g["likes"], -g["seq"]))
        lines = Counter(g["root"] for g in out)
        for g in out:
            g["versions"] = lines[g["root"]]
        return out

    def active_guides(self) -> list[dict]:
        """The guides not retired, best first: what overlays offer."""
        return [g for g in self.guides() if g["status"] == "active"]

    def liked(self, cid: str, author: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM likes WHERE guide = ? AND author = ?", (cid, author)).fetchone())

    # --- cards ---------------------------------------------------------------------------------------
    def _boards(self, builds: list[str]) -> list[tuple[set, int]]:
        if not builds:
            return []
        q = ",".join("?" * len(builds))
        return self._cached("boards:" + ",".join(builds), lambda: [
            ({cards.name_of(c) for c in json.loads(b)} - {""}, p) for b, p in self.db.execute(
                f"SELECT board, place FROM games WHERE mode = 'solo' AND build IN ({q}) AND id IN ({SEATS})", builds)],
            slow=True)

    def card_usage(self) -> tuple[list[dict], int, list[str]]:
        """Per shop pool card, on the final boards of the latest builds' solo games: on how many,
        their share, average place and top-4 rate. Returns (rows by boards, boards, builds)."""
        return self._cached("card_usage", self._card_usage, slow=True)

    def _card_usage(self) -> tuple[list[dict], int, list[str]]:
        builds = self.builds_for_stats()
        boards = self._boards(builds)
        tiers = cards.tier_by_name()
        places: dict[str, list] = {}
        for names, p in boards:
            for n in names:
                if n in tiers:
                    places.setdefault(n, []).append(p)
        rows = [{"name": n, "tier": tiers[n], "boards": len(ps), "share": len(ps) / len(boards),
                 "avg_place": sum(ps) / len(ps), "top4": sum(x <= 4 for x in ps) / len(ps)} for n, ps in places.items()]
        rows.sort(key=lambda r: (-r["boards"], r["avg_place"], r["name"]))
        return rows, len(boards), builds

    def card_together(self, name: str, top: int = 12) -> list[tuple[str, float]]:
        """Cards most often on the same final board as `name`, with the share of its boards."""
        def make():
            mine = [names for names, _ in self._boards(self.card_usage()[2]) if name in names]
            tiers = cards.tier_by_name()
            seen = Counter(n for names in mine for n in names if n != name and n in tiers)
            return [(n, k / len(mine)) for n, k in seen.most_common(top)]
        return self._cached(f"together:{name}:{top}", make, slow=True)


class OverlayStore(ItemStore):
    """An overlay's copy: every guide, like and retract, but of the games only the last SAMPLE_DAYS
    days, and of a busy day only those whose slot (from the id) is below the day's share. The share
    is the largest power of two up to 256 that keeps about SAMPLE_GAMES games that day, judged from
    the games in slot 0 (always kept), so every overlay holding the same games keeps the same ones
    and computes the same numbers. An id comes out of the proof of work, so getting games into the
    sample costs a spammer as much as getting the same share into the whole commons. The overlay's
    own items stay until sent to a node."""

    def share(self, day: str) -> int:
        """Games of `day` are kept when slot(id) < this (of 256)."""
        n = self.db.execute("SELECT COUNT(*) FROM items WHERE kind = 'game' AND day = ? AND substr(id, 64) = '0'"
                            " AND substr(id, 63) = '00'", (day,)).fetchone()[0]
        return day_share(n, SAMPLE_GAMES)

    def keeps(self, kind: str, day: str, iid: str = "", own: bool = False, today: date | None = None) -> bool:
        if not super().keeps(kind, day, iid, own, today):
            return False
        if kind != "game" or own:
            return True
        return day >= self._cut(SAMPLE_DAYS, today) and (not iid or slot(iid) < self.share(day))

    def reference(self, kind: str) -> str | None:
        return "00" if kind == "game" else None

    def takes(self, kind: str, day: str, tail: str = "") -> list[str] | None:
        share = self.share(day) if kind == "game" else 256
        if share == 256:
            return None
        tails = sample_tails(share)
        if any(tail.endswith(t) for t in tails):
            return None
        return [t for t in tails if t.endswith(tail)]

    def prune(self, today: date | None = None) -> int:
        """Also drop the games that fell out of the window or the sample (not our own before they are sent)."""
        n = super().prune(today)
        cut = self._cut(SAMPLE_DAYS, today)
        with self.lock:
            shares, drop = {}, []
            for iid, day in self.db.execute("SELECT id, day FROM items WHERE kind = 'game'"
                                            " AND (origin != '' OR id IN (SELECT id FROM pushed))").fetchall():
                if day >= cut and day not in shares:
                    shares[day] = self.share(day)
                if day < cut or slot(iid) >= shares[day]:
                    drop.append(iid)
            for iid in drop:
                self._drop(iid)
            self.db.execute("DELETE FROM refused WHERE kind = 'game' AND day < ?", (cut,))
            self.db.execute("DELETE FROM peer_buckets WHERE bucket > 'game/' AND bucket < ?", (f"game/{cut}",))
            self.db.commit()
        return n + len(drop)
