"""Items: the units of community data (docs/protocol.md). An item is one line of canonical JSON, and its id is
the SHA-256 of that line. There are three streams of them:

    game    the anonymous record of a game (taverncompass.share.game_record)
    trace   {"lobby", "trace"}: a game's decisions, for training
    post    {"v", "kind", "author", "day", "body", "sig"}: what someone says under a key of their own: a guide, a like of
            one, or taking back one's own guide

Games and traces carry no signature: nobody stands behind them but the node that took them in, whose signed log (chain.py)
fixes what it took. A post is signed by its author's key, so nobody else can speak for them.

Items are kept and sent packed, many together (pack). An item a store does not pass on (a guide taken back, one the node's
owner hides) leaves its id in its place, a hole, so what it is part of still hashes the same.
"""
from __future__ import annotations

import hashlib
import json
import lzma
from dataclasses import dataclass
from datetime import date, timedelta

from .. import cards
from ..guides import ID, SHORT, Comp, parse as parse_guide
from ..i18n import listed, t
from . import ed25519

VERSION = 3  # of a post
TILE = {"game": 256, "trace": 64, "post": 256}  # the streams, and how many items of each make a tile (chain.py)
KINDS = ("guide", "like", "retract")  # of posts
MAX_LINE = {"game": 32 * 1024, "trace": 1024 * 1024, "post": 10 * 1024}  # bytes of an item
MAX_GUIDE = 8 * 1024 - 64
MAX_CORE = 12  # core cards of a guide: rating one takes every choice of three of them
MAX_INT = 1 << 40  # no number of a game is larger
FIRST_DAY = date(2024, 1, 1)
TRACE_FROM = 22  # the oldest trace format that can still be read (ai/tcai/oldtraces.py)
SIGNED = b"taverncompass-post:"  # before a post's bytes: a signature under a post is no signature under a head
# What items are packed with. To unpack them only the filter and the size of its dictionary must be known: these are part of
# the format, and a change needs a new API version (sync.API).
LZMA = [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": 1 << 23, "pb": 0, "nice_len": 273}]
QUICK = [{"id": lzma.FILTER_LZMA2, "preset": 2, "dict_size": 1 << 23, "pb": 0}]  # ten times as fast, a third larger


class Rejected(ValueError):
    """An item breaks a rule; the message says which (in Chinese when a person sees it)."""


def canonical(obj) -> bytes:
    """The one way to write it. ValueError for what no browser would read back: NaN, half a surrogate pair."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def is_hex(s, n: int) -> bool:
    return isinstance(s, str) and len(s) == n and all(c in "0123456789abcdef" for c in s)


@dataclass
class Identity:
    """A key pair: who signs. The secret never leaves the machine (or the visitor's cookie)."""
    secret: bytes

    @property
    def public(self) -> str:
        return ed25519.public_key(self.secret).hex()

    @classmethod
    def new(cls) -> "Identity":
        return cls(ed25519.new_secret())

    @classmethod
    def from_hex(cls, secret_hex: str) -> "Identity":
        if not is_hex(secret_hex, 64):
            raise ValueError("a secret key is 64 hex digits")
        return cls(bytes.fromhex(secret_hex))


def short_key(public_hex: str) -> str:
    """How a key is shown next to a name: its first 8 hex digits."""
    return public_hex[:8]


def line_id(line: bytes) -> bytes:
    """An item's id; of a hole, the one it holds."""
    return bytes.fromhex(line.decode()) if is_hole(line) else hashlib.sha256(line).digest()


def is_hole(line: bytes) -> bool:
    return len(line) == 64 and line[:1] != b"{"


def pack(lines, how=LZMA) -> bytes:
    """Items (or holes) as they are kept and sent; QUICK for what is packed anew each time it is asked for."""
    return lzma.compress(b"\n".join(lines), format=lzma.FORMAT_RAW, filters=how)


def unpack(data: bytes, stream: str, most: int | None = None, size: int | None = None) -> list[bytes]:
    """The items packed in `data`, at most `most` (a tile's, when not given), each no longer than its stream allows, and
    all of them no longer than `size`."""
    most = most or TILE[stream]
    z = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=LZMA)
    try:
        raw = z.decompress(data, min(size or 1 << 40, most * (MAX_LINE[stream] + 1)))
    except (lzma.LZMAError, EOFError):
        raise Rejected("not packed items") from None
    lines = raw.split(b"\n") if raw else []
    if not z.eof or len(lines) > most or any(len(x) > MAX_LINE[stream] or is_hole(x) and not is_hex(x.decode("latin-1"), 64) for x in lines):
        raise Rejected("not packed items")
    return lines


def _no_number(name: str):
    raise ValueError(name)


def read(line: bytes, logged: bool = False) -> dict:
    """The JSON object in a line, which must be written the canonical way: one item has one id. `logged`: it is in a log,
    where its id stands already; then only what could not be written out again is refused."""
    try:
        x = json.loads(line.decode("utf-8"), parse_constant=_no_number)  # of bytes json would take half a surrogate pair
        if isinstance(x, dict) and (logged and b"\\u" not in line or canonical(x) == line):
            return x
    except (ValueError, RecursionError):
        pass
    raise Rejected("not an item")


# --- posts ---------------------------------------------------------------------------------------
@dataclass
class Post:
    kind: str
    author: str
    day: str
    body: str  # a guide's text; the comp id a like or a retract is for
    subject: str  # the comp id it is about: of one author a store shows one post of a kind and subject


def make_post(ident: Identity, kind: str, body: str, day: str | None = None) -> bytes:
    """A signed post, as a line."""
    post = {"v": VERSION, "kind": kind, "author": ident.public, "day": day or date.today().isoformat(), "body": body}
    if kind == "guide":
        check_guide(body)
    return canonical(post | {"sig": ed25519.sign(ident.secret, SIGNED + canonical(post)).hex()})


def read_post(line: bytes, signed: bool = True) -> Post:
    """What a post says, when its shape is right (`signed`: and its signature). A guide's card names are the business of
    the node that takes it (check): another store's card table may be older or newer."""
    x = read(line)
    if set(x) != {"v", "kind", "author", "day", "body", "sig"} or x["v"] != VERSION or x["kind"] not in KINDS:
        raise Rejected("unknown post")
    if not is_hex(x["author"], 64) or not is_hex(x["sig"], 128) or not isinstance(x["body"], str):
        raise Rejected("bad author, signature or body")
    _check_day(x["day"])
    if signed and not ed25519.verify(bytes.fromhex(x["author"]), SIGNED + canonical({k: v for k, v in x.items() if k != "sig"}),
                                     bytes.fromhex(x["sig"])):
        raise Rejected("bad signature")
    return Post(x["kind"], x["author"], x["day"], x["body"], _subject(x["kind"], x["body"]))


def _subject(kind: str, body: str) -> str:
    if kind == "guide":
        comps = parse_guide(body)
        if len(comps) != 1 or len(comps[0].core) > MAX_CORE:
            raise Rejected("bad guide")
        return comps[0].id
    if not is_hex(body, ID):  # whole: two guides may begin alike
        raise Rejected("bad " + kind)
    return body


def tomorrow() -> str:
    """The last day anything can be of: somewhere it has begun."""
    return (date.today() + timedelta(days=1)).isoformat()


def is_day(day) -> bool:
    """A date up to tomorrow, as we write it (fromisoformat reads other forms too, which do not sort)."""
    try:
        return isinstance(day, str) and FIRST_DAY.isoformat() <= day <= tomorrow() and date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def _check_day(day) -> None:
    if not is_day(day):
        raise Rejected("bad day")


# --- games and traces ------------------------------------------------------------------------------
def check(stream: str, line: bytes, day: str | None = None) -> None:
    """What a node asks of an item before it takes it into its log, on `day`. The stores that copy the log only check its
    hashes: what an item says is checked again by whoever reads it (check_record, the trainer)."""
    if len(line) > MAX_LINE[stream]:
        raise Rejected("too large")
    if stream == "post":
        post = read_post(line)
        if day and abs((date.fromisoformat(post.day) - date.fromisoformat(day)).days) > 1:
            raise Rejected("bad day")
        if post.kind == "guide":
            check_guide(post.body)
    elif stream == "game":
        r = read(line)
        check_record(r)
        if not r.keys() <= RECORD.keys() | HEAD or not all(_only(r[k], shape) for k, shape in RECORD.items()):
            raise Rejected("a field no record has")  # it would be public for good: what may tell a player apart is asked first
    else:
        # Only the frame: the trace's own format (taverncompass.trace) has its own version and is read by the
        # trainer, so it can change without changing what is valid here.
        x = read(line)
        trace = x.get("trace")
        if set(x) != {"lobby", "trace"} or not is_hex(x["lobby"], 16) or not isinstance(trace, dict) \
                or type(trace.get("v")) is not int or trace["v"] < TRACE_FROM:
            raise Rejected("bad trace")


HEAD = {"v", "build", "day", "mode", "lobby", "hero", "place"}  # the fields of a game record that check_record asks one by one
BOARDS = {"#": [str]}  # card ids by turn
RECORD = {  # what each field of a game record holds: [of these], {"#": of these, by turn}, {field: ..}, or one value, perhaps not known
    "tribes": [str], "anomaly": int, "hero_options": [str], "hero_locked": [str], "turns": int, "tier_turns": {"#": int}, "comp": str,
    "picks": [{"turn": int, "category": str, "source": str, "options": [str], "picked": [str]}],
    "final_board": [(str, int, int)], "my_boards": BOARDS,
    "lobby_heroes": [{"hero": str, "place": int, "tier": int, "triples": int, "dead_turn": int, "boards": BOARDS}],
    "turn_log": [dict.fromkeys(("turn", "tier", "gold", "unspent", "rerolls", "freezes", "taken", "dealt", "health"), int) | {"result": str}],
}


def _all_fit(values, shape) -> bool:
    if shape is str:  # most of a record: a look at each value would take ten times as long
        return {str, type(None)}.issuperset(map(type, values))
    return all(_fits(v, shape) for v in values)


def _fits(x, shape) -> bool:
    if type(shape) is list:
        return type(x) is list and _all_fit(x, shape[0])
    if type(shape) is tuple:
        return type(x) is list and len(x) == len(shape) and all(map(_fits, x, shape))
    if type(shape) is dict:
        if type(x) is not dict:
            return False
        if "#" in shape:
            return (not x or (keys := "".join(x)).isascii() and keys.isdigit() and 0 < min(map(len, x)) and max(map(len, x)) < 4) \
                and _all_fit(x.values(), shape["#"])
        return all(k in x and _fits(x[k], s) for k, s in shape.items())
    return x is None or type(x) is shape and (shape is str or -MAX_INT < x < MAX_INT)


def _only(x, shape) -> bool:
    """Whether a value that fits its shape has no field besides."""
    if type(shape) is list:
        return type(shape[0]) is not dict or all(_only(v, shape[0]) for v in x)
    return type(shape) is not dict or "#" in shape or x.keys() == shape.keys()


def is_hero(card_id: str) -> bool:
    row = cards._table()[0].get(card_id)
    return bool(row) and row.get("type") == "HERO"


def check_record(r: dict, fields=tuple(RECORD)) -> None:
    """A game record (taverncompass.share.game_record): every field that the statistics read is what they take it for, or one
    record would stop those of every node and overlay that holds it. Whether the hero is one is asked when it is read
    (is_hero): a node of an older card table still takes the game. `fields`: for a reader that reads only these."""
    build, mode = r.get("build"), r.get("mode")
    if r.get("v") != 1 or not isinstance(build, str) or not build.isascii() or not build.isdigit() or len(build) > 9 or mode not in ("solo", "duos"):
        raise Rejected("bad record version, build or mode")
    _check_day(r.get("day"))
    lobby, hero, place = r.get("lobby"), r.get("hero"), r.get("place")
    if not is_hex(lobby, 16):
        raise Rejected("bad lobby id")
    if not isinstance(hero, str) or not hero or len(hero) > 60:
        raise Rejected("bad hero")
    top = 4 if mode == "duos" else 8
    if not isinstance(place, int) or isinstance(place, bool) or not 1 <= place <= top:
        raise Rejected("bad place")
    for key in fields:
        if key not in r or not _fits(r[key], RECORD[key]):
            raise Rejected(f"bad {key}")
    if any(o is None for key in ("hero_options", "hero_locked") for o in r[key]) or len(r["hero_options"]) > 8:
        raise Rejected("bad hero options")
    if len(r["lobby_heroes"]) > 7:
        raise Rejected("bad lobby")


def seat(line: bytes) -> tuple[bytes, dict] | None:
    """A game record, and an id of whose record of which game it is: the same for every copy of it, however it was written."""
    try:
        r = read(line, logged=True)
        return hashlib.sha256(canonical(["seat", r["lobby"], r["hero"]])).digest(), r
    except (Rejected, KeyError):
        return None


def within(new, old) -> bool:
    """Whether `old` says all that `new` says: nothing in it is different, and what it has beyond that is no matter."""
    if isinstance(new, dict):
        return isinstance(old, dict) and all(k in old and within(x, old[k]) for k, x in new.items())
    if isinstance(new, list) and new:
        return isinstance(old, list) and len(new) == len(old) and all(map(within, new, old))
    return new in (None, [], old)


def check_guide(text) -> Comp:
    """One comp, signed with an author name and a license, every card name known."""
    if not isinstance(text, str):
        raise Rejected("bad guide")
    if len(text.encode("utf-8", "replace")) > MAX_GUIDE:
        raise Rejected(t("攻略太长：最多 8 KB，约 2700 个汉字"))
    comps = parse_guide(text)
    if len(comps) != 1:
        raise Rejected(t("一篇只能写一个流派（以“流派：”开头）"))
    c = comps[0]
    if not c.author.strip():
        raise Rejected(t("请写作者名"))
    if not c.license.strip():
        raise Rejected(t("请写许可（比如 CC0 1.0）"))
    if len(c.core) < 2:
        raise Rejected(t("核心卡至少要能认出 2 张"))
    if len(c.core) > MAX_CORE:
        raise Rejected(t("核心卡最多 {n} 张，其余写进辅助卡", n=MAX_CORE))
    if c.unknown:
        raise Rejected(t("这些名字对不上卡牌：{names}", names=listed(c.unknown)))
    if c.parent and not (SHORT <= len(c.parent) <= ID and is_hex(c.parent, len(c.parent))):
        raise Rejected(t("“基于”要写原攻略的编号，至少前 {n} 位", n=SHORT))
    return c


def with_header(text: str, author: str, license: str) -> str:
    """A guide as published: author and license written into its text, so they travel with it
    and count in its id."""
    c = parse_guide(text)
    head = []
    if author.strip() and not (c and c[0].author):
        head.append(t("作者：{name}", name=author.strip()[:40]))
    if license.strip() and not (c and c[0].license):
        head.append(t("许可：{name}", name=license.strip()[:60]))
    return "\n".join(head + [text.strip()]) + "\n"
