"""A TavernCompass community node: it takes in games, guides and likes, keeps them in a log it signs, carries
the logs of the other nodes, and serves them all to overlays and nodes; and a web app for the statistics and the
guides people publish and improve (docs/protocol.md). The app is built from node/web into static/ (committed,
so running a node needs only Python); every page path serves its shell, /api/web/ its data.

Run: uvicorn compassnode.app:app (see node/README.md). Settings come from the environment:
COMPASSNODE_DB (SQLite file), COMPASSNODE_PEERS (comma-separated node URLs to copy from; unset:
the public node), COMPASSNODE_URL (this node's public address, told to its peers along with the
nodes it knows; unset: only the nodes are), COMPASSNODE_TRACES (keep | relay | drop, db.py),
COMPASSNODE_NAME (shown on the pages), COMPASSNODE_NO_PULL (set: do not copy from peers). No IP
address or player name is stored.

Every response says how long caches may keep it (CachePolicy), so a CDN in front of a node can
answer most reads: public reads for a minute, the parts of the logs for a day (they never change, but for
what is taken off), hashed assets and release zips for good, nothing that depends on the visitor or changes
anything, nor the release manifest (requests are counted). The names overlays ask for end in .bin, which
CDNs keep without being told to.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import ipaddress
import itertools
import json
import os
import re
import sqlite3
import sys
import threading
import traceback
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES

from taverncompass import cards, update
from taverncompass.commons import chain
from taverncompass.commons import items as it
from taverncompass.commons import sync
from taverncompass.commons.store import KINDS
from taverncompass.config import DEFAULT_NODES
from taverncompass.i18n import EN, ZH, reader, t

from . import views
from .db import TRACES, Db, Rejected
from .peers import Finder
from .release import UPSTREAM, Mirror

DB_PATH = os.environ.get("COMPASSNODE_DB", "compassnode.sqlite")
VERSION = update.current_version()
NAME = os.environ.get("COMPASSNODE_NAME", "酒馆罗盘社区")
OWN_URL = sync.public_url(os.environ.get("COMPASSNODE_URL", "").strip()) if os.environ.get("COMPASSNODE_URL") else None
_peers = os.environ.get("COMPASSNODE_PEERS")
PEERS = [u.strip().rstrip("/") for u in (",".join(DEFAULT_NODES) if _peers is None else _peers).split(",")
         if u.strip() and u.strip().rstrip("/") != OWN_URL]
PULL_EVERY = 600  # seconds between rounds of copying from peers
ALIVE = 3600  # seconds since this node last ran within which its database is surely no backup (Logs.doubt)
FRESH = 60  # seconds the statistics and listings stand before they are made again (and caches may keep them)
# What a sender's address may do a day (in memory only). It is what an invented game costs: a key or a node costs
# nothing. Games, traces and posts count when they are new or not what they should be, "announce" the new addresses checked.
PER_ADDRESS_DAY = {"game": 100, "trace": 300, "post": 50, "guide": 10, "like": 300, "announce": 20, "push": 2000}
COOKIE = "tckey"
MAX_PUSH = 1 << 20  # bytes of pushed items, packed (a trace is about 10 KB)
MAX_PUSHED = 8 << 20  # and unpacked
HEAVY = 2  # requests that unpack items at a time, and as many that pack them; the others wait their turn
MAX_JSON = 64 << 10  # bytes of any other request body (sync.ANNOUNCE_PEERS addresses fit)
STATIC = Path(__file__).parent / "static"  # the built web app (node/web)
WEB = json.loads(p.read_text())["version"] if (p := STATIC / "_app/version.json").is_file() else ""
SHORT = f"public, max-age={FRESH}"
MOST = 1 << 32  # tiles of a log: a number past what the database counts to names nothing
DAY = "public, max-age=86400"  # parts of a log
FOREVER = "public, max-age=31536000, immutable"
PRIVATE = "private, no-cache"  # depends on the visitor's cookie: never kept for others
MANIFEST = "private, max-age=300"  # not by CDNs: api_release counts who asks
OVERLAY = re.compile(r"TavernCompass/(0|\d{8}\.\d{4})")  # the User-Agent of taverncompass.update.fetch


class CachePolicy:
    """Sets Cache-Control on every response that has none: public reads (GET, 200 or 304) may be
    kept for FRESH seconds by browsers and CDNs, everything else (POSTs, errors) not at all."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        read = scope["method"] in ("GET", "HEAD")
        reader.set(EN if Headers(scope=scope).get("accept-language", "").lower().startswith(EN) else ZH)

        async def send_with_policy(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", []))
                headers = MutableHeaders(raw=message["headers"])
                if "cache-control" not in headers:
                    headers["Cache-Control"] = SHORT if read and message["status"] in (200, 304) else "no-store"
                if scope["path"].startswith("/api/"):  # a page of another version loads itself again
                    headers["X-Web-Version"] = WEB
            await send(message)

        await self.app(scope, receive, send_with_policy)


app = FastAPI(title=NAME, docs_url=None, redoc_url=None, openapi_url=None)
PACKED = "application/octet-stream"
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6,
                   exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, PACKED))
