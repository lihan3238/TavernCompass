"""A set of items (items.py) in one SQLite file: what a node serves, and the copy an overlay
keeps to compute statistics and guide rankings itself.

The set only grows by union, like a CRDT grow-only set, so peers that have seen the same items
hold the same data whatever the order they came in. Rules that involve several items pick a
winner the same way everywhere, the smallest short id:
  - one item per author, kind and subject (items.check_body): one record and one trace of a lobby,
    one copy of a guide, one like of it; of two traces the newer format wins first;
  - at most CAPS[kind] items per author and day;
  - a retract removes its target when both have the same author.
Losers, and what this store's owner hides or blocks (moderation is local), are remembered as
refused, so syncing does not fetch them again.

One table holds every kind: a row is an item as it is sent (items.pack) with the few numbers that
find it, numbered in the order of arrival; statistics, guides and likes are read from the bodies.
Sync compares buckets (kind and day; games and traces also by the last hex digit of the id) by a
hash of their ids, then lists only what came into a changed one since the last visit (`cursor`),
and fetches what is missing (sync.py). An overlay keeps a sample of the games (OverlayStore);
nodes keep them all.

Derived results (stats, rankings, the bucket listing) are cached until an item of a kind they are made
from comes or goes. A store that serves many readers while items keep arriving (a node) sets `fresh_for`:
a result then stands that many seconds (the slow ones, statistics and rankings, SLOW times as long) and is
made again in the background while the last one is still served. Made again, it reads what is new: the
games already read and the days that did not change are kept.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .. import cards, ratings
from ..guides import parse as parse_guide
from . import items as it

FORMAT = 3  # of the file (PRAGMA user_version)
SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE items (n INTEGER PRIMARY KEY AUTOINCREMENT, short INTEGER NOT NULL UNIQUE, kind TEXT NOT NULL,
    day TEXT NOT NULL, author INTEGER NOT NULL, subject INTEGER NOT NULL, origin INTEGER NOT NULL, data BLOB NOT NULL);
CREATE UNIQUE INDEX items_one ON items(author, kind, subject);
CREATE INDEX items_bucket ON items(kind, day, short & 15, short);
CREATE TABLE refused (short INTEGER PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL, author INTEGER NOT NULL,
    reason TEXT NOT NULL);
CREATE INDEX refused_bucket ON refused(kind, day);
CREATE TABLE blocked (author INTEGER PRIMARY KEY);
CREATE TABLE peers (n INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE, checked TEXT, error TEXT, ok TEXT,
    auto INTEGER NOT NULL DEFAULT 0, pushed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE peer_buckets (peer INTEGER NOT NULL, bucket TEXT NOT NULL, hash TEXT NOT NULL, cursor TEXT NOT NULL,
    PRIMARY KEY (peer, bucket)) WITHOUT ROWID;
"""
OWN, ELSEWHERE = 0, -1  # origin of an item made here, and of one that came in a file; else its peer's n
CAPS = {"game": 60, "trace": 60, "guide": 50, "like": 300, "retract": 100}  # per author and day (a soft bound: keys are free)
GAME_DAYS = 180  # games and traces older than this are dropped: statistics follow the current seasons
PEER_DAYS = 7  # a node found automatically (auto) that has not answered for this long is forgotten
SLOW = 10  # the slow results stand this many times fresh_for
SHARDED = ("game", "trace")  # their day buckets split 16 ways by the item id's last hex digit
SAMPLE_DAYS = 28  # an overlay keeps the games of this many days (a rating weighs a 4-week-old game a quarter at most)
SAMPLE_GAMES = 2500  # and of a busy day about this many at most (OverlayStore)
RATE_GAMES = 1000  # games of a day the statistics and ratings read at most (records; tools/guidesim.py measured it)
MIN_GAMES = 300  # below this the latest build's stats also take in earlier builds


def bucket_hash(shorts) -> str:
    return hashlib.sha256("".join(sorted(shorts)).encode()).hexdigest()[:16]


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
        sql += " AND short & 15 = ?"
        args.append(int(tail[-1], 16))
    if len(tail) == 2:
        sql += " AND short & 255 = ?"
        args.append(int(tail, 16))
    return sql, args


