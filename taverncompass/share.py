"""The overlay's part in the community commons (taverncompass.commons, docs/protocol.md).

The overlay keeps its own copy of the commons (commons.sqlite: every guide, and a sample of the
recent games, OverlayStore) and computes the community hero statistics and guide rankings from it,
so it needs no particular server: any node that answers, or a bundle file, brings new items. It
talks to the public node unless config.json lists others or none (right-click menu), and sends
games and their traces unless the player turned uploading off (right-click menu). A game record
holds no player name, account id or time of day (`game_record`), and each game is signed by a key
of its own (`Identity.for_game`), so a player's games cannot be linked to each other.

Pulls spread over the community: each time, one node learned by peer exchange is chosen at random,
and the nodes in config.json are asked only when it fails or lags behind, and at least every
LISTED_EVERY. Most pulls list only yesterday's and today's buckets, one every WHOLE_EVERY all of
them (what arrives late for older days). The overlay's own items go only to the nodes in
config.json (an arbitrary node could link one address's games); the nodes copy them to each other.
For the same reason only they hear of the other nodes the overlay knows: once a day, each of them
that answered is told of the other public ones, so the nodes a player lists come to follow each other
(with uploads on: otherwise the overlay only pulls).
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import ratings
from .config import LOGS_DIR
from .commons import items as it
from .commons import sync
from .commons.store import ItemStore, OverlayStore

RECORD_VERSION = 1
LOBBY_SALT = "taverncompass-lobby-v1:"  # same for everyone: records of one lobby share an id
GUIDE_FILE = re.compile(r"^[0-9a-f]{12}$")  # community guides are saved as <comp id>.txt
SETTLE = 900  # seconds after a game ends before it is signed without a rating (HDT was not running)
ROUND_EVERY = 60
PULL_EVERY = 1800  # seconds between pulls from the nodes, give or take JITTER of it
JITTER = 0.25  # overlays restarted together (an update) drift apart instead of asking at the same moments
LISTED_EVERY = 6 * 3600  # the nodes in config.json are pulled at least this often: no other node holds us back longer
WHOLE_EVERY = 6 * 3600  # a pull lists every bucket this often; otherwise only yesterday's and today's
BEHIND_DAYS = 1  # a node whose newest bucket is older than ours by more than this lags behind
PULL_KINDS = ("game", "guide", "like", "retract")  # traces are for training (ai/), not pulled here


def lobby_id(seed: str) -> str:
    return hashlib.sha256((LOBBY_SALT + seed).encode()).hexdigest()[:16]


def rating_band(rating: int | None) -> int | None:
    return None if rating is None else rating // 1000 * 1000


def game_record(row) -> dict:
    """The anonymous record of one stored game (a sqlite3.Row of the games table)."""
    def j(key, default):
        v = row[key]
        return json.loads(v) if v else default

    game_type = row["game_type"]
    mine, seen = boards_of(j("combats", []))
    return {
        "v": RECORD_VERSION,
        "build": row["build"] or "",
        "day": datetime.fromtimestamp(row["started_at"]).strftime("%Y-%m-%d"),
        "mode": "duos" if game_type.startswith("GT_BATTLEGROUNDS_DUO") else "solo",
        "lobby": lobby_id(row["seed"]),
        "rating_band": rating_band(row["rating_before"]),
        "tribes": j("races", []),
        "anomaly": row["anomaly_dbf"],
        "hero": row["hero_card"],
        "hero_options": j("hero_options", []),
        "hero_locked": j("hero_locked", []),
        "place": row["placement"],
        "turns": row["turns"],
        "tier_turns": j("tier_turns", {}),
        "picks": [{k: o.get(k) for k in ("turn", "category", "source", "options", "picked")} for o in j("offers", [])],
        "final_board": j("final_board", []),
        "comp": row["comp"] or "",
        "lobby_heroes": [dict({k: o.get(k) for k in ("hero", "place", "tier", "triples", "dead_turn")},
                              boards=seen.get(o.get("seat"), {})) for o in j("lobby", [])],
        "my_boards": mine,
        "turn_log": [{k: t.get(k) for k in ("turn", "tier", "gold", "unspent", "rerolls", "freezes", "result", "taken",
                                            "dealt", "health")} for t in j("turn_log", [])],
    }


def boards_of(combats) -> tuple[dict, dict]:
    """Card ids on each side of every combat (Tracker._snapshot_combat): ours by turn, and each
    opponent seat's by turn ({"8": [card ids]}), what the comp ratings classify players by
    (taverncompass.ratings). A ghost fight shows a dead player's old board: not counted."""
    mine, seen = {}, {}
    for c in combats if isinstance(combats, list) else []:
        if not isinstance(c, dict) or not isinstance(c.get("turn"), int) or len(c.get("sides") or []) != 2:
            continue
        us, them = c["sides"]
        mine[str(c["turn"])] = [m.get("card") for m in us.get("minions", [])]
        if not c.get("ghost") and c.get("seat") is not None:
            seen.setdefault(c["seat"], {})[str(c["turn"])] = [m.get("card") for m in them.get("minions", [])]
    return mine, seen