app.add_middleware(CachePolicy)
db = Db(DB_PATH)
db.fresh_for = FRESH
db.traces = os.environ.get("COMPASSNODE_TRACES", "keep")
if db.traces not in TRACES:
    sys.exit(f"COMPASSNODE_TRACES must be one of {', '.join(TRACES)}")
if os.environ.get("COMPASSNODE_URL") and OWN_URL is None:
    print("COMPASSNODE_URL is not an https address of a public host: this node will not announce itself",
          file=sys.stderr)
finder = Finder(db, OWN_URL)
_counts: dict[tuple[str, str], int] = {}  # of _today
_today = ""
MAX_COUNTS = 100_000


def _pull_loop():
    while True:
        try:
            _told.clear()
            finder.round()
            if db.decide():
                db.alive()
        except Exception:  # a full disk, a busy database: the next round may do
            traceback.print_exc()
        _told.wait(PULL_EVERY if db.ready else FRESH)


for _url in PEERS:
    db.add_peer(_url)
_told = threading.Event()  # somebody has more of this node's own log than it has itself
_pulls = not os.environ.get("COMPASSNODE_NO_PULL")
if _pulls:
    if db.key is not None and not db.alive(ALIVE):
        db.doubt()
    threading.Thread(target=_pull_loop, daemon=True, name="compassnode-pull").start()
mirror = Mirror(Path(DB_PATH).resolve().parent / "release", PEERS)
if UPSTREAM and _pulls:
    threading.Thread(target=mirror.loop, daemon=True, name="compassnode-release").start()


def _sender(request: Request) -> str:
    """The address a request came from; of an IPv6 one the network (/64), which is what one customer gets. Behind a proxy (it
    reaches this node from its own machine or network) that is the one the proxy saw: the last in X-Forwarded-For. What a
    sender says of itself stands before it, or in other headers, and counts nothing."""
    host = request.client.host if request.client else ""
    for x in (host, ",".join(request.headers.getlist("x-forwarded-for")).rpartition(",")[2].strip()):
        try:
            ip = ipaddress.ip_address(x)
        except ValueError:
            continue
        if ip.version == 6:
            ip = ip.ipv4_mapped or ip
        host = str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))
        if ip.is_global:
            break
    return host


def _client_key(request: Request) -> str:
    """A per-day key for the sender's address, never stored."""
    return hashlib.sha256(f"{date.today()}:{_sender(request)}".encode()).hexdigest()[:16]


