"""The main panel during a game: tribes, counters, the next opponent, odds and warnings, the guide;
and the fight strip shown while a combat is animated."""
from __future__ import annotations

import re
from collections import Counter

from .. import cards, ratings
from ..events import KEYWORD_ZH, BgGame, race_name
from ..guides import Match
from ..i18n import english, listed, t
from ..pool import refresh_any
from .base import (SEP, TEXT_CHARS, Cell, Panel, ago_text, board_summary, card_rows, hp_text, pct, text_rows,
                   text_width, tiered_pairs, watched)


def choice_rows(choices) -> list:
    """Lines to pick from, (action, text, style, picked) each: the picked one ticked."""
    return [row for action, text, style, on in choices for row in text_rows("✓" if on else "", text, style, action, "gold")]


def match_style(m: Match) -> str:
    """How a comp stands in this lobby: green one to go for, red one it cannot bring together, yellow one that some of
    its core is missing for, white the rest."""
    return "good" if m.recommended else "bad" if m.out else "gold" if m.gone else ""


def match_note(m: Match) -> str:
    """Why it is red or yellow."""
    if m.lacks:
        return SEP + t("没有{tribes}", tribes=listed(map(race_name, m.lacks)))
    return SEP + t("少 {n} 张", n=len(m.gone)) if m.gone else ""


LISTED = 6  # guides to pick from before "全部"


def target_list(matches, picked: str | None = None, everything: bool = False) -> list:
    """The guides to pick one from, the ones to go for first (GuideBook.matches; `picked`: the Comp.key of the player's): the core cards
    you have of how many, the tier when there is one, and how it stands in this lobby (match_style, match_note). Of
    several of one name (an original and its new version) only the first, and LISTED of them, those this lobby rules out not
    among them, until `everything`."""
    first: dict = {}
    for m in matches:
        if m.comp.name not in first or m.comp.key == picked:
            first[m.comp.name] = m
    shown = [m for k, m in enumerate(first.values()) if everything or k < LISTED and not m.out or m.comp.key == picked]
    short = [re.split("（| \\(", m.comp.name)[0] for m in shown]
    guides = []
    for m, name in zip(shown, short):
        r = ratings.text(m.comp.learned)
        guides.append((f"guide:pick:{m.comp.key}", f"{name if short.count(name) == 1 else m.comp.name}"
                       f"{'' if m.lacks else f'  {len(m.have)}/{m.core}'}{f'  {r}' if r else ''}{match_note(m)}",
                       match_style(m), m.comp.key == picked))
    fold = [Cell(t("收起"), "dim", "guide:list")] if picked or everything else []
    rows = [[Cell(""), Cell(t("已有核心"), "dim"), *fold], *choice_rows(guides)]
    if len(shown) < len(first):
        rows += text_rows("", t("全部 {n} 篇 ▾", n=len(first)), "dim", "guide:all")
    return rows


def target_block(game: BgGame, m: Match | None, matches=(), listing: bool | str = False) -> Panel | None:
    """The right strip: the guides, the ones to go for first, to pick one from (`listing`: "all" for every one of them); once the player
    has picked one (`m`, session.Session._target) that one: the cards of its final board there and missing, those in the
    shop now lit (buy before you refresh), the chance one refresh shows a missing one, the early and supporting cards, those that
    have done their part, and when it is usually together. A click on its name lists the others again (`listing`)."""
    if m is not None and not listing:
        rows = target_rows(game, m)
    elif matches:
        rows = target_list(matches, m.comp.key if m is not None else None, listing == "all")
    else:
        return None
    return Panel("guide", t("推荐阵容"), rows=rows, footer=tribes_note(game), compact=True)


def tribes_note(game: BgGame) -> list:
    """Said while the lobby's tribes are still being told from the cards seen (on a Mac for some turns)."""
    return [] if game.races_certain else [Cell(t("种族待定 {n}/5", n=len(game.confirmed_races)), "dim")]


