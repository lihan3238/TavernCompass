//! complab: how far a comp grows, in whole simulated games, and how its boards fare against
//! real ones.
//!
//! One seat follows a plan (a card list in priority order and a levelling curve); the engine's bot
//! plays the other seven. The plan's seat cannot die (its Health is set very high; the damage it
//! takes is reported instead), so every game reaches the last snapshot turn. When it ends a turn
//! listed in `snap`, its board is taken as it goes to combat and fought against every board of
//! the panel for that turn (real boards from logged games, in bgsim's SIDE format).
//!
//! Reads one job (JSON) on stdin:
//!   {"games": 40, "seed": 1, "snap": [8, 10, 12, 14], "fights": 20, "threads": 16,
//!    "cfg": {RulesConfig fields},
//!    "plans": [{"name": "星元机械", "tribes": ["MECHANICAL"], "cards": ["星元自动机", ...],
//!               "curve": [1, 2, 2, 3, 3, 4, 4, 5, 5, 6], "start": {"turn": 9, "tier": 5}}],
//!    "panel": {"12": [SIDE, ...]}}         (or "panel_file": a path to that map, read on the turns in `snap`)
//! `threads` defaults to 4: the game this is meant to help may be running on the same machine.
//! A job with an "expert" object is played by a look-ahead pilot instead (expert.rs).
//! A job {"meet": [{"turn": 13, "side": SIDE, "opps": [SIDE, ...]}, ...], "fights": 4, "threads": 8} plays
//! no games: each side fights its opponents as they stand, one line each, in order:
//!   {"share": win share, a tie half, "gains": [[atk, hp] a minion keeps after the fight, the median]}
//! `cards` are Chinese card names (the engine's name_zh) or card ids. `curve[t - 1]` is the
//! tier to reach on turn t (the last entry holds after). Writes one JSON line per game:
//!   {"plan": 0, "game": 3, "seed": 4, "lobby": [...], "hero": "...", "taken": [damage per turn],
//!    "snaps": {"12": {"tier": 5, "board": [[name, atk, hp, golden]], "stats": 812,
//!                     "win": 230, "tie": 12, "n": 400}}, "unknown": [names not found]}

#[path = "../../../sim/src/side.rs"]
#[allow(dead_code)]
mod side;
mod expert;
mod meet;

use std::collections::BTreeMap;
use std::io::{Read, Write};

use hsbg_engine::actions::{Action, N_BOARD, N_HAND, N_SHOP};
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::engine::Phase;
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Continuation, Item, Minion, Pending};
use hsbg_engine::types::Kw;
use hsbg_engine::{Game, RulesConfig, bot};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
struct PlanIn {
    name: String,
    #[serde(default)]
    tribes: Vec<String>,
    cards: Vec<String>,
    /// Tavern spells of the plan of which one copy stays in hand (cards that cast copies of it).
    #[serde(default)]
    hold: Vec<String>,
    #[serde(default)]
    curve: Vec<u8>,
    #[serde(default)]
    start: Option<StartIn>,
}

/// Start from a finished comp: as turn `turn` begins, the board is cleared, the tier set and
/// `cards` (the first 7 minions of the plan when empty) and one copy of each spell to `hold` put in
/// hand, for the plan to play.
#[derive(Deserialize, Clone)]
struct StartIn {
    turn: u32,
    tier: u8,
    #[serde(default)]
    cards: Vec<String>,
}

#[derive(Deserialize)]
struct Job {
    #[serde(default = "forty")]
    games: u64,
    #[serde(default)]
    seed: u64,
    snap: Vec<u32>,
    #[serde(default = "twenty")]
    fights: u32,
    #[serde(default)]
    threads: usize,
    /// One line per plan instead of one per game: its games' stats and fight totals by turn.
    #[serde(default)]
    summary: bool,
    #[serde(default)]
    cfg: Value,
    plans: Vec<PlanIn>,
    #[serde(default)]
    panel: Panel,
    /// A file holding `panel`, for a job sent to another machine many times with the same panel.
    #[serde(default)]
    panel_file: Option<String>,
}

fn forty() -> u64 {
    40
}

fn twenty() -> u32 {
    20
}

/// A seat that cannot die: what it would have lost is in `taken`.
const UNDYING: i32 = 1_000_000;