def _take(client: str, what: str, n: int = 1) -> bool:
    """Take n from what the sender (`client`: _client_key) may still do today (0: only ask); False when it is spent."""
    global _today
    key = client, what
    if _today != (now := date.today().isoformat()):
        _today = now
        _counts.clear()
    if len(_counts) > MAX_COUNTS:  # those who came first today may go on: not everybody
        for old in list(itertools.islice(_counts, MAX_COUNTS // 10)):
            _counts.pop(old, None)
    if _counts.get(key, 0) + max(n, 1) > PER_ADDRESS_DAY[what]:
        return False
    _counts[key] = _counts.get(key, 0) + n
    return True


def _spend(request: Request, what: str, n: int = 1) -> None:
    if not _take(_client_key(request), what, n):
        raise HTTPException(429, t("今天发得太多了，明天再来"))


def _visitor(request: Request) -> tuple[it.Identity, bool]:
    """A browser visitor's key (from their cookie), and whether it is new (to set the cookie)."""
    try:
        return it.Identity.from_hex(request.cookies.get(COOKIE, "")), False
    except ValueError:
        return it.Identity.new(), True


def _with_cookie(resp, ident: it.Identity, new: bool):
    if new:
        resp.set_cookie(COOKIE, ident.secret.hex(), max_age=5 * 365 * 86400, httponly=True, samesite="lax")
    return resp


async def _raw(request: Request, limit: int) -> bytes:
    """What was posted, of at most `limit` bytes (reading stops there)."""
    chunks, n = [], 0
    async for chunk in request.stream():
        n += len(chunk)
        if n > limit:
            raise HTTPException(413, "body too large")
        chunks.append(chunk)
    return b"".join(chunks)


_taking_in, _reading = asyncio.Semaphore(HEAVY), asyncio.Semaphore(HEAVY)


async def _in_turn(turns: asyncio.Semaphore, do, *args):
    """Runs `do` in a thread when it is its turn. It waits without a thread, so whoever sends many of these holds up nothing
    else, and a slow sender or reader holds up nobody. Reading has turns of its own: anybody may ask for as much as they like,
    and games still come in."""
    async with turns:
        return await run_in_threadpool(do, *args)


async def _packed(request: Request) -> bytes:
    return await _raw(request, MAX_PUSH)


async def _json(request: Request) -> dict:
    """A posted JSON object."""
    try:
        body = json.loads(await _raw(request, MAX_JSON))
    except (ValueError, RecursionError):
        raise HTTPException(422, "body: not JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "body: a JSON object")
    return body


async def _form(request: Request) -> dict:
    """A visitor's post. Only JSON is taken, so another site's plain form cannot post for a visitor (a
    cross-site JSON post needs a CORS preflight this node never grants)."""
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, t("请求格式不对：要用 JSON"))
    return await _json(request)


# What an endpoint takes. The bodies are read here; the endpoints are plain functions, which FastAPI runs
# in its threads, so checking signatures or making a rating keeps no other request waiting.
Packed = Annotated[bytes, Depends(_packed)]
Json = Annotated[dict, Depends(_json)]
Form = Annotated[dict, Depends(_form)]


def _page(request: Request, name: str, make, kinds=KINDS) -> Response:
    """What every visitor of a page gets alike, in Chinese (views.names has the English), encoded and compressed once per
    change of the data."""
    reader.set(ZH)
    zipped, tag = db.page(name, make, kinds)
    headers = {"ETag": tag, "Cache-Control": SHORT, "Vary": "Accept-Encoding"}
    if request.headers.get("if-none-match", "").removeprefix("W/") == tag:
        return Response(status_code=304, headers=headers)
    if "gzip" not in request.headers.get("accept-encoding", ""):
        return Response(gzip.decompress(zipped), media_type="application/json", headers=headers)
    return Response(zipped, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})


@app.get("/healthz")
def healthz(response: Response):
    """Whether this node works, whatever the interface's version: for run.py, Docker and monitors."""
    db.state()
    response.headers["Cache-Control"] = "no-store"
    return {"version": VERSION}


# --- API: overlays and other nodes (docs/protocol.md) --------------------------------------------
@app.get(sync.API + "/node.bin")
def api_node(response: Response, probe: str = ""):
    """What this node is, the nodes it knows, and the head of every log it carries (JSON; the name is for the caches)."""
    if probe:  # a node checking an address (peers.Finder.admit): perhaps this one's own
        finder.probed(probe)
        response.headers["Cache-Control"] = "no-store"
    return {"name": NAME, "version": VERSION, **db.totals(), "traces": db.traces, **finder.about()}


@app.post(sync.API + "/announce")
def api_announce(request: Request, body: Json):
    """A node or an overlay tells of the nodes it knows (`peers`), a node also of its own public
    address (`url`, COMPASSNODE_URL). Each is checked before it is followed and listed. And of what it has of this node's
    log (`head`): when that is more than is here, this database came back from a backup (Logs.doubt)."""
    url, listed, head = body.get("url"), body.get("peers", []), body.get("head")
    if (url is not None and not isinstance(url, str) or not isinstance(listed, list)
            or len(listed) > sync.ANNOUNCE_PEERS or url is None and not listed and head is None):
        raise HTTPException(422, f"url: the sender's https address; peers: at most {sync.ANNOUNCE_PEERS} node addresses")
    client = _client_key(request)
    if isinstance(head, dict) and head.get("key") == db.key is not None and _take(client, "push"):
        try:
            if not db.witness(chain.check_head(head)):
                _told.set() if _pulls else db.decide(wait=0)
        except Rejected:
            pass
    return finder.announced(url, listed, lambda: _take(client, "announce"))


@app.get(update.MIRROR + "{name}")
def api_release(name: str, request: Request):
    """The overlay's newest release, mirrored (release.py): latest.json and the zips it names (their
    names carry the version, so they never change). An overlay that asks for latest.json says its own
    version: counted by day, with nothing about who asked."""
    path = mirror.file(name)
    if path is None:
        raise HTTPException(404)
    if name == "latest.json":
        if m := OVERLAY.fullmatch(request.headers.get("user-agent", "")):
            try:
                db.count_check(m[1])
            except sqlite3.Error:  # a busy or full database must not keep an update back
                pass
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": MANIFEST})
    return FileResponse(path, media_type="application/zip", headers={"Cache-Control": FOREVER})


@app.get(sync.API + "/chain/{key}/{stream}/{page:int}-{count:int}.bin")
def api_chain(key: str, stream: str, page: int, count: int):
    return _part(db.links(key, stream, page, count) if max(page, count) < MOST else None)


@app.get(sync.API + "/items/{key}/{stream}/{tile:int}/{a:int}-{b:int}.bin")
async def api_items(key: str, stream: str, tile: int, a: int, b: int):
    return _part(await _in_turn(_reading, db.items, key, stream, tile, a, b) if stream in it.TILE and tile < MOST else None)


def _part(data: bytes | None) -> Response:
    """A part of a log: the same whenever it is asked for."""
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type=PACKED, headers={"Cache-Control": DAY})


