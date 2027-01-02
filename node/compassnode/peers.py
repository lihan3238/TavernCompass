"""How nodes find each other without their owners listing them (docs/protocol.md, 节点发现).

Once a day a node tells each node it pulls from of the public nodes it knows, and of its own
address when it knows it (COMPASSNODE_URL); overlays tell the nodes in their config.json the same
(taverncompass.share). A node also tries the public nodes its peers list (peer exchange). Either
way an address is checked before it is followed or listed: https, every address of its host public
(so it is no way into a private network and nothing internal shows on the pages), not this node
itself, and it answers as a node of this protocol within a few seconds and a few kilobytes. What such
a node took in itself is copied and counted only up to a share, as nobody vouches for it (commons.logs).
Nodes found this way count against MAX_PEERS and are forgotten after PEER_DAYS without an answer.
"""
from __future__ import annotations

import random
import secrets
import threading
import time
from collections import Counter
from datetime import date

from taverncompass.commons import sync
from taverncompass.commons.logs import Logs

CHECK_TIMEOUT = 5  # seconds for the answer of a node to be checked (Peer.about)
CHECKS_PER_HOUR = 30  # checks of new addresses, announced or listed by peers, all together
FOUND_EVERY = 600  # seconds of a round for the peers found automatically, all together
LEARN_PER_PEER = 3  # new addresses checked from one list at a time (a peer's in a round, an announcement's)
BACKOFF = (600, 6 * 3600)  # seconds before a peer that failed is tried again: doubling from the first to the second
RESULTS = ("added", "known", "later", "refused")  # what became of the addresses of an announcement


class Refused(ValueError):
    """An address that is not followed; the message says why."""


class Busy(Refused):
    """No check left (this hour's, or the sender's today): try again later."""


