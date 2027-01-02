"""What a store of the commons gives its owner (docs/protocol.md): the hero and card statistics, the guides with
their likes and ratings, made from the logs it keeps (logs.py). A node and an overlay compute them the same way, each from its
own copy, so nobody has to believe a number another one made.

The statistics read a sample of the last SAMPLE_DAYS days: of a busy day a share of the tiles, picked by their
hashes (sample), so the stores that hold the same logs read the same games, at the same cost however many the
community plays. Games from logs nobody vouches for count up to one for every REST of the others that day.

Derived results are cached until something they are made from changes. A store that serves many readers while items keep
arriving (a node) sets `fresh_for`: a result then stands that many seconds (the slow ones, statistics and rankings, SLOW
times as long) and is made again in the background while the last one is still served. Made again, it reads what is new: the
tiles already read are kept.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from collections import Counter
from datetime import date, timedelta

from .. import cards, ratings
from ..guides import named
from ..guides import parse as parse_guide
from . import items as it
from . import logs
from .logs import UNVOUCHED, Logs

FORMAT = logs.FORMAT  # node/run.py asks here
KINDS = ("game", "trace", "guide", "like")  # what a result can be made from (Logs._touch)
SLOW = 10  # the slow results stand this many times fresh_for
SAMPLE_DAYS = 28  # an overlay keeps the games of this many days (a rating weighs a 4-week-old game a quarter at most)
SAMPLE_GAMES = 2500  # and of a busy day about this many (OverlayStore)
RATE_GAMES = 1000  # games of a day the statistics and ratings read, about (records; tools/guidesim.py measured it)
MAX_FOUND_GUIDES = 300  # guides taken of all the logs nobody vouches for: of each its first, as many as of the others
REST = 3  # of the logs nobody vouches for, at most one game for this many of the others: a quarter of all
MIN_GAMES = 300  # below this the latest build's stats also take in earlier builds
READ = ("final_board", "turns", "hero_options", "hero_locked", "my_boards", "lobby_heroes")  # of a record, by ratings.rated_part
LIVE = """NOT EXISTS (SELECT 1 FROM hidden WHERE guide = subject) AND NOT EXISTS (SELECT 1 FROM blocked WHERE blocked.author = posts.author)
    AND NOT EXISTS (SELECT 1 FROM posts r WHERE r.kind = 'retract' AND r.subject = posts.subject AND r.author = posts.author)"""  # guides shown


def share_of(games: int, budget: int) -> int:
    """The largest power of two up to 65536 that, of as many parts of a day's `games`, makes about `budget`."""
    share = 65536
    while share > 1 and games * share > budget * 65536:
        share //= 2
    return share


