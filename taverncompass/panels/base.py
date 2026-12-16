"""Pieces every panel uses: cells, styles, number formats, card and board text."""
from __future__ import annotations

import re

from dataclasses import asdict, dataclass, field
from .. import cards
from ..events import BgGame, RACE_ZH


@dataclass
class Cell:
    text: str
    style: str = ""  # "", "dim", "good", "bad", "gold", "bold"; on a chip: "hot" (in the shop now), "alert", "win"
    action: str = ""  # clickable: passed to Session.action, e.g. "tier:3"
    parts: list = field(default_factory=list)  # [Cell]: `text` in pieces styled apart, SEP between them


@dataclass
class Panel:
    kind: str  # "waiting" | "heroes" | "ingame" | "end"
    title: str
    header: list = field(default_factory=list)  # column titles of a table
    rows: list = field(default_factory=list)  # list of rows; a row is a list of Cells
    footer: list = field(default_factory=list)  # small notes (Cells)
    tabs: list = field(default_factory=list)  # clickable Cells above the table
    tabs_per_row: int = 8
    compact: bool = False  # a smaller font: for the windows in the narrow strips beside the play area

    def to_dict(self):
        return asdict(self)

    def text(self) -> str:
        parts = [" ".join(c.text for c in row) for row in self.rows if row] + [c.text for c in self.footer]
        return f"[{self.title}] " + " | ".join(parts)


def avg_style(avg: float | None) -> str:
    if avg is None:
        return "dim"
    return "good" if avg <= 3.9 else "bad" if avg >= 4.5 else ""


def place_style(place: int | None) -> str:
    if place is None:
        return "dim"
    return "gold" if place == 1 else "good" if place <= 4 else "bad"


def fmt_avg(v):
    return "—" if v is None else f"{v:.2f}"


def fmt_pct(v):
    return "—" if v is None else f"{v * 100:.0f}%"


def fmt_delta(d) -> str:
    return "" if d is None else f"{d:+.0f}"


SPARK = "▁▂▃▄▅▆▇█"


def sparkline(values) -> str:
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    return "".join(SPARK[0 if hi == lo else round((v - lo) / (hi - lo) * (len(SPARK) - 1))] for v in values)


TIER_MARK = "①②③④⑤⑥⑦"


LINE_CHARS = 10  # characters a line in the narrow windows beside the play area


def tiered(names) -> list[str]:
    """Card names by tavern tier, each marked with it: "③拔线机"."""
    return [m for m, _ in tiered_pairs(names)]


def tiered_pairs(names) -> list[tuple[str, str]]:
    """(marked, name) by tavern tier: ("③拔线机", "拔线机")."""
    tiers = cards.tier_by_name()
    marked = [(tiers.get(n, 0), i, n) for i, n in enumerate(names)]
    return [((TIER_MARK[t - 1] if 1 <= t <= 7 else "") + n, n) for t, _, n in sorted(marked)]


def card_rows(label: str, names, style: str = "", lit=(), lit_style: str = "hot") -> list:
    """Cards by tavern tier, as many a line as fit (the windows sit in the strips beside the game).
    Those in `lit` (in the shop now) stand out in `lit_style`."""
    rows = []
    for i, line in enumerate(pack_lines(tiered_pairs(names), LINE_CHARS, text=lambda p: p[0])):
        parts = [Cell(m, lit_style if n in lit else style) for m, n in line] if any(n in lit for _, n in line) else []
        rows.append([Cell(label if i == 0 else "", "dim"), Cell(SEP.join(m for m, _ in line), style, parts=parts)])
    return rows


def watched(title: str, game: BgGame) -> str:
    return f"观战 {title}" if game.spectated else title


def races_text(game: BgGame) -> str:
    """Confirmed tribes first; inferred ones get a question mark until a card confirms them."""
    known = game.confirmed_races | game.declared_races
    conf = sorted(known, key=lambda r: RACE_ZH.get(r, r))
    rest = [r for r in game.lobby_races if r not in known]
    return " ".join([RACE_ZH.get(r, r) for r in conf] + [RACE_ZH.get(r, r) + "?" for r in rest])


def race_tabs(game: BgGame, choosing: bool = False) -> list[Cell]:
    """Every tribe a lobby can have, to click in the five the hero choice screen shows: gold
    for known ones (confirmed by a card, or clicked), plain with "?" for guessed ones. Always at
    the hero choice; in the game (which shows the five itself) only to complete or correct them:
    on turn 1 after a click (to compare with the game's list), and while some are unknown or a
    click is ruled out by a card, to turn 3. A ruled-out click is red. None once all five are
    confirmed (by cards, or read from the game's memory)."""
    known = game.confirmed_races | game.declared_races
    wrong = game.wrong_clicks
    if game.finished or len(game.confirmed_races) >= 5 or not (choosing or (game.turn <= 1 and game.declared_races)
                             or (game.turn <= 3 and (len(known) < 5 or wrong))):
        return []
    lobby = set(game.lobby_races)
    tabs = []
    for r in cards.lobby_tribes():
        name = RACE_ZH.get(r, r)
        if r in game.confirmed_races:
            tabs.append(Cell(name, "gold"))  # a card proved it: not to be clicked away
        elif r in wrong:
            tabs.append(Cell(name, "bad", f"race:{r}"))  # click it away
        elif r in game.declared_races:
            tabs.append(Cell(name, "gold", f"race:{r}"))
        else:
            tabs.append(Cell(name + ("?" if r in lobby else ""), "" if r in lobby else "dim", f"race:{r}"))
    return tabs


