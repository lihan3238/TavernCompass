"""The main panel during a game: tribes, counters, the next opponent, odds and warnings, the guide;
and the fight strip shown while a combat is animated."""
from __future__ import annotations

from .. import cards, ratings
from ..events import KEYWORD_ZH, RACE_ZH, BgGame
from ..guides import Comp, Match
from ..pool import refresh_any
from .base import (SEP, TEXT_CHARS, Cell, Panel, ago_text, board_summary, card_rows, hp_text, pct, race_tabs, text_rows,
                   text_width, watched)


def choice_rows(choices) -> list:
    """Lines to pick from, (action, text, picked) each: the picked one ticked."""
    return [row for action, text, on in choices
            for row in text_rows("✓" if on else "", text, "gold" if on else "", action, "gold")]


LISTED = 6  # guides to pick from before "全部"


def target_list(matches, picked: str | None, everything: bool = False) -> list:
    """What to play toward, to pick one: chosen for you (Session._target), or one of the guides that fit this lobby, the closest first (`picked`: a Comp.key):
    the core cards you have of how many, and the tier when there is one. Of several of one name (an
    original and its new version) only the closest, and LISTED of them until `everything`."""
    first: dict = {}
    for m in matches:
        if m.comp.name not in first or m.comp.key == picked:
            first[m.comp.name] = m
    shown = [m for k, m in enumerate(first.values()) if everything or k < LISTED or m.comp.key == picked]
    short = [m.comp.name.split("（")[0] for m in shown]
    guides = []
    for m, name in zip(shown, short):
        r = ratings.text(m.comp.learned, m.comp.rating)
        guides.append((f"guide:pick:{m.comp.key}", f"{name if short.count(name) == 1 else m.comp.name}"
                       f"  {len(m.have)}/{m.core}{f'  {r}' if r else ''}", m.comp.key == picked))
    rows = [[Cell("选阵容", "bold", "guide:list"), Cell("收起", "dim", "guide:list")],
            *choice_rows([("guide:auto", "自动选", picked is None)]),
            [], [Cell("攻略", "dim"), Cell("已有核心", "dim")], *choice_rows(guides)]
    if len(shown) < len(first):
        rows += text_rows("", f"全部 {len(first)} 篇 ▾", "dim", "guide:all")
    return rows


def plan_target(game: BgGame, plan: dict) -> Match:
    """The comp of the network's plan, as a guide's Match."""
    c = plan_comp(plan)
    return Match(c, [n for n in c.core if n in game.owned], [n for n in c.core if n not in game.owned])


def target_block(game: BgGame, m: Match | None, matches=(), pinned: str | None = None, listing: bool | str = False,
                 plan: dict | None = None, planning: bool = False) -> Panel | None:
    """The right strip: what to play toward (`m`, session.Session._target; None: nothing yet, and
    `planning` while the network's plan is being made): its core cards owned and missing, those
    in the shop now lit (buy before you refresh), the chance one refresh shows a missing one, the
    supporting cards in the shop, and when it is usually together. A click on its name lists what
    else there is (`listing`: True, or "all" the guides)."""
    if listing and matches:
        rows = target_list(matches, pinned, listing == "all")
    elif m is not None:
        rows = target_rows(game, m, m.comp.key == pinned, bool(matches), plan)
    elif planning:
        rows = [[Cell("计算中…", "dim")] + ([Cell("换", "dim", "guide:list")] if matches else [])]
    elif matches:
        rows = [[Cell("攻略", "dim", "guide:list"), Cell("选一篇 ▾", "", "guide:list")]]
    else:
        return None
    return Panel("guide", "推荐阵容", rows=rows, compact=True)


