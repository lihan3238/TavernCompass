"""Copying the logs of the nodes from any of them: over HTTP (docs/protocol.md), from a static copy, or from a file.

A node says in one answer what it is and the signed head of every log it carries (Peer.about). A head says how long the log
is and what it hashes to, so a store asks only for what came since, and takes it only when it hashes to the head
(logs.py): a peer can keep something back, but the head shows it, and it cannot alter anything or make it up. What is
asked for never changes: a page of a chain, a tile, the first so many items of a tile. So caches in front of a node answer for it,
and files on any web server do as well (export_bundle).

Nodes found automatically (peer exchange, announcements) are reached only at https addresses that resolve to public
networks, without redirects; every response is bounded in size and time, from the first byte of the connection on. Of the
logs such a node carries only those are taken that the store carries already, and its own. Nodes and overlays also tell the nodes they talk to of the public
nodes they know (announce): what one side knows, the other learns.
"""
from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import random
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from collections import Counter, deque
from pathlib import Path

from . import chain
from . import items as it
from .chain import PAGE, Forked
from .logs import MAX_PART, MAX_RAW, MAX_TILES, Logs

USER_AGENT = "TavernCompass/4"
API = "/api/v4"
MAX_RESPONSE = 64 << 20  # bytes of one response, after decompression (a tile of traces is about 450 KB)
MAX_ABOUT = 1 << 20  # bytes of a node's answer about itself (a head is about 700)
PEER_TIME = 900  # seconds all the calls to one peer may take together (a pull goes on the next time)
FOUND_TIME = 180  # and to one found automatically
LINES = 6  # requests to one peer under way at once
CALL_TIME = 120  # and one call, however steadily bytes come in: 1 MB at 9 KB/s
MAX_PEERS = 64  # nodes a store follows or tries that it found itself (peer exchange, announcements)
MAX_HEADS = 1000  # logs a node may say it carries
ANNOUNCE_PEERS = 100  # addresses in one announcement (a node takes no more)
ALLOW_LOCAL = False  # tests: let found nodes be plain http on this machine or its network


