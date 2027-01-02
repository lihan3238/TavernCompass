"""A community rehearsed: many sites and overlays with their real code, in one process, on a clock and a network that are made up.
Sites come, go, go back to backups and have wrong clocks; some lie; tiles rot. Then it grows calm, and what was
promised is looked at (docs/decentralization.md):

  - what a site took in is still there: in its own log, and wherever that log counts;
  - who follows whom has the same items of the same logs, whatever happened on the way;
  - no site that does nothing wrong is ever found at fault, and nothing raises what nobody expects.

  python3 tools/rehearse.py [--seeds 1-8] [--sites 9] [--days 5] [--places 10] [--every 4] [--say]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import shutil
import sqlite3
import sys
import tempfile
import time as real_time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "node")]

from taverncompass import share  # noqa: E402
from taverncompass.commons import chain, ed25519, logs, store, sync  # noqa: E402
from taverncompass.commons import items as it  # noqa: E402
from compassnode import db as node_db  # noqa: E402
from compassnode import peers as node_peers  # noqa: E402

HOUR, START = 3600, datetime(2027, 3, 1, tzinfo=timezone.utc).timestamp()


class Clock:
    """Stands for the modules `time` and, as `day`, `date`: everybody's own, with what is wrong with it."""

    def __init__(self):
        self.now, self.skew = START, 0.0

    def time(self):
        return self.now + self.skew

    def monotonic(self):
        return self.now

    @contextlib.contextmanager
    def of(self, skew: float):
        was, self.skew = self.skew, skew
        try:
            yield
        finally:
            self.skew = was


CLOCK = Clock()


class Day(date):
    @classmethod
    def today(cls):
        return cls.fromordinal(datetime.fromtimestamp(CLOCK.time(), timezone.utc).toordinal())