/// Tier to reach on each turn when a plan gives no curve: 2 on turn 2, 3 on 4, 4 on 6, 5 on 8,
/// 6 on 10 (the common "level on even turns" line).
const CURVE: [u8; 10] = [1, 2, 2, 3, 3, 4, 4, 5, 5, 6];

struct Plan {
    cards: Vec<CardId>, // normal (non-golden) ids, best first
    hold: Vec<CardId>,
    curve: Vec<u8>,
    start: Option<(u32, u8, Vec<CardId>)>,
}

fn base(c: CardId) -> CardId {
    db().get(c).normal.unwrap_or(c)
}

fn lookup(name: &str) -> Option<CardId> {
    if let Some(c) = db().find(name) {
        return Some(base(c));
    }
    db().iter()
        .filter(|c| c.name_zh == name && c.normal.is_none())
        .find(|c| c.pools.minion || c.pools.spell || c.kind == CardKind::Minion)
        .or_else(|| db().iter().find(|c| c.name_zh == name && c.normal.is_none()))
        .map(|c| c.cid)
}

impl Plan {
    fn rank(&self, c: CardId) -> Option<usize> {
        let b = base(c);
        self.cards.iter().position(|x| *x == b)
    }

    /// The hand slot of the spell to keep: the first copy of one the plan holds.
    fn held(&self, pl: &hsbg_engine::state::Player) -> Option<usize> {
        pl.hand.iter().position(|h| matches!(&h.item, Item::Spell { card, .. } if self.hold.contains(&base(*card))))
    }

    fn target_tier(&self, turn: u32) -> u8 {
        let c = if self.curve.is_empty() { &CURVE[..] } else { &self.curve[..] };
        c[(turn.max(1) as usize - 1).min(c.len() - 1)]
    }
}

fn value(m: &Minion) -> i32 {
    bot::minion_value(m)
}

fn item_value(i: &Item) -> i32 {
    match i {
        Item::Minion(m) => value(m),
        Item::Spell { card, .. } => 2 + db().get(*card).tier as i32,
    }
}

/// How many of this card we hold (board and hand): a third copy makes a golden one.
fn copies(g: &Game, p: usize, c: CardId) -> usize {
    let pl = &g.players[p];
    let b = base(c);
    pl.board.iter().filter(|m| !m.golden && base(m.card) == b).count()
        + pl.hand.iter().filter(|h| matches!(&h.item, Item::Minion(m) if !m.golden) && base(h.item.card()) == b).count()
}

/// Sort key of a card to buy or keep: plan cards by rank, then pairs, then the rest by value.
fn want(g: &Game, p: usize, plan: &Plan, it: &Item) -> i64 {
    let c = it.card();
    let pair = matches!(it, Item::Minion(m) if !m.golden) && copies(g, p, c) >= 1;
    match plan.rank(c) {
        Some(r) => 1_000_000 - 1000 * r as i64 + if pair { 500 } else { 0 },
        None => item_value(it) as i64 + if pair { 40 } else { 0 },
    }
}

fn keep_value(plan: &Plan, m: &Minion) -> i64 {
    match plan.rank(m.card) {
        Some(r) => 1_000_000 - 1000 * r as i64 + if m.golden { 500 } else { 0 },
        None => value(m) as i64,
    }
}

fn choose(g: &Game, p: usize, plan: &Plan, top: &Pending) -> Option<Action> {
    match top {
        Pending::Discover { options, .. } => {
            let i = (0..options.len()).max_by_key(|i| want(g, p, plan, &options[*i]))?;
            Some(Action::Choose(i))
        }
        Pending::Timewarp { options, chronum, .. } => {
            let i = (0..options.len())
                .filter(|i| options[*i].1 <= *chronum)
                .max_by_key(|i| (plan.rank(options[*i].0.card()).map(|r| 100 - r as i64), options[*i].1))
                .unwrap_or(options.len());
            Some(Action::Choose(i))
        }
        Pending::Target { options, cont } => {
            let pl = &g.players[p];
            let text = |c: CardId| db().get(c).text_zh.as_str();
            let source = match cont {
                Continuation::Activate { eid } | Continuation::Battlecry { eid, .. } => {
                    pl.board.iter().find(|m| m.eid == *eid).map(|m| m.card)
                }
                Continuation::Spell { card, .. } => Some(*card),
                Continuation::HandSpell { hid, .. } => pl.hand.iter().find(|h| h.hid == *hid).map(|h| h.item.card()),
                _ => None,
            };
            let ours = |e: &hsbg_engine::types::EntityId| pl.board.iter().find(|m| m.eid == *e);
            if source.is_some_and(|c| text(c).contains("消灭")) {
                // Destroys the target: only a minion the plan does not need, else not at all.
                let victim = (0..options.len())
                    .filter(|i| ours(&options[*i]).is_some_and(|m| plan.rank(m.card).is_none()))
                    .min_by_key(|i| ours(&options[*i]).map_or(0, |m| keep_value(plan, m)));
                return Some(victim.map_or(Action::Cancel, Action::Choose));
            }
            let i = (0..options.len()).max_by_key(|i| match ours(&options[*i]) {
                Some(m) => {
                    let echo = if text(m.card).contains("对本随从施放法术") { 10_000_000 } else { 0 };
                    echo + keep_value(plan, m) + (m.atk + m.hp) as i64
                }
                None => 0,
            })?;
            Some(Action::Choose(i))
        }
        _ => None,
    }
}

