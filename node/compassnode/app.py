"""A TavernCompass community node: a copy of the commons (signed games, guides, likes) that
overlays and other nodes sync with, and a web app for the statistics and the guides people
publish and improve (docs/protocol.md). The app is built from node/web into static/ (committed,
so running a node needs only Python); every page path serves its shell, /api/v3/web/ its data.

Run: uvicorn compassnode.app:app (see node/README.md). Settings come from the environment:
COMPASSNODE_DB (SQLite file), COMPASSNODE_PEERS (comma-separated node URLs to copy from; unset:
the public node), COMPASSNODE_URL (this node's public address, told to its peers along with the
nodes it knows; unset: only the nodes are), COMPASSNODE_TRACES (keep | relay | drop, db.py),
COMPASSNODE_NAME (shown on the pages), COMPASSNODE_NO_PULL (set: do not copy from peers). No IP
address or player name is stored.

Every response says how long caches may keep it (CachePolicy), so a CDN in front of a node can
answer most reads: public reads for a minute, hashed assets and release zips for good, nothing
that depends on the visitor or changes anything, nor the release manifest (requests are counted).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import zlib
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES

from taverncompass import cards, update
from taverncompass.commons import items as it
from taverncompass.commons import sync
from taverncompass.config import DEFAULT_NODES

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
FRESH = 60  # seconds the statistics and listings stand before they are made again (and caches may keep them)
PER_ADDRESS_DAY = {"push": 5000, "guide": 10, "like": 300, "announce": 20}  # per sender address per day
# (in memory only); "announce" counts the new addresses checked, not the announcements
COOKIE = "tckey"
MAX_IDS = 500  # items asked for, and items pushed, at a time
MAX_BODY = 128 << 20  # bytes of a request body, compressed or not (a push of traces of up to 1 MB each)
ANNOUNCE_BODY = 64 << 10  # bytes of an announcement: ANNOUNCE_PEERS addresses of up to 200 characters fit
STATIC = Path(__file__).parent / "static"  # the built web app (node/web)
SHORT = f"public, max-age={FRESH}"
FOREVER = "public, max-age=31536000, immutable"
PRIVATE = "private, no-cache"  # depends on the visitor's cookie: never kept for others
MANIFEST = "private, max-age=300"  # not by CDNs: api_release counts who asks
OVERLAY = re.compile(r"TavernCompass/(0|\d{8}\.\d{4})")  # the User-Agent of taverncompass.update.fetch


class CachePolicy:
    """Sets Cache-Control on every response that has none: public reads (GET, 200 or 304) may be
    kept for FRESH seconds by browsers and CDNs, everything else (POSTs, errors) not at all. Also
    says, per RFC 7694, that request bodies may come gzip-compressed."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        read = scope["method"] in ("GET", "HEAD")

        async def send_with_policy(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", []))
                headers = MutableHeaders(raw=message["headers"])
                if "cache-control" not in headers:
                    headers["Cache-Control"] = SHORT if read and message["status"] in (200, 304) else "no-store"
                headers["Accept-Encoding"] = "gzip"
            await send(message)

        await self.app(scope, receive, send_with_policy)


app = FastAPI(title=NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6,
                   exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, sync.PACKED))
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
_counts: dict[tuple[str, str, str], int] = {}


def _pull_loop():
    while True:
        db.prune_peers()
        for p in db.peers():
            if not finder.due(p["url"]):
                continue
            peer = sync.Peer(p["url"], guarded=p["auto"])
            try:
                sync.sync_with(db, peer)
            except Exception:  # a peer that is down only delays its items (the error is in its row)
                finder.failed(p["url"])
                continue
            finder.after_pull(peer)
        db.prune()
        time.sleep(PULL_EVERY)


for _url in PEERS:
    db.add_peer(_url)
if not os.environ.get("COMPASSNODE_NO_PULL"):
    threading.Thread(target=_pull_loop, daemon=True, name="compassnode-pull").start()