def slot(short: int) -> int:
    """Where an item falls in an overlay's sample of a day's games, 0-255, from the id's last two hex
    digits (the last one counts most: 16 slots or more are whole buckets)."""
    return (short & 15) * 16 + (short >> 4 & 15)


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


class ItemStore:
    CACHE = False  # whether the file can be made anew from the nodes (OverlayStore)

    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self._conns: dict[threading.Thread, sqlite3.Connection] = {}
        self.lock = threading.RLock()  # one writer at a time; readers use their own connections
        self._cache: dict[str, tuple] = {}  # name -> (state of its kinds, monotonic time, value, kinds)
        self._making: dict[str, threading.Lock] = {}
        self._forgotten = Counter()  # kind -> invalidate() calls: a result made before one is not kept
        self.fresh_for = 0.0  # seconds a cached result stands even if the data has changed since
        self._days: dict[tuple, tuple] = {}  # (kind, day) -> (its state, its buckets): buckets
        self._games: dict[int, dict] = {}  # short -> its rated_part: records
        self._open()
        # Changes by any connection (another thread, another process) show in this one's data_version
        self._watch = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self._watch_lock = threading.Lock()
        self._seen: tuple = (None, {})  # data_version, and kind -> (items, the last one's n) then

    def _open(self) -> None:
        """Make the tables of a new file."""
        had = self.db.execute("PRAGMA user_version").fetchone()[0]
        new = had != FORMAT
        if new and self.db.execute("SELECT 1 FROM sqlite_master").fetchone():
            if not self.CACHE:
                raise ValueError(f"{self.path}: made by another version of this program (format {had}, not {FORMAT})")
            self.close()
            for end in ("", "-wal", "-shm"):
                Path(self.path + end).unlink(missing_ok=True)
        self.db.execute("PRAGMA journal_mode = WAL")
        if new:
            self.db.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version = {FORMAT}; COMMIT;")
        rules = hashlib.sha256(cards.PATH.read_bytes()).hexdigest()[:16]
        if self.meta("rules") != rules:  # what an older card table did not know may be valid now: listed again
            self.db.execute("DELETE FROM peer_buckets")
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('rules', ?)", (rules,))
            self.db.commit()

    @property
    def db(self) -> sqlite3.Connection:
        """This thread's connection (FastAPI runs sync endpoints in a thread pool; queries that
        interleave on one connection return wrong rows)."""
        c = getattr(self._local, "db", None)
        if c is None:
            for t in [t for t in list(self._conns) if not t.is_alive()]:  # a thread pool's come and go
                if (left := self._conns.pop(t, None)) is not None:
                    left.close()
            c = self._local.db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            self._conns[threading.current_thread()] = c
        return c

    def close(self):
        for c in list(self._conns.values()):
            c.close()
        self._conns.clear()
        self._local = threading.local()
        if hasattr(self, "_watch"):
            self._watch.close()

    def _state(self, kinds) -> tuple:
        """Which items of `kinds` there are, in short: how many of each, and the last one's n."""
        with self._watch_lock:
            version = self._watch.execute("PRAGMA data_version").fetchone()[0]
            if version != self._seen[0]:
                self._seen = version, {kind: state for kind, *state in self._watch.execute(
                    "SELECT kind, COUNT(*), MAX(n) FROM items GROUP BY kind")}
            return tuple(self._seen[1].get(k) for k in kinds)

    def _cached(self, name: str, make, kinds=it.KINDS, slow: bool = False):
        """A result made from the items of `kinds`: it holds until one of them comes or goes (other
        threads and processes write too). With fresh_for set, it stands that long (SLOW times that when
        `slow`) even so, and is then made again in another thread while this one is still returned. A
        result made from one that was behind is behind too: it stands as long, but is never up to date."""
        now, fresh = time.monotonic(), self.fresh_for * (SLOW if slow else 1)
        making = getattr(self._local, "making", False)
        hit = self._cache.get(name)
        stands = hit is not None and now - hit[1] < fresh
        if stands and not making:
            return hit[2]
        state = self._state(kinds)
        if hit is not None and hit[0] == state:
            return hit[2]
        if stands:
            self._local.behind = True
            return hit[2]
        lock = self._making.setdefault(name, threading.Lock())
        if hit is not None and fresh and not making:
            if lock.acquire(blocking=False):
                threading.Thread(target=self._remake, args=(name, make, kinds, state, lock), daemon=True).start()
            return hit[2]
        with lock:
            hit = self._cache.get(name)
            if hit is not None and hit[0] == state:
                return hit[2]
            return self._keep(name, make, kinds, state)

    def _keep(self, name: str, make, kinds, state: tuple):
        forgotten = [self._forgotten[k] for k in kinds]
        making, behind = getattr(self._local, "making", False), getattr(self._local, "behind", False)
        self._local.making, self._local.behind = True, False
        try:
            value = make()
        finally:
            made_behind = self._local.behind
            self._local.making, self._local.behind = making, behind or made_behind
        if forgotten == [self._forgotten[k] for k in kinds]:
            self._cache[name] = (None if made_behind else state, time.monotonic(), value, kinds)
        return value

    def _remake(self, name: str, make, kinds, state: tuple, lock) -> None:
        try:
            self._keep(name, make, kinds, state)
        except Exception:  # the last result keeps being served; the next request tries again
            pass
        finally:
            lock.release()
            c = getattr(self._local, "db", None)  # this thread's connection: it ends here
            if c is not None:
                c.close()
                self._local.db = None
                self._conns.pop(threading.current_thread(), None)

    def invalidate(self, *kinds: str) -> None:
        """Forget the results made from items of these kinds (none named: all of them): what this process
        just changed shows at once."""
        kinds = kinds or it.KINDS
        self._forgotten.update(kinds)
        for name in [name for name, hit in list(self._cache.items()) if set(kinds) & set(hit[3])]:
            self._cache.pop(name, None)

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
        """Check and keep one item, packed or not: (id, "new" | "known" | "refused"). `origin`: the peer
        it came from, or "file"; "", made here. Raises items.Rejected when the item itself is invalid."""
        packed = None
        if not isinstance(item, dict):
            packed, item = item, it.unpack(item)
            iid = it.sha256_hex(it.canonical(item["h"]))
            if self.db.execute("SELECT 1 FROM items WHERE short = ?", (it.number(iid[-it.SHORT:]),)).fetchone():
                return iid, "known"
        c = it.check(item, today)
        if packed is None or len(packed) > c.size:  # packed badly: packed anew
            packed = it.pack(item)
        with self.lock:
            status = self._add(c, packed, origin)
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

    def _peer(self, url: str) -> int | None:
        row = self.db.execute("SELECT n FROM peers WHERE url = ?", (url.rstrip("/"),)).fetchone()
        return row[0] if row else None

    def _add(self, c: it.Checked, packed: bytes, origin: str) -> str:
        q = self.db.execute
        short, author, subject = it.number(c.short), it.number(c.author[:it.SHORT]), it.number(c.subject)
        if q("SELECT 1 FROM items WHERE short = ?", (short,)).fetchone():
            return "known"
        if q("SELECT 1 FROM refused WHERE short = ?", (short,)).fetchone():
            return "refused"

        def refuse(reason: str) -> str:
            q("INSERT INTO refused VALUES (?,?,?,?,?)", (short, c.kind, c.day, author, reason))
            return "refused"

        if q("SELECT 1 FROM blocked WHERE author = ?", (author,)).fetchone():
            return refuse("blocked")
        if c.kind != "retract" and q("SELECT 1 FROM items WHERE author = ? AND kind = 'retract' AND subject = ?",
                                     (author, short)).fetchone():
            return refuse("retracted")
        if not self.keeps(c.kind, c.day, short, own=not origin):
            if c.kind in SHARDED and c.day < (date.today() - timedelta(days=GAME_DAYS)).isoformat():
                return refuse("old")
            return "refused"  # this store does not keep such items (a node's trace policy, an overlay's sample): not recorded
        rival = q("SELECT short, data FROM items WHERE author = ? AND kind = ? AND subject = ?",
                  (author, c.kind, subject)).fetchone()
        if rival is not None:
            newer = c.item["b"]["trace"]["v"] - it.body_of(rival[1])["trace"]["v"] if c.kind == "trace" else 0
            if newer < 0 or newer == 0 and rival[0] < short:
                return refuse("duplicate")
            self._evict(rival[0], "duplicate")
        source = OWN if not origin else self._peer(origin) or ELSEWHERE
        q("INSERT INTO items (short, kind, day, author, subject, origin, data) VALUES (?,?,?,?,?,?,?)",
          (short, c.kind, c.day, author, subject, source, packed))
        if c.kind == "retract" and q("SELECT 1 FROM items WHERE short = ? AND author = ?", (subject, author)).fetchone():
            self._evict(subject, "retracted")
        over = q("SELECT short FROM items WHERE author = ? AND kind = ? AND day = ? ORDER BY short LIMIT -1 OFFSET ?",
                 (author, c.kind, c.day, CAPS[c.kind])).fetchall()
        for (x,) in over:
            self._evict(x, "over the daily cap")
        return "refused" if (short,) in over else "new"

    def _evict(self, short: int, reason: str) -> None:
        """Take a kept item out, and refuse it from now on."""
        self.db.execute("INSERT OR REPLACE INTO refused SELECT short, kind, day, author, ? FROM items WHERE short = ?",
                        (reason, short))
        self.db.execute("DELETE FROM items WHERE short = ?", (short,))

    def _evict_all(self, where: str, args: tuple, reason: str) -> int:
        found = self.db.execute(f"SELECT short FROM items WHERE {where}", args).fetchall()
        for (short,) in found:
            self._evict(short, reason)
        return len(found)

    def _allow(self, where: str, args: tuple) -> int:
        """Stop refusing some items: they come back with the next sync, looked for everywhere again."""
        n = self.db.execute(f"DELETE FROM refused WHERE {where}", args).rowcount
        self.db.execute("DELETE FROM peer_buckets")
        return n

    # --- local moderation --------------------------------------------------------------------------
    def hide_guide(self, cid: str, hidden: bool = True) -> int:
        """Take every copy of a guide off this store (or let them come back with the next sync)."""
        with self.lock:
            n = (self._evict_all("kind = 'guide' AND subject = ?", (it.number(cid),), "hidden:" + cid) if hidden
                 else self._allow("reason = ?", ("hidden:" + cid,)))
            self.db.commit()
        self.invalidate()
        return n

    def block(self, author: str, blocked: bool = True) -> int:
        """Refuse everything a key signed (spam), or stop refusing it. `author`: its first 16 digits do."""
        key = (it.number(author[:it.SHORT]),)
        with self.lock:
            if blocked:
                self.db.execute("INSERT OR IGNORE INTO blocked VALUES (?)", key)
                n = self._evict_all("author = ?", key, "blocked")
            else:
                self.db.execute("DELETE FROM blocked WHERE author = ?", key)
                n = self._allow("author = ? AND reason = 'blocked'", key)
            self.db.commit()
        self.invalidate()
        return n

    def keep_days(self, kind: str) -> int | None:
        """How many days back this store keeps items of `kind`: None, all of them; 0, none."""
        return GAME_DAYS if kind in SHARDED else None

    def _cut(self, days: int, today: date | None) -> str:
        return "9999" if days == 0 else ((today or date.today()) - timedelta(days=days)).isoformat()

    def keeps(self, kind: str, day: str, short: int | None = None, own: bool = False, today: date | None = None) -> bool:
        """Whether this store keeps an item of `kind` and `day` (with the id `short`, when known; `own`:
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

    def _forget(self, kind: str, cut: str) -> int:
        """Drop the items of a kind older than `cut`, and forget having refused or listed such."""
        n = self.db.execute("DELETE FROM items WHERE kind = ? AND day < ?", (kind, cut)).rowcount
        self.db.execute("DELETE FROM refused WHERE kind = ? AND day < ?", (kind, cut))
        self.db.execute("DELETE FROM peer_buckets WHERE bucket > ? AND bucket < ?", (kind + "/", f"{kind}/{cut}"))
        return n

    def prune(self, today: date | None = None) -> int:
        """Drop the items older than this store keeps."""
        with self.lock:
            n = sum(self._forget(k, self._cut(self.keep_days(k), today)) for k in it.KINDS if self.keep_days(k) is not None)
            self.db.commit()
        return n

    # --- serving and syncing -------------------------------------------------------------------------
    def buckets(self) -> dict[str, list]:
        """{bucket key: [count, hash of the sorted ids]} of everything this store serves: "kind/day",
        and for games and traces "kind/day/x", x the last hex digit of the ids."""
        def make():
            had, self._days = self._days, {}
            for kind, day, *state in self.db.execute("SELECT kind, day, COUNT(*), MAX(n) FROM items GROUP BY 1, 2").fetchall():
                old = had.get((kind, day))
                self._days[kind, day] = old if old and old[0] == state else (state, self._day_buckets(kind, day))
            return {k: v for _, buckets in self._days.values() for k, v in buckets.items()}
        return self._cached("buckets", make)

    def _day_buckets(self, kind: str, day: str) -> dict[str, list]:
        parts: dict[str, list] = {}
        for (short,) in self.db.execute("SELECT short FROM items WHERE kind = ? AND day = ? ORDER BY short & 15, short",
                                        (kind, day)):
            x = it.digits(short)
            parts.setdefault(x[-1] if kind in SHARDED else "", []).append(x)
        return {bucket_key(kind, day, tail): [len(xs), bucket_hash(xs)] for tail, xs in parts.items()}

    def cursor(self) -> str:
        """Where this store's arrivals stand now: bucket_ids lists what came after it. Good for this file
        only (`epoch`): of another one's it knows nothing, and lists all."""
        n = self.db.execute("SELECT MAX(n) FROM items").fetchone()[0] or 0
        return f"{self.meta('epoch', lambda: secrets.token_hex(4))}:{n}"

    def bucket_ids(self, key: str, after: str = "") -> list[str]:
        """The short ids in a bucket, by any key parse_key reads: a whole day ("game/2026-12-15"), one of
        its 16 buckets ("game/2026-12-15/a") or a 256th of it ("game/2026-12-15/3a"); only those that
        came after the cursor `after`, when given."""
        p = parse_key(key)
        if p is None:
            return []
        epoch, _, n = after.partition(":")
        since = int(n) if n.isdecimal() and len(n) < 19 and epoch == self.meta("epoch") else 0
        where, args = _in_bucket(*p)
        return [it.digits(r[0]) for r in self.db.execute(f"SELECT short FROM items WHERE {where} AND n > ? ORDER BY short",
                                                         (*args, since))]

    def settled_hash(self, key: str) -> str:
        """The hash of what this store has decided about a bucket (kept or refused): when a peer
        serves exactly that, there is nothing to fetch from it."""
        p = parse_key(key)
        if p is None:
            return ""
        where, args = _in_bucket(*p)
        return bucket_hash(it.digits(r[0]) for r in self.db.execute(
            f"SELECT short FROM items WHERE {where} UNION SELECT short FROM refused WHERE {where}", args + args))

    def unknown(self, shorts) -> list[str]:
        """The ids this store has neither kept nor refused."""
        return [x for x in shorts if it.is_hex(x, it.SHORT) and not self.db.execute(
            "SELECT 1 FROM items WHERE short = ?1 UNION SELECT 1 FROM refused WHERE short = ?1", (it.number(x),)).fetchone()]

    def get(self, shorts) -> list[bytes]:
        """The kept ones of these items, packed."""
        rows = (self.db.execute("SELECT data FROM items WHERE short = ?", (it.number(x),)).fetchone()
                for x in shorts if it.is_hex(x, it.SHORT))
        return [r[0] for r in rows if r]

    def packed(self, kinds=it.KINDS):
        """Every item of `kinds`, packed."""
        for (data,) in self.db.execute(f"SELECT data FROM items WHERE kind IN ({','.join('?' * len(kinds))})"
                                       " ORDER BY kind, day, short", kinds):
            yield data

    def seen_bucket(self, peer: str, key: str) -> tuple[str, str]:
        """What a peer's bucket was when last fetched from (sync.pull), and the peer's cursor then."""
        return self.db.execute("SELECT hash, cursor FROM peer_buckets WHERE peer = ? AND bucket = ?",
                               (self._peer(peer), key)).fetchone() or ("", "")

    def mark_bucket(self, peer: str, key: str, h: str, cursor: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO peer_buckets SELECT n, ?, ?, ? FROM peers WHERE url = ?",
                            (key, h, cursor, peer))
            self.db.commit()

    def newest_day(self, kinds=it.KINDS) -> str | None:
        return self.db.execute(f"SELECT MAX(day) FROM items WHERE kind IN ({','.join('?' * len(kinds))})",
                               kinds).fetchone()[0]

    def unpushed(self, peer: str) -> list[tuple[int, bytes]]:
        """(n, packed item) of what was made here and has not been sent to `peer`, in order."""
        return self.db.execute("SELECT n, data FROM items WHERE n > COALESCE((SELECT pushed FROM peers WHERE url = ?), 0)"
                               " AND origin = ? ORDER BY n", (peer.rstrip("/"), OWN)).fetchall()

    def mark_pushed(self, peer: str, n: int) -> None:
        """Everything made here up to `n` has been sent to `peer`."""
        with self.lock:
            self.add_peer(peer)
            self.db.execute("UPDATE peers SET pushed = ? WHERE url = ?", (n, peer.rstrip("/")))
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

    def _drop_peer(self, url: str) -> None:
        self.db.execute("DELETE FROM peer_buckets WHERE peer = ?", (self._peer(url),))
        self.db.execute("DELETE FROM peers WHERE url = ?", (url,))

    def unfollow(self, url: str) -> None:
        """Stop following a peer; what came from it stays."""
        with self.lock:
            self._drop_peer(url)
            self.db.commit()

    def prune_peers(self, today: date | None = None) -> list[str]:
        """Forget the nodes found automatically that have not answered for PEER_DAYS."""
        cut = ((today or date.today()) - timedelta(days=PEER_DAYS)).isoformat()
        with self.lock:
            gone = [r[0] for r in self.db.execute("SELECT url FROM peers WHERE auto = 1 AND COALESCE(ok, '') < ?",
                                                  (cut,))]
            for url in gone:
                self._drop_peer(url)
            self.db.commit()
        return gone

    def forget_peer(self, url: str) -> int:
        """Stop following a peer and drop the items that came from it: those the other peers have too come
        back from them."""
        url = url.rstrip("/")
        with self.lock:
            n = self.db.execute("DELETE FROM items WHERE origin = ?", (self._peer(url),)).rowcount
            self._drop_peer(url)
            self.db.execute("DELETE FROM peer_buckets")
            self.db.commit()
        self.invalidate()
        return n

    # --- statistics --------------------------------------------------------------------------------
    def records(self) -> list[dict]:
        """The games the statistics and the guide ratings read (ratings.rated_part): those of the
        SAMPLE_DAYS days up to the newest one, and of each day those below the share that keeps
        RATE_GAMES of them, chosen like an overlay's sample (OverlayStore). So a node and the overlays
        holding those games get the same numbers, at the same cost however many games a day the
        community plays."""
        def make():
            newest = self.newest_day(("game",))
            if not newest:
                return []
            cut = (date.fromisoformat(newest) - timedelta(days=SAMPLE_DAYS - 1)).isoformat()
            days = self.db.execute("SELECT day, SUM(short & 255 = 0) FROM items WHERE kind = 'game' AND day >= ?"
                                   " GROUP BY day", (cut,)).fetchall()
            chosen = sorted(short for day, n0 in days for (short,) in self.db.execute(
                "SELECT short FROM items WHERE kind = 'game' AND day = ? AND (short & 15) * 16 + (short >> 4 & 15) < ?",
                (day, day_share(n0, RATE_GAMES))))
            had, self._games = self._games, {}
            for short in chosen:
                game = had.get(short)
                if game is None:
                    data = self.db.execute("SELECT data FROM items WHERE short = ?", (short,)).fetchone()
                    if data is None:
                        continue  # gone meanwhile
                    game = ratings.rated_part(it.body_of(data[0]))
                self._games[short] = game
            return list(self._games.values())
        return self._cached("records", make, ("game",), slow=True)

    def stats_file(self, own=()) -> dict:
        """The hero statistics in the format of hero_stats.json (what the overlay reads), of the community's
        games and of `own`, this player's records (a game in both counts once)."""
        def make():
            chosen, builds = latest([*self.records(), *own])
            n = len({r["lobby"] for r in chosen})
            more = " 含旧版本" if len(builds) > 1 else ""  # the newest build alone has too few games
            return {"source": f"社区统计 {n} 局{more}", "games": n, "updated": date.today().isoformat(), "builds": builds,
                    "heroes": ratings.heroes(chosen)}
        return make() if own else self._cached("stats_file", make, ("game",), slow=True)

    def totals(self) -> dict:
        def make():
            q = self.db.execute
            count = "SELECT COUNT(DISTINCT subject) FROM items WHERE kind = ?"
            return {"games": q(count, ("game",)).fetchone()[0], "guides": q(count, ("guide",)).fetchone()[0],
                    "items": q("SELECT COUNT(*) FROM items").fetchone()[0]}
        return self._cached("totals", make)

    # --- guides ------------------------------------------------------------------------------------
    def guide_text(self, cid: str) -> str | None:
        row = self.db.execute("SELECT data FROM items WHERE kind = 'guide' AND subject = ? ORDER BY short LIMIT 1",
                              (it.number(cid),)).fetchone()
        return it.body_of(row[0])["text"] if row else None

    def guide_comps(self) -> list:
        """Every guide, one per text (its first publisher's copy: the smallest id), parsed, with the day
        it was published, its likes, the key that signed it and its place in the order of arrival."""
        def make():
            out = {}
            for n, subject, data in self.db.execute("SELECT n, subject, data FROM items WHERE kind = 'guide' ORDER BY short"):
                if subject not in out:
                    item = it.unpack(data)
                    c = out[subject] = parse_guide(item["b"]["text"])[0]
                    c.id, c.day, c.signer, c.seq = it.digits(subject, 12), item["h"]["day"], item["h"]["author"], n
            return list(out.values())
        comps = self._cached("guide_comps", make, ("guide",))
        likes = {it.digits(s, 12): k for s, k in self.db.execute(
            "SELECT subject, COUNT(*) FROM items WHERE kind = 'like' GROUP BY subject")}
        for c in comps:
            c.likes = likes.get(c.id, 0)
        return comps

    def guides(self) -> list[dict]:
        """Every guide (one row per text, its first publisher) with its likes, versions, rating and
        status (taverncompass.ratings: learned from the game records; retired with a reason); best
        first: active ones before retired ones, rated ones by their rating, then by likes, then the
        newest. A revision ("基于") is listed with the other versions of its line (`root`)."""
        return self._cached("guides", self._rank_guides, ("game", "guide", "like"), slow=True)

    def _rank_guides(self) -> list[dict]:
        comps = self.guide_comps()
        known = {c.id for c in comps}
        rated = ratings.with_status(*self._cached(
            "rated", lambda: ratings.rate_all(self.records(), comps), ("game", "guide"), slow=True))
        out = []
        for c in comps:
            r = rated.get(c.id) or ratings.Rating(c.id)
            out.append({"id": c.id, "key": c.signer, "author": c.author[:40], "name": c.name[:60], "season": c.season[:40],
                        "license": c.license[:60], "day": c.day, "parent": c.parent if c.parent in known else "",
                        "root": r.line, "tribes": c.tribes, "core": c.core, "extra": c.extra, "heroes": c.heroes,
                        "timing": c.timing, "rating": c.rating, "likes": c.likes, **r.as_dict(),
                        "turns": r.turns, "places": r.places, "final_places": r.final_places, "seq": c.seq})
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
        return bool(self.db.execute("SELECT 1 FROM items WHERE author = ? AND kind = 'like' AND subject = ?",
                                    (it.number(author[:it.SHORT]), it.number(cid))).fetchone())

    # --- cards ---------------------------------------------------------------------------------------
    def boards(self) -> list[tuple[frozenset, int]]:
        """The final boards of the latest builds' solo games: (card names, place)."""
        return self._cached("boards", lambda: ratings.boards(latest(self.records())[0]), ("game",), slow=True)

    def card_usage(self) -> tuple[list[dict], int]:
        """Per shop pool card, on the final boards of the latest builds' solo games: on how many,
        their share, average place and top-4 rate. Returns (rows by boards, boards)."""
        return self._cached("card_usage", self._card_usage, ("game",), slow=True)

    def _card_usage(self) -> tuple[list[dict], int]:
        boards = self.boards()
        tiers = cards.tier_by_name()
        places: dict[str, list] = {}
        for names, p in boards:
            for n in names:
                if n in tiers:
                    places.setdefault(n, []).append(p)
        rows = [{"name": n, "tier": tiers[n], "boards": len(ps), "share": len(ps) / len(boards),
                 "avg_place": sum(ps) / len(ps), "top4": sum(x <= 4 for x in ps) / len(ps)} for n, ps in places.items()]
        rows.sort(key=lambda r: (-r["boards"], r["avg_place"], r["name"]))
        return rows, len(boards)

    def card_together(self, name: str, top: int = 12) -> list[tuple[str, float]]:
        """Cards most often on the same final board as `name`, with the share of its boards."""
        def make():
            mine = [names for names, _ in self.boards() if name in names]
            tiers = cards.tier_by_name()
            seen = Counter(n for names in mine for n in names if n != name and n in tiers)
            return [(n, k / len(mine)) for n, k in seen.most_common(top)]
        return self._cached(f"together:{name}:{top}", make, ("game",), slow=True)


