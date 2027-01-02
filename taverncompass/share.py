"""The overlay's part in the community commons (taverncompass.commons, docs/protocol.md).

The overlay keeps its own copy of the commons (commons.sqlite: every guide, and a sample of the
recent games, OverlayStore) and computes the community hero statistics and guide rankings from it,
so it needs no particular server: any node that answers, or a bundle file, brings what is new. It
talks to the public node unless config.json lists others or none (`nodes`), and sends games and
their traces unless it turns uploading off (`share_enabled`). A game record holds no player name,
account id or time of day (`game_record`), and nothing that says two games are of one player.

Pulls spread over the community: each time, one node learned by peer exchange is chosen at random,
and the nodes in config.json are asked only when it fails or lags behind, and at least every
LISTED_EVERY. The overlay's own items go only to the nodes in config.json (an arbitrary node could
link one address's games); the nodes copy them from each other. For the same reason only they hear
of the other nodes the overlay knows: once a day, each of them that answered is told of the other
public ones, so the nodes a player lists come to follow each other, and of how far the overlay has its log,
which it may have lost (with uploads on: otherwise the overlay only pulls).
"""
from __future__ import annotations

import contextlib
import json
import os
import random
import re
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path

from . import ratings, trace
from .config import LOGS_DIR
from .gamelog import lobby_id
from .commons import items as it
from .commons import sync
from .commons.logs import sound
from .commons.store import SAMPLE_DAYS, OverlayStore

RECORD_VERSION = 1
GUIDE_FILE = re.compile(r"^[0-9a-f]{12,40}$")  # community guides are saved as <comp id>.txt; the overlay before an update wrote 12 digits
ROUND_EVERY = 60
PULL_EVERY = 1800  # seconds between pulls from the nodes, give or take JITTER of it
JITTER = 0.25  # overlays restarted together (an update) drift apart instead of asking at the same moments
LISTED_EVERY = 6 * 3600  # the nodes in config.json are pulled at least this often: no other node holds us back longer
SEND_WITHIN = SAMPLE_DAYS * 86400  # older games and logs are not sent any more: the overlays' statistics do not read them
LOG_WITHIN = ROUND_EVERY  # seconds a game that has just ended waits for its log to be kept: its record and its trace are sent together
SEND_EVERY = 1800  # seconds between two games of a backlog at most: at random, so they do not stand side by side in a node's log
BEHIND = 86400  # a node whose copy of the logs that count is older than ours by more than this lags behind
STREAMS = ("game", "post")  # traces are for training (ai/), not pulled here


def game_record(row) -> dict:
    """The anonymous record of one stored game (a sqlite3.Row of the games table)."""
    def of(key):
        return json.loads(row[key])

    def those(x, keys):
        return {k: x[k] for k in keys}

    mine, seen = boards_of(of("combats"))
    return {
        "v": RECORD_VERSION,
        "build": row["build"],
        "day": datetime.fromtimestamp(row["started_at"]).strftime("%Y-%m-%d"),
        "mode": "duos" if row["game_type"].startswith("GT_BATTLEGROUNDS_DUO") else "solo",
        "lobby": lobby_id(row["seed"]),
        "tribes": of("races"),
        "anomaly": row["anomaly_dbf"],
        "hero": row["hero_card"],
        "hero_options": of("hero_options"),
        "hero_locked": of("hero_locked"),
        "place": row["placement"],
        "turns": row["turns"],
        "tier_turns": of("tier_turns"),
        "picks": [those(o, ("turn", "category", "source", "options", "picked")) for o in of("offers")],
        "final_board": of("final_board"),
        "comp": row["comp"],
        "lobby_heroes": [those(o, ("hero", "place", "tier", "triples", "dead_turn")) | {"boards": seen.get(o["seat"], {})} for o in of("lobby")],
        "my_boards": mine,
        "turn_log": [those(t, ("turn", "tier", "gold", "unspent", "rerolls", "freezes", "result", "taken", "dealt", "health")) for t in of("turn_log")],
    }


def boards_of(combats: list) -> tuple[dict, dict]:
    """Card ids on each side of every combat (Tracker._snapshot_combat): ours by turn, and each
    opponent seat's by turn ({"8": [card ids]}), what the comp ratings classify players by
    (taverncompass.ratings). A ghost fight shows a dead player's old board: not counted."""
    mine, seen = {}, {}
    for c in combats:
        us, them = ([m["card"] for m in side["minions"]] for side in c["sides"])
        mine[str(c["turn"])] = us
        if not c["ghost"] and c["seat"] is not None:
            seen.setdefault(c["seat"], {})[str(c["turn"])] = them
    return mine, seen


def unshared_traces(games, folder: Path, since: float, log=print):
    """(kept log, [(lobby, decision trace)]) of the logs (gamelog.Keeper) written after a moment and not read yet, one that
    has grown or that an update reads better (trace.REREAD) included: what the network in ai/ learns from."""
    paths = [p for p in sorted(folder.glob("*.log.xz")) if p.stat().st_mtime >= since and (games.traced(p) or 0) < trace.REREAD]
    for path in paths:
        try:
            found = trace.from_log(path)
        except Exception as e:  # a log it cannot read: tried again when REREAD goes up
            log(f"sync: no traces from {path.name}: {e!r}")
            found = []
        yield path, found