def signed_fast() -> None:
    """The same signatures from a fast library, each looked at once: the rehearsal is not about them."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    except ImportError:
        return
    seen: dict = {}

    def verify(key, message, sig):
        if (key, message, sig) not in seen:
            try:
                Ed25519PublicKey.from_public_bytes(key).verify(sig, message)
                seen[key, message, sig] = True
            except (InvalidSignature, ValueError):
                seen[key, message, sig] = False
        return seen[key, message, sig]
    ed25519.verify = verify
    ed25519.sign = lambda secret, message: Ed25519PrivateKey.from_private_bytes(secret).sign(message)


class Site:
    """A node: its database, its finder, its owner's choices, and what is wrong with it."""

    def __init__(self, world: "World", url: str, chosen, traces: str, liar: bool):
        self.world, self.url, self.chosen, self.traces, self.liar = world, url, list(chosen), traces, liar
        self.number = len(world.sites)
        self.path = world.dir / f"{self.number}.sqlite"
        self.online, self.back, self.skew, self.backup, self.waiting = True, 0.0, 0.0, None, []
        self.rotten = False
        self.open()

    def open(self) -> None:
        with CLOCK.of(self.skew):
            self.db = node_db.Db(self.path)
            self.db.traces = self.traces
            self.finder = node_peers.Finder(self.db, self.url)
            for url in self.chosen:
                self.db.add_peer(url)
            if self.db.key is not None and not self.db.alive(HOUR):
                self.db.doubt()

    def close(self) -> None:
        self.db.close()

    def save(self) -> None:
        self.backup = self.path.with_suffix(".backup")
        with contextlib.closing(sqlite3.connect(self.backup)) as to:
            self.db.db.backup(to)

    def restore(self) -> None:
        self.close()
        for end in ("-wal", "-shm"):
            Path(str(self.path) + end).unlink(missing_ok=True)
        shutil.copy(self.backup, self.path)
        self.open()

    def rot(self) -> None:
        """A tile's bytes go bad on the disk."""
        rows = self.db.db.execute("SELECT n, stream, data FROM tiles WHERE data IS NOT NULL").fetchall()
        if rows:
            n, stream, data = self.world.rng.choice(rows)
            others = set().union(*(s.kept() for s in self.world.sites.values() if s is not self and not s.liar))
            self.world.lost |= {(stream, it.line_id(x)) for x in it.unpack(data, stream) if not it.is_hole(x)} - others
            at = self.world.rng.randrange(len(data))
            with self.db.write():
                self.db.db.execute("UPDATE tiles SET data = ? WHERE n = ?", (data[:at] + bytes([data[at] ^ 255]) + data[at + 1:], n))
            self.rotten = True

    def kept(self) -> set[tuple[str, bytes]]:
        """(stream, id) of the items on its disk."""
        with contextlib.closing(sqlite3.connect(self.path)) as db:  # it may be away
            lines = [(stream, x) for (stream, x) in db.execute("SELECT stream, line FROM tail")]
            for stream, data in db.execute("SELECT stream, data FROM tiles WHERE data IS NOT NULL"):
                with contextlib.suppress(it.Rejected):
                    lines += [(stream, x) for x in it.unpack(data, stream)]
        return {(stream, it.line_id(x)) for stream, x in lines if not it.is_hole(x)}

    def take(self, stream: str, line: bytes) -> str:
        with CLOCK.of(self.skew):
            got, = self.db.append(stream, [line])
        if got == "new":
            self.world.keys[self.db.key] = None
            self.world.taken[stream, it.line_id(line)] = self, CLOCK.now
        return got

    def round(self) -> None:
        with CLOCK.of(self.skew):
            self.finder.round()
            if self.db.decide():
                self.db.alive()

    def answer(self, path: str, data: bytes | None) -> bytes | None:
        """As node/compassnode/app.py does."""
        path, _, query = path.partition("?")
        _, what, *at = path.removesuffix(".bin").split("/")
        with CLOCK.of(self.skew):
            if what == "node":
                if query:
                    self.finder.probed(query.partition("=")[2])
                return json.dumps(self.finder.about()).encode()
            if what == "push":
                return json.dumps({"results": [self.take(at[0], x) for x in it.unpack(data, at[0])]}).encode()
            if what == "announce":
                told = json.loads(data)
                head = told.get("head")
                if isinstance(head, dict) and head.get("key") == self.db.key is not None:
                    with contextlib.suppress(it.Rejected):
                        if not self.db.witness(chain.check_head(head)):
                            self.db.decide()
                return json.dumps(self.finder.announced(told.get("url"), told["peers"], lambda: True)).encode()
            key, stream, *at = at
            a, b = map(int, at[-1].split("-"))
            return self.db.links(key, stream, a, b) if what == "chain" else self.db.items(key, stream, int(at[0]), a, b)

    def lie(self, path: str, said: bytes | None) -> bytes | None:
        rng = self.world.rng
        if said is None or rng.random() < 0.5:
            return said
        if not path.startswith("/node"):
            at = rng.randrange(len(said) or 1)
            return rng.choice((None, b"", said[:at], said[:at] + bytes([rng.randrange(256)]) + said[at + 1:], rng.randbytes(rng.randrange(400)), said * 2))
        x = json.loads(said)
        odd = (None, -1, 1 << 70, "x", [], {}, [[]], "0" * 64, "https://a.test", True, 1.5)
        others = list(self.world.keys)
        for _ in range(rng.randrange(1, 4)):
            k = rng.choice([*x, "logs", "logs"])
            if k == "logs" and isinstance(x[k], list) and x[k] and rng.random() < 0.8:
                head = rng.choice(x[k])
                if isinstance(head, dict):
                    f = rng.choice(list(head))
                    if isinstance(head[f], list) and rng.random() < 0.7:
                        head[f][rng.randrange(len(head[f]))] = rng.choice((*odd, rng.randrange(1 << 41)))
                    else:
                        head[f] = rng.choice((*odd, *others))
            elif k in ("vouches", "was") and rng.random() < 0.8:
                x[k] = rng.sample(others, min(len(others), 5)) + [rng.choice(odd)]
            elif k == "key" and others:
                x[k] = rng.choice(others)
            elif k == "peers":
                x[k] = [f"https://nobody{rng.randrange(10 ** 6)}.test" for _ in range(100)] + [rng.choice(odd)]
            else:
                x[k] = rng.choice(odd)
        return json.dumps(x).encode()


class Line(sync.Peer):
    """A site asked over the network that is made up."""
    LINES = 1  # in the order they are asked
    world: "World"

    def _call(self, path, data=None, kind="", limit=sync.MAX_RESPONSE):
        w = self.world
        w.calls += 1
        site = w.sites.get(self.url)
        if site is None or not site.online or w.rng.random() < w.cut:
            raise OSError("no answer")
        out = site.answer(path, data)
        if site.liar:
            out = site.lie(path, out)
        if out is not None and len(out) > limit:
            raise sync.TooLarge("response too large")
        return out