/// One action for the plan's seat.
fn act(g: &mut Game, p: usize, plan: &Plan, refreshes: &mut u32) -> Action {
    if let Some(top) = g.players[p].pending.last().cloned() {
        if let Some(a) = choose(g, p, plan, &top)
            && g.legal_mask(p)[a.encode()]
        {
            return a;
        }
        return bot::choose_action(g, p);
    }
    if g.phase != Phase::Recruit || g.players[p].actions_this_turn > 120 {
        return Action::EndTurn;
    }
    let mask = g.legal_mask(p);
    let legal = |a: Action| mask[a.encode()];
    let pl = &g.players[p];
    let size = g.cfg.board_size;
    let worst = pl
        .board
        .iter()
        .enumerate()
        .take(N_BOARD)
        .min_by_key(|(_, m)| keep_value(plan, m))
        .map(|(i, m)| (i, keep_value(plan, m)));

    // 1. Play what is in hand: Magnetic minions onto the best Mech, spells at once.
    for (h, card) in pl.hand.iter().enumerate().take(N_HAND) {
        match &card.item {
            Item::Minion(m) => {
                if m.has(Kw::MAGNETIC) {
                    // A keyword it gives (Divine Shield...) goes to a host without it.
                    let gives = [Kw::DIVINE_SHIELD, Kw::TAUNT, Kw::REBORN, Kw::WINDFURY, Kw::VENOMOUS];
                    let host = (0..pl.board.len().min(N_BOARD))
                        .filter(|b| legal(Action::Magnetize { hand: h, board: *b }))
                        .max_by_key(|b| {
                            let x = &pl.board[*b];
                            let new = gives.iter().filter(|k| m.has(**k) && !x.has(**k)).count() as i64;
                            new * 100_000_000 + keep_value(plan, x) + (x.atk + x.hp) as i64
                        });
                    if let Some(b) = host {
                        return Action::Magnetize { hand: h, board: b };
                    }
                }
                let pos = pl.board.len();
                if pos < size && legal(Action::Play { hand: h, pos }) {
                    return Action::Play { hand: h, pos };
                }
                // Board full: make room if this one is worth more than the worst on board.
                if let Some((wi, wv)) = worst
                    && keep_value(plan, m) > wv + 2
                    && legal(Action::Sell(wi))
                {
                    return Action::Sell(wi);
                }
            }
            Item::Spell { .. } => {
                if legal(Action::Play { hand: h, pos: 0 }) && plan.held(pl) != Some(h) {
                    return Action::Play { hand: h, pos: 0 };
                }
            }
        }
    }
    // 2. Level on the curve.
    if pl.tier < plan.target_tier(g.turn) && legal(Action::Upgrade) && pl.gold >= g.upgrade_price(p) {
        return Action::Upgrade;
    }
    // 3. Buy: plan cards first, then pairs, then the best card while there is room.
    let minions = pl.board.len() + pl.hand.iter().filter(|h| matches!(h.item, Item::Minion(_))).count();
    let best = pl
        .shop
        .iter()
        .enumerate()
        .take(N_SHOP)
        .filter(|(i, _)| legal(Action::Buy(*i)))
        .max_by_key(|(_, s)| want(g, p, plan, &s.item));
    // 3a. Plan cards and triples first.
    if let Some((i, s)) = best {
        let is_minion = matches!(s.item, Item::Minion(_));
        let planned = plan.rank(s.item.card()).is_some();
        let triple = is_minion && copies(g, p, s.item.card()) >= 2;
        let magnetic = matches!(&s.item, Item::Minion(m) if m.has(Kw::MAGNETIC)) && !pl.board.is_empty();
        if (planned || triple) && (!is_minion || minions < size || triple || magnetic) {
            return Action::Buy(i);
        }
    }
    // 3b. Activations ("发动"), before fillers and rolling; one that destroys a friendly minion
    // only when one the plan does not need is there.
    for i in 0..pl.board.len().min(N_BOARD) {
        if legal(Action::Activate(i)) {
            let destroys = db().get(pl.board[i].card).text_zh.contains("消灭");
            let spare = pl.board.iter().enumerate().any(|(k, m)| k != i && plan.rank(m.card).is_none());
            if !destroys || spare {
                return Action::Activate(i);
            }
        }
    }
    if let Some((i, s)) = best {
        let w = want(g, p, plan, &s.item);
        let is_minion = matches!(s.item, Item::Minion(_));
        let triple = is_minion && copies(g, p, s.item.card()) >= 2;
        let planned = plan.rank(s.item.card()).is_some();
        if !is_minion {
            if planned || pl.gold >= 3 + g.minion_price(p) {
                return Action::Buy(i);
            }
        } else if minions < size || triple {
            // From turn 6 gold goes to plan cards and rolling for them; a filler only fills a gap.
            let spare = g.turn < 6 || minions < size.saturating_sub(2) || pl.gold >= 2 * g.minion_price(p);
            if planned || triple || (w > 0 && spare) {
                return Action::Buy(i);
            }
        } else if let Some((wi, wv)) = worst
            && w > wv + 4
            && legal(Action::Sell(wi))
        {
            return Action::Sell(wi);
        }
    }
    // 4. Hero power, activated minions.
    for slot in 0..hsbg_engine::actions::N_POWERS {
        if legal(Action::HeroPower(slot)) && pl.gold >= 2 {
            return Action::HeroPower(slot);
        }
    }
    // 5. Keep a plan card we cannot afford; spend the rest rolling for plan cards.
    let held = pl.shop.iter().any(|s| plan.rank(s.item.card()).is_some());
    if held && !pl.is_frozen() && legal(Action::Freeze) {
        return Action::Freeze;
    }
    if !held && legal(Action::Refresh) && pl.gold >= 1 && *refreshes < 25 {
        *refreshes += 1;
        return Action::Refresh;
    }
    Action::EndTurn
}