def latest(records) -> tuple[list[dict], list[str]]:
    """The solo records of the latest build, and of earlier ones until there are MIN_GAMES games; and
    those builds, newest first."""
    lobbies: dict[str, set] = {}
    for r in records:
        if r["mode"] == "solo" and str(r["build"]).isdigit():
            lobbies.setdefault(str(r["build"]), set()).add(r["lobby"])
    builds, n = [], 0
    for b in sorted(lobbies, key=int, reverse=True):
        builds.append(b)
        n += len(lobbies[b])
        if n >= MIN_GAMES:
            break
    return [r for r in records if r["mode"] == "solo" and str(r["build"]) in builds], builds


class OverlayStore(ItemStore):
    """An overlay's copy: every guide, like and retract, but of the games only the last SAMPLE_DAYS
    days, and of a busy day only those whose slot (from the id) is below the day's share. The share
    is the largest power of two up to 256 that keeps about SAMPLE_GAMES games that day, judged from
    the games in slot 0 (always kept), so every overlay holding the same games keeps the same ones
    and computes the same numbers. An id comes out of the proof of work, so getting games into the
    sample costs a spammer as much as getting the same share into the whole commons. The overlay's
    own items stay until sent to a node; a trace, only the trainer's, goes then. The nodes have all of
    it: a file of another format is made anew."""
    CACHE = True

    def share(self, day: str) -> int:
        """Games of `day` are kept when slot(short) < this (of 256)."""
        n = self.db.execute("SELECT COUNT(*) FROM items WHERE kind = 'game' AND day = ? AND short & 15 = 0"
                            " AND short & 255 = 0", (day,)).fetchone()[0]
        return day_share(n, SAMPLE_GAMES)

    def keeps(self, kind: str, day: str, short: int | None = None, own: bool = False, today: date | None = None) -> bool:
        if not super().keeps(kind, day, short, own, today):
            return False
        if kind != "game" or own:
            return True
        return day >= self._cut(SAMPLE_DAYS, today) and (short is None or slot(short) < self.share(day))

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
        """Also drop the games that fell out of the window or the sample, and our own traces, but nothing of
        our own before it is sent."""
        n = super().prune(today)
        cut = self._cut(SAMPLE_DAYS, today)
        with self.lock:
            shares, drop = {}, []
            sent = f"(origin != {OWN} OR n <= (SELECT MAX(pushed) FROM peers))"
            for short, day in self.db.execute(f"SELECT short, day FROM items WHERE kind = 'game' AND {sent}").fetchall():
                if day >= cut and day not in shares:
                    shares[day] = self.share(day)
                if day < cut or slot(short) >= shares[day]:
                    drop.append((short,))
            self.db.executemany("DELETE FROM items WHERE short = ?", drop)
            n += len(drop) + self.db.execute(f"DELETE FROM items WHERE kind = 'trace' AND {sent}").rowcount
            self.db.execute("DELETE FROM refused WHERE kind = 'game' AND day < ?", (cut,))
            self.db.execute("DELETE FROM peer_buckets WHERE bucket > 'game/' AND bucket < ?", (f"game/{cut}",))
            self.db.commit()
        return n
