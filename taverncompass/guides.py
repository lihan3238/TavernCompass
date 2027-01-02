"""Comp guides: plain-text files (docs/guide-format.md), in Chinese or English.

A file holds one or more comps. Each line is "key：value" (a full-width or ASCII colon);
a line without a known key continues the previous value. "流派" ("Comp") starts a new comp; keys
before the first comp (作者, 来源, 许可, 赛季) apply to every comp in the file. Card,
time-warp and hero names, in either language, are matched to the card table and come out in ours
(i18n.language); names that match nothing are kept in Comp.unknown so the player can fix them.
What a guide says in its own words stays as its author wrote it, but for those this program has
in English (`translations`).

A comp is named by a hash of its own text (`comp_id`), the same on every node and machine, so
copies from anywhere merge; "基于：<id>" makes it a revision of another comp (the first digits do: `named`).
"""
from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import cards, english, i18n
from .events import RACE_ZH
from .i18n import listed, t

KEYS = {
    "流派": "name", "名称": "name", "作者": "author", "来源": "source", "许可": "license",
    "赛季": "season", "版本": "season", "种族": "tribes", "核心": "core", "核心卡": "core",
    "辅助": "extra", "辅助卡": "extra", "过渡": "early", "可选": "extra",
    "时空扭曲": "picks", "时空扭曲可选": "picks", "小时空扭曲": "picks", "小时空扭曲可选": "picks", "小时空": "picks",
    "大时空扭曲": "picks", "大时空扭曲可选": "picks", "大时空": "picks",
    "英雄": "heroes", "推荐英雄": "heroes", "成型": "timing", "时机": "timing",
    "要点": "tips", "思路": "tips", "运营": "tips", "基于": "parent",
    "评级": "", "强度": "", "rating": "",  # what authors think of their own guide is read over: the games say how good it is
    "comp": "name", "author": "author", "source": "source", "license": "license", "season": "season",
    "tribes": "tribes", "core": "core", "support": "extra", "early": "early", "timewarp": "picks",
    "heroes": "heroes", "timing": "timing", "tips": "tips", "based on": "parent",
}
ID = 40  # hex digits of a comp's id: nobody can make a second text with the same
SHORT = 12  # of them, from the first, that name a comp where a person writes it
FILE_KEYS = ("author", "source", "license", "season")
LIST_KEYS = ("tribes", "core", "extra", "early", "picks", "heroes")
TRIBES = {**{v: k for k, v in RACE_ZH.items() if k not in ("MIXED", "ALL")},
          "龙族": "DRAGON", "野猪": "QUILBOAR", "畸变": "ABERRATION", "纳迦": "NAGA", "机甲": "MECHANICAL",
          **{english.TEXTS[v].lower(): k for k, v in RACE_ZH.items() if k not in ("MIXED", "ALL")}}
TIER_RE = re.compile(r"([1-7])\s*本|\btier\s*([1-7])", re.I)
TURN_RE = re.compile(r"(\d{1,2})\s*回合|\bturn\s*(\d{1,2})", re.I)
KEY_RE = re.compile(r"^\s*([^:：]{1,10}?)\s*[:：]\s*(.*)$")
LINE_RE = re.compile(r"^\s*([^\s:：]{1,6})\s*[:：]\s*(.*)$")  # what `comp_id` evens out: another pattern, other ids
SPLIT_RE = re.compile(r"[、，,；;/／|]+|\s{2,}")
WORD_RE = re.compile(r"[、，,；;/／|：:\s]+")  # what separates the names a tip mentions
IGNORED = re.compile(r"[\s·•・.。,，'\"“”‘’（）()]")
HOWTO_NAME = "_格式说明.txt|file"  # files whose name starts with "_" are not read
HOWTO = """# 酒馆罗盘的流派攻略文件（本文件以“_”开头，不会被读取）
#
# 在这个文件夹里放 .txt 或 .md 文件（UTF-8 编码），一个文件可以写多个流派。
# 每行写“项目：内容”，冒号全角半角都行；没有项目名的行接在上一行后面。
# 卡名、英雄名按游戏里的中文名写，可以只写名字的一部分（比如“罗杰斯”），
# 只要能唯一对上一张卡；对不上的名字，在浮窗的文件夹里运行 run-console.bat --stats 会列出来。
# 多个名字用顿号、逗号、斜杠或两个空格隔开。
#
# 写在第一个“流派：”之前的作者、来源、许可、赛季，对本文件所有流派生效。
#
# 作者：
# 来源：（链接，或“自创”）
# 许可：（别人的攻略仅供自己使用；要分享请先征得作者同意）
# 赛季：
#
# 流派：（名称，必填，每个流派以这一行开头）
# 种族：（本局必须有的种族，如“机械”；中立流派不写）
# 核心：（成型必需的卡）
# 辅助：（过渡或加分的卡）
# 时空扭曲：（想选的时空扭曲卡）
# 英雄：（适合的英雄）
# 成型：（比如“6 本，第 9 回合前后”）
# 要点：（运营思路，可以写多行）
# 基于：（改进别人的攻略时，写原攻略的编号，至少前 12 位，如 3f2a9c81d0e4）
#
# 想把自己写的攻略分享给大家：到社区站（比如 https://bg.lihan3238.com）点“发布攻略”。
"""


