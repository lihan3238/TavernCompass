"""Copying items between stores: over HTTP from any node (docs/protocol.md), or through a file.

Pulling compares buckets first (kind and day, with a hash of their ids), the way BitTorrent
peers compare piece hashes: a bucket whose hash has not changed since the last visit is skipped,
and of a changed one only the ids this store has neither kept nor refused are fetched. Every
fetched item is checked again here (items.check), so a peer can withhold items but never forge
or alter them. Pushing sends a store's own items to a node, which checks them the same way.
"""
from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

from . import items as it
from .store import ItemStore

USER_AGENT = "TavernCompass/2"
API = "/api/v2"
IDS_PER_CALL = 50  # buckets per ids request
ITEMS_PER_CALL = 200  # items per get request
PUSH_PER_CALL = 50
MAX_PEERS = 64  # peers a store remembers from what others tell it (peer exchange)


class Peer:
    """One node's HTTP API."""

    def __init__(self, url: str, timeout: float = 20):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def _call(self, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + API + path, data=data, method="POST" if data else "GET")
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept-Encoding", "gzip")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw or b"null")

    def info(self) -> dict:
        return self._call("/node")

    def buckets(self) -> dict:
        return self._call("/buckets")["buckets"]

    def ids(self, keys: list[str]) -> dict:
        return self._call("/ids", {"buckets": keys})["buckets"]

    def get(self, ids: list[str]) -> list:
        return self._call("/items/get", {"ids": ids})["items"]

    def push(self, items: list) -> dict:
        return self._call("/items", {"items": items})


def pull(store: ItemStore, peer: Peer, kinds=it.KINDS) -> Counter:
    """Copy into `store` what `peer` serves of `kinds` and the store has not decided on yet."""
    got = Counter()
    remote = {k: v for k, v in peer.buckets().items() if k.split("/")[0] in kinds}
    changed = [k for k, v in remote.items() if isinstance(v, list) and len(v) == 2
               and store.seen_bucket(peer.url, k) != v[1] and store.settled_hash(k) != v[1]]
    for k in set(remote) - set(changed):
        if isinstance(remote[k], list) and len(remote[k]) == 2 and store.seen_bucket(peer.url, k) != remote[k][1]:
            store.mark_bucket(peer.url, k, remote[k][1])  # same as ours: nothing to fetch
    for i in range(0, len(changed), IDS_PER_CALL):
        keys = changed[i:i + IDS_PER_CALL]
        listed = peer.ids(keys)
        want = []
        for k in keys:
            want += store.unknown(listed.get(k) or [])
        for j in range(0, len(want), ITEMS_PER_CALL):
            got += store.add_many(peer.get(want[j:j + ITEMS_PER_CALL]), origin=peer.url)
        for k in keys:
            store.mark_bucket(peer.url, k, remote[k][1])
    return got


def push(peer: Peer, items: list) -> Counter:
    got = Counter()
    for i in range(0, len(items), PUSH_PER_CALL):
        r = peer.push(items[i:i + PUSH_PER_CALL])
        got.update({k: v for k, v in r.items() if k in ("new", "known", "refused", "invalid") and isinstance(v, int)})
    return got


def learn_peers(store: ItemStore, peer: Peer) -> list[str]:
    """Peer exchange: remember the nodes `peer` follows (they are only tried when asked to sync)."""
    try:
        listed = peer.info().get("peers") or []
    except (OSError, ValueError, AttributeError):
        return []
    known = {p["url"] for p in store.peers()}
    new = [u.rstrip("/") for u in listed if isinstance(u, str) and u.startswith(("http://", "https://"))
           and len(u) < 200 and u.rstrip("/") not in known | {peer.url}]
    for u in new[:max(0, MAX_PEERS - len(known))]:
        store.add_peer(u)
    return new


def sync_with(store: ItemStore, url: str, kinds=it.KINDS) -> Counter:
    """Pull from one node and note how it went (for the peers list)."""
    peer = Peer(url)
    store.add_peer(url)
    try:
        got = pull(store, peer, kinds)
    except (OSError, ValueError, KeyError, TypeError) as e:
        store.peer_checked(url, f"{type(e).__name__}: {e}"[:200])
        raise
    store.peer_checked(url, None)
    return got


# --- bundles: items in a file, for any channel (a chat group, a USB stick) -----------------------
def export_bundle(store: ItemStore, path: Path, kinds=it.KINDS) -> int:
    """Write the store's items, one JSON per line, gzip-compressed when the name ends in .gz."""
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    n = 0
    with opener(path, "wt", encoding="utf-8") as f:
        for item in store.all_items(kinds):
            f.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
            n += 1
    return n


def import_bundle(store: ItemStore, path: Path) -> Counter:
    path = Path(path)
    with open(path, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    opener = gzip.open if gz else open
    got = Counter()
    with opener(path, "rt", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                got += store.add_many([json.loads(line)], origin="file:" + path.name)
            except ValueError:
                got["invalid"] += 1
    return got