fn assemble(g: &mut Game, p: usize, tier: u8, cards: &[CardId], hold: &[CardId]) {
    use hsbg_engine::debug::{DebugCmd, run_debug};
    let _ = run_debug(g, DebugCmd::ClearZone { p, zone: "board".into() });
    let _ = run_debug(g, DebugCmd::ClearZone { p, zone: "hand".into() });
    g.players[p].tier = tier;
    for c in hold {
        let _ = run_debug(g, DebugCmd::AddSpell { p, zone: "hand".into(), card: db().get(*c).id.clone(), data: 0 });
    }
    for c in cards.iter().take(7) {
        let id = db().get(*c).id.clone();
        let _ = run_debug(g, DebugCmd::AddMinion { p, zone: "hand".into(), card: id, pos: None, golden: false, atk: None, hp: None });
    }
}

fn wipe(g: &mut Game, p: usize) {
    let pl = &mut g.players[p];
    pl.pending.clear();
    pl.hand.clear();
    pl.stats = Default::default();
    pl.effects.clear();
    pl.quests.clear();
    pl.counters.clear();
    pl.board.clear();
    pl.powers.clear();
    pl.trinkets.clear();
    pl.rewards.clear();
    pl.deity = None;
    pl.owed.clear();
    pl.alive = true;
}

/// Our board (seat `p` of `snap`) against each panel side: (wins, ties, fights).
fn fight(snap: &Game, p: usize, panel: &[side::SideIn], fights: u32, seed: u64) -> (u32, u32, u32) {
    let (mut win, mut tie, mut n) = (0, 0, 0);
    let opp = (p + 1) % snap.players.len();
    for (k, s) in panel.iter().enumerate() {
        let mut g = snap.clone();
        wipe(&mut g, opp);
        let (mut unknown, mut unmatched) = (vec![], vec![]);
        side::set_side(&mut g, opp, s, &mut unknown, &mut unmatched);
        for i in 0..fights {
            let mut c = g.clone();
            c.rng = Rng::new(seed ^ (k as u64 * 7919 + i as u64 + 1).wrapping_mul(0x9E37_79B9_7F4A_7C15));
            let out = c.simulate_combat(p, Some(opp), None);
            n += 1;
            match out.winner {
                0 => win += 1,
                2 => tie += 1,
                _ => {}
            }
        }
    }
    (win, tie, n)
}

