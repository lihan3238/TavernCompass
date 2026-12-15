"""Storage of a community node, in one SQLite file.

Everything that replicates is an item (a game record, a guide, a like) named by a hash of its
content, so the same item reaching a node from several places is stored once. Items keep their
arrival order (`seq`): other nodes page through it (`feed`) and copy what they lack (`pull`).
Tables derived from the items serve the statistics. Nothing here names a person: senders are
known by the hash of a random token, and that hash never leaves the node.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import urllib.request
from collections import Counter
from datetime import date

from taverncompass import cards
from taverncompass.events import base_hero_id
from taverncompass.guides import parse as parse_guide
from taverncompass.guides import split as split_guides

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (hash TEXT PRIMARY KEY, created_day TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (
    seq INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,            -- game | guide | like
    id TEXT NOT NULL,              -- hash of the content (see *_id below)
    data TEXT NOT NULL,            -- JSON, exactly as it travels between nodes
    origin TEXT NOT NULL,          -- '' when sent to this node, else the peer it came from
    sender TEXT,                   -- token hash of a local sender: rate limits; never exported
    day TEXT NOT NULL,             -- day it arrived here
    hidden INTEGER NOT NULL DEFAULT 0,
    UNIQUE (kind, id)
);
CREATE INDEX IF NOT EXISTS items_sender ON items(kind, sender, day);
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY, build TEXT NOT NULL, mode TEXT NOT NULL, hero TEXT NOT NULL,
    place INTEGER NOT NULL, final_board TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS games_build ON games(mode, build);
CREATE TABLE IF NOT EXISTS hero_offers (
    game TEXT NOT NULL, hero TEXT NOT NULL, picked INTEGER NOT NULL, locked INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS guides (
    id TEXT PRIMARY KEY, author TEXT NOT NULL, name TEXT NOT NULL, season TEXT NOT NULL,
    license TEXT NOT NULL, parent TEXT NOT NULL, text TEXT NOT NULL, day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS likes (id TEXT PRIMARY KEY, guide TEXT NOT NULL, voter TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS peers (url TEXT PRIMARY KEY, cursor INTEGER NOT NULL DEFAULT 0, checked TEXT, error TEXT);
"""
KINDS = ("game", "guide", "like")
MAX_RECORD = 64 * 1024
MAX_GUIDE = 8 * 1024
GAMES_PER_DAY = 60  # per token, sent to this node
GUIDES_PER_DAY = 5
OWNER = "node-owner"  # sender of guides the node owner imported from the shell (not a token hash)
MIN_GAMES = 300  # below this the latest build's stats also take in earlier builds
MATCH_SHARE = 0.6  # a final board "is" a comp when it holds this share of the comp's core cards
MIN_RANKED = 5  # games a guide needs before its average place ranks it
SUGGEST_SHARE = 0.4  # a card on this share of a guide's top-4 boards, and not in the guide, is suggested
FEED_PAGE = 500
USER_AGENT = "TavernCompass-node/1"


class Rejected(ValueError):
    """The input breaks a rule; the message is shown to the sender."""


class TooMany(Rejected):
    pass


def fetch(url: str) -> dict:
    """GET one JSON document from another node."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _h(*parts) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _is_hex(s, n) -> bool:
    return isinstance(s, str) and len(s) == n and all(c in "0123456789abcdef" for c in s)


def _is_hero(card_id: str) -> bool:
    row = cards._table()[0].get(card_id)
    return bool(row) and row.get("type") == "HERO"


def check_record(r) -> dict:
    """Validate a game record (see taverncompass.share.game_record); returns the stored fields."""
    if not isinstance(r, dict) or r.get("v") != 1:
        raise Rejected("unknown record version")
    build, day, mode = str(r.get("build", "")), str(r.get("day", "")), r.get("mode")
    if not build.isdigit() or mode not in ("solo", "duos"):
        raise Rejected("bad build or mode")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise Rejected("bad day") from None
    lobby, hero, place = r.get("lobby"), r.get("hero"), r.get("place")
    if not _is_hex(lobby, 16):
        raise Rejected("bad lobby id")
    if not isinstance(hero, str) or not _is_hero(hero):
        raise Rejected("unknown hero")
    top = 4 if mode == "duos" else 8
    if not isinstance(place, int) or not 1 <= place <= top:
        raise Rejected("bad place")
    band = r.get("rating_band")
    if band is not None and (not isinstance(band, int) or band % 1000 or not 0 <= band <= 30000):
        raise Rejected("bad rating band")
    options = r.get("hero_options") or []
    if not isinstance(options, list) or not all(isinstance(o, str) for o in options) or len(options) > 8:
        raise Rejected("bad hero options")
    board = r.get("final_board") or []
    if not isinstance(board, list):
        raise Rejected("bad final board")
    return {"build": build, "mode": mode, "lobby": lobby, "hero": base_hero_id(hero), "place": place,
            "options": options, "locked": set(r.get("hero_locked") or []),
            "board": [m[0] for m in board if isinstance(m, list) and m and isinstance(m[0], str)]}


def game_id(f: dict) -> str:
    """One player's game: their lobby, hero and place (two senders of it make one item)."""
    return _h(f["lobby"], f["hero"], f["place"])