def target_rows(game: BgGame, m: Match) -> list:
    """Of each place of the comp only what is better than the card there is listed (Match.wants): a card that holds a place until
    a better one comes goes from the list when that one is there."""
    c = m.comp
    r = ratings.text(c.learned)
    name = f"{c.name}  {len(m.have)}/{m.core}{f'  {r}' if r else ''}"
    rows = text_rows(t("攻略"), name + SEP + t("换"), "gold", "guide:list")
    lit = {n for n in game.shop if mark(game, m, n)}
    rest = [n for n in c.board if n not in c.core]  # of the final board, besides the core
    there = Counter(n for card in (*c.core, *rest) for n in m.there(card))
    short = {n: f" {k}/{c.board[n]}" for n, k in there.items() if k < c.board.get(n, 1)}  # two on the final board, one here
    rows += card_rows(t("有"), there, "good", lit, note=short)  # on the board or in hand
    rows += place_rows(t("缺"), m, [n for n in c.core if n not in m.gone], lit)
    p = refresh_any(game, {n for card in c.core if not m.there(card) for n in m.wants(card)})
    if p > 0:  # one of those at or below your tier, of this lobby's tribes
        rows += text_rows(t("刷新"), t("{p} 出货", p=f"{p:.0%}") if p >= 0.01 else t("不到 1% 出货"))
    # Core cards of tribes this lobby does not have: they cannot come (guessed tribes: may not)
    rows += card_rows(t("本局没有") if game.races_certain else t("可能没有"), m.gone, "dim")
    # The others stand out less than core ones: worth a look, not a sure buy.
    shop = {n for n in game.shop if n not in game.golden}
    rows += place_rows(t("补齐"), m, rest, shop, "dim", "gold")
    early = m.early(game.turn)
    rows += card_rows(t("过渡"), early, "dim", shop, "gold")
    rows += card_rows(t("辅助"), [n for n in c.extra if n not in c.board and n not in c.early], "dim", shop, "gold")
    rows += card_rows(t("可卖"), m.spare(game.owned), "dim")
    if c.timing:
        rows += text_rows(t("成型"), c.timing)
    return rows


def place_rows(label: str, m: Match, places, lit, style: str = "", lit_style: str = "hot") -> list:
    """The places that still wait for their card: that card and, under it, what holds the place until it comes, green when it
    stands there already. Nothing for a place whose card, or a better one, is there."""
    plain, rows, times = [], [], {n: f" ×{k}" for n, k in m.comp.board.items() if k > 1}
    for card in places:
        wants, on = m.wants(card), m.on.get(card, [])
        if not wants or m.there(card):
            continue
        until = [n for n in m.comp.line(card) if n != card and (n in wants or n in on)]
        if not until:
            plain.append(card)
            continue
        rows += card_rows("", [card] if card in wants else [], style, lit, lit_style, times)
        for k, (text, n) in enumerate(tiered_pairs(until)):
            look = "good" if n in on else "gold" if n in lit else "dim"
            rows.append([Cell(""), Cell(t("先用") + SEP + text, look, parts=[Cell(t("先用"), "dim"), Cell(text, look)])])
    rows = card_rows("", plain, style, lit, lit_style, times) + rows
    if rows:
        rows[0][0] = Cell(label, "dim")
    return rows


def target_marks(game: BgGame, m: Match | None) -> list[tuple[int, int, str]]:
    """(slot, slots in the shop row, label) for each card in the shop that the guide picked wants now (see `mark`), put on
    the card itself (HSReplay's and Firestone's pins)."""
    if m is None or not game.shop_slots:
        return []
    n = len(game.shop_slots)
    return [(k, n, label) for k, name in enumerate(game.shop_slots) if (label := mark(game, m, name))]


def mark(game: BgGame, m: Match, name: str) -> str:
    """What a card in the shop is to the comp you follow: 核心, a core card missing or not golden yet; 过渡, one that holds
    the place of a core card until that is there, or an early one not yet owned; "" when it is not worth buying for it. It is for sale: whether this lobby has its tribe is no question."""
    if name in m.comp.core:
        return t("核心") if name not in game.golden and (name in m.better(name) or name in m.on.get(name, ())) else ""
    bridges = any(name in m.better(card) for card in m.comp.core) or name in m.early(game.turn) and name not in game.owned
    return t("过渡") if bridges else ""


# Win odds only against a board seen this recently: replayed against the board from the previous
# fight with the same seat, odds from boards 4-8 turns old said "100% win" for 5 of 11 fights
# that were lost (the boards had grown since); the one board 1 turn old was right.
SIM_MAX_AGE = 2