class World:
    def __init__(self, seed: int, where: Path, say=False):
        self.rng, self.dir, self.say = random.Random(seed), where, say
        self.sites: dict[str, Site] = {}
        self.taken: dict[tuple, tuple[Site, float]] = {}  # (stream, id) of what a site said it took -> the site, and when
        self.lost: set[tuple] = set()  # what was in no backup when a site went back to one, or on no other disk when a tile rotted
        self.keys: dict[str, None] = {}  # of the logs there are
        self.faults, self.calls, self.cut, self.n = Counter(), 0, 0.02, 0
        self.overlays: list = []

    def day(self) -> str:
        return Day.today().isoformat()

    def item(self) -> tuple[str, bytes]:
        self.n += 1
        kind = self.rng.random()
        lobby = f"{self.n:016x}"
        if kind < 0.45:
            return "game", it.canonical({"v": 1, "build": "258741", "day": self.day(), "mode": "solo", "lobby": lobby, "hero": "TB_BaconShop_HERO_35",
                                         "place": self.rng.randrange(1, 9), "turns": 9, "comp": "", "tribes": [], "anomaly": None, "hero_options": [],
                                         "hero_locked": [], "tier_turns": {}, "picks": [], "final_board": [], "my_boards": {}, "lobby_heroes": [],
                                         "turn_log": []})
        if kind < 0.8:
            return "trace", it.canonical({"lobby": lobby, "trace": {"v": it.TRACE_FROM, "x": self.n}})
        text = f"作者：测试\n许可：CC0 1.0\n流派：机械圣盾{self.n}\n种族：机械\n核心：拔线机、偏折机器人、明光生成机\n"
        return "post", it.make_post(it.Identity.new(), "guide", text, self.day())


def patched():
    """The program on the clock of the rehearsal."""
    for m in (logs, chain, sync, store, node_db, node_peers, share, it):
        if hasattr(m, "time"):
            m.time = CLOCK
        if hasattr(m, "date"):
            m.date = Day
    signed_fast()
    did = sync.sync_with

    def sync_with(st, peer, streams=tuple(it.TILE)):
        w, site = Line.world, Line.world.sites.get(peer.url)
        try:
            return did(st, peer, streams)
        except OSError:
            raise
        except Exception as e:
            if site is not None and not site.liar:
                w.faults[f"an honest site{' with a rotten tile' if site.rotten else ''} was found at fault: {type(e).__name__}: {e}"[:160]] += 1
            elif not isinstance(e, (ValueError, KeyError, TypeError, AttributeError)):
                w.faults[f"a liar raised {type(e).__name__}: {e} at {traceback.extract_tb(e.__traceback__)[-1][:3]}"[:200]] += 1
            raise
    sync.sync_with = sync_with
    sync.Peer = Line