def check_guide(data) -> tuple:
    """Validate a guide item {"text", "day"}; returns (id, its one Comp)."""
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise Rejected("bad guide")
    text = data["text"]
    if len(text.encode()) > MAX_GUIDE:
        raise Rejected("攻略太长（最多 8 KB）")
    try:
        date.fromisoformat(str(data.get("day", "")))
    except ValueError:
        raise Rejected("bad day") from None
    comps = parse_guide(text)
    if len(comps) != 1:
        raise Rejected("一篇只能写一个流派（以“流派：”开头）")
    c = comps[0]
    if not c.author.strip():
        raise Rejected("请写作者名")
    if not c.license.strip():
        raise Rejected("请写许可（比如 CC0 1.0）")
    if len(c.core) < 2:
        raise Rejected("核心卡至少要能认出 2 张")
    if c.unknown:
        raise Rejected("这些名字对不上卡牌：" + "、".join(c.unknown))
    if c.parent and not _is_hex(c.parent, 12):
        raise Rejected("“基于”要写原攻略的 12 位编号")
    return c.id, c


def with_header(text: str, author: str, license: str) -> str:
    """A guide as published: its author and license written into the text, so they travel and
    count in its id."""
    c = parse_guide(text)
    head = []
    if author.strip() and not (c and c[0].author):
        head.append(f"作者：{author.strip()[:40]}")
    if license.strip() and not (c and c[0].license):
        head.append(f"许可：{license.strip()[:60]}")
    return "\n".join(head + [text.strip()]) + "\n"


