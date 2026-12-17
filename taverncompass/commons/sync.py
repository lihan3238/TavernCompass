"""Copying items between stores: over HTTP from any node (docs/protocol.md), or through a file.

Pulling compares buckets first (kind and day, games and traces also by the last hex digit of
the id, with a hash of their ids), the way BitTorrent peers compare piece hashes: a bucket whose
hash has not changed since the last visit is skipped, and of a changed one only the ids this store
has neither kept nor refused are fetched (of an overlay's games, only its sample: OverlayStore).
Every fetched item is checked again here (items.check), so a peer can withhold items but never
forge or alter them. Pushing sends a store's own items to a node, which checks them the same way.

Nodes found automatically (peer exchange, announcements) are reached only at https addresses
that resolve to public networks, without redirects; every response is bounded in size and time.
Nodes and overlays also tell the nodes they talk to of the public nodes they know (announce):
what one side knows, the other learns.
"""
from __future__ import annotations

import gzip
import ipaddress
import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import items as it
from .store import ItemStore, bucket_key, parse_key

USER_AGENT = "TavernCompass/2"
API = "/api/v2"
IDS_PER_CALL = 50  # bucket keys per ids request, about (a node takes 100)
IDS_PER_BATCH = 100_000  # ids per ids request, as the listing counts them (a busy day's bucket still fits)
ITEMS_PER_CALL = {"trace": 20}  # items per get request: traces are up to 1 MB each
ITEMS_DEFAULT = 200
PUSH_PER_CALL = 50
MAX_RESPONSE = 64 << 20  # bytes of one response, after decompression
PEER_TIME = 900  # seconds all the calls to one peer may take together (one pull)
MAX_PEERS = 64  # nodes a store follows or tries that it found itself (peer exchange, announcements)
ANNOUNCE_PEERS = 100  # addresses in one announcement (a node takes no more)
ALLOW_LOCAL = False  # tests: let found nodes be plain http on this machine or its network


class Peer:
    """One node's HTTP API. `guarded`: a node found automatically, reached only at public
    addresses (public_url, check_addresses) and never through a redirect."""

    def __init__(self, url: str, timeout: float = 20, guarded: bool = False, limit: int = MAX_RESPONSE,
                 budget: float = PEER_TIME):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.guarded = guarded
        self.limit = limit
        self.until = time.monotonic() + budget
        self.gzip = False  # the node takes gzip request bodies: it says Accept-Encoding: gzip (RFC 7694)
        self.newest = None  # the newest day in its bucket listing (pull)

    def _call(self, path: str, body=None):
        left = self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError("peer took too long")
        if self.guarded:
            check_addresses(self.url)
        data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
        req = urllib.request.Request(self.url + API + path, method="POST" if data is not None else "GET")
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept-Encoding", "gzip")
        if data is not None:
            req.add_header("Content-Type", "application/json")
            if self.gzip and len(data) > 1024:
                data = gzip.compress(data, 6)
                req.add_header("Content-Encoding", "gzip")
            req.data = data
        opener = _GUARDED if self.guarded else _OPENER
        with opener.open(req, timeout=min(self.timeout, left)) as r:
            if "gzip" in r.headers.get("Accept-Encoding", ""):
                self.gzip = True
            raw = _read(r, self.limit, self.until)
        return json.loads(raw or b"null")

    def info(self, probe: str | None = None) -> dict:
        """/api/v2/node; `probe`: a one-time token in the query (a node checking an address sees
        its own token come in when the address is its own; caches do not answer it)."""
        return self._call("/node" + (f"?probe={probe}" if probe else ""))

    def buckets(self, since: str | None = None) -> dict:
        return self._call("/buckets" + (f"?since={since}" if since else ""))["buckets"]

    def ids(self, keys: list[str]) -> dict:
        return self._call("/ids", {"buckets": keys})["buckets"]

    def get(self, ids: list[str]) -> list:
        return self._call("/items/get", {"ids": ids})["items"]

    def push(self, items: list) -> dict:
        return self._call("/items", {"items": items})

    def announce(self, url: str | None, peers: list[str]) -> dict:
        return self._call("/announce", ({"url": url} if url else {}) | {"peers": peers})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx becomes an error


_OPENER = urllib.request.build_opener()
_GUARDED = urllib.request.build_opener(_NoRedirect)


