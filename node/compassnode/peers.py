"""How nodes find each other without their owners listing them (docs/protocol.md, 节点发现).

A node that knows its own public address (COMPASSNODE_URL) announces it to the nodes it pulls
from, once a day each. A node also tries the public nodes its peers list (peer exchange). Either
way the address is checked before it is followed or listed: https, every address of its host
public (so it is no way into a private network and nothing internal shows on the pages), and
/api/v2/node answers as a node of this protocol within a few seconds and a few kilobytes. What
such a node then serves is checked item by item like everything else (items.check). Nodes found
this way count against MAX_PEERS and are forgotten after PEER_DAYS without an answer.
"""
from __future__ import annotations

import threading
import time
from datetime import date

from taverncompass.commons import sync
from taverncompass.commons.store import ItemStore

CHECK_TIMEOUT = 5  # seconds for the /api/v2/node answer of a node to be checked
CHECK_LIMIT = 64 << 10  # bytes of that answer
CHECKS_PER_HOUR = 30  # checks of new addresses, announced or listed by peers, all together
LEARN_PER_PEER = 3  # new addresses tried from one peer's list per round
BACKOFF = (600, 6 * 3600)  # seconds before a peer that failed is tried again: doubling from the first to the second


class Refused(ValueError):
    """An address that is not followed; the message says why."""


class Busy(Refused):
    """Too many checks this hour: try again later."""


class Finder:
    def __init__(self, db: ItemStore, own: str | None):
        self.db, self.own = db, own
        self._checks: list[float] = []
        self._announced: dict[str, str] = {}  # peer url -> day this node last announced itself there
        self._refused: dict[str, str] = {}  # url listed by a peer -> day it failed the check
        self._retry: dict[str, tuple[int, float]] = {}  # failing peer -> (failures in a row, when to try again)
        self._lock = threading.Lock()

    def due(self, url: str) -> bool:
        """Whether to pull from a peer now: one that keeps failing is tried less and less often
        (a dead host can hold a round up for the whole timeout)."""
        return self._retry.get(url, (0, 0.0))[1] <= time.monotonic()

    def failed(self, url: str) -> None:
        n = self._retry.get(url, (0, 0.0))[0]
        self._retry[url] = (n + 1, time.monotonic() + min(BACKOFF[0] * 2 ** n, BACKOFF[1]))

    def listed(self) -> list[str]:
        """The peers this node shows to others: public, and answering at the last try."""
        return [p["url"] for p in self.db.peers() if not p["error"] and p["ok"] and sync.public_url(p["url"]) == p["url"]]

    def admit(self, url: str) -> str:
        """Check an address and follow it: "added", or "known" when it already is. Raises Refused."""
        url = sync.public_url(url)
        if url is None:
            raise Refused("not the https address of a host on a public network")
        if url == self.own:
            raise Refused("that is this node")
        peers = self.db.peers()
        if any(p["url"] == url for p in peers):
            return "known"
        if sum(p["auto"] for p in peers) >= sync.MAX_PEERS:
            raise Refused("this node follows as many nodes as it takes")
        with self._lock:
            now = time.monotonic()
            self._checks = [t for t in self._checks if now - t < 3600]
            if len(self._checks) >= CHECKS_PER_HOUR:
                raise Busy("too many new nodes this hour")
            self._checks.append(now)
        peer = sync.Peer(url, timeout=CHECK_TIMEOUT, guarded=True, limit=CHECK_LIMIT, budget=2 * CHECK_TIMEOUT)
        try:
            info = peer.info()
        except Exception as e:
            raise Refused(f"no answer: {type(e).__name__}") from None
        if not sync.compatible(info):
            raise Refused("not a TavernCompass node of this protocol")
        self.db.add_peer(url, auto=True)
        return "added"

    def after_pull(self, peer: sync.Peer) -> None:
        """Once a peer has answered: tell it this node's address (once a day), and try the new
        public nodes it lists."""
        self._retry.pop(peer.url, None)
        today = date.today().isoformat()
        if self.own and self._announced.get(peer.url) != today:
            self._announced[peer.url] = today
            try:
                peer.announce(self.own)
            except Exception:  # an older node, or busy: the next day's try may do
                pass
        try:
            info = peer.info()
        except Exception:
            return
        known = {p["url"] for p in self.db.peers()} | {peer.url, self.own}
        listed = info.get("peers") if isinstance(info, dict) else None
        new = [u for u in map(sync.public_url, listed if isinstance(listed, list) else [])
               if u and u not in known and self._refused.get(u) != today]
        for url in new[:LEARN_PER_PEER]:
            try:
                self.admit(url)
            except Busy:
                return
            except Refused:
                if len(self._refused) > 10000:
                    self._refused.clear()
                self._refused[url] = today