fn board_json(g: &Game, p: usize) -> Value {
    let b: Vec<Value> = g.players[p]
        .board
        .iter()
        .map(|m| json!([db().get(m.card).name_zh, m.atk, m.hp, m.golden]))
        .collect();
    Value::Array(b)
}

/// What a game has recorded so far: snapshots, damage taken per turn, the turn it is on.
#[derive(Clone)]
struct Track {
    snaps: serde_json::Map<String, Value>,
    taken: Vec<i32>,
    health: i32,
    turn: u32,
}

/// A new turn began: the damage of the last combat is noted and the seat made undying again.
fn new_turn(g: &mut Game, me: usize, tr: &mut Track) {
    tr.turn = g.turn;
    if g.phase == Phase::Recruit {
        if g.players[me].health < UNDYING / 2 {
            g.players[me].health = UNDYING; // just after hero choice
        } else {
            tr.taken.push(tr.health - g.players[me].health);
        }
        g.players[me].health = UNDYING;
        tr.health = UNDYING;
    }
}

fn new_game(job: &Job, cfg: &RulesConfig, tribes: &[String], seed: u64) -> Game {
    let mut cfg = cfg.clone();
    cfg.lobby_types = tribes.to_vec();
    let last = job.snap.iter().copied().max().unwrap_or(14);
    cfg.continue_until_turn = cfg.continue_until_turn.max(last + 1);
    Game::new(seed, cfg)
}

/// Every seat by the bot until the recruit phase of turn `stop` begins: the part of a game that
/// is the same whatever the plan, played once for all plans that start from a finished comp.
fn prefix(mut g: Game, me: usize, stop: u32, tr: &mut Track) -> Game {
    let mut guard = 0;
    while !g.is_over() && g.stopped_reason.is_none() && guard < 200_000 {
        guard += 1;
        if g.turn != tr.turn {
            if g.phase == Phase::Recruit && g.turn >= stop {
                break;
            }
            new_turn(&mut g, me, tr);
        }
        let mut progressed = false;
        for q in 0..g.players.len() {
            if g.needs_action(q) {
                progressed |= bot::play_turn(&mut g, q);
            }
        }
        if !progressed {
            break;
        }
    }
    g
}

fn finish(job: &Job, plan: &Plan, mut g: Game, seed: u64, mut tr: Track) -> Value {
    let me = 0usize;
    let last = job.snap.iter().copied().max().unwrap_or(14);
    let mut refreshes = 0u32;
    let mut guard = 0u32;
    while !g.is_over() && g.stopped_reason.is_none() && guard < 200_000 {
        guard += 1;
        if g.turn != tr.turn {
            refreshes = 0;
            if g.phase == Phase::Recruit
                && let Some((t, tier, cards)) = &plan.start
                && *t == g.turn
            {
                assemble(&mut g, me, *tier, cards, &plan.hold);
            }
            new_turn(&mut g, me, &mut tr);
            if tr.turn > last {
                break;
            }
        }
        if g.needs_action(me) {
            let a = act(&mut g, me, plan, &mut refreshes);
            if a == Action::EndTurn && g.phase == Phase::Recruit && job.snap.contains(&g.turn) {
                let key = g.turn.to_string();
                let stats: i32 = g.players[me].board.iter().map(|m| m.atk + m.hp).sum();
                let (win, tie, n) = match job.panel.get(&key) {
                    Some(panel) if !panel.is_empty() => fight(&g, me, panel, job.fights, seed ^ g.turn as u64),
                    _ => (0, 0, 0),
                };
                tr.snaps.insert(key, json!({"tier": g.players[me].tier, "board": board_json(&g, me), "stats": stats,
                                            "win": win, "tie": tie, "n": n}));
            }
            if g.apply(me, a).is_err() {
                let fallback = if g.players[me].pending.is_empty() {
                    Action::EndTurn
                } else if g.legal_mask(me)[Action::Cancel.encode()] {
                    Action::Cancel
                } else {
                    Action::Choose(0)
                };
                if g.apply(me, fallback).is_err() {
                    break;
                }
            }
            continue;
        }
        let mut progressed = false;
        for q in 0..g.players.len() {
            if q != me && g.needs_action(q) {
                progressed |= bot::play_turn(&mut g, q);
            }
        }
        if !progressed && !g.needs_action(me) {
            break;
        }
    }
    let lobby: Vec<&str> = hsbg_engine::types::Races::NAMES
        .iter()
        .enumerate()
        .filter(|(i, _)| g.lobby_races.intersects(hsbg_engine::types::Races(1 << i)))
        .map(|(_, n)| *n)
        .collect();
    let hero = g.players[me].hero.map(|h| db().get(h).name_zh.clone()).unwrap_or_default();
    json!({"seed": seed, "lobby": lobby, "hero": hero, "taken": tr.taken, "snaps": tr.snaps,
           "stopped": g.stopped_reason.map(|r| format!("{r:?}"))})
}