class Finder:
    def __init__(self, db: Logs, own: str | None):
        self.db, self.own = db, own
        self._checks: list[float] = []
        self._told: dict[str, str] = {}  # peer url -> day this node last told it of the nodes it knows
        self._refused: dict[str, str] = {}  # url -> day it failed the check: not checked again that day
        self._retry: dict[str, tuple[int, float]] = {}  # failing peer -> (failures in a row, when to try again)
        self._probes: dict[str, bool] = {}  # token of a check under way -> whether it came back to this node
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
        return sync.shareable(self.db)

    def probed(self, token: str) -> None:
        """This node was asked with this token: when it is one of its own checks, the
        address checked is this node's own (a node need not know its address: COMPASSNODE_URL)."""
        if token in self._probes:
            self._probes[token] = True

    def admit(self, url: str, spend=None, alias: bool = False, itself: bool = False) -> tuple[str, dict | None]:
        """Check an address and follow it: ("added", its answer about itself), or ("known", None)
        when it already is. `spend`: takes one check from the sender's allowance, False when it is
        spent. A node that states an address of its own is followed there (`alias`: this is that one),
        when it answers there too. With every place taken, one that says it is there `itself` gets that of another, a
        node that does not answer or any: so however many nodes there are, each is copied again and again, and nobody can keep the
        places. Raises Refused, or Busy when no check is left."""
        url = sync.public_url(url)
        if url is None:
            raise Refused("not the https address of a host on a public network")
        if url == self.own:
            raise Refused("that is this node")
        peers = self.db.peers()
        if any(p["url"] == url for p in peers):
            return "known", None
        full = sum(p["auto"] for p in peers) >= sync.MAX_PEERS
        if full and not itself:
            raise Refused("this node follows as many nodes as it takes")
        with self._lock:  # neither allowance is taken when the other one is spent
            now = time.monotonic()
            self._checks = [t for t in self._checks if now - t < 3600]
            if len(self._checks) >= CHECKS_PER_HOUR:
                raise Busy("too many new nodes this hour")
            if spend is not None and not spend():
                raise Busy("too many new nodes from this address today")
            self._checks.append(now)
        peer = sync.Peer(url, timeout=CHECK_TIMEOUT, guarded=True, budget=2 * CHECK_TIMEOUT)
        token = secrets.token_hex(16)
        self._probes[token] = False
        try:
            info = peer.about(probe=token)
        except Exception as e:
            raise Refused(f"no answer: {type(e).__name__}") from None
        finally:
            ours = self._probes.pop(token)
        if ours:
            raise Refused("that is this node")
        if not sync.compatible(info):
            raise Refused("not a TavernCompass node of this protocol")
        name = sync.public_url(info.get("url"))
        if name not in (None, url):
            if alias:
                raise Refused("a node that goes by another address")
            try:
                return self.admit(name, spend, alias=True, itself=itself)
            except Refused:
                pass
        if full:
            found = [p for p in self.db.peers() if p["auto"]]
            self.db.unfollow(random.choice([p for p in found if p["error"]] or found)["url"])
        self.db.add_peer(url, auto=True)
        return "added", info

    def learn(self, listed, spend=None) -> dict:
        """Check up to LEARN_PER_PEER of the new addresses in `listed`, picked at random so that a
        long list is worked through over the days, and follow those that pass. Returns how many
        were added, known, left for later, refused (an address counts once)."""
        today = date.today().isoformat()
        known = {p["url"] for p in self.db.peers()}
        got, new, seen = Counter(), [], set()
        for url in map(sync.public_url, listed if isinstance(listed, list) else []):
            if url in seen:
                continue
            if url is not None:
                seen.add(url)
            if url is None or url == self.own or self._refused.get(url) == today:
                got["refused"] += 1
            elif url in known:
                got["known"] += 1
            else:
                new.append(url)
        picked = random.sample(new, min(len(new), LEARN_PER_PEER))
        got["later"] += len(new) - len(picked)
        for i, url in enumerate(picked):
            try:
                got[self.admit(url, spend)[0]] += 1
            except Busy:
                got["later"] += len(picked) - i
                break
            except Refused:
                if len(self._refused) > 10000:
                    self._refused.clear()
                self._refused[url] = today
                got["refused"] += 1
        return {k: got[k] for k in RESULTS}

    def announced(self, url: str | None, listed: list, spend) -> dict:
        """An announcement: the sender's own address (`url`: a node's that knows it) and the
        nodes it knows (`listed`). Once the sender's address passes the check, the nodes its
        answer lists join `listed`. `spend` as in admit. Returns what became of them."""
        out = {}
        if url is not None:
            try:
                out["url"], info = self.admit(url, spend, itself=True)
            except Busy:
                out["url"] = "later"
            except Refused as e:
                out["url"] = str(e)
            else:
                more = info.get("peers") if info else None
                listed = list(listed) + (more if isinstance(more, list) else [])
        out["peers"] = self.learn(listed, spend)
        return out

    def round(self) -> None:
        """Copy from every peer that is due, those the owner chose first."""
        self.db.prune_peers()
        peers, until = self.db.peers(), None
        random.shuffle(peers)
        for p in sorted(peers, key=lambda p: p["auto"]):
            if not self.due(p["url"]):
                continue
            if p["auto"]:
                until = until or time.monotonic() + FOUND_EVERY
                if time.monotonic() > until:
                    break
            peer = sync.Peer(p["url"], guarded=p["auto"])
            try:
                sync.sync_with(self.db, peer, follow=False)
            except Exception:  # a peer that is down only delays its items (the error is in its row)
                self.failed(p["url"])
                continue
            self.after_pull(peer)
            self.db.decide(sure=peer.ours and not peer.guarded)
        self.db.prune()
        self.db.verify()

    def about(self) -> dict:
        """What this node says of itself to nodes and overlays (sync.Peer.about)."""
        heads = self.db.heads()  # before the key: it may begin with this
        return {"software": sync.USER_AGENT, "url": self.own, "peers": self.listed(), "key": self.db.key, "vouches": self.db.vouches(),
                "was": self.db.former(), "logs": heads[:sync.MAX_HEADS]}

    def after_pull(self, peer: sync.Peer) -> None:
        """Once a peer has answered: tell it of the nodes this node knows and of this node's
        address (once a day, and at once when it has lost a part of its own log), and try the new public nodes it lists."""
        self._retry.pop(peer.url, None)
        today = date.today().isoformat()
        if self._told.get(peer.url) != today or peer.astray:
            self._told[peer.url] = today
            try:
                sync.announce(self.db, peer, self.own)
            except Exception:  # unreachable or busy: the next day's try may do
                pass
        listed, name = peer.said.get("peers"), sync.public_url(peer.said.get("url"))
        if peer.guarded and name not in (None, peer.url):  # found under another address of its
            try:
                self.admit(name, alias=True)
                self.db.unfollow(peer.url)
            except (Refused, Busy):
                pass
        self.learn(listed)
