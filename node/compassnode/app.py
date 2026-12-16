"""A TavernCompass community node: a copy of the commons (signed games, guides, likes) that
overlays and other nodes sync with, and a web app for the statistics and the guides people
publish and improve (docs/protocol.md). The app is built from node/web into static/ (committed,
so running a node needs only Python); every page path serves its shell, /api/v2/web/ its data.

Run: uvicorn compassnode.app:app (see node/README.md). Settings come from the environment:
COMPASSNODE_DB (SQLite file), COMPASSNODE_PEERS (comma-separated node URLs to copy from),
COMPASSNODE_NAME (shown on the pages), COMPASSNODE_NO_PULL (set: do not copy from peers). No IP
address or player name is stored.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from taverncompass import cards
from taverncompass.commons import items as it
from taverncompass.commons.sync import USER_AGENT, sync_with

from . import views
from .release import UPSTREAM, Mirror
from .db import Db, Rejected

DB_PATH = os.environ.get("COMPASSNODE_DB", "compassnode.sqlite")
NAME = os.environ.get("COMPASSNODE_NAME", "酒馆罗盘社区")
PEERS = [u.strip() for u in os.environ.get("COMPASSNODE_PEERS", "").split(",") if u.strip()]
PULL_EVERY = 600  # seconds between rounds of copying from peers
PER_ADDRESS_DAY = {"push": 5000, "guide": 10, "like": 300}  # per sender address per day (counted in memory only)
COOKIE = "tckey"
MAX_IDS = 500
STATIC = Path(__file__).parent / "static"  # the built web app (node/web)

app = FastAPI(title=NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
db = Db(DB_PATH)
_counts: dict[tuple[str, str, str], int] = {}


def _pull_loop():
    while True:
        for p in db.peers():
            try:
                sync_with(db, p["url"])
            except Exception:  # a peer that is down only delays its items (the error is in its row)
                pass
        db.prune()
        time.sleep(PULL_EVERY)


for _url in PEERS:
    db.add_peer(_url)
if not os.environ.get("COMPASSNODE_NO_PULL"):
    threading.Thread(target=_pull_loop, daemon=True, name="compassnode-pull").start()
mirror = Mirror(Path(DB_PATH).resolve().parent / "release")
if UPSTREAM and not os.environ.get("COMPASSNODE_NO_PULL"):
    threading.Thread(target=mirror.loop, daemon=True, name="compassnode-release").start()


def _client_key(request: Request) -> str:
    """A per-day key for the sender's address, never stored: behind Cloudflare the address is in
    CF-Connecting-IP."""
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    return hashlib.sha256(f"{date.today()}:{ip}".encode()).hexdigest()[:16]


def _spend(request: Request, what: str, n: int = 1) -> None:
    key = (date.today().isoformat(), _client_key(request), what)
    if len(_counts) > 100000:
        _counts.clear()
    if _counts.get(key, 0) + n > PER_ADDRESS_DAY[what]:
        raise HTTPException(429, "今天发得太多了，明天再来")
    _counts[key] = _counts.get(key, 0) + n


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


# --- API: overlays and other nodes (docs/protocol.md) --------------------------------------------
@app.get("/api/v2/node")
def api_node():
    return {"name": NAME, "software": USER_AGENT, **db.totals(), "peers": [p["url"] for p in db.peers()]}


@app.get("/api/v2/release/{name}")
def api_release(name: str):
    """The overlay's newest release, mirrored (release.py): latest.json and the zip it names."""
    path = mirror.file(name)
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, media_type="application/json" if name == "latest.json" else "application/zip",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/v2/buckets")
def api_buckets():
    return {"buckets": db.buckets()}


@app.post("/api/v2/ids")
async def api_ids(request: Request):
    keys = (await request.json()).get("buckets")
    if not isinstance(keys, list) or len(keys) > 100:
        raise HTTPException(422, "buckets: a list of at most 100 keys")
    return {"buckets": {k: db.bucket_ids(k) for k in keys if isinstance(k, str)}}


@app.post("/api/v2/items/get")
async def api_get(request: Request):
    ids = (await request.json()).get("ids")
    if not isinstance(ids, list) or len(ids) > MAX_IDS:
        raise HTTPException(422, f"ids: a list of at most {MAX_IDS}")
    return {"items": db.get(i for i in ids if isinstance(i, str))}


@app.post("/api/v2/items")
async def api_push(request: Request):
    """Signed items from anyone: each is checked like a copied one."""
    batch = (await request.json()).get("items")
    if not isinstance(batch, list) or len(batch) > 100:
        raise HTTPException(422, "items: a list of at most 100")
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


@app.get("/api/v2/stats/heroes")
def api_hero_stats():
    return db.stats_file()


@app.get("/api/v2/guides")
def api_guides(limit: int = 50):
    """The best version of each guide line still in the pool, with its text (for light clients)."""
    out = [{**g, "text": db.guide_text(g["id"])} for g in db.best_versions() if not g["expired"]]
    return {"guides": out[:max(1, min(limit, 200))]}


@app.post("/api/v2/check")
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


@app.get("/api/v2/web/site")
def web_site():
    return views.site(db, NAME)


@app.get("/api/v2/web/heroes")
def web_heroes():
    return views.heroes(db)


@app.get("/api/v2/web/guides")
def web_guides(tribe: str = "", sort: str = "rank", q: str = "", all: int = 0):
    return views.guides(db, tribe, sort if sort in views.SORTS else "rank", q[:40], bool(all))


@app.get("/api/v2/web/guides/{gid}")
def web_guide(request: Request, gid: str):
    g = _guide(gid)
    ident, new = _visitor(request)
    return views.guide(db, g, not new and db.liked(gid, ident.public))


@app.get("/api/v2/web/guides/{gid}/draft")
def web_draft(gid: str):
    return {"text": views.draft(db, _guide(gid))}


@app.post("/api/v2/web/guides")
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


@app.post("/api/v2/web/guides/{gid}/like")
async def web_like(request: Request, gid: str):
    await _json_body(request)
    _guide(gid)
    ident, new = _visitor(request)
    _spend(request, "like")
    db.like(ident, gid)
    return _with_cookie(JSONResponse({"likes": _guide(gid)["likes"], "liked": True}), ident, new)


@app.get("/api/v2/web/cards")
def web_cards(tier: int = 0):
    return views.card_list(db, tier)


@app.get("/api/v2/web/cards/{name}")
def web_card(name: str):
    if name not in cards.tier_by_name():
        raise HTTPException(404, "卡池里没有这张卡")
    return views.card_page(db, name)


@app.get("/api/v2/web/pool")
def web_pool():
    return views.pool()


@app.get("/api/v2/web/nodes")
def web_nodes():
    return {"totals": db.totals(), "peers": db.peers()}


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
    """The app's page; it reads the path and asks /api/v2/web/ for the data."""
    if not (STATIC / "index.html").is_file():
        return PlainTextResponse("网页还没有构建：在 node/web 里运行 pnpm build", status_code=503)
    return FileResponse(STATIC / "index.html", status_code=status, headers={"Cache-Control": "no-cache"})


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