/// `complab catalog`: the shop pool's minions and spells and the Timewarped Tavern's minions, one
/// JSON line each.
fn catalog() {
    let mut o = std::io::stdout().lock();
    for d in db().iter() {
        let minion = d.kind == CardKind::Minion && (d.pools.minion || d.pools.timewarp);
        if d.normal.is_some() || !(minion || d.pools.spell) {
            continue;
        }
        let races: Vec<&str> = hsbg_engine::types::Races::NAMES
            .iter()
            .enumerate()
            .filter(|(i, _)| d.races.intersects(hsbg_engine::types::Races(1 << i)))
            .map(|(_, n)| *n)
            .collect();
        let pool = if d.pools.timewarp { "timewarp" } else if minion { "shop" } else { "spell" };
        let _ = writeln!(o, "{}", json!({"id": d.id, "name": d.name_zh, "tier": d.tier, "races": races, "pool": pool}));
    }
}

fn main() {
    match std::env::args().nth(1).as_deref() {
        Some("catalog") => catalog(),
        // One job per line, each answered by its lines and then {"done": true}: a driver on another
        // machine keeps one connection and one process for a whole search.
        Some("serve") => {
            for line in std::io::stdin().lines() {
                let line = line.expect("stdin");
                if line.trim().is_empty() {
                    continue;
                }
                run(&line);
                println!("{}", json!({"done": true}));
            }
        }
        _ => {
            let mut input = String::new();
            std::io::stdin().read_to_string(&mut input).expect("stdin");
            run(&input);
        }
    }
}

fn run(job: &str) {
    let v: Value = serde_json::from_str(job).expect("bad job");
    if v["meet"].is_array() {
        meet::run_job(serde_json::from_value(v).expect("bad meet job"));
    } else if v["expert"].is_object() {
        expert::run_job(serde_json::from_value(v).expect("bad expert job"));
    } else {
        run_job(serde_json::from_value(v).expect("bad job"));
    }
}

type Panel = BTreeMap<String, Vec<side::SideIn>>;

fn read_panel(file: &str) -> Panel {
    serde_json::from_str(&std::fs::read_to_string(file).expect("panel file")).expect("bad panel file")
}

/// The engine's default rules with the job's changes.
fn rules(over: &Value) -> RulesConfig {
    let mut cfg = serde_json::to_value(RulesConfig::default()).expect("config");
    if let (Value::Object(base), Value::Object(over)) = (&mut cfg, over) {
        for (k, v) in over {
            base.insert(k.clone(), v.clone());
        }
    }
    serde_json::from_value(cfg).expect("bad cfg")
}

/// The plans with their cards looked up, and the names nothing was found for.
fn read_plans(plans: &[PlanIn]) -> (Vec<Plan>, Vec<String>) {
    let mut unknown = vec![];
    let out = plans
        .iter()
        .map(|p| {
            let mut ids = |names: &[String]| -> Vec<CardId> {
                let found = names.iter().filter_map(|n| {
                    let c = lookup(n);
                    if c.is_none() {
                        unknown.push(n.clone());
                    }
                    c
                });
                found.collect()
            };
            let (cards, hold) = (ids(&p.cards), ids(&p.hold));
            let start = p.start.as_ref().map(|st| {
                let minion = |c: &CardId| db().get(*c).kind == CardKind::Minion;
                let named = if st.cards.is_empty() { cards.iter().copied().filter(minion).collect() } else { ids(&st.cards) };
                (st.turn, st.tier, named)
            });
            Plan { cards, hold, curve: p.curve.clone(), start }
        })
        .collect();
    (out, unknown)
}