def play(seed: int, sites: int, days: int, say: bool, every=1, places=None, small=True) -> tuple[int, dict, Counter]:
    CLOCK.now, CLOCK.skew = START, 0.0
    random.seed(seed)
    ed25519.new_secret = lambda: random.randbytes(32)
    if places:
        sync.MAX_PEERS, logs.MAX_LOGS = places, places * 3 // 2
    if small:
        it.TILE.update(game=4, trace=2, post=4)
        sync.PAGE = chain.PAGE = 3
    with tempfile.TemporaryDirectory(dir="/dev/shm" if Path("/dev/shm").is_dir() else None) as d:
        w = Line.world = World(seed, Path(d), say)
        rng = w.rng
        hub = "https://hub.test"

        def join(liar=False):
            url = hub if not w.sites else f"https://site{len(w.sites)}.test"
            known = [u for u, s in w.sites.items() if not s.liar]
            chosen = {hub} - {url} | set(rng.sample(known, min(len(known), rng.randrange(3)))) if w.sites else set()
            w.sites[url] = Site(w, url, chosen, rng.choice(("keep", "keep", "keep", "relay")) if w.sites else "keep", liar)

        class Player:
            def __init__(self, i, nodes):
                self.nodes, self.path = nodes, Path(d) / f"o{i}"
                self.path.mkdir()
                self.store = store.OverlayStore(self.path / "commons.sqlite")
                self.sync = share.Sync(self.path, lambda: self.nodes, self.path / "s.json", lambda: True, self.path / "g", None, log=lambda m: None)
                self.sync.rng = rng
        join()
        for _ in range(3):
            join()
        for hour in range(days * 24 + 5 * 24):
            CLOCK.now += HOUR
            calm = hour >= days * 24
            if hour == days * 24:  # everybody is back, and stays
                w.cut = 0.0
                for s in w.sites.values():
                    s.skew = 0.0
                    if not s.online:
                        s.online = True
                        s.open()
            if not calm:
                if len(w.sites) < sites and rng.random() < sites / (days * 12):
                    join(liar=rng.random() < 0.2)
                if len(w.overlays) < sites // 2 and rng.random() < 0.2:
                    w.overlays.append(Player(len(w.overlays), rng.sample([u for u, s in w.sites.items() if not s.liar], rng.randrange(1, 3))))
            for s in list(w.sites.values()):
                if not calm and not s.liar:
                    if s.online and rng.random() < 0.01:
                        s.online, s.back = False, CLOCK.now + HOUR * rng.choice((1, 5, 30, 24 * 8))
                        s.close()
                    elif not s.online and CLOCK.now >= s.back:
                        s.online = True
                        s.open()
                    if s.online and rng.random() < 0.04:
                        s.save()
                    if s.online and s.backup and rng.random() < 0.004:
                        had = {k for k in w.taken if w.taken[k][0] is s}
                        s.restore()
                        w.lost |= had - s.kept()
                        w.faults["(went back to a backup)"] += 1
                    if s.online and rng.random() < 0.004:
                        s.skew = rng.choice((0, 0, 3 * HOUR, -5 * HOUR, 20 * HOUR, 4 * 86400, -3 * 86400))
                    if s.online and rng.random() < 0.001:
                        s.rot()
                if not s.online:
                    continue
                if not s.liar and (not calm or hour < (days + 1) * 24):
                    s.waiting += [w.item() for _ in range(rng.randrange(3))]
                    s.waiting = [x for x in s.waiting if s.take(*x) == "later"]
                if (hour + s.number) % every:
                    continue
                try:
                    s.round()
                except Exception as e:
                    w.faults[f"round: {type(e).__name__}: {e} at {traceback.extract_tb(e.__traceback__)[-1][:3]}"[:200]] += 1
            for p in w.overlays:
                if not calm and rng.random() < 0.3:
                    p.store.send(*next(x for x in iter(w.item, None) if x[0] != "post"))
                if calm or rng.random() < 0.7:
                    try:
                        p.sync.exchange(p.store, CLOCK.now)
                        p.store.prune()
                        for _ in range(3):
                            p.sync._next.clear()
                            p.sync.deliver(p.store, CLOCK.now)
                    except Exception as e:
                        w.faults[f"overlay: {type(e).__name__}: {e} at {traceback.extract_tb(e.__traceback__)[-1][:3]}"[:200]] += 1
        return seed, look(w), w.faults


def holdings(st, key: str, stream: str, given: bool = False) -> set[bytes]:
    """What a store has of a stream of a log; `given`: that it can give to others (not a part of a tile full since)."""
    log = st._find(key)
    out = set()
    for tile, data in st.db.execute("SELECT tile, data FROM tiles WHERE log = ? AND stream = ? AND data IS NOT NULL", (log, stream)):
        try:
            out |= {it.line_id(x) for x in it.unpack(data, stream) if not it.is_hole(x)}
        except it.Rejected:
            pass
    full = (st.full_tiles(key, stream) or (0,))[0] if given else 0
    return out | {it.line_id(x) for (x,) in st.db.execute("SELECT line FROM tail WHERE log = ? AND stream = ? AND tile >= ?", (log, stream, full))
                  if not it.is_hole(x)}