def target_rows(game: BgGame, m: Match, chosen: bool, more: bool, plan: dict | None) -> list:
    c = m.comp
    r = ratings.text(c.learned, c.rating)
    name = f"{c.name}  {len(m.have)}/{m.core}{f'  {r}' if r else ''}" if c.file else c.name
    rows = text_rows("攻略" if c.file else "阵容", name + ("  换" if more else ""), "gold" if chosen else "bold",
                     "guide:list" if more else None)
    lit = {n for n in game.shop if wanted(game, c, n)}
    rows += card_rows("有", m.have, "good", lit)  # on the board or in hand
    rows += card_rows("缺", m.missing, "", lit)
    p = refresh_any(game, m.missing) if m.missing else 0.0
    if p > 0:  # the missing ones at or below your tier, of this lobby's tribes
        rows += text_rows("刷新", f"{p:.0%} 出货" if p >= 0.01 else "不到 1% 出货")
    # Core cards of tribes this lobby does not have: they cannot come (guessed tribes: may not)
    rows += card_rows("本局没有" if game.races_certain else "可能没有", m.gone, "dim")
    # Support cards in the shop stand out less than core ones: worth a look, not a sure buy. Early
    # cards (过渡) only until the comp should be together. All of them for a guide you picked.
    support = c.support_at(game.turn)
    extra = {n for n in game.shop if n in support and n not in game.golden}
    if chosen or extra:
        rows += card_rows("辅助", support if chosen else [n for n in support if n in extra], "dim", extra, "gold")
    if c.timing:
        rows += text_rows("成型", c.timing)
    elif plan is not None and (plan.get("complete") or 0) > game.turn:
        rows += text_rows("成型", f"第 {plan['complete']} 回合")
    return rows


def target_marks(game: BgGame, m: Match | None) -> list[tuple[int, int, str]]:
    """(slot, slots in the shop row, label) for each core card in the shop still wanted (see
    `wanted`), put on the card itself (HSReplay's and Firestone's pins)."""
    if m is None or not game.shop_slots:
        return []
    n = len(game.shop_slots)
    return [(k, n, "核心") for k, name in enumerate(game.shop_slots) if wanted(game, m.comp, name)]


# A supporting card of the plan: on this share of the good rollouts' final boards (not a core one).
PLAN_SUPPORT = 0.25


def plan_comp(plan: dict) -> Comp:
    """The plan (sim/src/plan.rs) as a comp, for what reads one (wanted, timewarp_rows): its core
    cards, the supporting ones, its main tribes, by name."""
    def names(ids):
        return [n for n in map(cards.name_of, ids) if n]
    core = plan.get("core", [])
    support = [c["card"] for c in plan.get("cards", []) if c["card"] not in core and c["share"] >= PLAN_SUPPORT]
    return Comp(name=plan_tribes(plan), tribes=[t for t, m in plan.get("tribes", []) if m >= 1.5], core=names(core),
                extra=names(support))


def plan_tribes(plan: dict) -> str:
    """e.g. "龙 机械": the tribes a good final board has two or more of. Not how many: "海盗×3" read as
    three of a card (2026-12-23)."""
    main = [(t, m) for t, m in plan.get("tribes", []) if m >= 1.5][:2]
    return " ".join(RACE_ZH.get(t, t) for t, _ in main) or "混合"


def wanted(game: BgGame, comp, name: str) -> bool:
    """A core card of the comp you follow that is still worth buying: missing, or not golden yet."""
    return name in comp.core and name not in game.golden


def damage(tier: int, board, cap: int | None) -> tuple[int, bool]:
    """Damage a board deals if every minion survives: hero tier + the minions' tavern tiers,
    held to the early-game cap. Minions summoned during combat add theirs too, so it is an
    estimate. Returns (damage, cut by the cap)."""
    raw = tier + sum(m.tier for m in board)
    return (min(raw, cap), raw > cap) if cap else (raw, False)


def damage_rows(game: BgGame) -> list:
    """Warnings only: the next fight can kill us, or our board can finish the opponent."""
    o = game.opponents.get(game.next_opponent) if game.next_opponent else None
    if o is None or game.finished:
        return []
    rows = []
    if o.board and game.health is not None:
        d, _ = damage(o.tier, o.board, game.damage_cap)
        if d >= game.health:
            rows.append([Cell("输了可能死", "alert"), Cell(f"它满伤 {d}  你 {hp_text(game.health, game.armor)} 血", "dim")])
    if game.my_board and o.health is not None and o.dead_turn is None:
        d, _ = damage(game.tier, game.my_board, game.damage_cap)
        if d >= o.health:
            rows.append([Cell("赢了可能斩杀", "win"), Cell(f"你满伤 {d}  它 {hp_text(o.health, o.armor)} 血", "dim")])
    return rows