def damage(tier: int, board, cap: int | None) -> tuple[int, bool]:
    """Damage a board deals if every minion survives: hero tier + the minions' tavern tiers,
    held to the early-game cap. Minions summoned during combat add theirs too, so it is an
    estimate. Returns (damage, cut by the cap)."""
    raw = tier + sum(m.tier for m in board)
    return (min(raw, cap), raw > cap) if cap else (raw, False)


def damage_rows(game: BgGame) -> list:
    """Warnings only: the next fight can kill us, or our board can finish the opponent. The damage of
    a board seen long ago is said to be that turn's."""
    o = game.opponents.get(game.next_opponent) if game.next_opponent else None
    if o is None or game.finished:
        return []
    rows = []
    if o.board and game.health is not None:
        d, _ = damage(o.tier, o.board, game.damage_cap)
        if d >= game.health:
            hp = hp_text(game.health, game.armor)
            rows.append([Cell(t("输了可能死"), "alert"), Cell(
                t("它第 {n} 回合满伤 {d}  你 {hp} 血", n=o.board_turn, d=d, hp=hp) if game.turn - o.board_turn > SIM_MAX_AGE
                else t("它满伤 {d}  你 {hp} 血", d=d, hp=hp), "dim")])
    if game.my_board and o.health is not None and o.dead_turn is None:
        d, _ = damage(game.tier, game.my_board, game.damage_cap)
        if d >= o.health:
            rows.append([Cell(t("赢了可能斩杀"), "win"),
                         Cell(t("你满伤 {d}  它 {hp} 血", d=d, hp=hp_text(o.health, o.armor)), "dim")])
    return rows


THREATS = [(k, KEYWORD_ZH[k]) for k in ("DIVINE_SHIELD", "TAUNT", "REBORN", "VENOMOUS", "POISONOUS", "WINDFURY")]


def threat_text(board) -> str:
    """e.g. "圣盾3 嘲讽2 金色1": the keywords that decide how a board is fought."""
    found = [(name, sum(1 for m in board if k in m.keywords)) for k, name in THREATS]
    found.append(("金色", sum(1 for m in board if m.golden)))
    return " ".join(f"{t(name)}{'×' if english() else ''}{n}" for name, n in found if n)


def opponent_rows(game: BgGame, in_fight: bool = False) -> list:
    """The next opponent, once we have seen its board (before that the game's own leaderboard says
    all we know: its hero, health and tier). How old the board is comes first. In Duos both of the next team."""
    rows = []
    for o in game.next_opponents:
        if not o.board:
            continue
        ghost = SEP + t("旧阵容") if o.dead_turn is not None else ""
        rows.append([Cell(t("对手|next"), "dim"), Cell(f"{o.hero_name or '?'}{SEP}{t('{n} 本', n=o.tier)}{ghost}")])
        if not in_fight:  # in the fight its board is on the screen
            tribes = 1 if english() else 2  # as many as fit in the strip left of the leaderboard
            rows.append([Cell(t("上次"), "dim"), Cell(f"{ago_text(game.turn - o.board_turn, narrow=True)}  {board_summary(o.board, tribes)}",
                                                  "bold" if game.turn - o.board_turn <= 2 else "")])
            if threat_text(o.board):
                rows.append([Cell(""), Cell(threat_text(o.board), "dim")])
    return rows


OFFER_KINDS = {"timewarp": "时空扭曲", "trinket": "饰品", "quest": "任务"}


def odds_rows(shown) -> list:
    """Simulated odds of our board against the next opponent's last seen one (shown: (Odds,
    turn the opponent's board was seen) or None)."""
    if shown is None:
        return []
    o, seen = shown
    # against the board of the 上次 row above, which says how old it is; lethal lines are in the banner
    return [[Cell(t("模拟"), "dim"), Cell(odds_text(o), odds_style(o))]]


def odds_text(o) -> str:
    return t("胜 {w}  平 {d}  负 {l}", w=pct(o.win), d=pct(o.tie), l=pct(o.loss))


def odds_style(o) -> str:
    """Green when a win is clearly likely, red when a loss is."""
    return "good" if o.win >= 0.6 else "bad" if o.loss >= 0.6 else ""