def _read(r, limit: int, until: float) -> bytes:
    """The body of a response, decompressed, at most `limit` bytes and read before `until`."""
    unzip = zlib.decompressobj(31) if r.headers.get("Content-Encoding") == "gzip" else None
    out, n, raw = [], 0, 0
    while True:
        chunk = r.read(1 << 16)
        if not chunk:
            break
        raw += len(chunk)
        if unzip is not None:
            chunk = unzip.decompress(chunk, limit - n + 1)
            if unzip.unconsumed_tail:
                raise ValueError("response too large")
        n += len(chunk)
        if n > limit or raw > limit:
            raise ValueError("response too large")
        if time.monotonic() > until:
            raise TimeoutError("peer took too long")
        out.append(chunk)
    return b"".join(out)


def _public(ip) -> bool:
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ALLOW_LOCAL or (ip.is_global and not ip.is_multicast)


def public_url(url) -> str | None:
    """`url` as the address of a node that may be found automatically, listed and tried:
    https://host[:port] with no path, credentials or query, the host not a name or address of a
    private network. Returns it normalized, or None."""
    if not isinstance(url, str) or len(url) > 200:
        return None
    try:
        u = urllib.parse.urlsplit(url.strip())
        port = u.port
    except ValueError:
        return None
    host = (u.hostname or "").rstrip(".")
    if (u.scheme not in (("https", "http") if ALLOW_LOCAL else ("https",)) or not host or u.username
            or u.password or u.query or u.fragment or u.path not in ("", "/")):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
        if not ALLOW_LOCAL and ("." not in host or host == "localhost" or host.endswith(
                (".localhost", ".local", ".lan", ".internal", ".intranet", ".home.arpa"))):
            return None
    if ip is not None and not _public(ip):
        return None
    netloc = f"[{host}]" if ip is not None and ip.version == 6 else host
    return f"{u.scheme}://{netloc}" + (f":{port}" if port else "")


def check_addresses(url: str) -> None:
    """Raise OSError unless every address the url's host resolves to is public: a name that
    points into a private network (or is made to, later) is not fetched from."""
    u = urllib.parse.urlsplit(url)
    for *_, addr in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM):
        if not _public(ipaddress.ip_address(addr[0].split("%")[0])):
            raise OSError(f"{u.hostname} resolves to a non-public address")


def compatible(info) -> bool:
    """Whether /api/v2/node's answer is from a node that speaks this protocol."""
    software = info.get("software") if isinstance(info, dict) else None
    return isinstance(software, str) and (software == USER_AGENT or software.startswith(USER_AGENT + "."))


def _listed(key, kinds, store: ItemStore) -> tuple[str, str, str] | None:
    """(kind, day, tail) of a listed bucket this store takes, or None (another kind, a malformed
    key, a day out of range or past what the store keeps)."""
    p = parse_key(key)
    if p is None or p[0] not in kinds:
        return None
    kind, day, _ = p
    if not it.FIRST_DAY <= date.fromisoformat(day) <= date.today() + timedelta(days=1) or not store.keeps(kind, day):
        return None
    return p


def pull(store: ItemStore, peer: Peer, kinds=it.KINDS, since: str | None = None) -> Counter:
    """Copy into `store` what `peer` serves of `kinds` and the store has not decided on yet (in
    the buckets of `since` and later, when given)."""
    got = Counter()
    listing = peer.buckets(since)
    if not isinstance(listing, dict):
        raise ValueError("bad bucket listing")
    remote = {}
    for k, v in listing.items():
        p = _listed(k, kinds, store)
        if p and isinstance(v, list) and len(v) == 2 and isinstance(v[0], int) and isinstance(v[1], str):
            remote[k] = (p, v[0], v[1])
    peer.newest = max((p[1] for p, _, _ in remote.values()), default=None)
    # A store that keeps a sample of a day (OverlayStore) sizes it from one part of the day: that part first
    first = []
    for k, ((kind, day, tail), _, h) in remote.items():
        ref = store.reference(kind)
        if ref and ref != tail and ref.endswith(tail) and (store.seen_bucket(peer.url, k) or "").split("|")[0] != h:
            first.append(bucket_key(kind, day, ref))
    for i in range(0, len(first), IDS_PER_CALL):
        got += _fetch(store, peer, first[i:i + IDS_PER_CALL])
    done = set(first)
    batch, asked, size = [], 0, 0
    for k in sorted(remote):
        (kind, day, tail), n, h = remote[k]
        part = store.takes(kind, day, tail)
        seen = h if part is None else h + "|" + ",".join(part)  # what was fetched of it, noted per peer
        if store.seen_bucket(peer.url, k) == seen:
            continue
        want = [k] if part is None else [w for w in (bucket_key(kind, day, t) for t in part) if w not in done]
        if not want or (part is None and store.settled_hash(k) == h):
            store.mark_bucket(peer.url, k, seen)  # nothing to fetch
            continue
        batch.append((k, seen, want))
        asked, size = asked + len(want), size + max(0, n)
        if asked >= IDS_PER_CALL or size >= IDS_PER_BATCH:
            got += _fetch_marking(store, peer, batch)
            batch, asked, size = [], 0, 0
    if batch:
        got += _fetch_marking(store, peer, batch)
    return got


