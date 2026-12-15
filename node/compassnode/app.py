"""A TavernCompass community node: a copy of the commons (signed games, guides, likes) that
overlays and other nodes sync with, pages for the statistics and the guides people publish and
improve (docs/protocol.md).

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

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from taverncompass import cards
from taverncompass.commons import items as it
from taverncompass.commons.sync import USER_AGENT, sync_with
from taverncompass.events import RACE_ZH
from taverncompass.guides import parse
from taverncompass.guides import split as split_guides

from .db import Db, Rejected

DB_PATH = os.environ.get("COMPASSNODE_DB", "compassnode.sqlite")
NAME = os.environ.get("COMPASSNODE_NAME", "酒馆罗盘社区")
PEERS = [u.strip() for u in os.environ.get("COMPASSNODE_PEERS", "").split(",") if u.strip()]
PULL_EVERY = 600  # seconds between rounds of copying from peers
PER_ADDRESS_DAY = {"push": 5000, "guide": 10, "like": 300}  # per sender address per day (counted in memory only)
COOKIE = "tckey"
LICENSES = ("CC0 1.0", "CC BY 4.0", "CC BY-SA 4.0")
MAX_IDS = 500

app = FastAPI(title=NAME, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=2000)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals.update(race_zh=lambda r: RACE_ZH.get(r, r), hero_name=lambda c: cards.name_of(c) or c,
                             tier=lambda n: cards.tier_by_name().get(n, 0), site=NAME, short_key=it.short_key,
                             by_tier=lambda names: sorted(names, key=lambda n: (cards.tier_by_name().get(n, 9), n)))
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
        raise HTTPException(429, "今天从这个地址发得太多了")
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


# --- pages --------------------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def home(request: Request, sort: str = "avg_place"):
    s = db.stats_file()
    rows = sorted(((c, v) for c, v in s["heroes"].items() if v.get("games")),
                  key=lambda cv: (-cv[1].get("games", 0)) if sort == "games" else (cv[1].get("avg_place") or 9))
    return templates.TemplateResponse(request, "home.html", {
        "stats": s, "rows": rows, "totals": db.totals(), "sort": sort, "guides": db.best_versions()[:6]})


SORTS = {"rank": "综合", "new": "最新", "likes": "点赞", "games": "成型对局"}


@app.get("/guides", response_class=HTMLResponse)
def guide_list(request: Request, tribe: str = "", sort: str = "rank", q: str = "", all: int = 0):
    guides = db.guides() if all else db.best_versions()
    tribes = sorted({t for g in guides for t in g["tribes"]})
    if tribe == "NONE":
        guides = [g for g in guides if not g["tribes"]]
    elif tribe:
        guides = [g for g in guides if tribe in g["tribes"]]
    if q:
        guides = [g for g in guides if q in g["name"] or q in g["author"] or any(q in n for n in g["core"] + g["extra"])]
    if sort == "new":
        guides = sorted(guides, key=lambda g: -g["seq"])
    elif sort == "likes":
        guides = sorted(guides, key=lambda g: (-g["likes"], -g["seq"]))
    elif sort == "games":
        guides = sorted(guides, key=lambda g: (-g["games"], -g["seq"]))
    return templates.TemplateResponse(request, "guides.html", {
        "guides": guides, "tribe": tribe, "tribes": tribes, "sort": sort, "sorts": SORTS, "q": q, "all": all})


def _guide(gid: str) -> dict:
    g = next((g for g in db.guides() if g["id"] == gid), None) if it.is_hex(gid, 12) else None
    if g is None:
        raise HTTPException(404, "没有这篇攻略")
    return g


def _form(request: Request, error="", author="", text="", license=LICENSES[0], status=200):
    return templates.TemplateResponse(request, "new.html", {
        "error": error, "author": author, "text": text, "license": license, "licenses": LICENSES,
        "pool": sorted(cards.tier_by_name(), key=lambda n: (cards.tier_by_name()[n], n))}, status_code=status)


@app.get("/guides/new", response_class=HTMLResponse)
def guide_form(request: Request, base: str = ""):
    """A blank form, or one holding a guide to improve: its text minus its author and license lines
    (the reviser writes their own), with "基于：" naming it."""
    if not base:
        return _form(request)
    g = _guide(base)
    keep = [line for line in split_guides(db.guide_text(base))[0].splitlines()
            if not line.lstrip().startswith(("作者", "许可", "基于", "来源"))]
    return _form(request, text="\n".join(keep) + f"\n基于：{g['id']}\n")


@app.post("/guides", response_class=HTMLResponse)
def guide_create(request: Request, author: str = Form(""), text: str = Form(""), license: str = Form(LICENSES[0]),
                 agree: str = Form("")):
    ident, new = _visitor(request)
    try:
        if agree != "yes":
            raise Rejected("请确认这是你自己写的（改进别人的攻略时，原攻略的许可要允许修改），并同意按所选许可公开")
        if license not in LICENSES:
            raise Rejected("请从列表里选许可")
        it.check_guide(it.with_header(text, author, license))
        _spend(request, "guide")
        gid = db.publish_guide(ident, author, text, license)
    except Rejected as e:
        return _with_cookie(_form(request, str(e), author, text, license, status=422), ident, new)
    return _with_cookie(RedirectResponse(f"/guides/{gid}", status_code=303), ident, new)


@app.get("/guides/{gid}.txt", response_class=PlainTextResponse)
def guide_text(gid: str):
    _guide(gid)
    return PlainTextResponse(db.guide_text(gid), headers={
        "Content-Disposition": f"attachment; filename=guide-{gid}.txt"}, media_type="text/plain; charset=utf-8")


@app.get("/guides/{gid}", response_class=HTMLResponse)
def guide_page(request: Request, gid: str):
    g = _guide(gid)
    ident, new = _visitor(request)
    line = [x for x in db.guides() if x["root"] == g["root"]]
    c = parse(db.guide_text(gid))[0]
    return templates.TemplateResponse(request, "guide.html", {
        "g": g, "c": c, "text": db.guide_text(gid), "liked": not new and db.liked(gid, ident.public), "line": line,
        "parent": next((x for x in db.guides() if x["id"] == g["parent"]), None)})


@app.post("/guides/{gid}/like")
def guide_like(request: Request, gid: str):
    _guide(gid)
    ident, new = _visitor(request)
    _spend(request, "like")
    db.like(ident, gid)
    return _with_cookie(RedirectResponse(f"/guides/{gid}", status_code=303), ident, new)


@app.post("/api/v2/check")
async def api_check(request: Request):
    """The publish form's live check: what the text parses to, what is wrong, how complete it is
    (the completeness only guides the author; nothing requires it)."""
    body = await request.json()
    text = str(body.get("text", ""))
    full = it.with_header(text, str(body.get("author", "")), str(body.get("license", "")))
    error = ""
    try:
        it.check_guide(full)
    except Rejected as e:
        error = str(e)
    comps = parse(full)
    if not comps:
        return {"error": error or "还没有“流派：”开头的一行", "completeness": 0, "hints": ["先写“流派：名称”"]}
    c = comps[0]
    tiers = cards.tier_by_name()
    parts = [(len(c.core) >= 3, 30, "核心卡写 3 张以上"), (len(c.tips) >= 40, 25, "要点写写怎么运营（40 字以上）"),
             (bool(c.timing), 15, "写成型时机，比如“6 本，第 9 回合前后”"), (bool(c.heroes), 15, "写适合的英雄"),
             (bool(c.extra), 15, "写辅助卡（过渡或加分的）")]
    return {"error": error, "name": c.name, "tribes": [RACE_ZH.get(t, t) for t in c.tribes],
            "core": [(n, tiers.get(n, 0)) for n in c.core], "extra": [(n, tiers.get(n, 0)) for n in c.extra],
            "heroes": [cards.name_of(h) for h in c.heroes], "unknown": c.unknown,
            "completeness": sum(w for ok, w, _ in parts if ok), "hints": [h for ok, _, h in parts if not ok]}


@app.get("/cards", response_class=HTMLResponse)
def card_list(request: Request, tier: int = 0):
    rows, boards, builds = db.card_usage()
    if tier:
        rows = [r for r in rows if r["tier"] == tier]
    return templates.TemplateResponse(request, "cards.html", {
        "rows": rows, "boards": boards, "builds": builds, "tier_sel": tier})


@app.get("/cards/{name}", response_class=HTMLResponse)
def card_page(request: Request, name: str):
    if name not in cards.tier_by_name():
        raise HTTPException(404, "卡池里没有这张卡")
    rows, _, _ = db.card_usage()
    return templates.TemplateResponse(request, "card.html", {
        "name": name, "u": next((r for r in rows if r["name"] == name), None), "together": db.card_together(name),
        "guides": [g for g in db.best_versions() if name in g["core"] or name in g["extra"]]})


@app.get("/nodes", response_class=HTMLResponse)
def nodes_page(request: Request):
    return templates.TemplateResponse(request, "nodes.html", {"totals": db.totals(), "peers": db.peers()})