def fresh(game: BgGame, odds):
    """Shop-phase odds ((Odds, turn the board was seen) or None) if that board is recent enough."""
    return odds if odds is not None and game.turn - odds[1] <= SIM_MAX_AGE else None


def lethal_rows(o) -> list:
    """Death as a share of the losses: "if you lose, how likely it kills you", not a forecast of death."""
    rows = []
    if o.lethal_us >= 0.01 and o.loss > 0:
        rows.append([Cell(t("输了 {p} 会死", p=pct(min(o.lethal_us / o.loss, 1))), "alert")])
    if o.lethal_them >= 0.01 and o.win > 0:
        rows.append([Cell(t("赢了 {p} 斩杀", p=pct(min(o.lethal_them / o.win, 1))), "win")])
    return rows


def damage_text(o, ghost: bool = False) -> str:
    """e.g. "赢了打 4–9 · 输了掉 5–12": nearly all of the simulated damage (sim.spread). Against a ghost (a
    dead player's last board) only what you take: nobody takes the damage you deal."""
    def band(r):
        return str(r[0]) if r[0] == r[1] else f"{r[0]}–{r[1]}"
    parts = []
    if o.dealt and o.win >= 0.05 and not ghost:
        parts.append(t("赢了打 {d}", d=band(o.dealt)))
    if o.taken and o.loss >= 0.05:
        parts.append(t("输了掉 {d}", d=band(o.taken)))
    return "  ".join(parts)


def counter_rows(game: BgGame) -> list:
    """Numbers the game does not show, each only when it matters (HDT's rules): Blood Gems once
    above +3 or with a Quilboar on the board, the Undead bonus with an Undead on it, the deity
    once big or with three Aberrations."""
    c = game.counters
    if not c:
        return []
    board = [r for m in game.my_board for r in m.races]
    items = []
    gem = c.get("gem")
    if gem and (max(gem) > 3 or "QUILBOAR" in board):
        items.append(f"{t('血宝石')} +{gem[0]}/+{gem[1]}")
    if c.get("spell") and max(c["spell"]) > 1:
        items.append(f"{t('酒馆法术')} +{c['spell'][0]}/+{c['spell'][1]}")
    if c.get("elemental"):
        items.append(f"{t('元素|counter')} +{c['elemental'][0]}/+{c['elemental'][1]}")
    if c.get("undead") and ("UNDEAD" in board or "ALL" in board):
        a, h = c["undead"]
        items.append(f"{t('亡灵')} +{a}" + (f"/+{h}" if h else t(" 攻")))
    deity = c.get("deity")
    if deity and (max(deity) >= 25 or sum(1 for r in board if r in ("ABERRATION", "ALL")) >= 3):
        items.append(f"{t('神明')} {deity[0]}/{deity[1]}")
    if c.get("gold_next"):
        items.append(t("下回合 +{n} 铸币", n=c["gold_next"]))
    if c.get("free_refresh"):
        items.append(t("免费刷新 ×{n}", n=c["free_refresh"]))
    if c.get("max_gold"):
        items.append(t("铸币上限 {n}", n=c["max_gold"]))
    return [[Cell(item)] for item in items]


def fight_strip(game: BgGame, odds, pending: bool) -> Panel:
    """The combat being animated, in its own small window at the top of the game (where HDT puts
    Bob's Buddy): the simulated odds on the real warbands, damage, lethal chances."""
    o = game.opponents.get(game.next_opponent)
    ghost = o is not None and o.dead_turn is not None  # an odd number left: a dead player's last board
    name = o.hero_name if o is not None and o.hero_name else ""
    title = t("对 {name} 旧阵容", name=name) if ghost and name else t("对 {name}", name=name) if name else t("本场")
    if odds is None:
        return Panel("fight", title, rows=[[Cell(t("模拟中…") if pending else t("算不出"), "dim")]])
    rows = [[Cell(odds_text(odds), odds_style(odds) or "bold")]]
    if damage_text(odds, ghost):
        rows.append([Cell(damage_text(odds, ghost), "dim")])
    return Panel("fight", title, rows=rows + lethal_rows(odds))