@dataclass
class Comp:
    name: str
    author: str = ""
    source: str = ""
    license: str = ""
    season: str = ""
    tribes: list = field(default_factory=list)  # race keys, e.g. ["UNDEAD"]
    core: list = field(default_factory=list)  # official card names
    extra: list = field(default_factory=list)  # support cards, the early ones (过渡) among them
    early: list = field(default_factory=list)  # the early cards (过渡): bought on the way, sold once it is together
    picks: list = field(default_factory=list)  # the time-warp cards to take, by id
    heroes: list = field(default_factory=list)  # base hero card ids
    timing: str = ""
    tips: str = ""
    parent: str = ""  # comp_id of the comp this one revises, or how it begins (`named`)
    id: str = ""  # comp_id of its text
    file: str = ""
    unknown: list = field(default_factory=list)  # names in the file that match no card
    lost: list = field(default_factory=list)  # core cards named that are no longer in the shop pool (also unknown)
    day: str = ""  # when it was published (a community guide); "" for the player's own
    likes: int = 0  # a community guide's likes
    own: bool = False  # read from the player's own folder (GuideBook)
    learned: dict | None = None  # its rating and status from games (taverncompass.ratings), filled in by GuideBook

    def mentions(self, card_id: str) -> bool:
        """Whether the card is among its picks, or the tips name it in full, in either language."""
        zh, en = cards.names_of(card_id)
        return zh in map(cards.name_of, self.picks) or zh in WORD_RE.split(self.tips) or bool(en and re.search(rf"\b{re.escape(en)}\b", self.tips))

    @property
    def shape(self) -> tuple[int, int]:
        """(tavern tier, turn) it is together by, read from 成型 ("6 本，第 10 回合前后": the highest
        tier and the first turn named); 0 for what it does not say."""
        tiers = [int(a or b) for a, b in TIER_RE.findall(self.timing)]
        turn = TURN_RE.search(self.timing)
        return (max(tiers) if tiers else 0, int(turn[1] or turn[2]) if turn else 0)

    def support_at(self, turn: int) -> list:
        """The support cards worth a look on `turn`: the early ones (过渡) only before the turn the
        comp is together by."""
        done = self.shape[1]
        return [n for n in self.extra if not (done and turn >= done and n in self.early)]

    @property
    def key(self) -> str:
        """Names the comp across re-reads of the files (a click picks it by this)."""
        return f"{self.file}|{self.name}"

    def unmatched(self) -> list:
        """Names in the file that match no card at all: the unknown ones less the cards that left
        the pool (those retire the guide, taverncompass.ratings)."""
        lost = {_key(n) for n in self.lost}
        return [n for n in self.unknown if _key(n) not in lost]


def comp_id(block: str) -> str:
    """A comp's name everywhere: a hash of its text (one comp with its file-level lines, as `split`
    gives it), blind to blank and comment lines, spacing and the colon's width."""
    lines = []
    for line in block.splitlines():
        line = " ".join(line.split())
        if line and not line.startswith("#"):
            lines.append(LINE_RE.sub(lambda m: f"{m.group(1)}：{m.group(2)}", line))
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:ID]


def named(ref: str, ids: list[str]) -> str:
    """The comp somebody means by an id, or by the first SHORT digits of one at least, among `ids` (sorted). "" when there is
    none, and when several begin so: two texts that do can be made, and a reference must not pass from one to the other."""
    i = bisect_left(ids, ref)
    hits = [x for x in ids[i:i + 2] if x == ref or len(ref) >= SHORT and x.startswith(ref)]
    return hits[0] if len(hits) == 1 else ""


def key_of(line: str) -> tuple[str | None, str]:
    """(the field a line gives, its value); None: it goes on with the one before."""
    m = KEY_RE.match(line)
    key = KEYS.get(m[1].lower()) if m else None
    return (None, line.strip()) if key is None else (key, m[2].strip())