mirror = Mirror(Path(DB_PATH).resolve().parent / "release", PEERS)
if UPSTREAM and not os.environ.get("COMPASSNODE_NO_PULL"):
    threading.Thread(target=mirror.loop, daemon=True, name="compassnode-release").start()


def _client_key(request: Request) -> str:
    """A per-day key for the sender's address, never stored: behind Cloudflare the address is in
    CF-Connecting-IP."""
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    return hashlib.sha256(f"{date.today()}:{ip}".encode()).hexdigest()[:16]


def _take(client: str, what: str, n: int = 1) -> bool:
    """Take n from what the sender (`client`: _client_key) may still do today; False when it is spent."""
    key = (date.today().isoformat(), client, what)
    if len(_counts) > 100000:
        _counts.clear()
    if _counts.get(key, 0) + n > PER_ADDRESS_DAY[what]:
        return False
    _counts[key] = _counts.get(key, 0) + n
    return True


def _spend(request: Request, what: str, n: int = 1) -> None:
    if not _take(_client_key(request), what, n):
        raise HTTPException(429, "今天发得太多了，明天再来")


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


async def _raw(request: Request, limit: int = MAX_BODY) -> bytes:
    """What an overlay or a node posted, plain or gzip-compressed (Content-Encoding), of at most
    `limit` bytes either way (reading stops there)."""
    chunks, n = [], 0
    async for chunk in request.stream():
        n += len(chunk)
        if n > limit:
            raise HTTPException(413, "body too large")
        chunks.append(chunk)
    raw = b"".join(chunks)
    coding = request.headers.get("content-encoding", "identity").strip().lower()
    if coding == "gzip":
        unzip = zlib.decompressobj(31)
        try:
            raw = unzip.decompress(raw, limit + 1)
        except zlib.error:
            raise HTTPException(400, "body: not gzip") from None
        if unzip.unconsumed_tail or len(raw) > limit:
            raise HTTPException(413, "body too large")
    elif coding != "identity":
        raise HTTPException(415, "body: gzip or not compressed")
    return raw