class Peer:
    """One node's HTTP API. `guarded`: a node found automatically, reached only at public
    addresses (public_url, check_addresses) and never through a redirect. Its connections are kept for the next request."""
    LINES = LINES

    def __init__(self, url: str, timeout: float = 20, guarded: bool = False, budget: float | None = None):
        self.url = self.name = url.rstrip("/")
        self.timeout = timeout  # seconds without a byte
        self.guarded = guarded
        self.until = time.monotonic() + (budget or (FOUND_TIME if guarded else PEER_TIME))
        self.said: dict = {}  # its last answer about itself
        self._idle: list[_Wire] = []  # connections open to it that wait for a request
        self._next: deque[tuple[str, int]] = deque()  # what is to be asked for soon (ahead)
        self._coming: dict[str, _Answer] = {}  # and what is on its way
        self.got: dict[tuple, tuple] = {}  # tiles fetched to be compared with what the store had of them (_links), for _tile
        self.newest = 0  # when the newest head it has of a log that counts was signed (pull)
        self.ours = False  # whether it has shown what it has of the store's own log
        self.wrong: list[str] = []  # what it said of logs that count that is not so (_apart)
        self.astray = False  # whether it shows less of its own log than the store has, or something else: it is told so (announce)

    def spent(self) -> bool:
        """Whether the time left is too short for another call."""
        return self.until - time.monotonic() < self.timeout

    def _call(self, path: str, data: bytes | None = None, kind: str = "application/json", limit: int = MAX_RESPONSE) -> bytes | None:
        """What it answers, of at most `limit` bytes; None: it has no such thing."""
        left = min(self.until - time.monotonic(), CALL_TIME)
        if left <= 0:
            raise TimeoutError("peer took too long")
        req = urllib.request.Request(self.url + API + path, data, {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
        if data is not None:
            req.add_header("Content-Type", kind)
        with _Line(req, left, self.guarded, self._idle) as line:
            try:
                with (_GUARDED if self.guarded else _OPENER).open(req, timeout=min(self.timeout, left)) as r:
                    got = _read(r, limit)
                if line.cut:  # an end without a length looks like any other
                    raise TimeoutError("peer took too long")
                return got
            except urllib.error.HTTPError as e:
                with contextlib.suppress(OSError, http.client.HTTPException):
                    e.read(1 << 16)  # to its end, for the connection to go on
                e.close()
                if e.code == 404:
                    return None
                raise
            except (OSError, ValueError, http.client.HTTPException) as e:
                if line.cut or isinstance(getattr(e, "reason", e), TimeoutError):  # ours or the socket's own: whichever is first
                    raise TimeoutError("peer took too long") from None
                raise e if isinstance(e, (OSError, ValueError)) else OSError(f"{type(e).__name__}: {e}")

    def close(self) -> None:
        while self._idle:
            self._idle.pop().close()
    __del__ = close

    def ahead(self, asks) -> None:
        """What is going to be asked for next, (path, limit) in that order: it is fetched a few at a time, before it is asked for
        (_get). Most of the time of a request is spent waiting."""
        self._coming, self._next = {}, deque(asks if self.LINES > 1 else ())

    def _get(self, path: str, limit: int) -> bytes | None:
        """The same as _call, which may be under way already."""
        if path in self._coming:
            for before in list(self._coming):  # not asked for after all
                if before == path:
                    break
                del self._coming[before]
        elif any(path == p for p, _ in self._next):
            self._coming.clear()
            while self._next[0][0] != path:
                self._next.popleft()
        else:
            return self._call(path, limit=limit)
        while self._next and len(self._coming) < self.LINES:
            ask = self._next.popleft()
            self._coming[ask[0]] = _Answer(self._call, *ask)
        return self._coming.pop(path).get()

    def about(self, probe: str | None = None) -> dict:
        """What it is, the nodes it knows and the heads of the logs it carries. `probe`: a one-time token in the query (a
        node checking an address sees its own token come in when the address is its own; caches do not answer it)."""
        try:
            said = json.loads(self._call("/node.bin" + (f"?probe={probe}" if probe else ""), limit=MAX_ABOUT) or b"null")
        except RecursionError:
            said = None
        if not isinstance(said, dict):
            raise ValueError("not a node")
        self.said = said
        return said

    def links(self, key: str, stream: str, page: int, count: int) -> tuple[bytes, list[tuple[str, bytes]]] | None:
        """The first `count` tiles of a page of a log's chain: (the tip before them, [(day, hash)])."""
        data = self._get(*_chain(key, stream, page, count))
        return None if data is None else chain.read_page(data, count)

    def items(self, key: str, stream: str, tile: int, a: int, b: int, sure: bool = True) -> tuple[list[bytes], bytes] | None:
        """Items a..b of a tile, and the same as they came, packed. Those of a log nobody vouches for (`sure` False) may be
        no larger than MAX_PART, and MAX_RAW unpacked."""
        data = self._get(*_items(key, stream, tile, a, b, sure))
        if data is None:
            return None
        lines = it.unpack(data, stream, b - a, None if sure else MAX_RAW)
        if len(lines) != b - a:
            raise ValueError("not the items asked for")
        return lines, data

    def push(self, stream: str, lines: list[bytes]) -> list[str]:
        """Send items; what became of each: "new", "known", "later" (not today), "refused", or what is wrong with it."""
        got = json.loads(self._call(f"/push/{stream}", it.pack(lines), "application/octet-stream") or b"null")
        if not isinstance(got, dict) or not isinstance(got.get("results"), list) or len(got["results"]) != len(lines):
            raise ValueError("bad answer")
        return [str(x) for x in got["results"]]

    def announce(self, url: str | None, peers: list[str], head: dict | None = None) -> dict:
        said = ({"url": url} if url else {}) | {"peers": peers} | ({"head": head} if head else {})
        return json.loads(self._call("/announce", json.dumps(said).encode(),
                                     limit=MAX_ABOUT) or b"null")


def _chain(key: str, stream: str, page: int, count: int) -> tuple[str, int]:
    """Where the first `count` tiles of a page of a chain are, and how long that may be."""
    return f"/chain/{key}/{stream}/{page}-{count}.bin", PAGE * 64


def _items(key: str, stream: str, tile: int, a: int, b: int, sure: bool) -> tuple[str, int]:
    return f"/items/{key}/{stream}/{tile}/{a}-{b}.bin", MAX_RESPONSE if sure else MAX_PART


class _Answer:
    """What a call returns or raises, made in a thread of its own."""

    def __init__(self, call, path: str, limit: int):
        self.value = self.error = None
        self.thread = threading.Thread(target=self._make, args=(call, path, limit), daemon=True, name="taverncompass-fetch")
        self.thread.start()

    def _make(self, call, path, limit) -> None:
        try:
            self.value = call(path, limit=limit)
        except Exception as e:
            self.error = e

    def get(self) -> bytes | None:
        self.thread.join()
        if self.error is not None:
            raise self.error
        return self.value


class FilePeer(Peer):
    """The files of export_bundle in one zip: what a node would answer."""
    LINES = 1

    def __init__(self, path):
        super().__init__("")  # no node to follow
        self.name = secrets.token_hex(8)
        self.zip = zipfile.ZipFile(path)

    def _call(self, path, data=None, kind="", limit=MAX_RESPONSE):
        try:
            info = self.zip.getinfo((API + path)[1:])
        except KeyError:
            return None
        if info.file_size > limit:
            raise TooLarge("file too large")
        return self.zip.read(info)


class TooLarge(ValueError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx becomes an error


class _Redirect(urllib.request.HTTPRedirectHandler):
    """To where a node the owner chose sends (http to https, an alias): in the time of the same request."""

    def redirect_request(self, req, *args, **kwargs):
        new = super().redirect_request(req, *args, **kwargs)
        if new is not None:
            new.line = req.line
        return new


class _Wire:
    """A connection to a node, or to the proxy that leads there. `place`: what it can be used for."""

    def __init__(self, place: tuple, http_class, host: str, line: "_Line", timeout: float, args: dict):
        self.place, self.twin, self.answer = place, None, None
        self.http = http_class(host, timeout=timeout, **args)
        self.http._create_connection = lambda *a, **k: self._connect(line, *a, **k)

    def _connect(self, line, *args, **kwargs) -> socket.socket:
        s = line.connect(*args, **kwargs)
        self.twin = s.dup()  # to cut it by: TLS takes the socket itself over
        if line.cut:
            raise TimeoutError("peer took too long")
        return s

    def usable(self) -> bool:
        """Whether its last answer was read to the end, and the other side keeps it open."""
        return self.http.sock is not None and self.answer is not None and self.answer.isclosed()

    def cut(self) -> None:
        if self.twin is not None:
            with contextlib.suppress(OSError):  # it ended by itself
                self.twin.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self.http.close()
        if self.twin is not None:
            self.twin.close()


class _Line:
    """What one request goes over, cut when its time is up, whatever it is at (a handshake, the headers, the body): the
    timeout of a socket starts again with every byte. `guarded`: to no address of the node that is not public. `idle`: the
    connections there are; it takes one, or makes one, and leaves it there."""

    def __init__(self, req, seconds: float, guarded: bool, idle: list[_Wire]):
        self.until, self.guarded, self.host = time.monotonic() + seconds, guarded, req.host.rpartition("@")[2]
        self.cut, self.wires, self.idle = False, [], idle
        self.timer = threading.Timer(seconds, self._cut)
        self.timer.daemon = True
        req.line = self

    def __enter__(self):
        self.timer.start()
        return self

    def __exit__(self, *_):
        self.timer.cancel()
        for w in self.wires:
            if self.cut or not w.usable():
                w.close()
            else:
                self.idle.append(w)

    def _cut(self) -> None:
        self.cut = True
        for w in self.wires:
            w.cut()

    def wire(self, place: tuple, make) -> tuple[_Wire, bool]:
        """A connection to `place`, and whether it was open before: the other side may have closed it since."""
        for w in list(self.idle):
            if w.place == place:
                with contextlib.suppress(ValueError):  # another thread took it
                    self.idle.remove(w)
                    self.wires.append(w)
                    return w, True
        self.wires.append(w := make())
        return w, False

    def connect(self, address, timeout=None, source_address=None):
        """What http.client calls to connect (socket.create_connection). Through a proxy `address` is the proxy's."""
        node = urllib.parse.urlsplit(f"//{self.host}").hostname == address[0].lower()
        error = OSError(f"{address[0]} has no address")
        for family, kind, proto, _, to in socket.getaddrinfo(*address, type=socket.SOCK_STREAM):
            if self.guarded and node and not _public(ipaddress.ip_address(to[0].split("%")[0])):
                raise OSError(f"{address[0]} resolves to a non-public address")
            left = self.until - time.monotonic()
            if left <= 0:
                raise TimeoutError("peer took too long")
            s = socket.socket(family, kind, proto)
            try:
                s.settimeout(min(timeout, left))
                s.connect(to)
                s.settimeout(timeout)
                return s
            except OSError as e:
                s.close()
                error = e
        raise error


class _Timed:
    def do_open(self, http_class, req, **args):
        """As urllib does it, but over a connection that stays."""
        line, tunnel = req.line, req._tunnel_host
        headers = {k.title(): v for k, v in {**req.headers, **req.unredirected_hdrs}.items()}
        to_proxy = {k: headers.pop(k) for k in ("Proxy-Authorization",) if tunnel and k in headers}

        def make():
            if line.guarded:
                check_addresses(req.full_url)
            w = _Wire((http_class, req.host, tunnel), http_class, req.host, line, req.timeout, args)
            if tunnel:
                w.http.set_tunnel(tunnel, headers=to_proxy)
            return w
        while True:
            w, kept = line.wire((http_class, req.host, tunnel), make)
            try:
                if kept:
                    w.http.sock.settimeout(req.timeout)
                w.answer = None
                w.http.request(req.get_method(), req.selector, req.data, headers)
                w.answer = r = w.http.getresponse()
            except (OSError, http.client.HTTPException) as e:
                w.close()
                line.wires.remove(w)
                if kept and not line.cut:
                    continue
                raise urllib.error.URLError(e) if isinstance(e, OSError) else e
            r.url, r.msg = req.full_url, r.reason
            return r


class _Http(_Timed, urllib.request.HTTPHandler):
    pass


class _Https(_Timed, urllib.request.HTTPSHandler):
    pass


_OPENER = urllib.request.build_opener(_Http, _Https, _Redirect)
_GUARDED = urllib.request.build_opener(_Http, _Https, _NoRedirect)


def _read(r, limit: int) -> bytes:
    """The body of a response, decompressed, at most `limit` bytes."""
    unzip = zlib.decompressobj(31) if r.headers.get("Content-Encoding") == "gzip" else None
    out, n, raw = [], 0, 0
    while True:
        chunk = r.read1(1 << 16)
        if not chunk:
            break
        raw += len(chunk)
        if unzip is not None:
            chunk = unzip.decompress(chunk, limit - n + 1)
            if unzip.unconsumed_tail:
                raise TooLarge("response too large")
        n += len(chunk)
        if n > limit or raw > limit:
            raise TooLarge("response too large")
        out.append(chunk)
    if r.length:
        raise OSError("the response ends early")
    r.read()  # nothing: it is at its end, and the connection free
    return b"".join(out)


def _public(ip) -> bool:
    if ip.version == 6:  # an IPv4 address in an IPv6 one (mapped, NAT64, "compatible") is where it leads
        inner = ip.ipv4_mapped or (ipaddress.IPv4Address(int(ip) & 0xffffffff)
                                   if ip in _NAT64 or int(ip) >> 32 == 0 and int(ip) > 1 else None)
        ip = inner or ip
    return ALLOW_LOCAL or (ip.is_global and not ip.is_multicast)


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def public_url(url) -> str | None:
    """`url` as the address of a node that may be found automatically, listed and tried:
    https://host[:port] with no path, credentials or query, the host not a name or address of a
    private network. Returns it normalized, or None."""
    if not isinstance(url, str) or len(url) > 200 or not url.isascii():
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
    """Whether Peer.about's answer is from a node that speaks this protocol."""
    return isinstance(info, dict) and info.get("software") == USER_AGENT


def pull(store: Logs, peer: Peer, streams=tuple(it.TILE), follow: bool = True) -> Counter:
    """Bring `store` up to what `peer` has of `streams`: {"new": items}. The store follows it from then on; with `follow` False
    only one it still follows is asked: its owner may have had it forgotten since the round began. When the peer's time runs out first, the next pull
    goes on from there: what came is kept."""
    said = peer.about()
    if not compatible(said):
        raise ValueError("not a node of this protocol")
    own, chosen = said.get("key"), not peer.guarded
    if peer.url:
        if follow:
            store.add_peer(peer.url, auto=peer.guarded)
        elif all(p["url"] != peer.url for p in store.peers()):
            return Counter()
        store.meet(peer.url, own, said.get("vouches"), said.get("was"))
    kept = store.proofs(own) if it.is_hex(own, 64) and own != store.key else []  # of its own log
    peer.astray = bool(kept)
    vouched, got, heads, lacking = store.vouched(), Counter(), {}, set()
    logs = said.get("logs")
    for head in logs[:MAX_HEADS] if isinstance(logs, list) else ():
        key = head.get("key") if isinstance(head, dict) else None
        if not isinstance(key, str) or key in heads or not store.carries(key) and not (chosen or key == own):
            continue
        try:
            if head != store.head(key):  # one it took was checked then
                chain.check_head(head)
        except it.Rejected:
            continue
        if not store.room(head, heads):
            continue
        if key in vouched:
            peer.newest = max(peer.newest, head["time"])
        if key == own:
            peer.astray = any(head[stream][0] < h[stream][0] for h in kept for stream in it.TILE)
        if key == store.key:
            peer.ours = True
            store.witness(head)
        if not store.asked(peer.name, (key, "bad")):
            heads[key] = head
    peer.ahead([_chain(key, stream, (tiles - 1) // PAGE, (tiles - 1) % PAGE + 1) for key, head in heads.items() for stream in streams
                if (tiles := head[stream][0] // it.TILE[stream]) > (store.full_tiles(key, stream) or (0,))[0]])
    for key, head in list(heads.items()):
        with _apart(store, peer, head, heads, key in vouched):
            for stream in streams:
                if not _links(store, peer, head, stream, key in vouched):
                    lacking.add((key, stream))
                if key in vouched:
                    _earlier(store, peer, key, stream)
    for stream in streams:
        missing = store.missing(stream, peer.name, heads)
        peer.ahead([_items(key, stream, tile, 0, it.TILE[stream], key in vouched) for key, tile in missing if (key, stream, tile) not in peer.got])
        for key, tile in missing:
            if key in heads:  # not found to have two histories meanwhile
                if peer.spent():
                    return got
                with _apart(store, peer, heads[key], heads, key in vouched):
                    got["new"] += _tile(store, peer, key, stream, tile, key in vouched)
        tails = {key: _more(store, head, stream) for key, head in heads.items() if (key, stream) not in lacking and store.wants_tail(key, stream)}
        peer.ahead([_items(key, stream, *more, key in vouched) for key, more in tails.items() if more])
        for key in tails:
            if peer.spent():
                return got
            if not store.wants_tail(key, stream):  # of the strangers' there may be enough now
                continue
            head = heads[key]
            with _apart(store, peer, head, heads, key in vouched):
                got["new"] += _open_tile(store, peer, head, stream, key in vouched)
    for head in heads.values():
        store.set_head(head, streams)
    if peer.wrong and peer.guarded:  # another node may do better; one the owner chose may be the only one there is
        raise ValueError(f"not so: {peer.wrong[0]}")
    return +got


class _apart:
    """What is wrong with one log holds up no other: a tile gone bad on a node's disk would keep everything back that comes after it.
    When a peer shows another history of it than the store has, nothing is taken of that; one's own goes on in another log. What
    is not what its log says ends the log for this pull; what a log nobody vouches for has that is not taken (it may be too
    large), for today: whoever passes it on may have it in smaller parts, and is no liar."""

    def __init__(self, store: Logs, peer: Peer, head: dict, heads: dict, sure: bool):
        self.store, self.peer, self.head, self.heads, self.sure = store, peer, head, heads, sure

    def __enter__(self):
        pass

    def __exit__(self, kind, e, tb):
        key = self.head["key"]
        if kind is not None and issubclass(kind, ValueError):
            self.heads.pop(key, None)
            if self.sure:
                self.peer.wrong.append(f"{key[:8]}: {e}")
            else:
                self.store.ask(self.peer.name, (key, "bad"))
            return True
        if kind is not Forked:
            return False
        self.heads.pop(key, None)
        if key == self.store.key:
            self.store.new_log(self.store.agreed())
        else:
            self.peer.astray |= key == self.peer.said.get("key")
            self.store.set_forked(key, self.head, *self.store.proofs(key))
        return True


def _links(store: Logs, peer: Peer, head: dict, stream: str, sure: bool) -> bool:
    """The chain of a stream up to its head: every tile's hash, checked against the tip its node signed. False: this peer has
    not kept the part that joins what the store has. What a store has of a chain begins with what the first peer had
    (_earlier), or with the last MAX_TILES tiles when nobody vouches for the log (`sure`)."""
    key, (n, tip, _, _) = head["key"], head[stream]
    tiles, tip = n // it.TILE[stream], bytes.fromhex(tip)
    had = store.full_tiles(key, stream)
    if had is None and tiles == 0 or had and tiles <= had[0]:
        ours = store.tip(key, stream, tiles)
        if ours not in (None, tip):
            raise Forked
        return True
    cut, first, links, base = store.cut(stream), tiles, [], b""
    while first and (first > had[0] if had else not links or links[0][0] >= cut and (sure or len(links) < MAX_TILES)):  # the newest pages first
        page = (first - 1) // PAGE
        got = peer.links(key, stream, page, first - page * PAGE)
        if got is None:
            if had or not links:
                return False
            break
        base, links, first = got[0], got[1] + links, page * PAGE
    if chain.fold(base, links)[-1] != tip or first == 0 and base != chain.genesis(key, stream):
        raise ValueError("a chain that does not lead to its head")
    if had:
        skip = had[0] - first
        if (chain.fold(base, links[:skip]) or [base])[-1] != had[1]:
            raise Forked
        first, base, links = had[0], had[1], links[skip:]
    # The tile open here is full there: is it the same? Before anything of another history is taken. (Of a log nobody vouches for
    # _tile finds it out: a peer may show many at once, each as large as may be.)
    at = had[0] if had else 0
    if sure and first == at and (ids := store.tail_ids(key, stream, at)) and (got := _whole(store, peer, key, stream, at, links[0][1], sure)):
        if [it.line_id(x) for x in got[0][:len(ids)]] != ids:
            raise Forked
        peer.got[key, stream, at] = got
    store.extend(key, stream, first, base, links)
    return True


def _earlier(store: Logs, peer: Peer, key: str, stream: str) -> None:
    """The part of a chain before what the store has of it: the peer it came from had not kept that, and this one may have.
    It leads to the tip the store has."""
    begin, what = store.begins(key, stream), (key, stream, "earlier")
    if begin is None or store.asked(peer.name, what):
        return
    store.ask(peer.name, what)
    (first, tip), cut, links, base = begin, store.cut(stream), [], b""
    while first and (not links or links[0][0] >= cut):
        page = (first - 1) // PAGE
        got = peer.links(key, stream, page, first - page * PAGE)
        if got is None:
            break
        base, links, first = got[0], got[1] + links, page * PAGE
    if links:
        if chain.fold(base, links)[-1] != tip or first == 0 and base != chain.genesis(key, stream):
            raise ValueError("a chain that does not lead to its head")
        store.extend(key, stream, first, base, links)


def _whole(store: Logs, peer: Peer, key: str, stream: str, tile: int, want: bytes, sure: bool) -> tuple[list[bytes], bytes] | None:
    """The items of a full tile that hashes to `want`; None: the peer has not got them, or more than is taken (it is not asked for
    that tile again today), or something else (its disk may have failed it, or what stands between: the next pull asks again)."""
    try:
        got = peer.items(key, stream, tile, 0, it.TILE[stream], sure)
        if got is not None and chain.tile_hash(it.line_id(x) for x in got[0]) != want:
            raise ValueError("items that are not what their log says")
    except ValueError as e:
        if not sure and not isinstance(e, (it.Rejected, TooLarge)):
            raise
        if sure:
            peer.wrong.append(f"{key[:8]}/{stream}/{tile}: {e}")
        if sure and not isinstance(e, TooLarge):
            return None
        got = None
    if got is None:
        store.ask(peer.name, (key, stream, tile))
    return got


def _tile(store: Logs, peer: Peer, key: str, stream: str, tile: int, sure: bool) -> int:
    """The items of a full tile."""
    got = peer.got.pop((key, stream, tile), None) or _whole(store, peer, key, stream, tile, store.tile(key, stream, tile), sure)
    if got is None:
        return 0
    ids, had = [it.line_id(x) for x in got[0]], store.tail_ids(key, stream, tile)
    if had != ids[:len(had)]:
        raise Forked
    store.fill(key, stream, tile, *got)
    store.ask(peer.name, (key, stream, tile))
    return len(ids) - len(had)


def _more(store: Logs, head: dict, stream: str) -> tuple[int, int, int] | None:
    """(tile, a, b): what of the open tile of a log the store has not, by its head."""
    (tile, count), full = divmod(head[stream][0], it.TILE[stream]), store.full_tiles(head["key"], stream)
    had = len(store.tail_ids(head["key"], stream, tile))
    return (tile, had, count) if (full or (0,))[0] == tile and had < count else None


def _open_tile(store: Logs, peer: Peer, head: dict, stream: str, sure: bool) -> int:
    """The items of the tile still open."""
    key, (n, _, day, want) = head["key"], head[stream]
    tile, count, want = n // it.TILE[stream], n % it.TILE[stream], bytes.fromhex(want)
    if (store.full_tiles(key, stream) or (0,))[0] != tile:  # our copy is ahead
        if store.says(head, stream) is False:
            raise Forked
        return 0
    ids, what = store.tail_ids(key, stream, tile), (key, stream, tile, "open")
    if len(ids) >= count:
        if chain.tile_hash(ids[:count]) != want:
            raise Forked
        if store.tail_holes(key, stream, tile) and not store.asked(peer.name, what):  # another peer may have those
            store.ask(peer.name, what)
            got = peer.items(key, stream, tile, 0, count, sure)
            if got is not None and [it.line_id(x) for x in got[0]] == ids[:count]:
                store.mend_tail(key, stream, tile, got[0])
        return 0
    got = peer.items(key, stream, tile, len(ids), count, sure)
    if got is None or chain.tile_hash(ids + [it.line_id(x) for x in got[0]]) != want:
        got = peer.items(key, stream, tile, 0, count, sure) if ids else got  # a static copy has no other part
        if got is None:
            return 0
        now = [it.line_id(x) for x in got[0]]
        if chain.tile_hash(now) != want:
            raise ValueError("items that are not what their log says")
        if ids != now[:len(ids)]:
            raise Forked
        got = got[0][len(ids):], b""
    store.append_tail(key, stream, tile, len(ids), day, got[0])
    return len(got[0])


def push(store: Logs, peer: Peer, lobby: str) -> Counter:
    """Send `peer` what was made here of one lobby, a game and its trace, and has not been sent to it: what became of each.
    What comes in together stands side by side in the node's log, for everyone to see: a player's games of a week must not."""
    got = Counter()
    for n, stream in store.unsent(peer.url).get(lobby, ()):
        result, = peer.push(stream, [store.outgoing(n)])
        got[result if result in ("new", "known", "later", "refused") else "invalid"] += 1
        if result == "later":
            break
        store.mark_sent(peer.url, n)
    return got


def learn_peers(store: Logs, peer: Peer) -> list[str]:
    """Peer exchange: remember the public nodes `peer` lists, up to MAX_PEERS found this way. Returns the
    new ones."""
    listed = peer.said.get("peers")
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


def shareable(store: Logs) -> list[str]:
    """The nodes a store tells others of (a node's answer about itself, announcements): public https
    addresses that answered at the last try."""
    return [p["url"] for p in store.peers() if not p["error"] and public_url(p["url"]) == p["url"]]


def announce(store: Logs, peer: Peer, own: str | None = None) -> dict | None:
    """Tell `peer` of the nodes the store knows (shareable, but `peer` itself; ANNOUNCE_PEERS at
    random when there are more), of `own`, a node's public address when it has one, and what the store has of the log of
    `peer`: it may have lost that (Logs.witness). Nothing to tell: nothing is sent."""
    listed = [u for u in shareable(store) if u != peer.url]
    if len(listed) > ANNOUNCE_PEERS:
        listed = random.sample(listed, ANNOUNCE_PEERS)
    key = peer.said.get("key")
    head, *more = (store.proofs(key) if it.is_hex(key, 64) else None) or [None]
    out = peer.announce(own, listed, head) if own or listed or head else None
    for proof in more if peer.astray else ():
        peer.announce(None, [], proof)
    return out


def sync_with(store: Logs, peer: Peer | str, streams=tuple(it.TILE), follow: bool = True) -> Counter:
    """Pull from one node (a Peer, or the url of a node the owner chose) and note how it went
    (for the peers list)."""
    peer = Peer(peer) if isinstance(peer, str) else peer
    try:
        got = pull(store, peer, streams, follow)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        store.peer_checked(peer.url, f"{type(e).__name__}: {e}"[:200])
        raise
    store.peer_checked(peer.url, None)
    return got


# --- bundles: what a node answers, as files ---------------------------------------------------------
def export_bundle(store: Logs, path: Path) -> int:
    """Write what this store can pass on as a zip of files, each what a node answers at that address: for any channel (a chat
    group, a USB stick), and unpacked on any web server it is a node that only answers. Returns how many items."""
    n, heads = 0, store.heads()
    vouches = [*store.vouches(), *({store.key} - {None})]  # whoever chooses the copy trusts who made it
    with zipfile.ZipFile(path, "w") as z:  # stored as it is: the items are packed already
        def put(name: str, data: bytes | None) -> bool:
            if data is not None:
                z.writestr(f"{API[1:]}{name}", data)
            return data is not None
        put("/node.bin", json.dumps({"software": USER_AGENT, "key": None, "vouches": vouches, "was": [], "peers": shareable(store),
                                     "logs": heads}).encode())
        for head in heads:
            for stream, size in it.TILE.items():
                at, tiles, count = f"{head['key']}/{stream}", head[stream][0] // size, head[stream][0] % size
                here = store.held(head["key"], stream)  # not as many as the head says: anyone can sign any number
                for page in sorted({tile // PAGE for tile in here}):
                    k = min(PAGE, tiles - page * PAGE)
                    put(f"/chain/{at}/{page}-{k}.bin", store.links(head["key"], stream, page, k))
                for tile in (*here, tiles):
                    k = size if tile < tiles else count
                    if k and put(f"/items/{at}/{tile}/0-{k}.bin", store.items(head["key"], stream, tile, 0, k)):
                        n += k
    return n


def import_bundle(store: Logs, path: Path) -> Counter:
    return pull(store, FilePeer(path))