def _key(name: str) -> str:
    return IGNORED.sub("", name).lower()


@lru_cache(maxsize=1)
def _index():
    """Normalized name, of either language -> ours, per kind: pool cards, minions out of the pool; -> the card id of a
    time-warp card; and hero name -> card ids."""
    by_id, _ = cards._table()
    pool, heroes, out = {}, {}, {}
    warps = {_key(n): cid for cid in sorted(cards.timewarps()) for n in by_id[cid]["names"] if n}
    for cid, row in by_id.items():
        name = row.get("name", "")
        if not name:
            continue
        for k in dict.fromkeys(map(_key, row["names"])):
            if row.get("pool"):
                pool[k] = name
            elif row.get("type") == "HERO" and cards.base_hero_id(cid) == cid:
                heroes[k] = (*heroes.get(k, ()), cid)
            elif row.get("type") == "MINION":
                out[k] = name
    for k in pool:
        out.pop(k, None)
    return pool, warps, heroes, out


def _resolve(name: str, table: dict):
    """Exact name, else the one name that contains it (players shorten long names)."""
    k = _key(name)
    if not k:
        return None
    if k in table:
        return table[k]
    hits = {v for n, v in table.items() if k in n}
    return hits.pop() if len(hits) == 1 else None


def _matched(names: list[str], table: dict):
    """(name, what it is in the table or None) of each. A comma can be part of a name ("Goldrinn, the Great Wolf"):
    two pieces that are one card's whole name together are one."""
    i = 0
    while i < len(names):
        both = table.get(_key("".join(names[i:i + 2]))) if i + 1 < len(names) else None
        yield (names[i], both or _resolve(names[i], table))
        i += 2 if both else 1


def parse(text: str, file: str = "") -> list[Comp]:
    defaults: dict = {}
    comps: list[Comp] = []
    raw: dict | None = None
    last = None

    def finish():
        if raw is not None:
            comps.append(_build(raw, defaults, file))

    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = key_of(line)
        if key is None:  # a continuation line
            target = raw if raw is not None else defaults
            if last and last in target:
                sep = "、" if last in LIST_KEYS else "\n"
                target[last] += sep + value
            continue
        if key == "name":
            finish()
            raw = {"name": value}
        elif raw is None:
            defaults[key] = value
        else:
            raw[key] = f"{raw[key]}、{value}" if key in LIST_KEYS and raw.get(key) else value
        last = last if key == "picks" and last == "tips" else key  # named in the middle of the tips, which go on after it
    finish()
    for c, block in zip(comps, split(text)):
        c.id = comp_id(block)
    return comps


def split(text: str) -> list[str]:
    """One text per comp of a file: the file-level lines (作者, 来源, 许可, 赛季) and then the comp's
    own lines, so each stands alone (the community site takes one comp per guide)."""
    header: list[str] = []
    blocks: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if key_of(line)[0] == "name":
            blocks.append([])
        (blocks[-1] if blocks else header).append(line)
    return ["\n".join(header + b) + "\n" for b in blocks]


def _build(raw: dict, defaults: dict, file: str) -> Comp:
    pool, warps, heroes, out = _index()
    c = Comp(name=raw["name"], file=file)
    for k in FILE_KEYS:
        setattr(c, k, raw.get(k) or defaults.get(k, ""))
    c.timing, c.tips = raw.get("timing", ""), raw.get("tips", "")
    c.parent = raw.get("parent", "").strip().lower()

    def names(key):
        return [n.strip() for n in SPLIT_RE.split(raw.get(key, "")) if n.strip()]

    for n in names("tribes"):
        tribe = TRIBES.get(_key(n)) or TRIBES.get(_key(n).removesuffix("s"))
        (c.tribes.append(tribe) if tribe else c.unknown.append(n))
    for key, table in (("core", pool), ("extra", pool), ("early", pool)):
        for n, hit in _matched(names(key), table):
            (getattr(c, key).append(hit) if hit else c.unknown.append(n))
            if hit and key == "early":  # support cards too
                c.extra.append(hit)
            if not hit and key == "core" and out.get(_key(n)):  # a card that left the pool (a new season)
                c.lost.append(out[_key(n)])
    c.picks = [hit for _, hit in _matched(names("picks"), warps) if hit]  # a name that is none is no mistake of the guide's: read over
    for n, hit in _matched(names("heroes"), heroes):
        (c.heroes.extend(hit) if hit else c.unknown.append(n))
    for key in ("tribes", "core", "extra", "early", "picks", "heroes", "lost", "unknown"):  # a name written twice is meant once
        setattr(c, key, list(dict.fromkeys(getattr(c, key))))
    return c