def board_summary(board, tribes_shown: int = 3) -> str:
    """e.g. "龙×3 野兽  26/27": tribes by count, then total attack/health."""
    from collections import Counter
    races = Counter(r for m in board for r in m.races if r != "ALL")
    tribes = " ".join(RACE_ZH.get(r, r) + (f"×{n}" if n > 1 else "") for r, n in races.most_common(tribes_shown))
    total = f"{sum(m.atk for m in board)}/{sum(m.health for m in board)}"
    return f"{tribes}  {total}" if tribes else total


KEY_SHORT = {"DIVINE_SHIELD": "盾", "TAUNT": "嘲", "REBORN": "生", "POISONOUS": "毒", "VENOMOUS": "烈",
             "WINDFURY": "风", "STEALTH": "潜"}


def minion_text(m) -> str:
    """e.g. "6/7 獠牙露营者[盾嘲]"; golden ones are marked 金."""
    keys = "".join(KEY_SHORT[k] for k in m.keywords if k in KEY_SHORT)
    return f"{m.atk}/{m.health} {'金' if m.golden else ''}{m.name}{f'[{keys}]' if keys else ''}"


def board_lines(board, per_row=3) -> list[str]:
    texts = [minion_text(m) for m in board]
    return ["  ".join(texts[i:i + per_row]) for i in range(0, len(texts), per_row)]


def hp_text(health: int | None, armor: int = 0) -> str:
    """As the game shows it: health, then armor apart ("30+18"). `health` includes the armor."""
    if health is None:
        return "?"
    return f"{health - armor}+{armor}" if armor > 0 else str(health)


def ago_text(turns: int) -> str:
    return "本回合" if turns <= 0 else f"{turns} 回合前"


RESULT_ZH = {"W": "胜", "L": "负", "T": "平"}


def result_text(r) -> str:
    if r.result == "W":
        return "胜" + (f" {r.dealt}" if r.dealt else "")
    if r.result == "L":
        return f"负 -{r.taken}"
    return RESULT_ZH.get(r.result, "—")


def record_text(game: BgGame) -> str:
    res = game.results()
    return f"{res.count('W')}胜 {res.count('L')}负 {res.count('T')}平"


def pct(x: float) -> str:
    return f"{x * 100:.0f}%"


TOKEN = re.compile(r"[A-Za-z0-9.+\-/%~–]+|\s+|.")
NO_LINE_START = set("，。、：；）」』·…%！？,.:;)")
NO_LINE_END = set("第（「『(")
TEXT_CHARS = 12  # CJK characters of free text a line in the strip windows (YaHei 8 pt, ~180 px)
SEP = "  "  # between items on a line: where a long line breaks first


def text_width(s: str) -> float:
    """Width in CJK characters (Microsoft YaHei): a Latin letter or digit about half of one, a
    space or a middle dot less."""
    return sum(1 if ord(c) >= 0x2E80 else 0.3 if c in " ·" else 0.55 for c in s)


def _wrap_unit(text: str, width: float) -> list[str]:
    """Chinese breaks anywhere; a run of Latin letters or digits stays whole; closing punctuation
    never starts a line and "第" or an opening bracket never ends one (the character next to it
    moves down instead)."""
    lines, cur = [], ""
    for tok in TOKEN.findall(text):
        if not cur or tok.isspace() or text_width(cur + tok) <= width:
            cur += tok if cur or not tok.isspace() else ""
            continue
        kept = cur.rstrip()
        if len(kept) > 1 and (tok[0] in NO_LINE_START or kept[-1] in NO_LINE_END):
            lines.append(kept[:-1].rstrip())
            cur = cur[len(kept) - 1:] + tok if kept[-1] in NO_LINE_END else kept[-1] + tok
        else:
            lines.append(kept)
            cur = tok
    return lines + ([cur.rstrip()] if cur.strip() else [])


def wrap(text: str, width: float = TEXT_CHARS) -> list[str]:
    """Free text in lines of at most `width` CJK characters, broken between items (SEP) where it can be."""
    lines: list[str] = []
    for unit in text.split(SEP):
        if lines and text_width(lines[-1] + SEP + unit) <= width:
            lines[-1] += SEP + unit
        else:
            lines += _wrap_unit(unit, width)
    if len(lines) >= 2 and text_width(lines[-1]) < 2 and SEP in lines[-2]:  # no lone "换" on a line
        head, tail = lines[-2].rsplit(SEP, 1)
        if text_width(tail + SEP + lines[-1]) <= width:
            lines[-2:] = [head, tail + SEP + lines[-1]]
    return lines


def text_rows(label: str, text: str, style: str = "", tag: str | None = None, label_style: str = "dim",
              width: float = TEXT_CHARS) -> list:
    """A labelled line of free text in a narrow window, wrapped onto as many rows as it needs."""
    return [[Cell(label, label_style, tag) if i == 0 and label else Cell(""), Cell(line, style, tag)]
            for i, line in enumerate(wrap(text, width))]


def pack(names, width: int) -> list[str]:
    """Names joined two spaces apart, as many a line as fit in `width` characters (a long one alone)."""
    return [SEP.join(line) for line in pack_lines(names, width)]


def pack_lines(items, width: int, text=str) -> list[list]:
    """Items as many a line as fit in `width` characters with SEP between them (a long one alone)."""
    lines, cur = [], []
    for x in items:
        if cur and len(SEP.join(map(text, cur + [x]))) > width:
            lines.append(cur)
            cur = [x]
        else:
            cur.append(x)
    return lines + ([cur] if cur else [])