class ItemStore(Logs):
    def __init__(self, path):
        self._cache: dict[str, tuple] = {}  # name -> (state of its kinds, monotonic time, value, kinds)
        self._making: dict[str, threading.Lock] = {}
        self._forgotten = Counter()  # kind -> invalidate() calls: a result made before one is not kept
        self.fresh_for = 0.0  # seconds a cached result stands even if the data has changed since
        self._games: dict = {}  # tile, or id of an item of an open one -> its games as the statistics read them: records
        super().__init__(path)

    def state(self, kinds=KINDS) -> tuple:
        """How often each of `kinds` has changed, by whichever thread or process."""
        now = dict(self.db.execute("SELECT name, n FROM stamps"))
        return tuple(now.get(k) for k in kinds)

    def _cached(self, name: str, make, kinds=KINDS, slow: bool = False):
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
        state = self.state(kinds)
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
            print(f"{name}: not made again", traceback.format_exc(), file=sys.stderr, sep="\n")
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
        kinds = kinds or KINDS
        self._forgotten.update(kinds)
        for name in [name for name, hit in list(self._cache.items()) if set(kinds) & set(hit[3])]:
            self._cache.pop(name, None)

    # --- local moderation --------------------------------------------------------------------------
    def hide_guide(self, cid: str, hidden: bool = True) -> int:
        """Take a guide off this store, every copy of it, or show it again."""
        return self._moderate("hidden", "guide", cid, hidden, "SELECT COUNT(DISTINCT id) FROM posts WHERE kind = 'guide' AND subject = ?")

    def block(self, author: str, blocked: bool = True) -> int:
        """Show nothing a key signed (spam), nor pass it on; or do again."""
        return self._moderate("blocked", "author", author, blocked, "SELECT COUNT(DISTINCT id) FROM posts WHERE author = ?")

    def _moderate(self, table: str, column: str, value: str, on: bool, count: str) -> int:
        with self.write():
            self.db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?)" if on else f"DELETE FROM {table} WHERE {column} = ?", (value,))
            self._touch("guide", "like")
        self.invalidate("guide", "like")
        return self.db.execute(count, (value,)).fetchone()[0]

    # --- statistics --------------------------------------------------------------------------------
    def sample(self, budget: int, since: str) -> list[tuple[str, int, int, bool]]:
        """(key, tile, n, vouched for) of the full tiles of games since a day that make about `budget` games of each day,
        and of the logs nobody vouches for at most one for REST of those: the tiles whose hashes are lowest, so whoever
        holds the same logs picks the same ones, and nobody knows before a tile is full whether it will be."""
        vouched = self.vouched()
        days: dict[tuple, list] = {}
        for key, tile, day, n, h in self.db.execute(
                "SELECT key, tile, day, tiles.n, hash FROM tiles JOIN logs ON log = logs.n WHERE stream = 'game' AND day BETWEEN ? AND ?"
                " ORDER BY log, tile", (since or "0", it.tomorrow())):
            days.setdefault((day, key in vouched), []).append((key, tile, n, h))
        out = []
        for (day, sure), tiles in sorted(days.items(), reverse=True):
            if not sure:
                tiles = [x for i, x in enumerate(tiles) if i < UNVOUCHED or tiles[i - UNVOUCHED][0] != x[0]]  # in order of log
            share = share_of(len(tiles) * it.TILE["game"], budget if sure else budget // REST)
            out += [(key, tile, n, sure) for key, tile, n, h in tiles if int.from_bytes(h[:2]) < share]
        return out

    def records(self) -> list[dict]:
        """The games the statistics and the guide ratings read (ratings.rated_part), of the SAMPLE_DAYS days up to the
        newest one a log that counts tells of: the sample of RATE_GAMES a day, and the tiles still open. In the order the nodes
        took them, as far as the logs tell: of two that say different things of a lobby the first stands (ratings.merge)."""
        def make():
            vouched, last = self.vouched(), it.tomorrow()
            newest = max((day for table in ("tiles", "tail") for key, day in self.db.execute(
                f"SELECT key, MAX(day) FROM {table} JOIN logs ON log = logs.n WHERE stream = 'game' AND day <= ? GROUP BY key", (last,))
                if key in vouched), default="")
            if not newest:
                return []
            cut = (date.fromisoformat(newest) - timedelta(days=SAMPLE_DAYS - 1)).isoformat()
            had, self._games = self._games, {}
            games: dict[bool, dict] = {True: {}, False: {}}
            parts = []
            for key, tile, n, sure in self.sample(RATE_GAMES, cut):
                day, here = self.db.execute("SELECT day, data IS NOT NULL FROM tiles WHERE n = ?", (n,)).fetchone()
                if here and (part := had[n] if n in had else self._read(self._stored(n))):
                    self._games[n] = part
                    parts.append(((day, key, tile, 0), sure, part))
            # An open tile is of the day of its last item, as when it is full: when this store came by each is its own affair.
            for key, tile, pos, day, line in self.db.execute(
                    "SELECT key, tile, pos, last, line FROM tail JOIN logs ON log = logs.n JOIN (SELECT log, tile, MAX(day) AS last FROM tail"
                    " WHERE stream = 'game' GROUP BY log, tile) USING (log, tile) WHERE stream = 'game' AND last BETWEEN ? AND ?", (cut, last)):
                i = it.line_id(line)
                self._games[i] = part = had[i] if i in had else self._read([line])
                parts.append(((day, key, tile, pos), key in vouched, part))
            for (day, *_), sure, part in sorted(parts, key=lambda x: x[0]):
                late = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
                for i, r in part.items():
                    if cut <= r["day"] <= late:
                        games[sure].setdefault(i, r)
            out = games[True]
            a_day, taken, told = Counter(r["day"] for r in out.values()), Counter(), {r["lobby"] for r in out.values()}
            for i in sorted(games[False].keys() - out.keys()):
                r = games[False][i]  # of a lobby a log that counts tells of it adds nothing
                if r["lobby"] not in told and (taken[r["day"]] + 1) * REST <= a_day[r["day"]]:
                    taken[r["day"]] += 1
                    out[i] = r
            return list(out.values())
        return self._cached("records", make, ("game",), slow=True)

    @staticmethod
    def _read(lines) -> dict[bytes, dict]:
        """{id: game} of the records among `lines` that are what they should be."""
        out = {}
        for line in lines:
            if it.is_hole(line):
                continue
            try:
                r = it.read(line, logged=True)
                it.check_record(r, READ)
            except it.Rejected:
                continue
            if it.is_hero(r["hero"]):
                out[it.line_id(line)] = ratings.rated_part(r)
        return out

    def stats_file(self, own=()) -> dict:
        """The hero statistics in the format of hero_stats.json (what the overlay reads), of the community's
        games and of `own`, this player's records (a game in both counts once)."""
        return hero_stats(*latest([*own, *self.records()])) if own else self._solo()[0]  # what this player saw stands

    def _solo(self) -> tuple:
        """What is counted of the solo games, all from the same ones, so that every page tells of as many: the heroes
        (stats_file), the minions (card_usage), and the boards they stood on (ratings.boards)."""
        def make():
            chosen, builds = latest(self.records())
            boards = ratings.boards(chosen)
            return hero_stats(chosen, builds), usage(boards), boards
        return self._cached("solo", make, ("game",), slow=True)

    def totals(self) -> dict:
        """How many items this store has, each once however many logs it is in: games and traces of the days it keeps, and
        the guides it shows."""
        def make():
            counts = Counter(dict(self.db.execute("SELECT stream, COUNT(*) FROM known GROUP BY stream")))
            guides = self.db.execute(f"SELECT COUNT(DISTINCT subject) FROM posts WHERE kind = 'guide' AND {LIVE}").fetchone()[0]
            return {"games": counts["game"], "traces": counts["trace"], "guides": guides}
        return self._cached("totals", make)

    # --- guides ------------------------------------------------------------------------------------
    def _published(self, cid: str = "") -> dict[str, tuple]:
        """{guide: (order of arrival, key that signed it, day, text)}, one of each text: its first publisher's. That is the
        first of a log that counts; two of them on one day do not tell who was first."""
        counting, first = self._counting(), {}
        for n, subject, author, day, body, log, key in self.db.execute(
                "SELECT posts.n, subject, author, day, body, log, key FROM posts JOIN logs ON log = logs.n WHERE kind = 'guide'"
                f" AND (?1 = '' OR subject = ?1) AND {LIVE} ORDER BY log, place", (cid,)):
            first.setdefault((subject, log), ((log not in counting, day, key), (n, author, day, body)))
        found = Counter(log for (_, log) in first if log not in counting)
        room, taken, out = MAX_FOUND_GUIDES // max(len(found), 1), Counter(), {}
        for (subject, log), (rank, guide) in first.items():
            if log in found and not cid:
                taken[log] += 1
                if taken[log] > room:
                    continue
            if subject not in out or rank < out[subject][0]:
                out[subject] = rank, guide
        return {subject: guide for subject, (_, guide) in out.items()}

    def guide_text(self, cid: str) -> str | None:
        guide = self._published(cid).get(cid) if cid else None
        return guide[3] if guide else None

    def guide_comps(self) -> list:
        """Every guide, one per text (its first publisher's copy), parsed, with the day it was published, its likes, the
        key that signed it and its place in the order of arrival."""
        def make():
            out = []
            for subject, (n, author, day, body) in sorted(self._published().items()):
                c = parse_guide(body)[0]
                c.id, c.day, c.signer, c.seq = subject, day, author, n
                out.append(c)
            return out
        comps = self._cached("guide_comps", make, ("guide",))
        likes = self._cached("likes", self._likes, ("like",))
        for c in comps:
            c.likes = likes[c.id]
        return comps

    def _likes(self) -> Counter:
        """Likes per guide, of the logs that count: a key is free, and so is a node."""
        logs = ", ".join(map(str, self._counting())) or 0
        return Counter(dict(self.db.execute(f"SELECT subject, COUNT(DISTINCT author) FROM posts WHERE kind = 'like' AND log IN ({logs})"
                                            " AND author NOT IN (SELECT author FROM blocked) GROUP BY subject")))

    def guides(self) -> list[dict]:
        """Every guide (one row per text, its first publisher) with its likes, versions, rating and
        status (taverncompass.ratings: learned from the game records; retired with a reason); best
        first: active ones before retired ones, rated ones by their rating, then by likes, then the
        newest. A revision ("基于") is listed with the other versions of its line (`root`)."""
        return self._cached("guides", self._rank_guides, ("game", "guide", "like"), slow=True)

    def _rank_guides(self) -> list[dict]:
        comps = self.guide_comps()
        known = sorted(c.id for c in comps)
        rated = ratings.with_status(*self._cached(
            "rated", lambda: ratings.rate_all(self.records(), comps), ("game", "guide"), slow=True))
        out = []
        for c in comps:
            r = rated.get(c.id) or ratings.Rating(c.id)
            out.append({"id": c.id, "key": c.signer, "author": c.author[:40], "name": c.name[:60], "season": c.season[:40],
                        "license": c.license[:60], "day": c.day, "parent": named(c.parent, known),
                        "root": r.line, "tribes": c.tribes, "core": c.core, "extra": c.extra, "others": sorted(c.names - {*c.core, *c.extra}), "heroes": c.heroes,
                        "timing": c.timing, "early": c.early, "picks": c.picks, "likes": c.likes, **r.as_dict(),
                        "turns": r.turns, "places": r.places, "seq": c.seq})
        out.sort(key=lambda g: (g["status"] == "retired", g["delta"], -g["likes"], -g["seq"]))
        lines = Counter(g["root"] for g in out)
        for g in out:
            g["versions"] = lines[g["root"]]
        return out

    def active_guides(self) -> list[dict]:
        """The guides not retired, best first: what overlays offer."""
        return [g for g in self.guides() if g["status"] == "active"]

    def liked(self, cid: str, author: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM posts WHERE author = ? AND kind = 'like' AND subject = ?", (author, cid)).fetchone())

    # --- cards ---------------------------------------------------------------------------------------
    def boards(self) -> list[tuple[list[frozenset], int]]:
        """The boards of each player of them that told of their game: ([card names], place), see ratings.boards."""
        return self._solo()[2]

    def card_usage(self) -> list[dict]:
        """See `usage`."""
        return self._solo()[1]

    def card_together(self, name: str) -> list[tuple[str, float]]:
        """The cards that most often stood beside `name` in some fight, with the share of its games."""
        def make():
            beside = [frozenset().union(*with_it) for boards, _ in self.boards() if (with_it := [b for b in boards if name in b])]
            seen = Counter(n for names in beside for n in names if n != name and n in cards.minions())
            return [(n, k / len(beside)) for n, k in sorted(seen.items(), key=lambda x: (-x[1], x[0]))[:12]]
        return self._cached(f"together:{name}", make, ("game",), slow=True)


def hero_stats(chosen: list[dict], builds: list[str]) -> dict:
    """Of the games `latest` chose, in the format of hero_stats.json. A game counts once, however many told of it."""
    n = len({r["lobby"] for r in chosen})
    more = " 含旧版本" if len(builds) > 1 else ""  # the newest build alone has too few games
    return {"source": f"社区统计 {n} 局{more}", "games": n, "updated": date.today().isoformat(), "builds": builds,
            "heroes": ratings.heroes(chosen)}


def usage(boards) -> list[dict]:
    """Per minion a player can buy, those of `boards` (ratings.boards) on which it stood in any fight: how many, their share, average
    place, top-4 rate and places 1..8, the most used first."""
    minions, places = cards.minions(), {}
    for stood, p in boards:
        for n in frozenset().union(*stood):
            if n in minions:
                places.setdefault(n, [0] * 8)[p - 1] += 1
    rows = [{"name": n, "tier": minions[n][0], "games": (k := sum(ps)), "share": k / len(boards),
             "avg_place": sum(p * c for p, c in enumerate(ps, 1)) / k, "top4": sum(ps[:4]) / k, "places": ps} for n, ps in places.items()]
    return sorted(rows, key=lambda r: (-r["games"], r["avg_place"], r["name"]))


def latest(records) -> tuple[list[dict], list[str]]:
    """The solo records of the latest build the players went over to (ratings.builds), and of earlier ones until there are
    MIN_GAMES games; and those builds, newest first."""
    solo = [r for r in records if r["mode"] == "solo"]
    moved = ratings.builds((r["lobby"], r["build"], r["day"]) for r in solo)
    old = {b: ratings.behind(b, moved) for b in {r["build"] for r in solo}}
    lobbies = Counter(old[b] for b in {r["lobby"]: r["build"] for r in solo}.values())
    last = n = 0
    for last in range(len(moved)):
        n += lobbies[last]
        if n >= MIN_GAMES:
            break
    return [r for r in solo if old[r["build"]] <= last], [str(b) for b in moved[:last + 1]]


class OverlayStore(ItemStore):
    """An overlay's copy: every post, but no trace, and of the games only the last SAMPLE_DAYS days, about SAMPLE_GAMES
    a day. The rest it need not fetch to know that what it has is what the nodes took in: the chain says so. What was made
    here waits in the outbox until the nodes have it. The nodes have all of it: a file of another format is made anew."""
    CACHE = True

    def keep_days(self, stream: str) -> int | None:
        return {"game": SAMPLE_DAYS, "trace": 0}.get(stream)

    def wants(self, stream: str, expected=lambda key, tile: 0) -> list[tuple[str, int, int]]:
        if stream != "game":
            return super().wants(stream, expected)
        return [(key, tile, n) for key, tile, n, _ in self.sample(SAMPLE_GAMES, self.cut(stream))]

    def wants_tail(self, key: str, stream: str) -> bool:
        """Not of a log that fills a tile of games within the day: fetched every half hour, the open one would be most of
        what an overlay loads."""
        if stream == "game":
            last = self.db.execute("SELECT MAX(day) FROM tiles WHERE log = ? AND stream = 'game'", (self._find(key),)).fetchone()[0]
            if last and last >= date.today().isoformat():
                return False
        return super().wants_tail(key, stream)
