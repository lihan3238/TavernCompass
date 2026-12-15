"""Community nodes: anonymous game records sent to them, and the statistics and guides they give back.

Nothing is sent unless config.json lists nodes and the player turned uploading on (right-click
menu). A record holds no player name, account id or time of day: see `game_record`. Nodes copy
each other's data (docs/protocol.md), so one answering node is enough: the first in the list
that answers serves each call.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

RECORD_VERSION = 1
LOBBY_SALT = "taverncompass-lobby-v1:"  # same for everyone: records of one lobby share an id
USER_AGENT = "TavernCompass/1"
GUIDE_FILE = re.compile(r"^[0-9a-f]{12}$")  # community guides are saved as <comp id>.txt
SETTLE = 900  # seconds after a game ends before it is sent without a rating (HDT was not running)
UPLOAD_EVERY = 60
STATS_EVERY = 3600  # community stats and guides


def lobby_id(seed: str) -> str:
    return hashlib.sha256((LOBBY_SALT + seed).encode()).hexdigest()[:16]


def rating_band(rating: int | None) -> int | None:
    return None if rating is None else rating // 1000 * 1000


def game_record(row) -> dict:
    """The anonymous record of one stored game (a sqlite3.Row of the games table)."""
    def j(key, default):
        v = row[key]
        return json.loads(v) if v else default

    game_type = row["game_type"]
    return {
        "v": RECORD_VERSION,
        "build": row["build"] or "",
        "day": datetime.fromtimestamp(row["started_at"]).strftime("%Y-%m-%d"),
        "mode": "duos" if game_type.startswith("GT_BATTLEGROUNDS_DUO") else "solo",
        "lobby": lobby_id(row["seed"]),
        "rating_band": rating_band(row["rating_before"]),
        "tribes": j("races", []),
        "anomaly": row["anomaly_dbf"],
        "hero": row["hero_card"],
        "hero_options": j("hero_options", []),
        "hero_locked": j("hero_locked", []),
        "place": row["placement"],
        "turns": row["turns"],
        "tier_turns": j("tier_turns", {}),
        "picks": [{k: o.get(k) for k in ("turn", "category", "source", "options", "picked")} for o in j("offers", [])],
        "final_board": j("final_board", []),
        "comp": row["comp"] or "",
        "lobby_heroes": [{k: o.get(k) for k in ("hero", "place", "tier", "triples", "dead_turn")} for o in j("lobby", [])],
        "turn_log": [{k: t.get(k) for k in ("turn", "tier", "gold", "unspent", "rerolls", "freezes", "result", "taken",
                                            "dealt", "health")} for t in j("turn_log", [])],
    }


class Client:
    """Minimal JSON-over-HTTP(S) client for one node; its upload token is kept per node URL."""

    def __init__(self, base_url: str, tokens_path: Path, timeout: float = 15):
        self.base = base_url.rstrip("/")
        self.tokens_path = Path(tokens_path)
        self.timeout = timeout

    def _call(self, method: str, path: str, body=None, token: str | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("User-Agent", USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"null")

    def token(self) -> str:
        """This installation's upload token on this node: made by the node on first use."""
        try:
            tokens = json.loads(self.tokens_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tokens = {}
        if tokens.get(self.base):
            return tokens[self.base]
        tokens[self.base] = self._call("POST", "/api/v1/register", {})["token"]
        tmp = self.tokens_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tokens, indent=1), encoding="utf-8")
        os.replace(tmp, self.tokens_path)
        return tokens[self.base]

    def upload(self, record: dict) -> dict:
        return self._call("POST", "/api/v1/games", record, token=self.token())

    def hero_stats(self) -> dict:
        return self._call("GET", "/api/v1/stats/heroes")

    def guides(self) -> list:
        return self._call("GET", "/api/v1/guides")["guides"]


class Nodes:
    """Several nodes, in the player's order: each call goes to the first that answers. A node that
    answers with a refusal (4xx) has answered: the next one is not asked."""

    def __init__(self, urls, tokens_path: Path, timeout: float = 15):
        self.clients = [Client(u, tokens_path, timeout) for u in urls]

    def _first(self, call):
        error = None
        for c in self.clients:
            try:
                return call(c)
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise
                error = e
            except (OSError, ValueError) as e:  # unreachable, timed out, not JSON
                error = e
        raise error or OSError("no node configured")

    def upload(self, record: dict) -> dict:
        return self._first(lambda c: c.upload(record))

    def hero_stats(self) -> dict:
        return self._first(lambda c: c.hero_stats())

    def guides(self) -> list:
        return self._first(lambda c: c.guides())


class Sync(threading.Thread):
    """Background thread: sends settled games, refreshes the community stats file."""

    def __init__(self, db_path: Path, client: Nodes | Client, stats_path: Path, enabled, guides_dir: Path | None = None,
                 log=print):
        super().__init__(daemon=True, name="taverncompass-sync")
        self.db_path, self.client, self.stats_path = Path(db_path), client, Path(stats_path)
        self.guides_dir = Path(guides_dir) if guides_dir else None  # community guides land here, one file each
        self.enabled = enabled  # () -> bool: re-read each round (the menu can switch it)
        self.log = log
        self.status = ""  # last outcome, for the panel
        self._stats_at = 0.0

    def run(self):
        from .store import Store
        store = Store(self.db_path)  # its own connection: sqlite3 objects stay in their thread
        while True:
            try:
                self.round(store)
            except Exception as e:  # never let the thread die; try again next round
                self.status = f"同步出错：{type(e).__name__}"
                self.log(f"sync: {e!r}")
            time.sleep(UPLOAD_EVERY)

    def round(self, store, now: float | None = None):
        now = time.time() if now is None else now
        if self.enabled():
            sent = 0
            for row in store.unshared(now - SETTLE):
                try:
                    self.client.upload(game_record(row))
                except urllib.error.HTTPError as e:
                    if e.code not in (400, 409, 422):  # rejected records are not retried
                        raise
                store.set_shared(row["seed"], now)
                sent += 1
            if sent:
                self.status = f"已上传 {sent} 局"
        if now - self._stats_at > STATS_EVERY:
            stats = self.client.hero_stats()
            if isinstance(stats, dict) and isinstance(stats.get("heroes"), dict):
                tmp = self.stats_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.stats_path)
            if self.guides_dir is not None:
                self.save_guides(self.client.guides())
            self._stats_at = now

    def save_guides(self, guides: list) -> None:
        """Mirror the nodes' current guides as <comp id>.txt; files of guides no longer listed go."""
        self.guides_dir.mkdir(parents=True, exist_ok=True)
        keep = set()
        for g in guides:
            if not isinstance(g, dict) or not GUIDE_FILE.match(str(g.get("id"))) or not isinstance(g.get("text"), str):
                continue
            p = self.guides_dir / f"{g['id']}.txt"
            keep.add(p.name)
            try:
                if p.read_text(encoding="utf-8-sig") == g["text"]:
                    continue
            except OSError:
                pass
            p.write_text(g["text"], encoding="utf-8")
        for p in self.guides_dir.glob("*.txt"):
            if p.name not in keep and GUIDE_FILE.match(p.stem):
                p.unlink()