THREATS = [(k, KEYWORD_ZH[k]) for k in ("DIVINE_SHIELD", "TAUNT", "REBORN", "VENOMOUS", "POISONOUS", "WINDFURY")]


def threat_text(board) -> str:
    """e.g. "圣盾3 嘲讽2 金色1": the keywords that decide how a board is fought."""
    parts = [f"{name}{n}" for k, name in THREATS if (n := sum(1 for m in board if k in m.keywords))]
    gold = sum(1 for m in board if m.golden)
    return " ".join(parts + ([f"金色{gold}"] if gold else []))


def opponent_rows(game: BgGame, in_fight: bool = False) -> list:
    """The next opponent, once we have seen its board (before that the game's own leaderboard says
    all we know: its hero, health and tier). How old the board is comes first."""
    o = game.opponents.get(game.next_opponent) if game.next_opponent else None
    if o is None or not o.board:
        return []
    ghost = "  旧阵容" if o.dead_turn is not None else ""
    rows = [[Cell("对手", "dim"), Cell(f"{o.hero_name or '?'}  {o.tier} 本{ghost}")]]
    if not in_fight:  # in the fight its board is on the screen
        rows.append([Cell("上次", "dim"), Cell(f"{ago_text(game.turn - o.board_turn)}  {board_summary(o.board, 2)}",
                                              "bold" if game.turn - o.board_turn <= 2 else "")])
        if threat_text(o.board):
            rows.append([Cell(""), Cell(threat_text(o.board), "dim")])
    return rows


OFFER_KINDS = {"timewarp": "时空扭曲", "trinket": "饰品", "quest": "任务"}


def odds_rows(game: BgGame, shown) -> list:
    """Simulated odds of our board against the next opponent's last seen one (shown: (Odds,
    turn the opponent's board was seen) or None)."""
    if shown is None:
        return []
    o, seen = shown
    # against the board of the 上次 row above, which says how old it is; lethal lines are in the banner
    return [[Cell("模拟", "dim"), Cell(odds_text(o), odds_style(o))]]


def odds_text(o) -> str:
    return f"胜 {pct(o.win)}  平 {pct(o.tie)}  负 {pct(o.loss)}"


def odds_style(o) -> str:
    """Green when a win is clearly likely, red when a loss is."""
    return "good" if o.win >= 0.6 else "bad" if o.loss >= 0.6 else ""


# Win odds only against a board seen this recently: replayed against the board from the previous
# fight with the same seat, odds from boards 4-8 turns old said "100% win" for 5 of 11 fights
# that were lost (the boards had grown since); the one board 1 turn old was right.
SIM_MAX_AGE = 2


def fresh(game: BgGame, odds):
    """Shop-phase odds ((Odds, turn the board was seen) or None) if that board is recent enough."""
    return odds if odds is not None and game.turn - odds[1] <= SIM_MAX_AGE else None


def lethal_rows(o) -> list:
    """Death as a share of the losses: "if you lose, how likely it kills you", not a forecast of death."""
    rows = []
    if o.lethal_us >= 0.01 and o.loss > 0:
        rows.append([Cell(f"输了 {pct(min(o.lethal_us / o.loss, 1))} 会死", "alert")])
    if o.lethal_them >= 0.01 and o.win > 0:
        rows.append([Cell(f"赢了 {pct(min(o.lethal_them / o.win, 1))} 斩杀", "win")])
    return rows