class Db:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()  # one writer; FastAPI runs sync endpoints in a thread pool
        self._guide_cache = None
        self._guide_version = None  # PRAGMA data_version when the cache was filled
        row = self.db.execute("SELECT value FROM meta WHERE key = 'salt'").fetchone()
        if row is None:
            self.db.execute("INSERT INTO meta VALUES ('salt', ?)", (secrets.token_hex(16),))
            self.db.commit()
        self.salt = self.db.execute("SELECT value FROM meta WHERE key = 'salt'").fetchone()[0]

    # --- tokens --------------------------------------------------------------------------------
    def register(self) -> str:
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.db.execute("INSERT INTO tokens VALUES (?, ?)", (token_hash(token), date.today().isoformat()))
            self.db.commit()
        return token

    def known(self, token: str | None) -> str | None:
        """The stored hash of a valid token, else None."""
        if not token:
            return None
        h = token_hash(token)
        return h if self.db.execute("SELECT 1 FROM tokens WHERE hash = ?", (h,)).fetchone() else None

    # --- items ---------------------------------------------------------------------------------
    def add(self, kind: str, data, origin: str = "", sender: str | None = None, limit: int | None = None) -> tuple:
        """Check and store one item; (its id, whether it was new). `limit`: items of this kind the
        sender may add per day."""
        if kind == "game":
            f = check_record(data)
            iid = game_id(f)
        elif kind == "guide":
            iid, c = check_guide(data)
        elif kind == "like":
            if not isinstance(data, dict) or not _is_hex(data.get("guide"), 12) or not _is_hex(data.get("voter"), 16):
                raise Rejected("bad like")
            iid = _h(data["guide"], data["voter"])
        else:
            raise Rejected("unknown kind")
        today = date.today().isoformat()
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True)
        with self.lock:
            if self.db.execute("SELECT 1 FROM items WHERE kind = ? AND id = ?", (kind, iid)).fetchone():
                return iid, False
            if limit is not None and self.db.execute(
                    "SELECT COUNT(*) FROM items WHERE kind = ? AND sender = ? AND day = ?",
                    (kind, sender, today)).fetchone()[0] >= limit:
                raise TooMany("今天发得太多了" if kind == "guide" else "too many games today")
            self.db.execute("INSERT INTO items (kind, id, data, origin, sender, day) VALUES (?,?,?,?,?,?)",
                            (kind, iid, raw, origin, sender, today))
            if kind == "game":
                self.db.execute("INSERT INTO games VALUES (?,?,?,?,?,?)", (iid, f["build"], f["mode"], f["hero"],
                                f["place"], json.dumps(f["board"])))
                for o in f["options"]:
                    b = base_hero_id(o)
                    self.db.execute("INSERT INTO hero_offers VALUES (?,?,?,?)",
                                    (iid, b, int(b == f["hero"]), int(o in f["locked"])))
            elif kind == "guide":
                self.db.execute("INSERT INTO guides VALUES (?,?,?,?,?,?,?,?)",
                                (iid, c.author[:40], c.name[:60], c.season[:40], c.license[:60], c.parent,
                                 data["text"], data["day"]))
            else:
                self.db.execute("INSERT INTO likes VALUES (?,?,?)", (iid, data["guide"], data["voter"]))
            self.db.commit()
            self._guide_cache = None
        return iid, True

    def add_game(self, token_h: str, raw: bytes) -> bool:
        """A game an overlay sent; False if this node has it already."""
        if len(raw) > MAX_RECORD:
            raise Rejected("record too large")
        try:
            r = json.loads(raw)
        except ValueError:
            raise Rejected("not JSON") from None
        return self.add("game", r, sender=token_h, limit=GAMES_PER_DAY)[1]

    def add_guide(self, token_h: str, author: str, text: str, license: str = "", daily_limit: bool = True) -> str:
        data = {"text": with_header(text, author, license), "day": date.today().isoformat()}
        iid, new = self.add("guide", data, sender=token_h, limit=GUIDES_PER_DAY if daily_limit else None)
        if not new:
            raise Rejected("一模一样的攻略已经有了")
        return iid

    def import_guides(self, author: str, text: str) -> list[tuple[str, str]]:
        """The node owner publishes a whole guide file: one guide per comp, without the daily limit.
        Returns (comp name, new id or why it was rejected) per comp."""
        out = []
        for block in split_guides(text):
            name = parse_guide(block)[0].name
            try:
                out.append((name, self.add_guide(OWNER, author, block, daily_limit=False)))
            except Rejected as e:
                out.append((name, str(e)))
        return out

    def voter(self, token_h: str) -> str:
        """A visitor's name on their likes: unlinkable to their token outside this node."""
        return _h(self.salt, token_h)

    def like(self, guide_id: str, token_h: str) -> bool:
        if not self.guide_text(guide_id):
            raise Rejected("no such guide")
        return self.add("like", {"guide": guide_id, "voter": self.voter(token_h)})[1]

    def liked(self, guide_id: str, token_h: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM likes WHERE guide = ? AND voter = ?",
                                    (guide_id, self.voter(token_h))).fetchone())

    def hide(self, guide_id: str, hidden: bool = True) -> None:
        """Moderation is each node's own: a hidden guide leaves this node's pages and feed."""
        with self.lock:
            self.db.execute("UPDATE items SET hidden = ? WHERE kind = 'guide' AND id = ?", (int(hidden), guide_id))
            self.db.commit()
            self._guide_cache = None

    # --- replication ---------------------------------------------------------------------------
    def feed(self, since: int = 0, limit: int = FEED_PAGE) -> dict:
        """Items after `since` in arrival order, for other nodes; hidden ones left out."""
        rows = self.db.execute("SELECT seq, kind, id, data FROM items WHERE seq > ? AND hidden = 0 ORDER BY seq"
                               " LIMIT ?", (since, max(1, min(limit, FEED_PAGE)) + 1)).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]
        return {"items": [{"seq": s, "kind": k, "id": i, "data": json.loads(d)} for s, k, i, d in rows],
                "next": rows[-1][0] if rows else since, "more": more}

    def add_peer(self, url: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO peers (url) VALUES (?)", (url.rstrip("/"),))
            self.db.commit()

    def peers(self) -> list[dict]:
        return [{"url": u, "cursor": c, "checked": t, "error": e}
                for u, c, t, e in self.db.execute("SELECT url, cursor, checked, error FROM peers ORDER BY url")]

    def forget_peer(self, url: str) -> int:
        """Stop pulling from a peer and drop the items that first came from it; returns how many."""
        url = url.rstrip("/")
        with self.lock:
            ids = self.db.execute("SELECT kind, id FROM items WHERE origin = ?", (url,)).fetchall()
            for kind, iid in ids:
                table = {"game": "games", "guide": "guides", "like": "likes"}[kind]
                self.db.execute(f"DELETE FROM {table} WHERE id = ?", (iid,))
                if kind == "game":
                    self.db.execute("DELETE FROM hero_offers WHERE game = ?", (iid,))
            self.db.execute("DELETE FROM items WHERE origin = ?", (url,))
            self.db.execute("DELETE FROM peers WHERE url = ?", (url,))
            self.db.commit()
            self._guide_cache = None
        return len(ids)

    def pull(self, url: str, fetch, pages: int = 50) -> dict:
        """Copy what a peer has and this node lacks. `fetch(url) -> dict` gets one feed page.
        Every item is checked as if sent here; one that fails is skipped."""
        url = url.rstrip("/")
        self.add_peer(url)
        cursor = self.db.execute("SELECT cursor FROM peers WHERE url = ?", (url,)).fetchone()[0]
        got = Counter()
        try:
            for _ in range(pages):
                page = fetch(f"{url}/api/v1/feed?since={cursor}&limit={FEED_PAGE}")
                for it in page.get("items", []):
                    if it.get("kind") not in KINDS:
                        got["skipped"] += 1
                        continue
                    try:
                        iid, new = self.add(it["kind"], it.get("data"), origin=url)
                    except Rejected:
                        got["skipped"] += 1
                        continue
                    if iid != it.get("id"):  # the peer named it differently: count, keep ours
                        got["renamed"] += 1
                    got["new" if new else "known"] += 1
                cursor = max(cursor, int(page.get("next", cursor)))
                with self.lock:
                    self.db.execute("UPDATE peers SET cursor = ?, checked = ?, error = NULL WHERE url = ?",
                                    (cursor, date.today().isoformat(), url))
                    self.db.commit()
                if not page.get("more"):
                    break
        except Exception as e:  # a peer that is down only delays its items
            with self.lock:
                self.db.execute("UPDATE peers SET checked = ?, error = ? WHERE url = ?",
                                (date.today().isoformat(), f"{type(e).__name__}: {e}"[:200], url))
                self.db.commit()
            got["error"] = 1
        return dict(got)

    # --- statistics ----------------------------------------------------------------------------
    def builds_for_stats(self, mode="solo") -> list[str]:
        """The latest build, plus earlier ones (newest first) until there are MIN_GAMES games."""
        rows = self.db.execute("SELECT build, COUNT(*) FROM games WHERE mode = ? GROUP BY build"
                               " ORDER BY CAST(build AS INTEGER) DESC", (mode,)).fetchall()
        out, n = [], 0
        for build, count in rows:
            out.append(build)
            n += count
            if n >= MIN_GAMES:
                break
        return out

    def hero_stats(self, builds: list[str], mode="solo") -> dict:
        """Per base hero: games, average place, top-4 and first rates, pick rate when offered and not
        locked."""
        if not builds:
            return {}
        q = ",".join("?" * len(builds))
        out = {}
        for hero, n, avg, top4, first in self.db.execute(
                f"SELECT hero, COUNT(*), AVG(place), AVG(place <= 4), AVG(place = 1) FROM games"
                f" WHERE mode = ? AND build IN ({q}) GROUP BY hero", (mode, *builds)):
            out[hero] = {"games": n, "avg_place": round(avg, 3), "top4": round(top4, 3), "first": round(first, 3)}
        for hero, offered, picked in self.db.execute(
                f"SELECT o.hero, COUNT(*), SUM(o.picked) FROM hero_offers o JOIN games g ON g.id = o.game"
                f" WHERE g.mode = ? AND g.build IN ({q}) AND o.locked = 0 GROUP BY o.hero", (mode, *builds)):
            out.setdefault(hero, {"games": 0})["pick_rate"] = round(picked / offered, 3)
            out[hero]["offered"] = offered
        return out

    def totals(self) -> dict:
        n = self.db.execute("SELECT COUNT(*) FROM games").fetchone()[0]
        players = self.db.execute("SELECT COUNT(DISTINCT sender) FROM items WHERE kind = 'game' AND origin = ''"
                                  ).fetchone()[0]
        guides = self.db.execute("SELECT COUNT(*) FROM items WHERE kind = 'guide' AND hidden = 0").fetchone()[0]
        return {"games": n, "players": players, "guides": guides, "peers": len(self.peers())}

    # --- guides --------------------------------------------------------------------------------
    def guide_text(self, guide_id: str) -> str | None:
        row = self.db.execute("SELECT g.text FROM guides g JOIN items i ON i.kind = 'guide' AND i.id = g.id"
                              " WHERE g.id = ? AND i.hidden = 0", (guide_id,)).fetchone()
        return row[0] if row else None

    def guides(self) -> list[dict]:
        """Every visible guide with its likes, versions, and the results of games whose final board
        matches it; best first: by average place of matching games (when there are MIN_RANKED or
        more), then by likes. A guide is expired when one of its core cards has left the current
        shop pool (a new season). A revision ("基于") belongs to its parent's line."""
        # Other processes write too (python -m compassnode import/hide/pull): data_version changes then
        version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if self._guide_cache is not None and self._guide_version == version:
            return self._guide_cache
        self._guide_version = version
        pool = {name for _cid, name, *_ in cards.pool()}
        boards = [({cards.name_of(c) for c in json.loads(b)}, p)
                  for b, p in self.db.execute("SELECT final_board, place FROM games WHERE mode = 'solo'")]
        likes = dict(self.db.execute("SELECT guide, COUNT(*) FROM likes GROUP BY guide").fetchall())
        rows = self.db.execute(
            "SELECT g.id, g.author, g.name, g.season, g.license, g.parent, g.text, g.day, i.seq FROM guides g"
            " JOIN items i ON i.kind = 'guide' AND i.id = g.id WHERE i.hidden = 0").fetchall()
        parents = {r[0]: r[5] for r in rows}
        out = []
        for gid, author, name, season, lic, parent, text, day, seq in rows:
            c = parse_guide(text)[0]
            need = max(2, round(len(c.core) * MATCH_SHARE))
            hits = [(names, p) for names, p in boards if len(names & set(c.core)) >= need]
            places = [p for _, p in hits]
            top = [names for names, p in hits if p <= 4]
            seen = Counter(n for names in top for n in names if n in pool and n not in c.core and n not in c.extra)
            suggest = [n for n, k in seen.most_common(5) if len(top) >= 3 and k >= SUGGEST_SHARE * len(top)]
            root, hops = gid, 0
            while parents.get(root) in parents and hops < 50:  # a known parent: the same line
                root, hops = parents[root], hops + 1
            out.append({"id": gid, "author": author, "name": name, "season": season, "license": lic, "day": day,
                        "parent": parent if parent in parents else "", "root": root,
                        "tribes": c.tribes, "core": c.core, "extra": c.extra, "heroes": c.heroes,
                        "timing": c.timing, "rating": c.rating, "likes": likes.get(gid, 0), "games": len(places),
                        "avg_place": round(sum(places) / len(places), 2) if places else None,
                        "top4": round(sum(p <= 4 for p in places) / len(places), 2) if places else None,
                        "suggest": suggest, "expired": any(n not in pool for n in c.core),
                        "gone": [n for n in c.core if n not in pool], "seq": seq})
        out.sort(key=lambda g: (g["expired"], g["games"] < MIN_RANKED,
                                g["avg_place"] if g["games"] >= MIN_RANKED else 0, -g["likes"], -g["seq"]))
        lines = Counter(g["root"] for g in out)
        for g in out:
            g["versions"] = lines[g["root"]]
        self._guide_cache = out
        return out

    def best_versions(self) -> list[dict]:
        """The best-ranked version of each guide line (what overlays download)."""
        seen, out = set(), []
        for g in self.guides():
            if g["root"] not in seen:
                seen.add(g["root"])
                out.append(g)
        return out

    # --- cards ---------------------------------------------------------------------------------
    def _boards(self, builds: list[str]) -> list[tuple[set, int]]:
        q = ",".join("?" * len(builds))
        return [({cards.name_of(c) for c in json.loads(b)} - {""}, p) for b, p in self.db.execute(
            f"SELECT final_board, place FROM games WHERE mode = 'solo' AND build IN ({q})", builds)] if builds else []

    def card_usage(self) -> tuple[list[dict], int, list[str]]:
        """Per shop pool card, on the final boards of the latest builds' solo games: on how many,
        their share, average place and top-4 rate. Returns (rows by boards, boards, builds)."""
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
        mine = [names for names, _ in self._boards(self.builds_for_stats()) if name in names]
        tiers = cards.tier_by_name()
        seen = Counter(n for names in mine for n in names if n != name and n in tiers)
        return [(n, k / len(mine)) for n, k in seen.most_common(top)]