def _fetch_marking(store: ItemStore, peer: Peer, batch: list) -> Counter:
    got = _fetch(store, peer, [w for _, _, want in batch for w in want])
    for k, seen, _ in batch:
        store.mark_bucket(peer.url, k, seen)
    return got


def _fetch(store: ItemStore, peer: Peer, keys: list[str]) -> Counter:
    got = Counter()
    listed = peer.ids(keys)
    if not isinstance(listed, dict):
        raise ValueError("bad id listing")
    wanted: dict[str, dict] = {}  # kind -> the unknown ids listed
    for k in keys:
        ids = listed.get(k)
        wanted.setdefault(k.partition("/")[0], {}).update(dict.fromkeys(store.unknown(ids if isinstance(ids, list) else [])))
    for kind, want in wanted.items():
        want, step = list(want), ITEMS_PER_CALL.get(kind, ITEMS_DEFAULT)
        for j in range(0, len(want), step):
            chunk = want[j:j + step]
            items = peer.get(chunk)
            if not isinstance(items, list) or len(items) < len(chunk) // 2:
                raise ValueError("the peer does not serve the items it lists")
            got += store.add_many(items, origin=peer.url)
    return got


def push(peer: Peer, items: list) -> Counter:
    got = Counter()
    for i in range(0, len(items), PUSH_PER_CALL):
        r = peer.push(items[i:i + PUSH_PER_CALL])
        got.update({k: v for k, v in r.items() if k in ("new", "known", "refused", "invalid") and isinstance(v, int)})
    return got


def learn_peers(store: ItemStore, peer: Peer, info: dict | None = None) -> list[str]:
    """Peer exchange: remember the public nodes `peer` lists (`info`: its /api/v2/node answer,
    when already fetched), up to MAX_PEERS found this way. Returns the new ones."""
    try:
        info = peer.info() if info is None else info
        listed = info.get("peers") or []
    except (OSError, ValueError, AttributeError):
        return []
    known = {p["url"] for p in store.peers()}
    room = MAX_PEERS - sum(p["auto"] for p in store.peers())
    new = []
    for u in listed if isinstance(listed, list) else []:
        u = public_url(u)
        if u and u not in known | {peer.url} and len(new) < room:
            store.add_peer(u, auto=True)
            known.add(u)
            new.append(u)
    return new


def shareable(store: ItemStore) -> list[str]:
    """The nodes a store tells others of (a node's /api/v2/node, announcements): public https
    addresses that answered at the last try."""
    return [p["url"] for p in store.peers() if not p["error"] and p["ok"] and public_url(p["url"]) == p["url"]]


def announce(store: ItemStore, peer: Peer, own: str | None = None) -> dict | None:
    """Tell `peer` of the nodes the store knows (shareable, but `peer` itself; ANNOUNCE_PEERS at
    random when there are more), and of `own`, a node's public address when it has one. Nothing
    to tell: nothing is sent."""
    listed = [u for u in shareable(store) if u != peer.url]
    if len(listed) > ANNOUNCE_PEERS:
        listed = random.sample(listed, ANNOUNCE_PEERS)
    return peer.announce(own, listed) if own or listed else None


def sync_with(store: ItemStore, peer: Peer | str, kinds=it.KINDS, since: str | None = None) -> Counter:
    """Pull from one node (a Peer, or the url of a node the owner chose) and note how it went
    (for the peers list)."""
    peer = Peer(peer) if isinstance(peer, str) else peer
    store.add_peer(peer.url, auto=peer.guarded)
    try:
        got = pull(store, peer, kinds, since)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        store.peer_checked(peer.url, f"{type(e).__name__}: {e}"[:200])
        raise
    store.peer_checked(peer.url, None)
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