def damage_text(o, ghost: bool = False) -> str:
    """e.g. "赢了打 4–9 · 输了掉 5–12": the middle 80% of the simulated damage. Against a ghost (a
    dead player's last board) only what you take: nobody takes the damage you deal."""
    def band(r):
        return str(r[0]) if r[0] == r[1] else f"{r[0]}–{r[1]}"
    parts = []
    if o.dealt and o.win >= 0.05 and not ghost:
        parts.append(f"赢了打 {band(o.dealt)}")
    if o.taken and o.loss >= 0.05:
        parts.append(f"输了掉 {band(o.taken)}")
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
        items.append(f"血宝石 +{gem[0]}/+{gem[1]}")
    if c.get("spell") and max(c["spell"]) > 1:
        items.append(f"酒馆法术 +{c['spell'][0]}/+{c['spell'][1]}")
    if c.get("elemental"):
        items.append(f"元素 +{c['elemental'][0]}/+{c['elemental'][1]}")
    if c.get("undead") and ("UNDEAD" in board or "ALL" in board):
        a, h = c["undead"]
        items.append(f"亡灵 +{a}" + (f"/+{h}" if h else " 攻"))
    deity = c.get("deity")
    if deity and (max(deity) >= 25 or sum(1 for r in board if r in ("ABERRATION", "ALL")) >= 3):
        items.append(f"神明 {deity[0]}/{deity[1]}")
    if c.get("gold_next"):
        items.append(f"下回合 +{c['gold_next']} 铸币")
    if c.get("free_refresh"):
        items.append(f"免费刷新 ×{c['free_refresh']}")
    if c.get("max_gold"):
        items.append(f"铸币上限 {c['max_gold']}")
    return [[Cell(item)] for item in items]


def fight_strip(game: BgGame, odds, pending: bool) -> Panel:
    """The combat being animated, in its own small window at the top of the game (where HDT puts
    Bob's Buddy): the simulated odds on the real warbands, damage, lethal chances."""
    o = game.opponents.get(game.next_opponent)
    ghost = o is not None and o.dead_turn is not None  # an odd number left: a dead player's last board
    name = o.hero_name if o is not None and o.hero_name else ""
    title = f"对 {name} 旧阵容" if ghost and name else f"对 {name}" if name else "本场"
    if odds is None:
        return Panel("fight", title, rows=[[Cell("模拟中…" if pending else "算不出", "dim")]])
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
    return o if o.category == "timewarp" or any(n.startswith(TIMEWARP) for _, n in o.options) else None


def timewarp_rows(game: BgGame, comp=None) -> list:
    """Each option of the open timewarp choice, in the game's order, and how it fits: how many of
    its tribe you have on board, whether the comp you follow (comp) uses it (lit; in its card lists,
    or named in full in its tips: guides list their timewarp picks there), or that this lobby lacks
    its tribe (nothing in the shop will back it up). The game shows the cards themselves, the
    countdown and the coins."""
    o = timewarp_offer(game)
    if o is None:
        return []
    from collections import Counter
    board = Counter(r for m in game.my_board for r in m.races if r != "ALL")
    lobby = set(game.lobby_races)
    guide = set(comp.core) | set(comp.extra) if comp is not None else set()
    named = comp.mentioned if comp is not None else set()
    rows = [[Cell("时空扭曲", "dim")]]
    for cid, name in o.options:
        short = name.removeprefix(TIMEWARP) or name
        races = cards.races_of(cid)
        notes, style = [], "dim"
        if "ALL" in races:
            notes.append("全种族")
            style = ""
        else:
            have = sorted(((board[r], r) for r in races if board[r]), reverse=True)
            if have:
                notes.append(f"{RACE_ZH.get(have[0][1], have[0][1])}×{have[0][0]}")
                style = "good"
            elif races and lobby and not set(races) & lobby:
                notes.append("本局没有")
        if name in guide or short in guide or name in named:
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
    return " " + (("左边的", "右边的")[k - 1] if n == 2 else f"左数第 {k} 个")


