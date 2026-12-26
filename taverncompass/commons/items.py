"""Items: the units of community data (docs/protocol.md). Each one certifies itself, so it can
travel through any node, file or peer and still be checked by whoever receives it:

    {"h": header, "b": body, "s": signature}
    header = {"v": 2, "kind", "author": public key (hex), "day": "YYYY-MM-DD",
              "body": sha256 of the canonical body (hex), "nonce": int}
    id     = sha256 of the canonical header (hex); it must start with DIFFICULTY[kind] zero bits
    s      = Ed25519 signature of the id's 32 bytes by the author's key

As in a Bitcoin block header, the header commits to the body by its hash, so mining the nonce
hashes only the small header. Canonical JSON: keys sorted, no spaces, UTF-8.

Kept and sent, an item is packed (pack): the header's fields as bytes, without what follows from the
body, and the body compressed. A store sends the bytes it keeps. An item is named by its short id,
the last SHORT hex digits of its id.
"""
from __future__ import annotations

import hashlib
import json
import lzma
import os
import struct
import zlib
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .. import cards
from ..guides import Comp, parse as parse_guide
from . import ed25519

VERSION = 2
KINDS = ("game", "trace", "guide", "like", "retract")
DIFFICULTY = {"game": 18, "trace": 18, "guide": 20, "like": 16, "retract": 12}  # leading zero bits of the id
MAX_BODY = {"game": 64 * 1024, "trace": 1024 * 1024, "guide": 8 * 1024, "like": 256, "retract": 256}
FIRST_DAY = date(2024, 1, 1)
SHORT = 16  # hex digits of a short id
TRACE_FROM = 9  # the first trace format that holds whole states; nothing reads the ones before it
HEAD = struct.Struct(">BHQ32s64s")  # kind (its place in KINDS), days since FIRST_DAY, nonce, author, signature
LENGTH = struct.Struct(">I")  # before each packed item of a response or a file
# What the bodies are compressed with is part of the format: a change needs a new API version (sync.API)
WORDS = (Path(__file__).parent / "words.bin").read_bytes()  # deflate's preset dictionary: card ids, a guide, three game records
LZMA = [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": 1 << 20, "pb": 0, "nice_len": 273}]  # traces: long, much repeated


class Rejected(ValueError):
    """An item breaks a rule; the message says which (in Chinese when a person sees it)."""


def canonical(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zero_bits(hex_id: str) -> int:
    n = int(hex_id, 16)
    return 256 - n.bit_length()


def number(digits: str) -> int:
    """Up to 16 hex digits (a short id, the start of a key, a lobby) as the signed integer a store
    keeps: ordered as the digits are, and the last digits are its lowest bits."""
    return int(digits, 16) - (1 << 63)


def digits(number: int, n: int = SHORT) -> str:
    return f"{number + (1 << 63):0{n}x}"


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

    def for_game(self, lobby: str) -> "Identity":
        """The key that signs one game: derived from this key and the lobby, so a player's games
        cannot be linked to each other or to their guides, and sending a game twice gives the same
        author (one record per author and lobby)."""
        return Identity(hashlib.sha256(b"taverncompass-game-key:" + self.secret + lobby.encode()).digest())

    @classmethod
    def load(cls, path: Path) -> "Identity":
        """This installation's key, made on first use (identity.json, next to the games)."""
        try:
            return cls.from_hex(json.loads(Path(path).read_text(encoding="utf-8"))["secret"])
        except (OSError, ValueError, KeyError, TypeError):
            ident = cls.new()
            tmp = Path(path).with_suffix(".tmp")
            tmp.write_text(json.dumps({"secret": ident.secret.hex(), "note": "private: do not share or upload"}),
                           encoding="utf-8")
            os.replace(tmp, path)
            return ident


def short_key(public_hex: str) -> str:
    """How a key is shown next to a name: its first 8 hex digits."""
    return public_hex[:8]


def mine(header: dict, bits: int) -> dict:
    """Find a nonce that gives the header's id `bits` leading zero bits (proof of work)."""
    h = dict(header, nonce=0)
    raw = canonical(h)
    marker = b'"nonce":0'
    i = raw.index(marker) + len(b'"nonce":')
    prefix, suffix = raw[:i], raw[i + 1:]
    base = hashlib.sha256(prefix)
    target = 1 << (256 - bits)
    n = 0
    while True:
        d = base.copy()
        d.update(str(n).encode() + suffix)
        if int.from_bytes(d.digest(), "big") < target:
            h["nonce"] = n
            return h
        n += 1


def make(ident: Identity, kind: str, body: dict, day: str | None = None) -> dict:
    """A signed item, ready to send. Costs DIFFICULTY[kind] bits of work (about a second for a guide)."""
    check_body(kind, body, day or date.today().isoformat())
    header = {"v": VERSION, "kind": kind, "author": ident.public, "day": day or date.today().isoformat(),
              "body": sha256_hex(canonical(body))}
    header = mine(header, DIFFICULTY[kind])
    iid = sha256_hex(canonical(header))
    return {"h": header, "b": body, "s": ed25519.sign(ident.secret, bytes.fromhex(iid)).hex()}


def pack(item: dict) -> bytes:
    """An item as it is kept and sent."""
    h, body = item["h"], canonical(item["b"])
    if h["kind"] == "trace":
        body = lzma.compress(body, format=lzma.FORMAT_RAW, filters=LZMA)
    else:
        z = zlib.compressobj(9, zlib.DEFLATED, -15, 9, zdict=WORDS)
        body = z.compress(body) + z.flush()
    return HEAD.pack(KINDS.index(h["kind"]), (date.fromisoformat(h["day"]) - FIRST_DAY).days, h["nonce"],
                     bytes.fromhex(h["author"]), bytes.fromhex(item["s"])) + body


def body_of(data: bytes) -> dict:
    """The body in packed bytes, which may not be longer than its kind allows."""
    try:
        kind = KINDS[data[0]]
        z = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=LZMA) if kind == "trace" \
            else zlib.decompressobj(-15, zdict=WORDS)
        return json.loads(z.decompress(data[HEAD.size:], MAX_BODY[kind] + 1))
    except (IndexError, zlib.error, lzma.LZMAError, ValueError, EOFError, RecursionError):
        raise Rejected("not an item") from None


def unpack(data: bytes) -> dict:
    """The item in packed bytes. Says nothing of whether it is genuine (check)."""
    body = body_of(data)
    try:
        kind, day, nonce, author, sig = HEAD.unpack_from(data)
        return {"h": {"v": VERSION, "kind": KINDS[kind], "author": author.hex(), "body": sha256_hex(canonical(body)),
                      "day": (FIRST_DAY + timedelta(days=day)).isoformat(), "nonce": nonce}, "b": body, "s": sig.hex()}
    except struct.error:
        raise Rejected("not an item") from None


def joined(packed) -> bytes:
    """Packed items as one response, request or file: each after its length."""
    return b"".join(LENGTH.pack(len(p)) + p for p in packed)


def split(data: bytes) -> list[bytes]:
    out, i = [], 0
    while i < len(data):
        if i + LENGTH.size > len(data):
            raise ValueError("cut short")
        n = LENGTH.unpack_from(data, i)[0]
        i += LENGTH.size
        if i + n > len(data):
            raise ValueError("cut short")
        out.append(data[i:i + n])
        i += n
    return out


@dataclass
class Checked:
    """An item that passed every check. `subject`: what it is about, as hex digits (check_body)."""
    id: str
    kind: str
    author: str
    day: str
    item: dict
    subject: str
    size: int  # bytes of its body, not compressed

    @property
    def short(self) -> str:
        return self.id[-SHORT:]


def check(item, today: date | None = None) -> Checked:
    """Everything a receiver can check alone: shape, body hash, work, signature, body rules."""
    if not isinstance(item, dict) or not isinstance(item.get("h"), dict) or not isinstance(item.get("b"), dict):
        raise Rejected("not an item")
    h, b, s = item["h"], item["b"], item.get("s")
    if set(h) != {"v", "kind", "author", "day", "body", "nonce"} or h["v"] != VERSION:
        raise Rejected("unknown item version")
    kind = h["kind"]
    if kind not in KINDS:
        raise Rejected("unknown kind")
    if not is_hex(h["author"], 64) or not is_hex(s, 128) or not isinstance(h["nonce"], int) \
            or not 0 <= h["nonce"] < 1 << 64:
        raise Rejected("bad author, signature or nonce")
    raw = canonical(b)
    if len(raw) > MAX_BODY[kind]:
        raise Rejected("body too large")
    if h["body"] != sha256_hex(raw):
        raise Rejected("body does not match its hash")
    try:
        day = date.fromisoformat(str(h["day"]))
    except ValueError:
        raise Rejected("bad day") from None
    if not FIRST_DAY <= day <= (today or date.today()) + timedelta(days=1):
        raise Rejected("day out of range")
    iid = sha256_hex(canonical(h))
    if zero_bits(iid) < DIFFICULTY[kind]:
        raise Rejected("not enough work")
    if not ed25519.verify(bytes.fromhex(h["author"]), bytes.fromhex(iid), bytes.fromhex(s)):
        raise Rejected("bad signature")
    return Checked(iid, kind, h["author"], h["day"], item, check_body(kind, b, h["day"]), len(raw))


# --- bodies ------------------------------------------------------------------------------------
def _is_hero(card_id: str) -> bool:
    row = cards._table()[0].get(card_id)
    return bool(row) and row.get("type") == "HERO"


def check_body(kind: str, b: dict, day: str) -> str:
    """The rules of each kind's body. Returns its subject, at most 16 hex digits: of one author a store
    keeps one item of a kind and subject (the lobby of a game or trace, a guide's comp id, the comp a
    like is for, the item a retract takes back)."""
    if kind == "game":
        check_record(b, day)
        return b["lobby"]
    if kind == "trace":
        # Only the frame: the trace's own format (taverncompass.trace) has its own version and is
        # read by the trainer, so it can change without changing what is valid here.
        t = b.get("trace")
        if set(b) != {"lobby", "trace"} or not is_hex(b["lobby"], 16) or not isinstance(t, dict) \
                or not isinstance(t.get("v"), int) or isinstance(t["v"], bool) or t["v"] < TRACE_FROM:
            raise Rejected("bad trace")
        return b["lobby"]
    if kind == "guide":
        return check_guide(b.get("text")).id
    if kind == "like":
        if set(b) != {"guide"} or not is_hex(b["guide"], 12):
            raise Rejected("bad like")
        return b["guide"]
    if set(b) != {"item"} or not is_hex(b["item"], 64):
        raise Rejected("bad retract")
    return b["item"][-SHORT:]


def check_record(r: dict, day: str) -> None:
    """A game record (taverncompass.share.game_record): the fields the statistics use."""
    build, mode = str(r.get("build", "")), r.get("mode")
    if r.get("v") != 1 or not build.isdigit() or mode not in ("solo", "duos"):
        raise Rejected("bad record version, build or mode")
    if r.get("day") != day:
        raise Rejected("record day differs from the item's")
    lobby, hero, place = r.get("lobby"), r.get("hero"), r.get("place")
    if not is_hex(lobby, 16):
        raise Rejected("bad lobby id")
    if not isinstance(hero, str) or not _is_hero(hero):
        raise Rejected("unknown hero")
    top = 4 if mode == "duos" else 8
    if not isinstance(place, int) or isinstance(place, bool) or not 1 <= place <= top:
        raise Rejected("bad place")
    for key in ("hero_options", "hero_locked"):
        heroes = r.get(key) or []
        if not isinstance(heroes, list) or not all(isinstance(o, str) for o in heroes) or len(heroes) > 8:
            raise Rejected("bad hero options")
    if not isinstance(r.get("final_board") or [], list):
        raise Rejected("bad final board")


def check_guide(text) -> Comp:
    """One comp, signed with an author name and a license, every card name known."""
    if not isinstance(text, str):
        raise Rejected("bad guide")
    if len(text.encode()) > MAX_BODY["guide"] - 64:
        raise Rejected("攻略太长：最多 8 KB，约 2700 个汉字")
    comps = parse_guide(text)
    if len(comps) != 1:
        raise Rejected("一篇只能写一个流派（以“流派：”开头）")
    c = comps[0]
    if not c.author.strip():
        raise Rejected("请写作者名")
    if not c.license.strip():
        raise Rejected("请写许可（比如 CC0 1.0）")
    if len(c.core) < 2:
        raise Rejected("核心卡至少要能认出 2 张")
    if c.unknown:
        raise Rejected("这些名字对不上卡牌：" + "、".join(c.unknown))
    if c.parent and not is_hex(c.parent, 12):
        raise Rejected("“基于”要写原攻略的 12 位编号")
    return c


def with_header(text: str, author: str, license: str) -> str:
    """A guide as published: author and license written into its text, so they travel with it
    and count in its id."""
    c = parse_guide(text)
    head = []
    if author.strip() and not (c and c[0].author):
        head.append(f"作者：{author.strip()[:40]}")
    if license.strip() and not (c and c[0].license):
        head.append(f"许可：{license.strip()[:60]}")
    return "\n".join(head + [text.strip()]) + "\n"