@lru_cache(maxsize=1)
def translations() -> dict[str, Comp]:
    """Our own guides in English: how an id begins -> its name, timing and tips. The file is in the guide format, "Based on"
    naming the guide each is a translation of."""
    return {i: parse(text)[0] for i, text in translated().items()}


@lru_cache(maxsize=1)
def translated() -> dict[str, str]:
    """Their texts, each standing alone: how an id begins -> English."""
    try:
        return {parse(text)[0].parent: text for text in split(ENGLISH.read_text(encoding="utf-8"))}
    except OSError:
        return {}


@dataclass
class Match:
    comp: Comp
    have: list  # core cards owned (board or hand)
    missing: list  # core cards not owned that this lobby can still offer
    gone: list = field(default_factory=list)  # core cards not owned whose tribes are not in this lobby
    fit: float = 0.0  # how close the cards owned are to the comp (see `fit`)
    lacks: list = field(default_factory=list)  # tribes it needs that are not in this lobby
    recommended: bool = False  # one to go for now (GuideBook.matches)

    @property
    def core(self) -> int:
        """Core cards this game can have."""
        return len(self.have) + len(self.missing)

    @property
    def out(self) -> bool:
        """This lobby cannot bring it together: a tribe it needs is not there, or most of its core is not."""
        return bool(self.lacks) or len(self.gone) * 2 > len(self.comp.core)


def review(comp: Comp) -> tuple[list, list]:
    """(mistakes, things to look at) of a guide, by its text alone. Lenient: a mistake is something no
    comp can have, and such a guide is listed last; the rest are hints to
    its author (the community site shows them)."""
    bad, look = [], []
    if len(comp.core) < 2:
        bad.append(t("核心不到 2 张"))
    if comp.lost:
        (bad if len(comp.lost) >= len(comp.core) else look).append(t("核心已退环境：{cards}", cards=listed(cards.shown(comp.lost))))
    far = outside(comp)
    if len(far) * 2 > len(comp.core):
        look.append(t("核心多半是没写的种族：{cards}", cards=listed(cards.shown(far))))
    return bad, look


def outside(comp: Comp) -> list:
    """Its core cards of tribes it does not name: a lobby may not have them."""
    of = cards.races_by_name()
    return [n for n in comp.core if (t := set(of.get(n, ()))) and "ALL" not in t and not t & set(comp.tribes)]


def fit(comp: Comp, owned: set) -> float:
    """How close the cards owned are to a comp: 1 a core card, 0.5 a support card, 0.1 a minion of
    its tribes. On 49 real players' boards that ended with 3 core cards of one guide, the best by
    this was that guide on turns 5-10 60% of the time and among the best three 84%; by core cards
    alone 44% and 65% (2026-12-23)."""
    core = set(comp.core)
    tribes, of = set(comp.tribes), cards.races_by_name()
    return (len(core & owned) + 0.5 * len((set(comp.extra) - core) & owned)
            + 0.1 * sum(1 for n in owned if tribes & set(of.get(n, ()))))


ENGLISH = Path(__file__).parent / "data/guides_en.txt"
BEST = 3  # comps recommended: on real players' boards the one they ended with was among these 84% of the time (`fit`)
TOP = ("T0", "T1")  # the best tiers (ratings.tier)
COMMUNITY_DIR = "社区"  # subfolder the community sync fills (taverncompass.share); the player's files stay apart