TIMEWARP = "时空扭曲"  # the name prefix of a timewarped card


def timewarp_offer(game: BgGame):
    """The timewarp choice open now, or a choice of timewarped cards it led to (a Discover from a
    timewarp spell)."""
    o = game.offers[-1] if game.offers else None
    if o is None or o.picked or o.turn != game.turn:
        return None
    return o if o.category == "timewarp" or any(n.startswith(t(TIMEWARP)) for _, n in o.options) else None


def timewarp_rows(game: BgGame, m: Match | None = None) -> list:
    """Each option of the open timewarp choice, in the game's order, and how it fits: how many of
    its tribe you have on board, whether the comp you follow (`m`) uses it (lit; better than what stands on a place of it, in its
    card lists, its time-warp picks or named in full in its tips), or that this lobby lacks
    its tribe (nothing in the shop will back it up). The game shows the cards themselves, the
    countdown and the coins."""
    o = timewarp_offer(game)
    if o is None:
        return []
    board = Counter(r for minion in game.my_board for r in minion.races if r != "ALL")
    lobby = set(game.lobby_races)
    comp = m.comp if m is not None else None
    guide = {*comp.core, *comp.extra, *(n for card in comp.ranks for n in m.better(card))} if comp is not None else set()
    rows = [[Cell(t(TIMEWARP), "dim")]]
    for cid, name in o.options:
        short = name.removeprefix(t(TIMEWARP)).strip() or name
        races = cards.races_of(cid)
        notes, style = [], "dim"
        if "ALL" in races:
            notes.append(t("全种族"))
            style = ""
        else:
            have = sorted(((board[r], r) for r in races if board[r]), reverse=True)
            if have:
                notes.append(f"{race_name(have[0][1])}×{have[0][0]}")
                style = "good"
            elif races and lobby and not set(races) & lobby:
                notes.append(t("本局没有"))
        if name in guide or short in guide or comp is not None and comp.mentions(cid):
            style = "hot"  # take it: lit like the guide's cards in the shop (a note would not fit the strip)
        rows.append([Cell("  ".join([short] + notes), style)])
    return rows


# Not in it: ending the turn, which the player cannot do (the clock does).
ADVICE = {"refresh": "刷新", "upgrade": "升本", "freeze": "冻结", "power": "英雄技能", "gift": "黑暗赠礼"}


def which(twin) -> str:
    """Which of the minions of one name, `twin` as bgsim counts them: [2, 3] is the second of three."""
    if not twin:
        return ""
    k, n = twin
    return " " + (t(("左边的", "右边的")[k - 1]) if n == 2 else t("左数第 {k} 个", k=k))


def advice_text(a: dict) -> str:
    """One action of the advisor (sim/src/advise.rs `describe`, `aim`) in a few words; "" for one
    that says nothing to do."""
    kind = a.get("kind", "")
    name = cards.name_of(a["card"]) if a.get("card") else ""
    aim = SEP + t(("左边", "右边")[a["mode"]]) if a.get("mode") in (0, 1) else ""
    if a.get("on"):  # what it is used on
        on = a["on"]
        aim += SEP + t("给 {name}", name=cards.name_of(on["card"])) + which(on.get("twin"))
    if kind == "play":
        where = SEP + t("第 {n} 位", n=a["pos"] + 1) if a.get("pos") is not None else ""
        return t("打出 {name}", name=name) + where + aim
    if kind == "magnetize":
        if not a.get("target"):
            return t("打出 {name}", name=name)
        return name + SEP + t("吸附到 {name}", name=cards.name_of(a["target"])) + which(a.get("twin"))
    if kind == "move":
        return t("{name} 移到第 {n} 位", name=name, n=a["to"] + 1)
    verb = {"buy": "买 {name}", "sell": "卖 {name}", "choose": "选 {name}", "activate": "使用 {name}"}.get(kind)
    text = t(verb, name=name) + which(a.get("twin")) if verb else t("技能 {name}", name=name) if kind == "power" and name \
        else t(ADVICE[kind]) if kind in ADVICE else ""
    return text + aim if text else ""