@app.post(sync.API + "/push/{stream}")
async def api_push(request: Request, stream: str, data: Packed):
    """Items for this node's own log, from anyone: what became of each (sync.Peer.push)."""
    if stream not in it.TILE:
        raise HTTPException(404)
    _spend(request, "push")
    return await _in_turn(_taking_in, _take_in, request, stream, data)


def _take_in(request: Request, stream: str, data: bytes) -> JSONResponse:
    try:
        lines = it.unpack(data, stream, size=MAX_PUSHED)
    except it.Rejected as e:
        raise HTTPException(422, str(e)) from None
    client, results = _client_key(request), []
    for line in lines:
        if not _take(client, stream, 0):
            results.append("later")
            continue
        results += db.append(stream, [line])
        if results[-1] not in ("known", "later", "refused"):
            _take(client, stream)
    return JSONResponse({"results": results}, status_code=201 if "new" in results else 200)


# --- API: this node's web pages (docs/protocol.md, 网页) --------------------------------------------
def _open() -> None:
    if not db.ready:
        raise HTTPException(503, t("本站正在核对自己的记录，请过几分钟再试"))


def _guide(gid: str) -> dict:
    g = views.find(db, gid)
    if g is None:
        raise HTTPException(404, t("没有这篇攻略"))
    return g


@app.get("/api/web/site")
def web_site():
    return views.site(NAME)


@app.get("/api/web/heroes")
def web_heroes(request: Request):
    return _page(request, "heroes", lambda: views.heroes(db), ("game",))


@app.get("/api/web/guides")
def web_guides(request: Request):
    return _page(request, "guides", lambda: views.guides(db), ("game", "guide", "like"))


@app.get("/api/web/guides/{gid}")
def web_guide(request: Request, response: Response, gid: str):
    g = _guide(gid)
    ident, new = _visitor(request)
    response.headers["Cache-Control"] = PRIVATE  # "liked" is this visitor's
    return views.guide(db, g, not new and db.liked(g["id"], ident.public), not new and g["key"] == ident.public)


@app.get("/api/web/guides/{gid}/draft")
def web_draft(gid: str):
    return views.draft(_guide(gid))


@app.post("/api/web/check")
def web_check(body: Json):
    """The publish form's live check: what the text parses to, what is wrong, how complete it is."""
    return views.check(*(str(body.get(k) or "") for k in ("text", "author", "license")))