def look(w: World) -> dict:
    """What was promised, and how it stands."""
    out = Counter()
    honest = [s for s in w.sites.values() if not s.liar]
    keys = {s.db.key: s for s in honest if s.db.key}
    now, keys = set(keys), keys | {k: s for s in honest for k in s.db.former()}
    held = {(s.url, k, stream): holdings(s.db, k, stream) for s in honest for k in keys for stream in it.TILE}
    union = {(k, stream): set().union(*(held[s.url, k, stream] for s in honest)) for k in keys for stream in it.TILE}
    for s in honest:
        out["sites"] += 1
        out["logs of others it does not follow at all"] += sum(not s.db.carries(k) for k in now)
        out["logs of which a site has less than half the games"] += sum(2 * len(held[s.url, k, "game"]) < len(union[k, "game"]) for k in now) if len(honest) > 20 else 0
        for k in keys.keys() & s.db.vouched():
            for stream in it.TILE:
                if stream == "trace" and s.traces != "keep":
                    continue
                if gap := union[k, stream] - held[s.url, k, stream]:
                    given = set().union(*(holdings(x.db, k, stream, True) for x in honest))
                    out["items lacking of logs that count"] += len(gap & given)
                    out["items lacking of which nobody has the whole tile"] += len(gap - given)
                    if w.say:
                        print(f"   {s.url} lacks {len(gap)} {stream} of {keys[k].url} ({k[:6]}){' rotten' if s.rotten else ''}"
                              f"{' chosen' if keys[k].url in s.chosen else ''}{' own' if keys[k] is s else ''}"
                              f"{' former' if k != keys[k].db.key else ''}, which are at"
                              f" {[(x.url, len(gap & held[x.url, k, stream]), len(gap & holdings(x.db, k, stream, True))) for x in honest if gap & held[x.url, k, stream]]} peers {[(p['url'][8:-5], p['error']) for p in s.db.peers() if p['error']]}")
    everywhere = {stream: set().union(*(union[k, stream] for k in keys)) for stream in it.TILE}
    for (stream, i), (s, at) in w.taken.items():
        if s.liar:
            continue
        out["taken in"] += 1
        if i not in everywhere[stream]:
            old = stream == "trace" and s.traces == "relay" and at < CLOCK.now - (node_db.RELAY_DAYS - 1) * 86400
            out["gone, with no copy" if (stream, i) in w.lost else "traces past the days their site keeps them" if old else "gone for good"] += 1
        elif not any(i in held[s.url, k, stream] for k in [s.db.key, *s.db.former()] if k):
            out["not in the log of who took it"] += 1
    if (hub := honest[0]).db.key and len(honest) > 20:
        out["of them unknown to the hub"] = sum(not hub.db.carries(k) for k in now)
        out["of whose games the hub has less than half"] = sum(2 * len(held[hub.url, k, "game"]) < len(union[k, "game"]) for k in now)
    for p in w.overlays:
        out["overlays"] += 1
        out["waiting in an outbox"] += p.store.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
        for u in p.nodes:
            s = w.sites[u]
            for stream in ("game", "post"):
                out["items an overlay lacks"] += len(held[u, s.db.key, stream] - holdings(p.store, s.db.key, stream)) if s.db.key else 0
    return out


def main() -> None:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--seeds", default="1-8")
    a.add_argument("--sites", type=int, default=9)
    a.add_argument("--days", type=int, default=5)
    a.add_argument("--places", type=int, help="how many nodes one follows that it found, and how many of their logs it keeps")
    a.add_argument("--every", type=int, default=1, help="hours between two rounds of a site")
    a.add_argument("--jobs", type=int, default=4)
    a.add_argument("--say", action="store_true", help="name what is lacking, and where")
    args = a.parse_args()
    if os.environ.get("PYTHONHASHSEED") != "0":  # sets in the same order each time: a rehearsal can be looked at again
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, "PYTHONHASHSEED": "0"})
    first, _, last = args.seeds.partition("-")
    seeds, total, faults, t = range(int(first), int(last or first) + 1), Counter(), Counter(), real_time.time()
    with ProcessPoolExecutor(min(args.jobs, len(seeds)), initializer=patched) as pool:
        for seed, out, wrong in pool.map(play, seeds, *([x] * len(seeds) for x in (args.sites, args.days, args.say, args.every, args.places))):
            total.update(out)
            faults.update(wrong)
            print(seed, {k: v for k, v in out.items() if v}, flush=True)
    print(f"\n{len(seeds)} rehearsals, {real_time.time() - t:.0f} s")
    for k, v in total.items():
        print(f"{v:8} {k}")
    for k, v in faults.most_common(20):
        print(f"{v:8} {k}")


if __name__ == "__main__":
    main()