def advice_rows(advice) -> list:
    """The advisor's next action: `advice` is (its answer, fresh). Before the turn ends the moves
    that win more simulated fights come first. An answer for an earlier state stays, dimmed,
    until the new one comes (a few tenths of a second)."""
    if advice is None or advice[0] is None:
        return []
    answer, fresh = advice
    first = (answer.get("order") or [answer["best"]])[0]
    # A long name goes on its own line whole ("吸附到" stays on the one before).
    text = SEP.join(x.replace(" ", SEP, 1) if text_width(x) > TEXT_CHARS and not english() else x
                    for x in advice_text(first).split(SEP))
    return text_rows(t("建议"), text, "gold" if fresh else "dim") if text else []


def advice_marks(game: BgGame, advice) -> list[tuple[int, int, str]]:
    """(slot, slots, label) on the shop card the advisor buys next. Only its best action: its
    runner-up marked too said "buy" while the advice was to refresh or level."""
    if advice is None or advice[0] is None or not advice[1] or not game.shop_slots:
        return []
    best, n = advice[0]["best"], len(game.shop_slots)
    i = best.get("i") if best.get("kind") == "buy" else None
    return [(i, n, t("买"))] if isinstance(i, int) and 0 <= i < n else []


def left_block(game: BgGame, odds=None, in_fight=False, target: Match | None = None, advice=None) -> Panel:
    """The left strip, from the top of the leaderboard down: what helps this game's decisions and
    nothing that is only a record of past games, nor what the game shows (its five tribes: the
    tabs only to click in unknown ones early on). While a timewarp choice is open, how its
    options fit (`target`: the guide you follow); then deity, rule, counters, and the
    next opponent once its board has been seen, with the simulated odds of the next fight when
    that board is fresh (`odds`: (Odds, turn seen) or None). The advisor's next action first, when
    it is on (`advice`, see advice_rows).
    in_fight: the client animates a combat; `game` is then the state when it began."""
    about = []
    if game.deity_dbf and "ABERRATION" in game.lobby_races and cards.name_of_dbf(game.deity_dbf):
        about.append([Cell(t("神明"), "dim"), Cell(cards.name_of_dbf(game.deity_dbf))])
    if game.anomaly_dbf and cards.name_of_dbf(game.anomaly_dbf):
        about.append([Cell(t("规则"), "dim"), Cell(cards.name_of_dbf(game.anomaly_dbf))])
    about += counter_rows(game)
    if game.won_already:
        fight = [[Cell(t("名次"), "dim"), Cell(t("第 1 名已定"), "good")]]
    else:
        fight = opponent_rows(game, in_fight) + (odds_rows(odds) if odds is not None and not in_fight else [])
    rows = []
    advice_ = [] if in_fight or game.won_already else advice_rows(advice)
    for section in (advice_, [] if in_fight else timewarp_rows(game, target), about, fight):
        if section:
            rows += ([[]] if rows else []) + section  # [] draws a small gap
    return Panel("ingame", watched(game.hero_name or t("酒馆战棋"), game), rows=rows, compact=True)


def banner(game: BgGame, in_fight=False, fight_odds=None, fight_pending=False, odds=None, strip=True) -> Panel | None:
    """The band above the tavern keeper, centred: in a combat being animated its simulated odds
    (HDT's Bob's Buddy; `strip`: the player wants them); in the shop phase, and only then, a
    warning that the next fight can kill you or the opponent: from the simulation `odds` ((Odds,
    turn the board was seen)) when that board is fresh, else the deterministic bound of damage_rows,
    with its share from an older board's simulation when there is one."""
    if game.won_already or game.finished or game.duos:  # Duos: both boards fight, one health per team
        return None
    if in_fight:
        return fight_strip(game, fight_odds, fight_pending) if strip else None
    if fresh(game, odds) is not None:
        rows = lethal_rows(odds[0])
    else:
        # The bound says a kill is possible. A board that old cannot say who wins, but it can say how
        # often a win (or a loss) kills: shown with the board it assumed.
        sim = {r[0].style: r for r in lethal_rows(odds[0])} if odds is not None else {}
        rows = [sim[r[0].style] + [Cell(t("按第 {n} 回合阵容", n=odds[1]), "dim")] if r[0].style in sim else r
                for r in damage_rows(game)]
    return Panel("banner", t("下一场"), rows=rows) if rows else None