def advice_text(a: dict) -> str:
    """One action of the advisor (sim/src/advise.rs `describe`, `aim`) in a few words; "" for one
    that says nothing to do."""
    kind = a.get("kind", "")
    name = cards.name_of(a["card"]) if a.get("card") else ""
    aim = f"{SEP}{('左', '右')[a['mode']]}边" if a.get("mode") in (0, 1) else ""
    if a.get("on"):  # what it is used on
        on = a["on"]
        aim += f"{SEP}给 {cards.name_of(on['card'])}{which(on.get('twin'))}"
    if kind == "play":
        where = f"{SEP}第 {a['pos'] + 1} 位" if a.get("pos") is not None else ""
        return f"打出 {name}{where}{aim}"
    if kind == "magnetize":
        return f"{name}{SEP}吸附到 {cards.name_of(a['target'])}{which(a.get('twin'))}" if a.get("target") else f"打出 {name}"
    if kind == "move":
        return f"{name} 移到第 {a['to'] + 1} 位"
    verb = {"buy": "买", "sell": "卖", "choose": "选", "activate": "使用"}.get(kind)
    text = f"{verb} {name}{which(a.get('twin'))}" if verb else f"技能 {name}" if kind == "power" and name else ADVICE.get(kind, "")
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
    text = SEP.join(x.replace(" ", SEP, 1) if text_width(x) > TEXT_CHARS else x for x in advice_text(first).split(SEP))
    return text_rows("建议", text, "gold" if fresh else "dim") if text else []


def advice_marks(game: BgGame, advice) -> list[tuple[int, int, str]]:
    """(slot, slots, label) on the shop card the advisor buys next. Only its best action: its
    runner-up marked too said "buy" while the advice was to refresh or level."""
    if advice is None or advice[0] is None or not advice[1] or not game.shop_slots:
        return []
    best, n = advice[0]["best"], len(game.shop_slots)
    i = best.get("i") if best.get("kind") == "buy" else None
    return [(i, n, "买")] if isinstance(i, int) and 0 <= i < n else []


def left_block(game: BgGame, odds=None, in_fight=False, comp=None, advice=None) -> Panel:
    """The left strip, from the top of the leaderboard down: what helps this game's decisions and
    nothing that is only a record of past games, nor what the game shows (its five tribes: the
    tabs only to click in unknown ones early on). While a timewarp choice is open, how its
    options fit (comp: the guide comp you follow, or None); then deity, rule, counters, and the
    next opponent once its board has been seen, with the simulated odds of the next fight when
    that board is fresh (`odds`: (Odds, turn seen) or None). The advisor's next action first, when
    it is on (`advice`, see advice_rows).
    in_fight: the client animates a combat; `game` is then the state when it began."""
    about = []
    if game.wrong_clicks:
        wrong = "、".join(RACE_ZH.get(r, r) for r in sorted(game.wrong_clicks))
        about.append([Cell("种族", "dim"), Cell(f"没有{wrong}", "bad")])
    if game.deity_dbf and "ABERRATION" in game.lobby_races and cards.name_of_dbf(game.deity_dbf):
        about.append([Cell("神明", "dim"), Cell(cards.name_of_dbf(game.deity_dbf))])
    if game.anomaly_dbf and cards.name_of_dbf(game.anomaly_dbf):
        about.append([Cell("规则", "dim"), Cell(cards.name_of_dbf(game.anomaly_dbf))])
    about += counter_rows(game)
    if game.won_already:
        fight = [[Cell("名次", "dim"), Cell("第 1 名已定", "good")]]
    else:
        fight = opponent_rows(game, in_fight) + (odds_rows(game, odds) if odds is not None and not in_fight else [])
    rows = []
    advice_ = [] if in_fight or game.won_already else advice_rows(advice)
    for section in (advice_, [] if in_fight else timewarp_rows(game, comp), about, fight):
        if section:
            rows += ([[]] if rows else []) + section  # [] draws a small gap
    return Panel("ingame", watched(game.hero_name or "酒馆战棋", game), rows=rows, tabs=race_tabs(game), tabs_per_row=5,
                 compact=True)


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
        sim = {r[0].text[:2]: r for r in lethal_rows(odds[0])} if odds is not None else {}
        rows = [sim[r[0].text[:2]] + [Cell(f"按第 {odds[1]} 回合阵容", "dim")] if r[0].text[:2] in sim else r
                for r in damage_rows(game)]
    return Panel("banner", "下一场", rows=rows) if rows else None