fn run_job(mut job: Job) {
    if let Some(f) = &job.panel_file {
        job.panel = read_panel(f).into_iter().filter(|(t, _)| job.snap.iter().any(|s| s.to_string() == *t)).collect();
    }
    let cfg = rules(&job.cfg);
    let (plans, unknown) = read_plans(&job.plans);
    // Plans that start from a finished comp on the same turn, in the same kind of lobby, share
    // the game before it: played once per seed, then copied for each plan (the same lobby and
    // random numbers for all of them, so they are compared on equal terms).
    let mut groups: BTreeMap<(Vec<String>, u32), Vec<usize>> = BTreeMap::new();
    for (i, p) in plans.iter().enumerate() {
        let from = p.start.as_ref().map_or(0, |s| s.0);
        groups.entry((job.plans[i].tribes.clone(), from)).or_default().push(i);
    }
    // In parts, so a job of many plans and few games still keeps every thread busy.
    let groups: Vec<((Vec<String>, u32), Vec<usize>)> =
        groups.into_iter().flat_map(|(k, v)| v.chunks(64).map(|c| (k.clone(), c.to_vec())).collect::<Vec<_>>()).collect();
    let tasks: Vec<(usize, u64)> = (0..groups.len()).flat_map(|gi| (0..job.games).map(move |k| (gi, k))).collect();
    let threads = if job.threads > 0 { job.threads } else { 4 }.min(tasks.len().max(1));
    let next = std::sync::atomic::AtomicUsize::new(0);
    let out = std::sync::Mutex::new(std::io::stdout());
    let sums: std::sync::Mutex<BTreeMap<usize, BTreeMap<String, (Vec<i64>, u64, u64, u64)>>> = Default::default();
    std::thread::scope(|sc| {
        for _ in 0..threads {
            sc.spawn(|| {
                loop {
                    let t = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                    let Some(&(gi, k)) = tasks.get(t) else { break };
                    let ((tribes, from), members) = &groups[gi];
                    let seed = job.seed + k + 1;
                    let mut tr = Track { snaps: serde_json::Map::new(), taken: vec![], health: UNDYING, turn: 0 };
                    let start = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        let g = new_game(&job, &cfg, tribes, seed);
                        if *from > 1 { prefix(g, 0, *from, &mut tr) } else { g }
                    }));
                    for &i in members {
                        let r = match &start {
                            Ok(g) => {
                                let (g, tr) = (g.clone(), tr.clone());
                                std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| finish(&job, &plans[i], g, seed, tr)))
                                    .unwrap_or_else(|_| json!({"seed": seed, "error": "engine panic"}))
                            }
                            Err(_) => json!({"seed": seed, "error": "engine panic"}),
                        };
                        let mut v = r;
                        if job.summary {
                            let mut sm = sums.lock().unwrap();
                            let by = sm.entry(i).or_default();
                            if let Some(snaps) = v["snaps"].as_object() {
                                for (t, x) in snaps {
                                    let e = by.entry(t.clone()).or_default();
                                    e.0.push(x["stats"].as_i64().unwrap_or(0));
                                    e.1 += x["win"].as_u64().unwrap_or(0);
                                    e.2 += x["tie"].as_u64().unwrap_or(0);
                                    e.3 += x["n"].as_u64().unwrap_or(0);
                                }
                            }
                            continue;
                        }
                        v["plan"] = json!(i);
                        v["game"] = json!(k);
                        v["name"] = json!(job.plans[i].name);
                        let mut o = out.lock().unwrap();
                        let _ = writeln!(o, "{v}");
                    }
                }
            });
        }
    });
    if job.summary {
        let mut o = out.lock().unwrap();
        for (i, by) in sums.into_inner().unwrap() {
            let snaps: serde_json::Map<String, Value> = by
                .into_iter()
                .map(|(t, (stats, win, tie, n))| (t, json!({"stats": stats, "win": win, "tie": tie, "n": n})))
                .collect();
            let _ = writeln!(o, "{}", json!({"plan": i, "name": job.plans[i].name, "summary": true, "snaps": snaps}));
        }
    }
    if !unknown.is_empty() {
        eprintln!("unknown cards: {unknown:?}");
    }
}