class GuideBook:
    """The player's guide files and the community ones synced into its subfolder: re-read when any file
    changes. One comp text read from both counts once, as the player's. A guide the ratings retire
    (taverncompass.ratings.REASONS) is left out, unless it is the player's own: those always show, with why.
    Before the first ratings, a comp another loaded comp revises ("基于") steps aside for it."""

    def __init__(self, folder: Path, ratings_path: Path | None = None):
        self.folder = Path(folder)
        self.ratings_path = Path(ratings_path) if ratings_path else None  # share.Sync writes it
        self.stamp: tuple | None = None  # the files as they were read (names, times, sizes): another one, other comps
        self.comps: list[Comp] = []
        self.everything: list[Comp] = []  # the retired ones too: the ratings judge them all together
        self.errors: list[str] = []

    def _files(self):
        out = []
        for folder in (self.folder, self.folder / COMMUNITY_DIR):
            try:
                out += sorted(p for p in folder.iterdir() if p.is_file()
                              and p.suffix.lower() in (".txt", ".md") and not p.name.startswith("_"))
            except (OSError, TypeError, AttributeError):
                pass
        return out

    def write_howto(self) -> None:
        """Put the format description in an empty or new folder."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if not any(self.folder.iterdir()):
                (self.folder / t(HOWTO_NAME)).write_text(english.HOWTO if i18n.english() else HOWTO, encoding="utf-8-sig")
        except OSError:
            pass

    def refresh(self) -> bool:
        files = self._files()
        try:
            stamp = tuple((str(p), p.stat().st_mtime, p.stat().st_size) for p in files)
        except OSError:
            return False
        try:
            stamp += ((self.ratings_path.stat().st_mtime,) if self.ratings_path else ())
        except OSError:
            pass
        if stamp == self.stamp:
            return False
        self.stamp, self.errors = stamp, []
        comps: dict[str, Comp] = {}
        for p in files:
            try:
                text = p.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as e:
                self.errors.append(t("{file}：无法读取（{error}，请存成 UTF-8）", file=p.name, error=type(e).__name__))
                continue
            found = parse(text, p.name)
            if not found:
                self.errors.append(t("{file}：没有找到“流派：”开头的段落", file=p.name))
            for c in found:
                c.own = p.parent == self.folder
                if i18n.english() and (en := translations().get(c.id[:SHORT])):
                    c.name, c.timing, c.tips = en.name, en.timing, en.tips
                comps.setdefault(c.id, c)
        learned = {}
        if self.ratings_path:
            try:
                learned = json.loads(self.ratings_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        for c in comps.values():
            r = learned.get(c.id) if isinstance(learned, dict) else None
            c.learned = r if isinstance(r, dict) else None
        ids = sorted(comps)
        revised = {named(c.parent, ids) for c in comps.values()}

        def shown(c):
            if c.own:
                return True
            if c.learned:
                return c.learned["status"] != "retired"
            return c.id not in revised

        self.everything = list(comps.values())
        self.comps = [c for c in self.everything if shown(c)]
        return True

    def for_heroes(self, hero_ids, lobby_races=()) -> dict:
        """Base hero card id -> names of comps that recommend it, but those of a tribe this lobby lacks."""
        out: dict = {}
        for c in self.comps:
            if len(lobby_races) >= 5 and not set(c.tribes) <= set(lobby_races):
                continue
            for h in c.heroes:
                if h in hero_ids:
                    out.setdefault(h, []).append(c.name)
        return out

    def matches(self, lobby_races, owned_names, pinned: str | None = None, absent=()) -> list[Match]:
        """Every comp, the ones to go for first. The comp the player picked (`pinned`, a Comp.key) leads whatever the
        lobby; those this lobby cannot bring together (Match.out) end the list, before them the mistaken ones
        (`review`) and the player's own retired ones. The rest: a comp a core card (or as much, `fit`) is owned of by how
        close the cards owned are; before that those whose whole core can come first, then, while not all five tribes are
        known, those of known ones, then by how close, by how
        well it did in games (ratings.py `delta`), by how many players the games saw play it, and in the files'
        order. Core cards of the tribes `absent` (ruled out of the lobby) cannot come unless owned already. A partial
        lobby rules nothing out.

        Recommended: of the comps whose whole core can come, the BEST closest ones; while nothing owned says anything
        yet, those the games put at the top."""
        lobby = set(lobby_races)
        owned = set(owned_names)
        out = []
        for i, c in enumerate(self.comps):
            have = [n for n in c.core if n in owned]
            lacking = [n for n in c.core if n not in owned]
            gone = [n for n in lacking if not cards.can_appear(n, absent)]
            m = Match(c, have, [n for n in lacking if n not in gone], gone, fit(c, owned),
                      [r for r in c.tribes if r not in lobby] if len(lobby) >= 5 else [])
            learned = c.learned or {}
            poor = learned.get("status") == "retired" or bool(review(c)[0])  # retired: the player's own, shown anyway
            close = m.fit >= 1
            m.recommended = not (m.out or m.gone or poor) and (close or learned.get("tier") in TOP)
            out.append((c.key != pinned, m.out, poor, not close, not close and bool(m.gone), not close and 0 < len(lobby) < 5 and not lobby.issuperset(c.tribes),
                        -m.fit, -(len(have) / m.core) if m.core else 0, learned.get("delta", 0.0), 0 if m.fit else -(learned.get("games") or 0), i, m))
        out.sort(key=lambda r: r[:-1])
        found = [r[-1] for r in out]
        best = sorted((m for m in found if m.recommended and m.fit >= 1), key=lambda m: -m.fit)[:BEST]
        for m in found:  # by what is owned as soon as that says something
            m.recommended = any(m is b for b in best) if best else m.recommended
        return found