async def _body(request: Request, limit: int = MAX_BODY) -> dict:
    """The same, a JSON object."""
    try:
        body = json.loads(await _raw(request, limit))
    except ValueError:
        raise HTTPException(422, "body: not JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "body: a JSON object")
    return body


@app.get("/healthz")
def healthz(response: Response):
    """Whether this node works, whatever the interface's version: for run.py, Docker and monitors."""
    db.meta("rules")
    response.headers["Cache-Control"] = "no-store"
    return {"version": VERSION}


# --- API: overlays and other nodes (docs/protocol.md) --------------------------------------------
@app.get("/api/v3/node")
def api_node(response: Response, probe: str = ""):
    if probe:  # a node checking an address (peers.Finder.admit): perhaps this one's own
        finder.probed(probe)
        response.headers["Cache-Control"] = "no-store"
    return {"name": NAME, "software": sync.USER_AGENT, "version": VERSION, "url": OWN_URL, "traces": db.traces, **db.totals(),
            "peers": finder.listed()}


@app.post("/api/v3/announce")
async def api_announce(request: Request):
    """A node or an overlay tells of the nodes it knows (`peers`), a node also of its own public
    address (`url`, COMPASSNODE_URL). Each is checked before it is followed and listed."""
    body = await _body(request, ANNOUNCE_BODY)
    url, listed = body.get("url"), body.get("peers", [])
    if (url is not None and not isinstance(url, str) or not isinstance(listed, list)
            or len(listed) > sync.ANNOUNCE_PEERS or url is None and not listed):
        raise HTTPException(422, f"url: the sender's https address; peers: at most {sync.ANNOUNCE_PEERS} node addresses")
    client = _client_key(request)
    return await run_in_threadpool(finder.announced, url, listed, lambda: _take(client, "announce"))


@app.get("/api/v2/release/{name}")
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


@app.get("/api/v3/buckets")
def api_buckets(since: str = ""):
    """Every bucket, or those of the day `since` (YYYY-MM-DD) and later."""
    buckets = db.buckets()
    if since:
        buckets = {k: v for k, v in buckets.items() if k.split("/")[1] >= since}
    return {"buckets": buckets}


@app.post("/api/v3/ids")
async def api_ids(request: Request):
    """The ids in each bucket asked for, joined, that came after the cursor given with it ("": all of them)."""
    keys = (await _body(request)).get("buckets")
    if not isinstance(keys, dict) or len(keys) > 100 or not all(isinstance(c, str) for c in keys.values()):
        raise HTTPException(422, "buckets: at most 100 keys, each with a cursor or an empty string")
    cursor = db.cursor()  # before the ids: what comes meanwhile is listed again
    return {"cursor": cursor, "buckets": {k: "".join(db.bucket_ids(k, after)) for k, after in keys.items()}}


@app.post("/api/v3/items/get")
async def api_get(request: Request):
    ids = (await _body(request)).get("ids")
    if not isinstance(ids, str) or len(ids) > MAX_IDS * it.SHORT:
        raise HTTPException(422, f"ids: at most {MAX_IDS} of {it.SHORT} digits, joined")
    return Response(it.joined(db.get(ids[i:i + it.SHORT] for i in range(0, len(ids), it.SHORT))), media_type=sync.PACKED)


@app.post("/api/v3/items")
async def api_push(request: Request):
    """Signed items from anyone, packed: each is checked like a copied one."""
    try:
        batch = it.split(await _raw(request))
    except ValueError:
        raise HTTPException(422, "body: packed items, each after its length") from None
    if len(batch) > MAX_IDS:
        raise HTTPException(422, f"at most {MAX_IDS} items")
    _spend(request, "push", len(batch))
    out = {"new": 0, "known": 0, "refused": 0, "invalid": 0, "errors": []}
    for item in batch:
        try:
            out[db.add(item)[1]] += 1
        except Rejected as e:
            out["invalid"] += 1
            if len(out["errors"]) < 10:
                out["errors"].append(str(e))
    return JSONResponse(out, status_code=201 if out["new"] else 200)


@app.get("/api/v3/stats/heroes")
def api_hero_stats():
    return db.stats_file()


@app.get("/api/v3/guides")
def api_guides(limit: int = 50):
    """The guides not retired, best first, with their text (for light clients)."""
    out = [{**{k: v for k, v in g.items() if k not in ("turns", "places", "final_places")},
            "text": db.guide_text(g["id"])} for g in db.active_guides()]
    return {"guides": out[:max(1, min(limit, 200))]}


@app.post("/api/v3/check")
async def api_check(request: Request):
    """The publish form's live check: what the text parses to, what is wrong, how complete it is."""
    body = await request.json()
    return views.check(str(body.get("text", "")), str(body.get("author", "")), str(body.get("license", "")))


# --- API: this node's web pages (docs/protocol.md, 网页) --------------------------------------------
async def _json_body(request: Request) -> dict:
    """The body of a web post. Only JSON is taken, so another site's plain form cannot post for a
    visitor (a cross-site JSON post needs a CORS preflight this node never grants)."""
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "请求格式不对：要用 JSON")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(422, "请求格式不对：要一个 JSON 对象")
    return body


def _guide(gid: str) -> dict:
    g = views.find(db, gid)
    if g is None:
        raise HTTPException(404, "没有这篇攻略")
    return g


@app.get("/api/v3/web/site")
def web_site():
    return views.site(db, NAME)


@app.get("/api/v3/web/heroes")
def web_heroes():
    return views.heroes(db)


@app.get("/api/v3/web/guides")
def web_guides(tribe: str = "", sort: str = "rank", q: str = "", all: int = 0):
    return views.guides(db, tribe, sort if sort in views.SORTS else "rank", q[:40], bool(all))