def game_item(ident: it.Identity, row) -> dict:
    record = game_record(row)
    return it.make(ident.for_game(record["lobby"]), "game", record, day=record["day"])


class Sync(threading.Thread):
    """Background thread: signs settled games (when uploading is on), pulls from and pushes to the
    nodes, and writes the community stats file and guide folder from the local commons."""

    def __init__(self, app_dir: Path, nodes, stats_path: Path, enabled, guides_dir: Path | None = None,
                 log=print, book=None):
        super().__init__(daemon=True, name="taverncompass-sync")
        self.app_dir, self.stats_path = Path(app_dir), Path(stats_path)
        self._nodes = nodes  # a list, or () -> list re-read each round (the menu can switch it)
        self.guides_dir = Path(guides_dir) if guides_dir else None  # community guides land here, one file each
        self.book = book  # guides.GuideBook of this thread's own, with ratings_path: the comps to rate
        self._rated = None  # (commons items, own games, guide files) when the ratings were last written
        self.enabled = enabled  # () -> bool: re-read each round (the menu can switch it)
        self.log = log
        self.rng = random.Random()
        self._due = 0.0  # when the next pull is due
        self._listed_at = 0.0  # when the nodes in config.json last answered a pull
        self._whole_at = 0.0  # when a pull last listed every bucket
        self._told: dict[str, str] = {}  # node in config.json -> day it was last told of the nodes we know
        self._said = None  # the last problem logged: each is logged once, not every round
        self._items = -1  # items in the commons when the outputs were last written

    def run(self):
        from .store import Store
        games = Store(self.app_dir / "games.sqlite")  # own connections: sqlite3 objects stay in their thread
        commons = OverlayStore(self.app_dir / "commons.sqlite")
        ident = it.Identity.load(self.app_dir / "identity.json")
        while True:
            try:
                self.round(games, commons, ident)
            except Exception as e:  # never let the thread die; try again next round
                self.say(f"sync: {e!r}")
            time.sleep(ROUND_EVERY)

    def say(self, problem: str | None) -> None:
        """Log a problem once, not every round while it lasts (None: no problem now)."""
        if problem and problem != self._said:
            self.log(problem)
        self._said = problem

    def round(self, games, commons: ItemStore, ident: it.Identity, now: float | None = None):
        now = time.time() if now is None else now
        self.extract(games)
        signed = 0
        if self.enabled():
            started = {lobby_id(r["seed"]): r["started_at"] for r in games.rows()}
            for lobby, v, data in games.unshared_traces():
                day = datetime.fromtimestamp(started.get(lobby, now)).strftime("%Y-%m-%d")
                try:
                    commons.add(it.make(ident.for_game(lobby), "trace", {"lobby": lobby, "trace": json.loads(data)}, day=day))
                    signed += 1
                except it.Rejected as e:
                    self.log(f"sync: trace not shared: {e}")
                games.set_trace_shared(lobby, v, now)
            for row in games.unshared(now - SETTLE):
                if row["placement"]:
                    try:
                        commons.add(game_item(ident, row))
                        signed += 1
                    except it.Rejected as e:  # not a game the commons takes (unknown hero, ...)
                        self.log(f"sync: game not shared: {e}")
                games.set_shared(row["seed"], now)
        if signed or now >= self._due:
            if self.nodes:  # none: not connected, to no node at all
                self.exchange(commons, now)
            commons.prune()  # what fell out of the window or the sample (OverlayStore)
            self._due = now + PULL_EVERY * self.rng.uniform(1 - JITTER, 1 + JITTER)
        n = commons.totals()["items"]
        if n and n != self._items:  # an empty commons (no node answered yet) keeps the old files
            self.write_outputs(commons)
            self._items = n
        if self.book is not None:
            self.book.refresh()
            key = (n, games.count(), tuple(c.id for c in self.book.everything))
            if key != self._rated:
                self.write_ratings(games, commons)
                self._rated = key

    def extract(self, games) -> None:
        """Turn each kept log (gamelog.Keeper) into decision traces, again when it has grown or
        when an update brought a newer trace format: what the network in ai/ learns from."""
        from . import trace
        for path in sorted((self.app_dir / LOGS_DIR).glob("*.log.gz")):
            size = path.stat().st_size
            if games.traced(path.name) == (size, trace.VERSION):
                continue
            try:
                found = trace.from_log(path)
            except Exception as e:  # a log the extractor cannot read: try again with the next version
                self.log(f"sync: no traces from {path.name}: {e!r}")
                found = []
            games.add_traces(path.name, size, trace.VERSION, found)

    def write_ratings(self, games, commons: ItemStore) -> None:
        """Rate every guide of the commons and every comp in the player's and the program's files,
        together, from the commons' games and our own (the same lobby from both counts once): the
        ratings and statuses for the guide panel (GuideBook.ratings_path). Then mirror the
        community guides that are not retired into the guide folder."""
        records = commons.records() + [game_record(r) for r in games.rows() if r["placement"]]
        community = commons.guide_comps()
        comps = {c.id: c for c in community}
        for c in self.book.everything:
            comps.setdefault(c.id, c)  # the player's own and the program's seeds the commons has not
        rated = ratings.rate(records, comps.values())
        path = self.book.ratings_path
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({cid: r.as_dict() for cid, r in rated.items()}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        if self.guides_dir is not None:
            self.save_guides([{"id": c.id, "text": commons.guide_text(c.id)} for c in community
                              if c.id in rated and rated[c.id].status == "active"])

    @property
    def nodes(self) -> list[str]:
        return list(self._nodes() if callable(self._nodes) else self._nodes)

    def pick_peer(self, commons: ItemStore, listed: list[str]) -> str | None:
        """A node learned by peer exchange, at random: public, and not failed today."""
        today = date.today().isoformat()
        urls = [p["url"] for p in commons.peers() if p["url"] not in listed
                and sync.public_url(p["url"]) == p["url"] and (not p["error"] or p["checked"] != today)]
        return self.rng.choice(urls) if urls else None

    def exchange(self, commons: ItemStore, now: float | None = None) -> None:
        """Pull from a node learned by peer exchange; from the nodes in config.json when there is
        none, it fails or lags behind, or they were last asked LISTED_EVERY ago. Then tell those
        of them that answered of the other nodes we know (once a day), and send our own items to
        the nodes in config.json."""
        now = time.time() if now is None else now
        listed = self.nodes
        commons.prune_peers()
        ours = commons.newest_day(PULL_KINDS)
        since = None if now - self._whole_at >= WHOLE_EVERY else (date.today() - timedelta(days=1)).isoformat()
        answered, failed = [], []
        url = self.pick_peer(commons, listed)
        if url is not None:
            peer = sync.Peer(url, guarded=True)
            try:
                sync.sync_with(commons, peer, PULL_KINDS, since)
                if ours and (peer.newest is None or peer.newest < (
                        date.fromisoformat(ours) - timedelta(days=BEHIND_DAYS)).isoformat()):
                    commons.peer_checked(url, "behind")  # not tried again today
                else:
                    answered.append(peer)
            except Exception:  # noted in its row: not tried again today
                pass
        mine = {}
        if not answered or now - self._listed_at >= LISTED_EVERY:
            for u in listed:
                peer = sync.Peer(u)
                try:
                    sync.sync_with(commons, peer, PULL_KINDS, since)
                    answered.append(peer)
                    mine[u] = peer
                    self._listed_at = now
                except Exception as e:  # unreachable, refused, not JSON
                    failed.append(f"{u}: {type(e).__name__}")
        if answered and since is None:
            self._whole_at = now
        for peer in answered:
            sync.learn_peers(commons, peer)  # its /api/v2/node also says whether it takes gzip bodies
        today = date.fromtimestamp(now).isoformat()
        # Only with uploads on: a player who turned them off sends nothing, only pulls.
        for u, peer in mine.items() if self.enabled() else ():  # never a node picked at random: it would learn our address
            if self._told.get(u) != today:
                self._told[u] = today
                try:
                    sync.announce(commons, peer)
                except Exception:  # an older node, or busy: the next day's try may do
                    pass
        unsent = []
        for u in listed:
            ids = commons.unpushed(u)
            if not ids:
                continue
            peer = mine.get(u) or sync.Peer(u)
            try:
                if u not in mine:
                    sync.learn_peers(commons, peer)
                sync.push(peer, commons.get(ids))
                commons.mark_pushed(u, ids)
            except Exception as e:
                unsent.append(f"{u}: {type(e).__name__}")
        if not answered:
            self.say("sync: no node answered: " + "; ".join(failed))
        else:
            self.say("sync: could not send to " + "; ".join(unsent) if unsent else None)

    def write_outputs(self, commons: ItemStore) -> None:
        stats = commons.stats_file()
        tmp = self.stats_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.stats_path)
        if self.guides_dir is not None and self.book is None:  # with a book, write_ratings mirrors what it keeps
            self.save_guides([{"id": g["id"], "text": commons.guide_text(g["id"])} for g in commons.active_guides()])

    def save_guides(self, guides: list) -> None:
        """Mirror the community guides as <comp id>.txt; files of guides no longer listed go."""
        self.guides_dir.mkdir(parents=True, exist_ok=True)
        keep = set()
        for g in guides:
            p = self.guides_dir / f"{g['id']}.txt"
            keep.add(p.name)
            try:
                if p.read_text(encoding="utf-8-sig") == g["text"]:
                    continue
            except OSError:
                pass
            p.write_text(g["text"], encoding="utf-8")
        for p in self.guides_dir.glob("*.txt"):
            if p.name not in keep and GUIDE_FILE.match(p.stem):
                p.unlink()