@app.post("/api/web/guides", dependencies=[Depends(_open)])
def web_publish(request: Request, body: Form):
    """Publish a guide signed with the visitor's key (from their cookie, made on first use)."""
    author, text, license = (str(body.get(k) or "") for k in ("author", "text", "license"))
    ident, new = _visitor(request)
    try:
        if body.get("agree") is not True:
            raise Rejected(t("请确认这是你自己写的（改进别人的攻略时，原攻略的许可要允许修改），并同意按所选许可公开"))
        if license not in views.LICENSES:
            raise Rejected(t("请从列表里选许可"))
        it.check_guide(it.with_header(text, author, license))
        _spend(request, "guide")
        gid = db.publish_guide(ident, author, text, license)
    except Rejected as e:
        return _with_cookie(JSONResponse({"error": str(e)}, status_code=422), ident, new)
    return _with_cookie(JSONResponse({"id": gid}, status_code=201), ident, new)


@app.post("/api/web/guides/{gid}/like", dependencies=[Depends(_open)])
def web_like(request: Request, gid: str, _body: Form):
    gid = _guide(gid)["id"]
    ident, new = _visitor(request)
    _spend(request, "like")
    db.like(ident, gid)
    return _with_cookie(JSONResponse({"likes": _guide(gid)["likes"], "liked": True}), ident, new)


@app.delete("/api/web/guides/{gid}", dependencies=[Depends(_open)])
def web_take_back(request: Request, gid: str):
    """Its author takes a guide back, with the key in the cookie it was published with (another site cannot: a DELETE
    needs a CORS preflight this node never grants)."""
    gid = _guide(gid)["id"]
    try:
        db.take_back(_visitor(request)[0], gid)
    except Rejected as e:
        return JSONResponse({"error": str(e)}, status_code=403)
    return JSONResponse({"id": gid})


@app.get("/api/web/cards")
def web_cards(request: Request):
    return _page(request, "cards", lambda: views.card_list(db), ("game",))


@app.get("/api/web/cards/{name}")
def web_card(name: str):
    if name not in cards.tier_by_name():
        raise HTTPException(404, t("卡池里没有这张卡"))
    return views.card_page(db, name)


@app.get("/api/web/pool")
def web_pool(request: Request):
    return _page(request, "pool", views.pool, ())


@app.get("/api/web/names")
def web_names(request: Request):
    return _page(request, "names", views.names, ())


@app.get("/api/web/nodes")
def web_nodes():
    return {"totals": views.totals(db), "peers": views.peers(db)}


# --- pages: every path the app routes serves its shell ---------------------------------------------
class _Assets(StaticFiles):
    """The app's files: hashed names under immutable/ never change, so browsers keep them."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if path.startswith("immutable/") and resp.status_code == 200:
            resp.headers["Cache-Control"] = FOREVER
        return resp


if (STATIC / "_app").is_dir():
    app.mount("/_app", _Assets(directory=STATIC / "_app"), name="assets")


def _shell(status: int = 200, *data: str):
    """The app's page; it reads the path and asks /api/web/ for the data. `data`: what the page at this
    path asks for, so that the browser fetches it along with the app's script instead of after it."""
    if not (STATIC / "index.html").is_file():
        return PlainTextResponse("网页还没有构建：在 node/web 里运行 pnpm build", status_code=503)
    wanted = ["/api/web/site", update.MIRROR + "latest.json", *(f"/api/web/{d}" for d in data)]
    return FileResponse(STATIC / "index.html", status_code=status, headers={
        "Link": ", ".join(f"<{url}>; rel=preload; as=fetch; crossorigin=anonymous" for url in wanted)})


@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "favicon.svg", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/service-worker.js", include_in_schema=False)
def service_worker():
    return FileResponse(STATIC / "service-worker.js", headers={"Cache-Control": "no-cache"})


@app.get("/")
def home():
    return _shell(200, "heroes", "guides")


@app.get("/guides")
@app.get("/cards")
@app.get("/nodes")
def page(request: Request):
    return _shell(200, request.url.path[1:])


@app.get("/guides/new")
def write_page():
    return _shell(200, "pool")


@app.get("/guides/{gid}")
def guide_page(gid: str):
    return _shell(200, f"guides/{gid}") if views.find(db, gid) else _shell(404)


@app.get("/cards/{name}")
def card_page(name: str):
    return _shell(200 if name in cards.tier_by_name() else 404)


@app.get("/{path:path}", include_in_schema=False)
def nowhere(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return _shell(404)