@app.get("/api/v3/web/guides/{gid}")
def web_guide(request: Request, response: Response, gid: str):
    g = _guide(gid)
    ident, new = _visitor(request)
    response.headers["Cache-Control"] = PRIVATE  # "liked" is this visitor's
    return views.guide(db, g, not new and db.liked(gid, ident.public))


@app.get("/api/v3/web/guides/{gid}/draft")
def web_draft(gid: str):
    return {"text": views.draft(db, _guide(gid))}


@app.post("/api/v3/web/guides")
async def web_publish(request: Request):
    """Publish a guide signed with the visitor's key (from their cookie, made on first use)."""
    body = await _json_body(request)
    author, text, license = (str(body.get(k) or "") for k in ("author", "text", "license"))
    ident, new = _visitor(request)
    try:
        if body.get("agree") is not True:
            raise Rejected("请确认这是你自己写的（改进别人的攻略时，原攻略的许可要允许修改），并同意按所选许可公开")
        if license not in views.LICENSES:
            raise Rejected("请从列表里选许可")
        it.check_guide(it.with_header(text, author, license))
        _spend(request, "guide")
        gid = db.publish_guide(ident, author, text, license)
    except Rejected as e:
        return _with_cookie(JSONResponse({"error": str(e)}, status_code=422), ident, new)
    return _with_cookie(JSONResponse({"id": gid}, status_code=201), ident, new)


@app.post("/api/v3/web/guides/{gid}/like")
async def web_like(request: Request, gid: str):
    await _json_body(request)
    _guide(gid)
    ident, new = _visitor(request)
    _spend(request, "like")
    db.like(ident, gid)
    return _with_cookie(JSONResponse({"likes": _guide(gid)["likes"], "liked": True}), ident, new)


@app.get("/api/v3/web/cards")
def web_cards(tier: int = 0):
    return views.card_list(db, tier)


@app.get("/api/v3/web/cards/{name}")
def web_card(name: str):
    if name not in cards.tier_by_name():
        raise HTTPException(404, "卡池里没有这张卡")
    return views.card_page(db, name)


@app.get("/api/v3/web/pool")
def web_pool():
    return views.pool()


@app.get("/api/v3/web/nodes")
def web_nodes():
    """The peers at public addresses (an owner's own peers inside a private network stay off the page)."""
    return {"totals": db.totals(), "peers": [{k: p[k] for k in ("url", "checked", "error")} for p in db.peers()
                                             if sync.public_url(p["url"]) == p["url"]]}


# --- pages: every path the app routes serves its shell ---------------------------------------------
class _Assets(StaticFiles):
    """The app's files: hashed names under immutable/ never change, so browsers keep them."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if path.startswith("immutable/") and resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp


if (STATIC / "_app").is_dir():
    app.mount("/_app", _Assets(directory=STATIC / "_app"), name="assets")


def _shell(status: int = 200):
    """The app's page; it reads the path and asks /api/v3/web/ for the data."""
    if not (STATIC / "index.html").is_file():
        return PlainTextResponse("网页还没有构建：在 node/web 里运行 pnpm build", status_code=503)
    return FileResponse(STATIC / "index.html", status_code=status)


@app.get("/favicon.svg", include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "favicon.svg", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/")
@app.get("/guides")
@app.get("/guides/new")
@app.get("/cards")
@app.get("/nodes")
def page():
    return _shell()


@app.get("/guides/{gid}.txt", response_class=PlainTextResponse)
def guide_text(gid: str):
    _guide(gid)
    return PlainTextResponse(db.guide_text(gid), headers={
        "Content-Disposition": f"attachment; filename=guide-{gid}.txt"}, media_type="text/plain; charset=utf-8")


@app.get("/guides/{gid}")
def guide_page(gid: str):
    return _shell(200 if views.find(db, gid) else 404)


@app.get("/cards/{name}")
def card_page(name: str):
    return _shell(200 if name in cards.tier_by_name() else 404)