class Sync(threading.Thread):
    """Background thread: sends settled games (when uploading is on), pulls from and pushes to the
    nodes, and writes the community stats file and guide folder from the local commons."""

    def __init__(self, app_dir: Path, nodes, stats_path: Path, enabled, guides_dir: Path, book, log=print):
        super().__init__(daemon=True, name="taverncompass-sync")
        self.app_dir, self.stats_path = Path(app_dir), Path(stats_path)
        self._nodes = nodes  # () -> list: config.json's
        self.guides_dir = Path(guides_dir)  # community guides land here, one file each
        self.book = book  # guides.GuideBook of this thread's own, with ratings_path: the comps to rate
        self._rated = None  # (commons items, own games, guide files) when the ratings were last written
        self.enabled = enabled  # () -> bool: whether to upload
        self.log = log
        self.rng = random.Random()
        self._due = 0.0  # when the next pull is due
        self._rest: dict[str, float] = {}  # node in config.json that failed, or takes no more today -> when it is sent to again
        self._now: dict[str, float] = {}  # lobbies of the games that have just ended -> when: they are sent before the older ones
        self._next: dict[str, float] = {}  # node in config.json -> when the next game of a backlog goes to it
        self._listed_at = 0.0  # when the nodes in config.json last answered a pull
        self._told: dict[str, str] = {}  # node in config.json -> day it was last told of the nodes we know
        self._woken = threading.Event()
        self._said = None  # the last problem logged: each is logged once, not every round
        self._have = None  # (items in the commons, own games) when the outputs were last written
        self._own: list = []  # our own games as the statistics read them (ratings.rated_part)

    def wake(self) -> None:
        """A game's log has been kept (gamelog.Keeper): send it now. A player who stops after it closes Hearthstone, and the
        overlay with it, before the next round comes."""
        self._woken.set()

    def run(self):
        from .store import Store
        games = commons = None  # own connections: sqlite3 objects stay in their thread
        while True:
            try:
                games = games or Store(self.app_dir / "games.sqlite")
                commons = commons or OverlayStore(self.app_dir / "commons.sqlite")
                self.round(games, commons)
            except Exception as e:  # never let the thread die; try again next round
                self.say(f"sync: {e!r}")
                if type(e) is sqlite3.DatabaseError and commons is not None and not sound(commons.db):  # the nodes have it all: made anew
                    with contextlib.suppress(OSError):
                        commons.erase()
                    commons = None
            self._woken.wait(ROUND_EVERY)
            self._woken.clear()

    def say(self, problem: str | None) -> None:
        """Log a problem once, not every round while it lasts (None: no problem now)."""
        if problem and problem != self._said:
            self.log(problem)
        self._said = problem

    def round(self, games, commons: OverlayStore, now: float | None = None):
        now = time.time() if now is None else now
        made = 0
        if commons.meta("sends") is None:  # the copy before this one may have held games not sent yet: sent again
            games.unshare()
            commons.meta("sends", lambda: "1")
        if self.enabled():
            logs = self.app_dir / LOGS_DIR
            ready = [row for row in games.unshared(now - SEND_WITHIN)
                     if now - row["ended_at"] > LOG_WITHIN or (logs / f"{lobby_id(row['seed'])}.log.xz").exists()]
            for path, found in unshared_traces(games, logs, now - SEND_WITHIN, self.log):
                for lobby, t in found:
                    made += self.send(commons, "trace", {"lobby": lobby, "trace": t})
                games.set_traced(path, trace.VERSION)
            for row in ready:
                if row["placement"]:
                    made += self.send(commons, "game", game_record(row))
                    self._now[lobby_id(row["seed"])] = row["ended_at"]
                games.set_shared(row["seed"], now)
            self.deliver(commons, now)  # before the pull, which may take minutes
        if made or now >= self._due:
            if self.nodes:  # none: not connected, to no node at all
                self.exchange(commons, now)
            commons.prune()  # what fell out of the window or the sample (OverlayStore)
            self._due = now + PULL_EVERY * self.rng.uniform(1 - JITTER, 1 + JITTER)
        have = (commons.state(), games.count())
        if have != self._have:
            self._have = have
            self._own = [ratings.rated_part(game_record(r)) for r in games.rows() if r["placement"]]
            if any(have[0]):  # an empty commons (no node answered yet) keeps the old files
                self.write_outputs(commons)
        self.book.refresh()
        key = (have, tuple(c.id for c in self.book.everything))
        if key != self._rated:
            self.write_ratings(commons)
            self._rated = key

    def send(self, commons: OverlayStore, stream: str, x: dict) -> bool:
        """Put an item of ours on its way to the nodes."""
        try:
            return commons.send(stream, it.canonical(x))
        except (it.Rejected, ValueError) as e:  # not what the commons takes
            self.log(f"sync: {stream} not shared: {e}")
            return False

    def write_ratings(self, commons: OverlayStore) -> None:
        """Rate every guide of the commons and every comp in the player's and the program's files,
        together, from the commons' games and our own (the same lobby from both counts once): the
        ratings and statuses for the guide panel (GuideBook.ratings_path). Then mirror the
        community guides that are not retired into the guide folder."""
        records = self._own + commons.records()  # what this player saw stands (ratings.merge)
        community = commons.guide_comps()
        comps = {c.id: c for c in community}
        for c in self.book.everything:
            comps.setdefault(c.id, c)  # the player's own and the program's seeds the commons has not
        rated = ratings.rate(records, comps.values())
        path = self.book.ratings_path
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({cid: r.as_dict() for cid, r in rated.items()}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        self.save_guides({c.id: commons.guide_text(c.id) for c in community if rated[c.id].status == "active"})

    @property
    def nodes(self) -> list[str]:
        return list(self._nodes())

    def pick_peer(self, commons: OverlayStore, listed: list[str]) -> str | None:
        """A node learned by peer exchange, at random: public, and not failed today."""
        today = date.today().isoformat()
        urls = [p["url"] for p in commons.peers() if p["url"] not in listed
                and sync.public_url(p["url"]) == p["url"] and (not p["error"] or p["checked"] != today)]
        return self.rng.choice(urls) if urls else None

    def exchange(self, commons: OverlayStore, now: float | None = None) -> None:
        """Pull from a node learned by peer exchange; from the nodes in config.json when there is
        none, it fails or lags behind, or they were last asked LISTED_EVERY ago. Then tell those
        of them that answered of the other nodes we know (once a day)."""
        now = time.time() if now is None else now
        listed = self.nodes
        commons.choose(listed)
        commons.prune_peers()
        ours = commons.newest()
        answered, failed = [], []
        url = self.pick_peer(commons, listed)
        if url is not None:
            peer = sync.Peer(url, guarded=True)
            try:
                sync.sync_with(commons, peer, STREAMS)
                if peer.newest < ours - BEHIND:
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
                    sync.sync_with(commons, peer, STREAMS)
                    answered.append(peer)
                    mine[u] = peer
                    self._listed_at = now
                except Exception as e:  # unreachable, refused, not JSON
                    failed.append(f"{u}: {type(e).__name__}")
        for peer in answered:
            try:
                sync.learn_peers(commons, peer)
            except Exception as e:  # what a stranger's node lists must not keep our games back
                self.log(f"sync: {e!r}")
        today = date.fromtimestamp(now).isoformat()
        # Only with uploads on: a player who turned them off sends nothing, only pulls.
        for u, peer in mine.items() if self.enabled() else ():  # never a node picked at random: it would learn our address
            if self._told.get(u) != today or peer.astray:
                self._told[u] = today
                try:
                    sync.announce(commons, peer)
                except Exception:  # unreachable or busy: the next day's try may do
                    pass
        self.say(None if answered else "sync: no node answered: " + "; ".join(failed))

    def deliver(self, commons: OverlayStore, now: float) -> None:
        """Send one of our own games to the nodes in config.json, to no other: whoever gets it learns our address. A game that
        has just ended goes at once; of a backlog any one, after a while."""
        listed, failed = self.nodes, []
        self._now = {x: at for x, at in self._now.items() if now - at < 10 * ROUND_EVERY}  # a node away for longer: a backlog
        for u in listed:
            waiting = commons.unsent(u) if now >= self._rest.get(u, 0.0) else {}
            fresh = [x for x in self._now if x in waiting]
            if not waiting or not fresh and now < self._next.get(u, 0.0):
                continue
            try:
                full = sync.push(commons, sync.Peer(u), fresh[0] if fresh else self.rng.choice(sorted(waiting)))["later"]
            except Exception as e:
                full = failed.append(f"{u}: {type(e).__name__}") or True
            if full:
                self._rest[u] = now + PULL_EVERY
            elif not fresh:
                self._next[u] = now + self.rng.uniform(ROUND_EVERY, SEND_EVERY)
        commons.clear_sent(listed, before=date.fromtimestamp(now - SEND_WITHIN).isoformat())
        if failed:
            self.say("sync: could not send to " + "; ".join(failed))

    def write_outputs(self, commons: OverlayStore) -> None:
        stats = commons.stats_file(self._own)
        tmp = self.stats_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.stats_path)

    def save_guides(self, guides: dict) -> None:
        """Mirror the community guides (id -> text) as <comp id>.txt; files of guides not listed go."""
        self.guides_dir.mkdir(parents=True, exist_ok=True)
        keep = set()
        for gid, text in guides.items():
            p = self.guides_dir / f"{gid}.txt"
            keep.add(p.name)
            try:
                if p.read_text(encoding="utf-8-sig") == text:
                    continue
            except OSError:
                pass
            p.write_text(text, encoding="utf-8")
        for p in self.guides_dir.glob("*.txt"):
            if p.name not in keep and GUIDE_FILE.match(p.stem):
                p.unlink()
