"""The copy of the logs a store keeps (docs/protocol.md): its own when it is a node, and those of the nodes it follows,
each as the chain its node signed (chain.py), with the items of the tiles this store wants.

What a log says goes in only when it hashes to the head its node signed (sync.pull asks for it, extend, fill and
append_tail put it in), whichever peer it came from. So no peer can alter or make up what another node took in; one that
keeps something back shows it, as the head says how much there is.

Which nodes count: those the owner chose, and those these chose (vouched). A key costs nothing, nor does a node, so
what the other logs hold is kept and counted only up to a share (UNVOUCHED, store.ItemStore.records), however many
of them there are.
"""
from __future__ import annotations

import contextlib
import json
import random
import sqlite3
import threading
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import chain
from . import items as it

FORMAT = 5  # of the file (PRAGMA user_version)
SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE logs (n INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, head TEXT, forked TEXT, read INTEGER NOT NULL DEFAULT 0,
    unread INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tiles (n INTEGER PRIMARY KEY AUTOINCREMENT, log INTEGER NOT NULL, stream TEXT NOT NULL, tile INTEGER NOT NULL,
    day TEXT NOT NULL, hash BLOB, tip BLOB NOT NULL, holes INTEGER NOT NULL DEFAULT 0, data BLOB);
CREATE UNIQUE INDEX tiles_place ON tiles(log, stream, tile);
CREATE INDEX tiles_day ON tiles(stream, day, log, tile, hash);
CREATE INDEX tiles_held ON tiles(stream, day) WHERE data IS NOT NULL;
CREATE INDEX tiles_lacking ON tiles(stream) WHERE data IS NULL OR holes > 0;
CREATE TABLE tail (n INTEGER PRIMARY KEY, log INTEGER NOT NULL, stream TEXT NOT NULL, tile INTEGER NOT NULL, pos INTEGER NOT NULL,
    day TEXT NOT NULL, line BLOB NOT NULL);
CREATE UNIQUE INDEX tail_place ON tail(log, stream, tile, pos);
CREATE TABLE known (id INTEGER PRIMARY KEY, stream TEXT NOT NULL, day TEXT NOT NULL, log INTEGER NOT NULL);
CREATE TABLE posts (n INTEGER PRIMARY KEY AUTOINCREMENT, id INTEGER NOT NULL, log INTEGER NOT NULL, place INTEGER NOT NULL, kind TEXT NOT NULL,
    author TEXT NOT NULL, day TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL);
CREATE UNIQUE INDEX posts_one ON posts(kind, subject, author, log);
CREATE INDEX posts_log ON posts(log, id);
CREATE TABLE hidden (guide TEXT PRIMARY KEY);
CREATE TABLE blocked (author TEXT PRIMARY KEY);
CREATE TABLE peers (n INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL UNIQUE, checked TEXT, error TEXT, ok TEXT,
    auto INTEGER NOT NULL DEFAULT 0, key TEXT, vouches TEXT NOT NULL DEFAULT '[]', was TEXT NOT NULL DEFAULT '[]');
CREATE TABLE outbox (n INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL, id INTEGER NOT NULL UNIQUE, day TEXT NOT NULL,
    lobby TEXT NOT NULL, line BLOB NOT NULL);
CREATE TABLE sent (item INTEGER NOT NULL, url TEXT NOT NULL, PRIMARY KEY (item, url)) WITHOUT ROWID;
CREATE TABLE stamps (name TEXT PRIMARY KEY, n INTEGER NOT NULL);
"""
KEEP_DAYS = 180  # games and traces older than this are dropped: statistics follow the current seasons
PEER_DAYS = 7  # a node found automatically (auto) that has not answered for this long is forgotten
UNVOUCHED = 2  # tiles of one stream and day kept of a log nobody vouches for (512 games)
MAX_LOGS = 100  # logs nobody vouches for that a store keeps
MAX_TILES = 1024  # of such a log, the hashes of so many full tiles of a stream are kept: the newest
MAX_FOUND = 512 << 20  # bytes of items kept of all those logs together: the newest
MAX_PART = 1 << 20  # bytes of one tile of theirs, packed (one of traces is about 450 KB)
MAX_RAW = 16 << 20  # and unpacked
MAX_POSTS = 256 << 10  # bytes of posts read of one of them (some 200 guides): each takes a signature to check
MAX_FORMER = 10  # logs a node wrote before (new_log) that it still stands behind
MAX_VOUCHES = 100  # logs a node the owner chose may bring to count
WAIT = 1200  # seconds a node that may lack the end of its own log waits for whoever has it: twice as long as between two pulls
HEAD_EVERY = 600  # seconds after which a node signs its head again though nothing came in: it says how fresh a copy is
KINDS = ("game", "trace", "guide", "like")  # what a result can be made from (_touch)
SEEN = ("game", "trace")  # streams whose ids are remembered, so an item comes into a log once
SEAT = "seat"  # and whose record of which game this node took in itself (_told), among the same


def _number(iid: bytes) -> int:
    """The first 63 bits of an id, the integer a store looks it up by: in the same order."""
    return int.from_bytes(iid[:8], "big") >> 1


def _sql(keys) -> str:
    """Keys of logs as an SQL list."""
    return "(" + ", ".join(f"'{k}'" for k in sorted(keys) if it.is_hex(k, 64)) + ")"


def sound(db: sqlite3.Connection) -> bool:
    """Whether the file is a database (a power cut or a bad disk may have ended that)."""
    try:
        return db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.DatabaseError as e:
        return isinstance(e, sqlite3.OperationalError)  # busy, or no room: it may still be one


class Logs:
    CACHE = False  # whether the file can be made anew from the nodes (store.OverlayStore)

    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        self._conns: dict[threading.Thread, sqlite3.Connection] = {}
        self.lock = threading.RLock()  # one writer at a time; readers use their own connections
        self._keys: tuple[str | None, str | None] = (None, None)  # the secret of the own log, and the key that goes with it (key)
        self._signed: tuple = (None, 0.0, None)  # key and length of the own log, when its head was signed, the head
        self._asked: tuple[date, set[tuple]] = (date.min, set())  # a day, and (peer, what) asked that day for what this store lacks of a tile
        self.ready = True  # whether the own log may grow and be shown (doubt)
        self._since = 0.0  # when it stopped being so
        self._shown: list[dict] = []  # heads of the own log, seen elsewhere, that it does not cover (witness)
        self._ahead: tuple = (None, b"")  # the lines of the open tile once full, and them packed (_pack_ahead)
        self._verified: int | None = None  # the last tile looked over (verify)
        self._agreed: tuple[str | None, dict] = (None, {})  # the own log, and how much of it others had when this file was opened
        self._open()

    def _open(self) -> None:
        """Make the tables of a new file. One made anew keeps what was on its way to the nodes: they have all the rest."""
        waiting = {}
        try:
            had = self.db.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.DatabaseError as e:
            if not self.CACHE or isinstance(e, sqlite3.OperationalError):
                raise
            had = None  # no database any more
        new = had != FORMAT
        if had is None or new and self.db.execute("SELECT 1 FROM sqlite_master").fetchone():
            if not self.CACHE:
                raise ValueError(f"{self.path}: made by another version of this program (format {had}, not {FORMAT})")
            with contextlib.suppress(sqlite3.Error):  # not to be read, or other tables: share.Sync sends every game again
                waiting = {"outbox": self.db.execute("SELECT * FROM outbox").fetchall(), "sent": self.db.execute("SELECT * FROM sent").fetchall(),
                           "meta": self.db.execute("SELECT * FROM meta WHERE key = 'sends'").fetchall()}
            self.erase()
        self.db.execute("PRAGMA journal_mode = WAL")
        if new:
            self.db.executescript(f"BEGIN; {SCHEMA} PRAGMA user_version = {FORMAT}; COMMIT;")
            with contextlib.suppress(sqlite3.Error), self.write():
                for table, rows in waiting.items():
                    for row in rows:
                        self.db.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(row))})", row)
        self._agreed = self.key, self._seen()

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

    @contextlib.contextmanager
    def write(self):
        """One change of the file, whole or not at all. Other threads wait for it, and so do other processes: the owner's
        commands beside the running node."""
        with self.lock:
            if self.db.in_transaction:  # part of a larger one
                yield
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.db.rollback()
                raise
            self.db.commit()

    def close(self):
        for c in list(self._conns.values()):
            c.close()
        self._conns.clear()
        self._local = threading.local()

    def erase(self) -> None:
        """Take the file away."""
        self.close()
        for end in ("", "-wal", "-shm"):
            Path(self.path + end).unlink(missing_ok=True)

    def meta(self, key: str, make=None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None and make is not None:
            with self.write():
                self.db.execute("INSERT OR IGNORE INTO meta VALUES (?, ?)", (key, make()))
            return self.meta(key)
        return row[0] if row else None

    def _touch(self, *names: str) -> None:
        """What was made from these is out of date (store.ItemStore._cached)."""
        self.db.executemany("INSERT INTO stamps VALUES (?, 1) ON CONFLICT(name) DO UPDATE SET n = n + 1", [(x,) for x in names])

    # --- this store's own log: what it takes in itself ---------------------------------------------
    def _own(self) -> it.Identity:
        return it.Identity.from_hex(self.meta("log_secret", lambda: it.Identity.new().secret.hex()))

    def _own_key(self) -> str:
        """The key of the store's own log, which begins with this when there is none."""
        self._own()
        return self.key

    @property
    def key(self) -> str | None:
        """The key of the store's own log; None: it has none (an overlay, a copy)."""
        secret, (last, key) = self.meta("log_secret"), self._keys  # another process may have gone on in another log
        if secret != last:
            self._keys = secret, key = secret, it.Identity.from_hex(secret).public if secret else None
        return key

    def _find(self, key: str) -> int | None:
        row = self.db.execute("SELECT n FROM logs WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _log(self, key: str) -> int:
        """The log's number, a new one's too (for whoever writes)."""
        return self._find(key) or self.db.execute("INSERT INTO logs (key) VALUES (?)", (key,)).lastrowid

    def append(self, stream: str, lines, day: str | None = None) -> list[str]:
        """Take items into this node's own log: "new", "known" (some log it carries has it, or has all it says), "later" (it does not know yet how
        long its log is, or what day it is), "refused" (its node takes none of these), or why it is invalid."""
        today, out = day or date.today().isoformat(), []
        self._pack_ahead(stream, lines, today)
        with self.write():
            log = self._log(self._own_key())
            for line in lines:
                if self._known(stream, line):  # byte for byte: nothing to check
                    out.append("known")
                    continue
                try:
                    it.check(stream, line, today)
                except it.Rejected as e:
                    out.append(str(e))
                    continue
                if not self.ready or not it.is_day(today):
                    out.append("later")
                elif self.keep_days(stream) == 0:
                    out.append("refused")
                elif stream == "post" and self._posted(line) or (seat := it.seat(line) if stream == "game" else None) and self._told(*seat):
                    out.append("known")
                else:
                    self._add(log, stream, today, line)
                    if seat:
                        self.db.execute("INSERT OR REPLACE INTO known VALUES (?, ?, ?, ?)", (_number(seat[0]), SEAT, today, log))
                    out.append("new")
        return out

    def _pack_ahead(self, stream: str, lines, today: str) -> None:
        """Pack the open tile before the write if this one item fills it: 64 traces take a second or two, and every other
        write would wait for them."""
        log = self._find(self.key)
        if log is None or len(lines) != 1:
            return
        tile, pos, _ = self._place(log, stream)
        if pos + 1 < it.TILE[stream] or not self.ready or self.keep_days(stream) == 0 or self._known(stream, lines[0]):
            return
        try:
            it.check(stream, lines[0], today)
        except it.Rejected:
            return
        full = [*self._tail(log, stream, tile), *lines]
        self._ahead = full, it.pack(full)

    def _add(self, log: int, stream: str, day: str, line: bytes) -> None:
        """One more item at the end of the own log."""
        tile, pos, tip = self._place(log, stream)
        self.db.execute("INSERT INTO tail (log, stream, tile, pos, day, line) VALUES (?,?,?,?,?,?)", (log, stream, tile, pos, day, line))
        self._learn(log, stream, day, [line], tile, pos, checked=True)
        if pos + 1 == it.TILE[stream]:
            self._seal(log, stream, tile, day, tip)

    def _place(self, log: int, stream: str) -> tuple[int, int, bytes | None]:
        """Where the next item of a log goes: (tile, place in it, tip of the tiles before)."""
        row = self.db.execute("SELECT tile, tip FROM tiles WHERE log = ? AND stream = ? ORDER BY tile DESC LIMIT 1",
                              (log, stream)).fetchone()
        tile, tip = (row[0] + 1, row[1]) if row else (0, None)
        return tile, self.db.execute("SELECT COUNT(*) FROM tail WHERE log = ? AND stream = ? AND tile = ?",
                                     (log, stream, tile)).fetchone()[0], tip

    def _known(self, stream: str, line: bytes) -> bool:
        """Whether a log that counts has an item: one only a stranger's log has is taken in like a new one."""
        logs = ", ".join(map(str, self._counting())) or 0
        return self.db.execute(f"SELECT 1 FROM {'known' if stream in SEEN else 'posts'} WHERE log IN ({logs}) AND id = ?",
                               (_number(it.line_id(line)),)).fetchone() is not None

    def _posted(self, line: bytes) -> bool:
        """Whether a log that counts has a post of the same author that says the same."""
        p = it.read_post(line, signed=False)
        return not self._counting().isdisjoint(n for (n,) in self.db.execute(
            "SELECT log FROM posts WHERE kind = ? AND subject = ? AND author = ?", (p.kind, p.subject, p.author)))

    def _told(self, seat: bytes, new: dict) -> bool:
        """Whether this node has taken in a record of the same player's same game that says all this one says: an overlay whose copy of
        the commons was lost sends its games again, and a later version of it may write them a little differently. One that says
        more is taken in too, like that of another player of the lobby: who reads them puts them together (ratings.merge)."""
        row = self.db.execute("SELECT day, log FROM known WHERE id = ? AND stream = ?", (_number(seat), SEAT)).fetchone()
        if row is None or row[1] not in self._counting():
            return False
        day, log = row
        full = self.db.execute("SELECT n FROM tiles WHERE log = ? AND stream = 'game' AND day >= ? AND data IS NOT NULL ORDER BY tile", (log, day))
        for lines in (*(self._stored(n) for n, in full.fetchall()),
                      [x for x, in self.db.execute("SELECT line FROM tail WHERE log = ? AND stream = 'game' AND day >= ?", (log, day))]):
            had = [s[1] for s in map(it.seat, lines) if s and s[0] == seat]
            if had:
                return any(it.within(new, r) for r in had)
        return False

    def _counting(self) -> set[int]:
        """The numbers of the logs that count in full."""
        return {n for (n,) in self.db.execute(f"SELECT n FROM logs WHERE key IN {_sql(self.vouched())}")}

    def _seal(self, log: int, stream: str, tile: int, day: str, tip: bytes | None) -> None:
        """The open tile of the own log is full."""
        lines, (ahead, packed) = self._tail(log, stream, tile), self._ahead
        self._ahead = None, b""
        h = chain.tile_hash(map(it.line_id, lines))
        tip = chain.link(tip or chain.genesis(self.key, stream), day, h)
        self.db.execute("INSERT INTO tiles (log, stream, tile, day, hash, tip, data) VALUES (?,?,?,?,?,?,?)",
                        (log, stream, tile, day, h, tip, packed if ahead == lines else it.pack(lines)))
        self.db.execute("DELETE FROM tail WHERE log = ? AND stream = ? AND tile = ?", (log, stream, tile))

    def _tail(self, log: int, stream: str, tile: int) -> list[bytes]:
        return [r[0] for r in self.db.execute("SELECT line FROM tail WHERE log = ? AND stream = ? AND tile = ? ORDER BY pos",
                                              (log, stream, tile))]

    def _learn(self, log: int, stream: str, day: str, lines, tile: int, pos: int = 0, checked: bool = False) -> None:
        """What items say beyond their place in a log: that they are known, and what posts post, a row for each log that has
        a post. Of a log nobody vouches for no more than MAX_POSTS of posts are read (logs.unread: some were not; settle)."""
        counting = self._counting()
        if stream in SEEN:  # of the logs that have it, one that counts
            self.db.executemany("INSERT INTO known VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET log = excluded.log"
                                f" WHERE {log in counting:d} AND log NOT IN ({', '.join(map(str, counting)) or 0})",
                                [(_number(it.line_id(x)), stream, day, log) for x in lines if not it.is_hole(x)])
            self._touch(stream)
            return
        kinds, read = set(), self.db.execute("SELECT read FROM logs WHERE n = ?", (log,)).fetchone()[0]
        for at, line in enumerate(lines, tile * it.TILE[stream] + pos):
            i = _number(it.line_id(line))
            if it.is_hole(line) or self.db.execute("SELECT 1 FROM posts WHERE log = ? AND id = ?", (log, i)).fetchone():
                continue
            read += len(line)
            if log not in counting and read > MAX_POSTS:
                self.db.execute("UPDATE logs SET unread = 1 WHERE n = ?", (log,))
                break
            try:
                p = it.read_post(line, signed=not checked)
            except it.Rejected:  # its node should not have taken it: nobody reads it
                continue
            # Of two posts of an author that say the same, the first in the log.
            self.db.execute("INSERT INTO posts (id, log, place, day, body, kind, author, subject) VALUES (?,?,?,?,?,?,?,?)"
                            " ON CONFLICT(kind, subject, author, log) DO UPDATE SET id = excluded.id, place = excluded.place, day = excluded.day,"
                            " body = excluded.body WHERE excluded.place < place", (i, log, at, p.day, p.body, p.kind, p.author, p.subject))
            kinds.add("like" if p.kind == "like" else "guide")
        self.db.execute("UPDATE logs SET read = ? WHERE n = ?", (read, log))
        self._touch(*kinds)

    def settle(self) -> None:
        """Somebody vouches for a log now of which not all posts were read: read them."""
        for log in self._counting() & {n for (n,) in self.db.execute("SELECT n FROM logs WHERE unread")}:
            self.db.execute("UPDATE logs SET unread = 0 WHERE n = ?", (log,))
            self.read_posts(log)

    def read_posts(self, log: int) -> None:
        """Read what posts a log has and nobody has read yet."""
        for n, tile, day in self.db.execute("SELECT n, tile, day FROM tiles WHERE log = ? AND stream = 'post' ORDER BY tile", (log,)).fetchall():
            self._learn(log, "post", day, self._stored(n), tile)
        for tile, pos, day, line in self.db.execute("SELECT tile, pos, day, line FROM tail WHERE log = ? AND stream = 'post' ORDER BY tile, pos",
                                                    (log,)).fetchall():
            self._learn(log, "post", day, [line], tile, pos)

    def _state(self, log: int, key: str, stream: str) -> list:
        """What a head says of a stream of a log as it is here."""
        tile, pos, tip = self._place(log, stream)
        day = self.db.execute("SELECT day FROM tail WHERE log = ?1 AND stream = ?2 AND tile = ?3 AND pos = ?4 - 1 UNION ALL"
                              " SELECT day FROM tiles WHERE log = ?1 AND stream = ?2 AND tile = ?3 - 1 AND ?4 = 0",
                              (log, stream, tile, pos)).fetchone()
        return [tile * it.TILE[stream] + pos, (tip or chain.genesis(key, stream)).hex(), day[0] if day else "",
                chain.tile_hash(map(it.line_id, self._tail(log, stream, tile))).hex()]

    def own_head(self) -> dict | None:
        """The signed head of this node's own log as it is now."""
        key, now = self.key, time.time()
        if key is None:
            return None

        def size(key):  # the log only grows: as long as it was, it is what it was
            return key, *(self._place(self._find(key), stream)[:2] for stream in it.TILE)
        if self._find(key) is None or size(key) != self._signed[0] or now - self._signed[1] > HEAD_EVERY:
            with self.write():
                key = self.key  # another process may just have gone on in another log
                log, streams = self._log(key), {}
                for stream in it.TILE:
                    streams[stream] = self._state(log, key, stream)
                self._signed = size(key), now, chain.sign_head(self._own(), streams)
                self.db.execute("UPDATE logs SET head = ? WHERE n = ?", (json.dumps(self._signed[2]), log))
        return self._signed[2]

    def says(self, head: dict, stream: str) -> bool | None:
        """Whether what this store has of a stream of a log is what a head says, or goes on from it. None: it has less (or
        cannot tell); False: it has something else."""
        key, (n, tip, _, want) = head["key"], head[stream]
        (tiles, count), log = divmod(n, it.TILE[stream]), self._find(key)
        if (self.full_tiles(key, stream) or (0,))[0] < tiles:
            return None
        if (ours := self.tip(key, stream, tiles)) is None:  # from before this copy of the chain begins
            return True
        if ours.hex() != tip:
            return False
        full = self.db.execute("SELECT n FROM tiles WHERE log = ? AND stream = ? AND tile = ?", (log, stream, tiles)).fetchone()
        lines = full and count and self._stored(*full) or self._tail(log, stream, tiles)
        if count == 0 or full and len(lines) < count:  # full since, and its items are not here, or not so many
            return True
        ids = [it.line_id(x) for x in lines[:count]]
        return None if len(ids) < count else chain.tile_hash(ids).hex() == want

    def _proves(self, head: dict, stream: str) -> bool:
        """Whether a head of a log is of the history of what this store has of a stream of it (but for _half)."""
        if (said := self.says(head, stream)) is not None:
            return said
        full = (self.full_tiles(head["key"], stream) or (0,))[0]
        return full in (0, head[stream][0] // it.TILE[stream]) and not self.tail_ids(head["key"], stream, full)

    def _length(self, key: str, stream: str) -> int:
        """How many items of a stream of a log are known here."""
        full = (self.full_tiles(key, stream) or (0,))[0]
        return full * it.TILE[stream] + self.db.execute("SELECT COUNT(*) FROM tail WHERE log = ? AND stream = ? AND tile = ?",
                                                        (self._find(key), stream, full)).fetchone()[0]

    def _half(self, key: str, stream: str) -> int | None:
        """The tile of which a part is here from before it was full: whether that is a part of it is not known yet."""
        tile, = self.db.execute("SELECT MIN(tile) FROM tail WHERE log = ? AND stream = ?", (self._find(key), stream)).fetchone()
        return tile if tile is not None and tile < (self.full_tiles(key, stream) or (0,))[0] else None

    def covers(self, head: dict) -> bool:
        return all(self.says(head, stream) for stream in it.TILE)

    # A file from a backup lacks the end of its own log. To go on with it would be to sign two histories, and the other nodes,
    # which have that end, would take nothing of what comes. So a node that may have come from one waits until it has heard those who
    # copy it (doubt, decide), and one that has gone on all the same starts another log once it hears of it (new_log).
    def doubt(self) -> None:
        """The own log may lack its end: it does not grow, nor is it shown, until decide says so."""
        with self.lock:
            if self.ready:
                self.ready, self._since = False, time.monotonic()

    def decide(self, sure: bool = False, wait: float = WAIT) -> bool:
        """Whether the own log may grow again: it covers what everybody has shown of it, and a node the owner chose has
        shown what it has (`sure`), or nobody has come up with more for so long. When what they have cannot be had, or is
        something else, it goes on in another log."""
        with self.lock:
            if not self.ready:
                heads, late = self.behind(), time.monotonic() - self._since >= wait
                if heads and (late or any(self.says(h, stream) is False for h in heads for stream in it.TILE)):
                    self.new_log(self.agreed())
                elif not heads and (sure or late):
                    self.ready = True
            return self.ready

    def witness(self, head: dict) -> bool:
        """A head of the own log that somebody else has (chain.check_head has passed it). False: the log does not cover it."""
        with self.lock:  # as it is between two changes
            if head["key"] != self.key:
                return True
            if not self.covers(head):
                self._shown = [*(h for h in self._shown[-7:] if h != head), head]
                self.doubt()
                return False
            seen, now = self._seen(), {stream: head[stream][0] // size for stream, size in it.TILE.items()}
            if any(now[s] > seen[s] for s in now):
                with self.write():
                    self.db.execute("INSERT OR REPLACE INTO meta VALUES ('seen', ?)",
                                    (json.dumps([head["key"], {s: max(now[s], seen[s]) for s in now}]),))
            return True

    def _seen(self) -> dict[str, int]:
        """How many full tiles of the own log others are known to have: that much of it is as it was, whatever came after."""
        key, seen = json.loads(self.meta("seen") or "[null, {}]")
        return dict.fromkeys(it.TILE, 0) | (seen if key == self.key else {})

    def behind(self) -> list[dict]:
        """The heads of the own log seen elsewhere that it does not cover, or not yet."""
        self._shown = [h for h in self._shown if h["key"] == self.key and not self.covers(h)]
        return self._shown

    def agreed(self) -> dict[str, int]:
        """How many full tiles of each stream of the own log are surely what the others have too. Of what they were known to
        have, only what was so when this file was opened: whoever came since may have copied a second history."""
        out = dict(self._agreed[1]) if self._agreed[0] == self.key else dict.fromkeys(it.TILE, 0)
        for h in self._shown:
            for stream, size in it.TILE.items():
                n = h[stream][0] // size
                if h["key"] == self.key and (self.full_tiles(self.key, stream) or (0,))[0] >= n and self.tip(self.key, stream, n) == bytes.fromhex(h[stream][1]):
                    out[stream] = max(out[stream], n)
        return out

    def former(self) -> list[str]:
        """The keys of the logs this node wrote before (new_log): it stands behind them."""
        return json.loads(self.meta("former") or "[]")

    def new_log(self, same: dict[str, int], more=()) -> None:
        """Go on in another log. `same`: how many full tiles of each stream stay in the old one, which this node still stands
        behind (and behind the logs `more`); what came after goes into the new one."""
        if self.key is None:  # its log begins with its first item
            with self.write():
                self.db.execute("INSERT OR REPLACE INTO meta VALUES ('former', ?)", (json.dumps([*self.former(), *more][-MAX_FORMER:]),))
            return
        with self.write():
            old, key, ident, moved = self._log(self.key), self.key, self._own(), []
            for stream, size in it.TILE.items():
                first = same[stream]
                for n, day in self.db.execute("SELECT n, day FROM tiles WHERE log = ? AND stream = ? AND tile >= ? ORDER BY tile",
                                              (old, stream, first)).fetchall():
                    moved += [(stream, day, x) for x in self._stored(n)]
                moved += [(stream, day, x) for day, x in self.db.execute("SELECT day, line FROM tail WHERE log = ? AND stream = ? ORDER BY tile, pos",
                                                                         (old, stream))]
                self.db.execute("DELETE FROM tiles WHERE log = ? AND stream = ? AND tile >= ?", (old, stream, first))
                self.db.execute("DELETE FROM tail WHERE log = ? AND stream = ?", (old, stream))
                if stream == "post":
                    self.db.execute("DELETE FROM posts WHERE log = ? AND place >= ?", (old, first * size))
            # What stays is a part of what the others have: its head can be signed.
            head = chain.sign_head(ident, {stream: self._state(old, key, stream) for stream in it.TILE})
            self.db.execute("UPDATE logs SET head = ? WHERE n = ?", (json.dumps(head), old))
            self.db.execute("DELETE FROM meta WHERE key = 'log_secret'")
            keys = list(dict.fromkeys([*self.former(), *more, key]))
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('former', ?)", (json.dumps(keys[-MAX_FORMER:]),))
            new = self._log(self._own_key())
            for stream, day, line in moved:
                if not it.is_hole(line):
                    self._add(new, stream, day, line)
            self._touch(*KINDS)
        self.ready, self._shown = True, []  # of the new one there is nothing anywhere

    # --- the logs of others --------------------------------------------------------------------------
    def heads(self) -> list[dict]:
        """The heads of the logs this store can pass on: its own first, then those that count, and of the others the newest first (a
        peer reads so many: sync.MAX_HEADS)."""
        own, vouched = self.own_head() if self.ready else None, self.vouched()
        rest = [json.loads(h) for (h,) in self.db.execute("SELECT head FROM logs WHERE head IS NOT NULL AND key IS NOT ? ORDER BY n", (self.key,))]
        rest.sort(key=lambda h: (0, 0) if h["key"] in vouched else (1, -h["time"]))
        return ([own] if own else []) + rest

    def head(self, key: str) -> dict | None:
        """The newest head of a log this store took."""
        row = self.db.execute("SELECT head FROM logs WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def newest(self) -> int:
        """When the newest head of the logs that count was signed."""
        vouched = self.vouched()
        return max((h["time"] for h in self.heads() if h["key"] in vouched), default=0)

    def carries(self, key: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM logs WHERE key = ?", (key,)).fetchone())

    def forks(self) -> list[str]:
        return [k for (k,) in self.db.execute("SELECT key FROM logs WHERE forked IS NOT NULL")]

    def room(self, head: dict, pulling=()) -> bool:
        """Whether a log is taken: of those nobody vouches for so many. For a new one the one goes whose head is oldest, of
        those no node this store knows says are its own (and none of `pulling`). One that grew by more tiles than are kept
        begins anew."""
        key, vouched = head["key"], self.vouched()
        if key in vouched:
            return True
        with self.write():
            if self.carries(key):
                if any(head[stream][0] // size - had[0] > MAX_TILES for stream, size in it.TILE.items() if (had := self.full_tiles(key, stream))):
                    self._drop(key)
                return True
            found = [k for (k,) in self.db.execute("SELECT key FROM logs ORDER BY json_extract(head, '$.time')") if k not in vouched]
            if len({*found, *pulling} - vouched) < MAX_LOGS:  # with those of this pull of which nothing is here yet
                return True
            idle = next((k for k in found if k not in pulling and self._only(k)), None)
            if idle is not None:
                self._drop(idle)
            return idle is not None

    def full_tiles(self, key: str, stream: str) -> tuple[int, bytes] | None:
        """How many full tiles of a log this store has the chain of, and their tip; None: it does not follow it yet."""
        return self.db.execute("SELECT tile + 1, tip FROM tiles WHERE log = (SELECT n FROM logs WHERE key = ?) AND stream = ?"
                               " ORDER BY tile DESC LIMIT 1", (key, stream)).fetchone()

    def tip(self, key: str, stream: str, tiles: int) -> bytes | None:
        """The tip after the first `tiles` tiles; None: from before this store's copy of the chain begins."""
        if tiles == 0:
            return chain.genesis(key, stream)
        row = self.db.execute("SELECT tip FROM tiles WHERE log = (SELECT n FROM logs WHERE key = ?) AND stream = ? AND tile = ?",
                              (key, stream, tiles - 1)).fetchone()
        return row[0] if row else None

    def begins(self, key: str, stream: str) -> tuple[int, bytes] | None:
        """(tiles, the tip after them) where this store's copy of a chain begins, when it wants what is before; else None."""
        log = self._find(key)
        row = self.db.execute("SELECT tile + 1, tip, hash IS NULL FROM tiles WHERE log = ? AND stream = ? ORDER BY tile LIMIT 1", (log, stream)).fetchone()
        if row is None or row[0] == 1 and not row[2]:
            return None
        day = self.db.execute("SELECT day FROM tiles WHERE log = ? AND stream = ? AND hash IS NOT NULL ORDER BY tile LIMIT 1", (log, stream)).fetchone()
        return row[:2] if day is None or day[0] >= self.cut(stream) else None

    def extend(self, key: str, stream: str, first: int, base: bytes, tiles) -> None:
        """Tiles `first`... of a log, (day, hash) each, whose tips lead to the head its node signed (sync.pull checked it).
        `base`: the tip before them."""
        with self.write():
            log = self._log(key)
            if first and self.tip(key, stream, first) is None:  # where this copy of the chain begins
                self.db.execute("INSERT INTO tiles (log, stream, tile, day, tip) VALUES (?,?,?,'',?)", (log, stream, first - 1, base))
            self.db.executemany("INSERT INTO tiles (log, stream, tile, day, hash, tip) VALUES (?,?,?,?,?,?) ON CONFLICT(log, stream, tile)"
                                " DO UPDATE SET day = excluded.day, hash = excluded.hash WHERE hash IS NULL",  # where the copy began before
                                [(log, stream, first + i, day, h, tip)
                                 for i, ((day, h), tip) in enumerate(zip(tiles, chain.fold(base, tiles)))])
            self._touch(stream)

    def tile(self, key: str, stream: str, tile: int) -> bytes:
        """The hash of a full tile."""
        return self.db.execute("SELECT hash FROM tiles WHERE log = ? AND stream = ? AND tile = ?",
                               (self._find(key), stream, tile)).fetchone()[0]

    def tail_ids(self, key: str, stream: str, tile: int) -> list[bytes]:
        return [it.line_id(x) for x in self._tail(self._find(key), stream, tile)]

    def append_tail(self, key: str, stream: str, tile: int, pos: int, day: str, lines) -> None:
        """More of a log's open tile."""
        with self.write():
            log = self._log(key)
            for i, line in enumerate(lines):
                self.db.execute("INSERT OR IGNORE INTO tail (log, stream, tile, pos, day, line) VALUES (?,?,?,?,?,?)",
                                (log, stream, tile, pos + i, day, line))
            self._learn(log, stream, day, lines, tile, pos)

    def mend_tail(self, key: str, stream: str, tile: int, lines) -> None:
        """The items of a log's open tile from another peer: they fill the holes the one before left."""
        with self.write():
            log = self._log(key)
            for pos, (n, day, had) in enumerate(self.db.execute("SELECT n, day, line FROM tail WHERE log = ? AND stream = ? AND tile = ?"
                                                                " ORDER BY pos", (log, stream, tile)).fetchall()):
                if pos < len(lines) and it.is_hole(had) and not it.is_hole(lines[pos]):
                    self.db.execute("UPDATE tail SET line = ? WHERE n = ?", (lines[pos], n))
                    self._learn(log, stream, day, [lines[pos]], tile, pos)

    def tail_holes(self, key: str, stream: str, tile: int) -> int:
        return sum(map(it.is_hole, self._tail(self._find(key), stream, tile)))

    def fill(self, key: str, stream: str, tile: int, lines, packed: bytes) -> None:
        """The items of a full tile, `packed` as they came. Where this store has an item and the peer a hole, it keeps the
        item."""
        with self.write():
            log = self._log(key)
            n, day, had = self.db.execute("SELECT n, day, data IS NOT NULL FROM tiles WHERE log = ? AND stream = ? AND tile = ?",
                                          (log, stream, tile)).fetchone()
            old = self._stored(n) if had else self._tail(log, stream, tile)
            merged = [o if it.is_hole(x) and not it.is_hole(o) else x for x, o in zip(lines, [*old, *lines[len(old):]])]
            self.db.execute("UPDATE tiles SET data = ?, holes = ? WHERE n = ?",
                            (packed if merged == lines else it.pack(merged), sum(map(it.is_hole, merged)), n))
            self.db.execute("DELETE FROM tail WHERE log = ? AND stream = ? AND tile = ?", (log, stream, tile))
            self._learn(log, stream, day, merged, tile)

    def set_head(self, head: dict, streams=tuple(it.TILE)) -> None:
        """A peer has shown this head of a log and given what it would of `streams`. It is what this store passes on, when the chains
        here lead to it. When it does not prove all that is here (the peer kept something back), what does is kept too (proofs)."""
        key = head["key"]
        if head == self.head(key):
            return
        with self.write():
            had = self.head(key)
            if key == self.key or had is not None and chain.length(head) <= chain.length(had):
                return
            proofs = []
            if not all(self._proves(head, stream) and self._half(key, stream) is None and head[stream][0] >= self._length(key, stream) for stream in streams):
                heads = [head, *self.proofs(key)]
                for stream in streams:
                    if (half := self._half(key, stream)) is not None:
                        ids = self.tail_ids(key, stream, half)
                        proofs += sorted((h for h in heads for tile, n in [divmod(h[stream][0], it.TILE[stream])]
                                          if tile == half and n <= len(ids) and chain.tile_hash(ids[:n]).hex() == h[stream][3]), key=lambda h: -h[stream][0])[:1]
                    proofs += sorted((h for h in heads if self._proves(h, stream)), key=lambda h: -h[stream][0])[:1]
            if all(self._joined(head, stream) for stream in streams):
                self.db.execute("UPDATE logs SET head = ? WHERE n = ?", (json.dumps(head), self._log(key)))
                had = head
            self.db.execute("DELETE FROM meta WHERE key = ?", (f"proofs {key}",))
            if proofs := [h for i, h in enumerate(proofs) if h != had and h not in proofs[:i]]:
                self.db.execute("INSERT INTO meta VALUES (?, ?)", (f"proofs {key}", json.dumps(proofs)))

    def _joined(self, head: dict, stream: str) -> bool:
        """Whether the chain of a stream here leads to a head, or nothing of it is here."""
        key, tiles, full = head["key"], head[stream][0] // it.TILE[stream], (self.full_tiles(head["key"], stream) or (0,))[0]
        if full < tiles:
            return full == 0 and not self.tail_ids(key, stream, 0)
        return (self.tip(key, stream, tiles) or bytes.fromhex(head[stream][1])).hex() == head[stream][1]

    def proofs(self, key: str) -> list[dict]:
        """Signed heads of a log that prove what is here of it: the newest, and those that prove what that one does not. A node
        that shows another history of its log is told of all of them: it would not learn from the newest alone that there are two."""
        return [h for h in (self.head(key), *json.loads(self.meta(f"proofs {key}") or "[]")) if h]

    def set_forked(self, key: str, *heads) -> None:
        """Its node signed two histories: mostly it came back from a backup, and leaves the log once it is told (new_log). This
        store goes on with the one it has, and takes nothing of the other. Both heads are kept to show."""
        with self.write():
            self.db.execute("UPDATE logs SET forked = ? WHERE n = ?", (json.dumps(heads), self._log(key)))

    # --- which nodes count -----------------------------------------------------------------------------
    def vouched(self) -> set[str]:
        """The keys of the logs that count in full: this store's own, those of the nodes its owner chose, and those that
        these nodes' owners chose; of each also the ones it wrote before (new_log). No further: whom a stranger's node vouches
        for is a stranger. A copy made from files alone, with no node to ask, counts every log."""
        keys = {self.key, *self.former()}
        for key, vouches, was in self.db.execute("SELECT key, vouches, was FROM peers WHERE auto = 0"):
            keys |= {key, *json.loads(vouches), *json.loads(was)}
        if keys == {None} and not self.db.execute("SELECT 1 FROM peers").fetchone():
            keys = {k for (k,) in self.db.execute("SELECT key FROM logs")}
        return keys - {None}

    def vouches(self) -> list[str]:
        """The logs this node's owner stands behind: those of the nodes the owner chose, and those they wrote before."""
        return sorted({k for key, was in self.db.execute("SELECT key, was FROM peers WHERE auto = 0 AND key IS NOT NULL")
                       for k in (key, *json.loads(was))} - {self.key})

    # --- what this store wants ---------------------------------------------------------------------------
    def keep_days(self, stream: str) -> int | None:
        """How many days back this store keeps items of a stream: None, all of them; 0, none."""
        return KEEP_DAYS if stream in SEEN else None

    def cut(self, stream: str, today: date | None = None) -> str:
        """The first day this store keeps of a stream."""
        days = self.keep_days(stream)
        return "" if days is None else "9999" if days == 0 else ((today or date.today()) - timedelta(days=days)).isoformat()

    def wants(self, stream: str, expected=lambda key, tile: 0) -> list[tuple[str, int, int]]:
        """(key, tile, n) of the full tiles this store wants the items of, newest first; of the logs nobody vouches for so many
        that what is here of them has room. `expected`: how large a tile is taken to be that is not here yet."""
        vouched, seen, out, size = self.vouched(), Counter(), [], 0
        for key, tile, day, n, held in self.db.execute(
                "SELECT key, tile, day, tiles.n, LENGTH(data) FROM tiles JOIN logs ON log = logs.n WHERE stream = ? AND day BETWEEN ? AND ?"
                " ORDER BY day DESC, log, tile", (stream, self.cut(stream) or "0", it.tomorrow())):  # "": where a copy of a chain begins
            if key not in vouched:
                seen[key, day] += 1
                if seen[key, day] > UNVOUCHED:
                    continue
                size += held or expected(key, tile)
                if size > MAX_FOUND // 4:
                    continue
            out.append((key, tile, n))
        return out

    def wants_tail(self, key: str, stream: str) -> bool:
        """Whether this store wants the items of the tile still open. Those of the logs nobody vouches for wait there
        unpacked, so they have a limit of their own."""
        vouched = self.vouched()
        if self.keep_days(stream) == 0 or key in vouched:
            return self.keep_days(stream) != 0
        return MAX_FOUND // 4 > sum(size for k, size in self.db.execute(
            "SELECT key, SUM(LENGTH(line)) FROM tail JOIN logs ON log = logs.n GROUP BY log") if k not in vouched)

    def missing(self, stream: str, peer: str, heads: dict[str, dict]) -> list[tuple[str, int]]:
        """(key, tile) of the tiles it wants and has not, or not whole, that `peer` has by the `heads` it shows and has not been
        asked for today. One of these is taken to be as large as it may be when nobody vouches for it; no other takes room."""
        lacks = {n for (n,) in self.db.execute("SELECT n FROM tiles WHERE stream = ? AND (data IS NULL OR holes > 0)", (stream,))}
        if not lacks:
            return []

        def there(key, tile):
            return key in heads and tile < heads[key][stream][0] // it.TILE[stream] and not self.asked(peer, (key, stream, tile))
        return [(key, tile) for key, tile, n in self.wants(stream, lambda *x: MAX_PART * there(*x)) if n in lacks and there(key, tile)]

    def asked(self, peer: str, what: tuple) -> bool:
        """Whether `peer` gave today what it has of a tile."""
        return self._asked[0] == date.today() and (peer, what) in self._asked[1]

    def ask(self, peer: str, what: tuple) -> None:
        if self._asked[0] != date.today():
            self._asked = date.today(), set()
        self._asked[1].add((peer, what))

    def prune(self, today: date | None = None) -> int:
        """Drop the items this store no longer wants. The chain stays: it is what proves the rest (of a log nobody vouches
        for, the end of it)."""
        dropped = 0
        with self.write():
            for stream in it.TILE:
                cut, last, wanted = self.cut(stream, today), it.tomorrow(), {n for _, _, n in self.wants(stream)}
                gone = [(n,) for n, day in self.db.execute("SELECT n, day FROM tiles WHERE stream = ? AND data IS NOT NULL", (stream,))
                        if n not in wanted and day <= last or day < cut]  # of a day to come: a clock was wrong
                self.db.executemany("UPDATE tiles SET data = NULL, holes = 0 WHERE n = ?", gone)
                if self.keep_days(stream) == 0:  # the own log stays as long as it was
                    self.db.execute("DELETE FROM tail WHERE stream = ? AND log IS NOT ?", (stream, self._find(self.key) if self.key else None))
                # Of a tile full since, what is here stays until all of it is: nobody may have the rest.
                full = self.db.execute("SELECT DISTINCT t.log, t.tile, tiles.n, day FROM (SELECT DISTINCT log, stream, tile FROM tail WHERE stream = ?) t"
                                       " LEFT JOIN tiles USING (log, stream, tile) WHERE tile <= (SELECT MAX(tile) FROM tiles x WHERE x.log = t.log"
                                       " AND x.stream = t.stream)", (stream,)).fetchall()
                self.db.executemany("DELETE FROM tail WHERE log = ? AND stream = ? AND tile = ?",
                                    [(log, stream, tile) for log, tile, n, day in full if n not in wanted and (day or "") <= last])
                dropped += len(gone)
                self.db.execute("DELETE FROM known WHERE stream = ? AND day < ?", (stream, cut))
                if gone:
                    self._touch(stream)
                if stream == "game":
                    self.db.execute("DELETE FROM known WHERE stream = ? AND day < ?", (SEAT, cut))
                self.db.execute(f"DELETE FROM tiles WHERE stream = ?1 AND log IN (SELECT n FROM logs WHERE key NOT IN {_sql(self.vouched())}) AND"
                                " tile < (SELECT MAX(tile) FROM tiles t WHERE t.log = tiles.log AND t.stream = ?1) - ?2", (stream, MAX_TILES))
        return dropped

    def verify(self, seconds: float = 1.0) -> int:
        """Look the items of the full tiles over for so long, going on where the last look stopped: those a disk has failed go,
        and come again from another node (missing). Returns how many tiles went."""
        until, bad = time.monotonic() + seconds, 0
        if self._verified is None:  # not always the same ones first, however often it starts
            self._verified = random.randrange((self.db.execute("SELECT MAX(n) FROM tiles").fetchone()[0] or 0) + 1)
        while row := self.db.execute("SELECT n FROM tiles WHERE n > ? AND data IS NOT NULL ORDER BY n LIMIT 1", (self._verified,)).fetchone():
            self._verified, = row
            bad += not self._stored(self._verified)
            if time.monotonic() > until:
                return bad
        self._verified = 0
        return bad

    def _stored(self, n: int) -> list[bytes]:
        """The items of a full tile; none when they are not here, or when the disk has failed them: then they are taken for not here."""
        stream, want, data = self.db.execute("SELECT stream, hash, data FROM tiles WHERE n = ?", (n,)).fetchone()
        if data is None:
            return []
        with contextlib.suppress(it.Rejected):
            lines = it.unpack(data, stream)
            if chain.tile_hash(map(it.line_id, lines)) == want:
                return lines
        with self.write():
            self.db.execute("UPDATE tiles SET data = NULL, holes = 0 WHERE n = ?", (n,))
            self._touch(stream)
        return []

    # --- what it passes on ---------------------------------------------------------------------------------
    def links(self, key: str, stream: str, page: int, count: int) -> bytes | None:
        """Page `page` of a log's chain, its first `count` tiles (Peer.chain); None: not here."""
        first = page * chain.PAGE
        rows = self.db.execute("SELECT day, hash FROM tiles WHERE log = (SELECT n FROM logs WHERE key = ?) AND stream = ?"
                               " AND tile >= ? AND tile < ? AND hash IS NOT NULL ORDER BY tile",
                               (key, stream, first, first + count)).fetchall()
        base = self.tip(key, stream, first)
        return chain.page_bytes(base, rows) if base is not None and len(rows) == count and 0 < count <= chain.PAGE else None

    def held(self, key: str, stream: str) -> list[int]:
        """The full tiles of a log this store knows of."""
        return [tile for (tile,) in self.db.execute("SELECT tile FROM tiles JOIN logs ON log = logs.n WHERE key = ? AND stream = ? ORDER BY tile",
                                                    (key, stream))]

    def items(self, key: str, stream: str, tile: int, a: int, b: int) -> bytes | None:
        """Items a..b of a tile, packed; None: not all of them are here, or it is full and only a part is asked for (whoever
        follows a log asks for a full tile whole, so a cache can answer). What this store does not pass on is a hole."""
        if not 0 <= a < b <= it.TILE[stream]:
            return None
        row = self.db.execute("SELECT n FROM logs WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        whole = self.db.execute("SELECT data, n FROM tiles WHERE log = ? AND stream = ? AND tile = ? AND data IS NOT NULL",
                                (row[0], stream, tile)).fetchone()
        if whole and (a, b) != (0, it.TILE[stream]):
            return None
        if whole and stream != "post":
            return whole[0]
        lines = (self._stored(whole[1]) if whole else self._tail(row[0], stream, tile))[a:b]
        if len(lines) < b - a:
            return None
        passed = self._passed_on(lines) if stream == "post" else lines
        return whole[0] if whole and passed == lines else it.pack(passed, it.QUICK)

    def _passed_on(self, lines) -> list[bytes]:
        """Posts, with a hole for each this store does not show: hidden, blocked, taken back, or no post at all."""
        return [line if it.is_hole(line) or self._shows(line) else it.line_id(line).hex().encode() for line in lines]

    def _shows(self, line: bytes) -> bool:
        try:
            p = it.read_post(line, signed=False)
        except it.Rejected:
            return False
        return not self.db.execute(
            "SELECT 1 FROM blocked WHERE author = ?1 UNION SELECT 1 FROM hidden WHERE guide = ?2 AND ?3 UNION"
            " SELECT 1 FROM posts WHERE kind = 'retract' AND subject = ?2 AND author = ?1 AND ?3", (p.author, p.subject, p.kind == "guide")).fetchone()

    def lines(self, stream: str, vouched: bool = False):
        """Every item this store has of a stream, once, whichever logs it is in; or only what a vouched log has."""
        seen, only = set(), f"AND log IN (SELECT n FROM logs WHERE key IN {_sql(self.vouched())})" if vouched else ""
        tiles = [n for (n,) in self.db.execute(
            f"SELECT n FROM tiles WHERE stream = ? AND data IS NOT NULL {only} ORDER BY day, log, tile", (stream,))]
        for n in tiles:
            yield from self._once(seen, self._stored(n))
        yield from self._once(seen, [x for (x,) in self.db.execute(f"SELECT line FROM tail WHERE stream = ? {only} ORDER BY log, tile, pos", (stream,))])

    @staticmethod
    def _once(seen: set, lines):
        for line in lines:
            if not it.is_hole(line) and (i := it.line_id(line)[-8:]) not in seen:
                seen.add(i)
                yield line

    # --- what was made here and goes to the nodes (an overlay's) --------------------------------------------
    def send(self, stream: str, line: bytes) -> bool:
        """Keep a game or a trace of our own until the nodes in config.json have it; False: it was already on its way."""
        it.check(stream, line)
        with self.write():
            new = self.db.execute("INSERT OR IGNORE INTO outbox (stream, id, day, lobby, line) VALUES (?, ?, ?, ?, ?)",
                                  (stream, _number(it.line_id(line)), date.today().isoformat(), it.read(line)["lobby"], line)).rowcount
        return bool(new)

    def unsent(self, peer: str) -> dict[str, list[tuple[int, str]]]:
        """{lobby: [(n, stream)]} of what has not been sent to `peer`: a game and its trace go together."""
        out: dict[str, list] = {}
        for lobby, n, stream in self.db.execute("SELECT lobby, n, stream FROM outbox WHERE n NOT IN (SELECT item FROM sent WHERE url = ?)"
                                                " ORDER BY n", (peer.rstrip("/"),)):
            out.setdefault(lobby, []).append((n, stream))
        return out

    def outgoing(self, n: int) -> bytes:
        return self.db.execute("SELECT line FROM outbox WHERE n = ?", (n,)).fetchone()[0]

    def mark_sent(self, peer: str, n: int) -> None:
        with self.write():
            self.db.execute("INSERT OR IGNORE INTO sent VALUES (?, ?)", (n, peer.rstrip("/")))

    def clear_sent(self, peers, before: str = "") -> None:
        """Forget what every one of `peers` has, and what has waited since a day before `before`."""
        peers = {p.rstrip("/") for p in peers}
        with self.write():
            has: dict[int, set] = {}
            for n, url in self.db.execute("SELECT item, url FROM sent"):
                has.setdefault(n, set()).add(url)
            done = [(n,) for n, urls in has.items() if peers and peers <= urls]
            done += self.db.execute("SELECT n FROM outbox WHERE day < ?", (before,)).fetchall()
            self.db.executemany("DELETE FROM outbox WHERE n = ?", done)
            self.db.executemany("DELETE FROM sent WHERE item = ?", done)

    # --- the nodes it knows -----------------------------------------------------------------------------------
    def add_peer(self, url: str, auto: bool = False) -> None:
        """Follow a node: one the owner chose, or (auto) one found by peer exchange or announced;
        those are forgotten after PEER_DAYS without an answer."""
        with self.write():
            if self.db.execute("INSERT INTO peers (url, ok, auto) VALUES (?, ?, ?) ON CONFLICT(url) DO UPDATE SET auto = 0"
                               " WHERE auto > excluded.auto", (url.rstrip("/"), date.today().isoformat(), int(auto))).rowcount:
                self._touch(*KINDS)  # another log may count now
                self.settle()

    def choose(self, urls) -> None:
        """The nodes the owner chose are these now: any other counts as one found."""
        urls = [u.rstrip("/") for u in urls]
        with self.write():
            for (url,) in self.db.execute("SELECT url FROM peers WHERE auto = 0").fetchall():
                if url not in urls:
                    self.db.execute("UPDATE peers SET auto = 1, was = '[]' WHERE url = ?", (url,))
                    self._touch(*KINDS)
            for url in urls:
                self.add_peer(url)

    def meet(self, url: str, key: str | None, vouches, was) -> None:
        """What a node says of itself: the key of its log, and of one the owner chose the logs its owner stands behind and
        those it wrote before; the ones it had when it was last asked are its own too, though it may have lost all it had. A found one has one log here at a time: with a new key its old one goes, unless another node says
        it is its own."""
        def keys(x, most: int) -> list[str]:
            return sorted({k for k in x if it.is_hex(k, 64)} if isinstance(x, list) else ())[:most]
        with self.write():
            had = self.db.execute("SELECT key, vouches, was, auto FROM peers WHERE url = ?", (url.rstrip("/"),)).fetchone()
            chosen = had is not None and not had[3]
            now = key if it.is_hex(key, 64) else None, json.dumps(keys(vouches if chosen else [], MAX_VOUCHES)), "[]"
            if chosen:
                before = dict.fromkeys([*json.loads(had[2]), *keys(was, MAX_FORMER), *([had[0]] if had[0] else [])])
                now = *now[:2], json.dumps([k for k in before if k != now[0]][-MAX_VOUCHES:])
            if had is not None and had[:3] != now:
                self.db.execute("UPDATE peers SET key = ?, vouches = ?, was = ? WHERE url = ?", (*now, url.rstrip("/")))
                self._touch(*KINDS)
                if had[3] and had[0] not in (None, now[0]) and self.carries(had[0]) and self._only(had[0]):
                    self._drop(had[0])
                self.settle()

    def _only(self, key: str) -> bool:
        """Whether a log is neither this store's own nor one a node it follows says is its own, or was, nor one that a node
        the owner chose vouches for: whoever says a key is theirs may lie."""
        said = {k for p in self.peers() for k in (p["key"], *p["was"])}
        said |= {k for (v,) in self.db.execute("SELECT vouches FROM peers WHERE auto = 0") for k in json.loads(v)}
        return key not in said | {self.key, *self.former()}

    def forget(self, what: str) -> int:
        """Stop following a node (its url), or drop a log (its key); returns how many items went. The logs of a node stay
        when another node says they are its own: anyone can say so of anyone's."""
        with self.write():
            keys = [k for p in self.peers() if p["url"] == what.rstrip("/") for k in (p["key"], *p["was"])]
            self.unfollow(what)
            keys = [k for k in dict.fromkeys(keys) if k and self._only(k)] if keys else [k for k in [what] if k not in (self.key, *self.former())]
            return sum(self.drop_log(k) for k in keys if self.carries(k))

    def peer_checked(self, url: str, error: str | None) -> None:
        today = date.today().isoformat()
        with self.write():
            self.db.execute("UPDATE peers SET checked = ?, error = ?, ok = CASE WHEN ? IS NULL THEN ? ELSE ok END"
                            " WHERE url = ?", (today, error, error, today, url.rstrip("/")))

    def peers(self) -> list[dict]:
        return [{"url": u, "checked": t, "error": e, "ok": ok, "auto": bool(a), "key": k, "was": json.loads(w)}
                for u, t, e, ok, a, k, w in self.db.execute("SELECT url, checked, error, ok, auto, key, was FROM peers ORDER BY url")]

    def unfollow(self, url: str) -> None:
        """Stop following a node; what is kept of its log stays."""
        with self.write():
            if self.db.execute("DELETE FROM peers WHERE url = ?", (url.rstrip("/"),)).rowcount:
                self._touch(*KINDS)

    def prune_peers(self, today: date | None = None) -> list[str]:
        """Forget the nodes found automatically that have not answered for PEER_DAYS."""
        cut = ((today or date.today()) - timedelta(days=PEER_DAYS)).isoformat()
        gone = [r[0] for r in self.db.execute("SELECT url FROM peers WHERE auto = 1 AND ok < ?", (cut,))]
        for url in gone:
            self.unfollow(url)
        return gone

    def drop_log(self, key: str) -> int:
        """Take a node's log out, with what only it brought; returns how many items it had here."""
        with self.write():
            log = self._log(key)
            n = sum(it.TILE[s] for s, in self.db.execute("SELECT stream FROM tiles WHERE log = ? AND data IS NOT NULL", (log,)))
            n += self.db.execute("SELECT COUNT(*) FROM tail WHERE log = ?", (log,)).fetchone()[0]
            known = [s for s, in self.db.execute("SELECT DISTINCT stream FROM known WHERE log = ?", (log,))]  # from it: another may have them
            self._drop(key)
            streams = ", ".join(f"'{s}'" for s in known)
            for other, stream, day, data in self.db.execute(f"SELECT log, stream, day, data FROM tiles WHERE data IS NOT NULL AND stream IN ({streams})"):
                with contextlib.suppress(it.Rejected):  # damaged: `verify` finds it, and it is fetched again
                    self._learn(other, stream, day, it.unpack(data, stream), 0)
            for other, stream, day, line in self.db.execute(f"SELECT log, stream, day, line FROM tail WHERE stream IN ({streams})").fetchall():
                self._learn(other, stream, day, [line], 0)
        return n

    def _drop(self, key: str) -> None:
        """The same, but what another log has of its games counts as not known any more: nothing that matters of a log nobody
        vouches for."""
        log = self._log(key)
        for table in ("tiles", "tail", "known", "posts"):
            self.db.execute(f"DELETE FROM {table} WHERE log = ?", (log,))
        self.db.execute("DELETE FROM logs WHERE n = ?", (log,))
        self.db.execute("DELETE FROM meta WHERE key = ?", (f"proofs {key}",))
        self._touch(*KINDS)
