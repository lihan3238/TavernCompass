//! Self-play arena for training a Battlegrounds recruit policy on engine/.
//!
//! Many eight-player games run at once. Every seat not given to the engine's bot is played by a
//! network, which Python runs between the calls (tcai/play.py), one round at a time:
//!
//!  1. `ask()`: every seat that must act now, in every game: which it is and how much its observation holds;
//!  2. `fill(rows, floats, cards)`: their observations, written where the caller wants them;
//!  3. `play(rows, logits, values)`: each seat plays an action drawn from the policy (`explore`), or the
//!     policy's first choice.
//!
//! With `learn` every decision with more than one legal action is kept until its game ends, with what
//! policy gradients need: the action, its log-probability and the value of the position when it was made,
//! and then the seat's placement, a TD(lambda) return of those values and the damage it took that turn.
//! `finished()` of them wait for `take()`. A game that ends starts again with a new seed.
//!
//! Move actions (board order) are never chosen: they change nothing the recruit policy should learn, and
//! an entropy bonus drifts into them (HSBRSIM's PPO notes). Before a seat ends its turn its board is put in
//! the order that wins most fights against the next opponent's board as last seen (`order_board`).
//!
//! `set_book` makes the network's seats play as the overlay plays: by the guide that fits their cards, at a
//! player's pace before one does (sim/src/comp.rs), and `set_tactics` adds what sim/src/tactics.rs works
//! out. Both are a fixed part of the policy that acts: a sample carries them, and the network learns to
//! play with them.
//!
//! After each observation come `PRIVY_F` numbers about each opponent that a player does not know (`privy`): the
//! boards the seats that follow real players are going to have. Only the critic reads them (tcai.model.critic_of).
//! They are drawn before the game and nothing done in it changes them, so a value that knows them is a fair
//! measure of what an action added, and a far less noisy one (Mao et al., arXiv 1807.02264).
//!
//! `set_real_seats` makes bot seats follow real players (tcai.human's boards.jsonl, "who"): each game such a
//! seat follows one player's boards, turn by turn (`real_turn`). Lobbies of networks alone stay at tavern
//! tier 3, and their boards from turn 10 on lose to real ones of the same turn (13+: 92% of fights,
//! 2026-12-22).

#[path = "../../../sim/src/side.rs"]
#[allow(dead_code)]
mod side;

#[path = "../../../sim/src/comp.rs"]
mod comp;

#[path = "../../../sim/src/grown.rs"]
mod grown;

#[path = "../../../sim/src/tactics.rs"]
mod tactics;

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

use half::f16;
use half::slice::HalfFloatSliceExt;
use hsbg_engine::actions::{A_ACTIVATE, A_BUY, A_CANCEL, A_CHOOSE, A_END, A_MOVE, A_PLAY, A_SELL, N_ACTIONS, N_BOARD};
use hsbg_engine::cards::db;
use comp::{NET_CARDS, NET_FLOATS, choices, observe};
use hsbg_engine::debug::{DebugCmd, run_debug};
use hsbg_engine::rng::Rng;
use hsbg_engine::engine::Phase;
use hsbg_engine::state::{Item, Minion};
use hsbg_engine::types::{Kw, Races};
use hsbg_engine::{Action, Game, RulesConfig, bot};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::buffer::PyBuffer;
use pyo3::types::{PyBytes, PyDict};
use rayon::prelude::*;

#[global_allocator]
static ALLOC: mimalloc::MiMalloc = mimalloc::MiMalloc;

const SEATS: usize = 8;

fn as_bytes<T: Copy>(v: &[T]) -> &[u8] {
    // Plain numbers laid out as numpy expects them (little-endian on every target we build).
    unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, std::mem::size_of_val(v)) }
}

/// The numbers of a numpy array handed over as its bytes, to read or to write (`&mut`: the caller lets nobody
/// else touch it meanwhile).
#[allow(clippy::mut_from_ref)]
fn numbers<T>(b: &PyBuffer<u8>) -> PyResult<&mut [T]> {
    let at = b.buf_ptr() as *mut T;
    if !b.is_c_contiguous() || b.readonly() || !at.is_aligned() || b.len_bytes() % std::mem::size_of::<T>() != 0 {
        return Err(PyValueError::new_err("not a plain writable array"));
    }
    Ok(unsafe { std::slice::from_raw_parts_mut(at, b.len_bytes() / std::mem::size_of::<T>()) })
}

fn halves(x: &[f32]) -> Vec<f16> {
    let mut out = vec![f16::ZERO; x.len()];
    out.convert_from_f32_slice(x);
    out
}

fn mix(a: u64, b: u64) -> u64 {
    let mut z = a ^ b.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

fn gumbel(rng: &mut Rng) -> f32 {
    let u = ((rng.next_u64() >> 11) as f64 + 0.5) / (1u64 << 53) as f64;
    -(-u.ln()).ln() as f32
}

/// log softmax(logits)[a] over the legal actions.
fn log_prob(logits: &[f32], mask: &[bool], a: usize) -> f32 {
    let legal = || (0..logits.len()).filter(|&i| mask[i]).map(|i| logits[i]);
    let mx = legal().fold(f32::NEG_INFINITY, f32::max);
    logits[a] - mx - legal().map(|x| (x - mx).exp()).sum::<f32>().ln()
}

/// The action with the largest score (the first of equals).
fn best(scores: impl Iterator<Item = (usize, f32)>) -> usize {
    scores.fold(None, |b: Option<(usize, f32)>, x| if b.is_none_or(|b| x.1.total_cmp(&b.1).is_gt()) { Some(x) } else { b }).map_or(A_END, |x| x.0)
}

/// An action of another kind than `drawn`, as `set_stray` has it: the kind drawn evenly among the legal ones, the action in it
/// by the policy. A turn is not ended this way. None: there is no other kind.
fn other_kind(logits: &[f32], mask: &[bool], drawn: usize, rng: &mut Rng) -> Option<usize> {
    let kind = |a: usize| match a {
        A_END | A_CANCEL => None,
        _ if a >= A_MOVE => None,
        _ if a < A_BUY => Some(a), // refresh, freeze, upgrade, the powers, the Dark Gift
        _ if a < A_SELL => Some(A_BUY),
        _ if a < A_ACTIVATE => Some(A_SELL),
        _ if a < A_CHOOSE => Some(A_ACTIVATE),
        _ if a < A_PLAY => None, // a choice has to be made anyway
        _ => Some(A_PLAY),
    };
    let mut kinds: Vec<usize> = (0..N_ACTIONS).filter(|&a| mask[a]).filter_map(kind).filter(|k| Some(*k) != kind(drawn)).collect();
    kinds.dedup();
    let k = *rng.pick(&kinds)?;
    Some(best((0..N_ACTIONS).filter(|&a| mask[a] && kind(a) == Some(k)).map(|a| (a, logits[a] + gumbel(rng)))))
}

/// A decision kept to learn from.
struct Rec {
    seat: u8,
    turn: u16,
    floats: Vec<f16>,
    cards: Vec<u16>,
    mask: Vec<bool>,
    /// What the comp and the tactics added to the logits: the learner adds it too.
    bias: Vec<f16>,
    action: u8,
    logp: f32,
    value: f32,
    /// Not the policy's own choice (`set_stray`).
    stray: bool,
}

struct Slot {
    game: Game,
    episode: u64,
    recs: Vec<Rec>,
    rng: Rng,
    /// Health + armor of every seat when each turn's recruit phase was first seen.
    hp: Vec<(u32, [i32; SEATS])>,
    /// (turn, actions taken that turn) per seat: a turn longer than MAX_ACTS may only end.
    acts: [(u32, u16); SEATS],
    /// Every seat's (tavern tier, board, stats) when the recruit phase of each of the arena's `marks`
    /// turns was first seen (the boards that fought the turn before), for `take_marks`.
    marked: Vec<Marked>,
    /// Per seat: the real player it follows (an index into Arena::tracks), if any.
    track: [Option<usize>; SEATS],
    /// Per seat: the guide of the arena's book it has taken up (`set_book`).
    guide: [Option<usize>; SEATS],
    /// Per seat: the turn it is given tavern tiers for free, and how many (`set_gifts`).
    gift: [Option<(u32, u8)>; SEATS],
    /// The deal seat 0 is given in this game (`set_deals`).
    deal: Option<usize>,
    /// Per seat: the turn it takes over a real player's game, and the draw of which (`set_starts`).
    start: [Option<(u32, u64)>; SEATS],
}

/// The seats whose turn for it this is go on from a real player's side of the turn before (board, tier,
/// health): one whose minions' types are in this lobby, all but one at most. Returns the seats changed.
fn take_over(g: &mut Game, start: &[Option<(u32, u64)>; SEATS], sides: &BTreeMap<u32, Vec<side::SideIn>>) -> Vec<usize> {
    let mut changed = vec![];
    for (p, x) in start.iter().enumerate() {
        let Some((turn, draw)) = *x else { continue };
        let Some(from) = sides.get(&(turn - 1)).filter(|x| !x.is_empty() && turn == g.turn && g.players[p].alive) else { continue };
        let fits = |s: &side::SideIn| {
            let out = |m: &side::MinionIn| {
                db().find(&m.card).is_some_and(|c| {
                    let races = db().get(c).races;
                    races != Races::NONE && !races.intersects(g.lobby_races)
                })
            };
            s.minions.iter().filter(|m| out(m)).count() <= 1
        };
        let Some(s) = (0..24).map(|k| &from[(mix(draw, k) % from.len() as u64) as usize]).find(|s| fits(s)) else { continue };
        put_real(g, p, s, true);
        let (t, top) = (g.players[p].tier, g.cfg.max_regular_tier);
        g.players[p].upgrade_cost = if t < top { g.cfg.upgrade_costs[t as usize - 1] - (draw >> 32) as i32 % 3 } else { 0 };
        g.with_recruit(p, |c| c.refresh_shop(0));
        changed.push(p);
    }
    changed
}

/// Raise the tavern tier of the seats whose turn for it this is (up to the top tier), as if they had levelled.
fn give(g: &mut Game, gifts: &[Option<(u32, u8)>; SEATS]) {
    for (p, x) in gifts.iter().enumerate() {
        let Some((turn, n)) = *x else { continue };
        if turn != g.turn || !g.players[p].alive {
            continue;
        }
        let top = g.cfg.max_regular_tier;
        for _ in 0..n {
            let t = g.players[p].tier;
            if t < top {
                g.players[p].tier = t + 1;
                g.players[p].upgrade_cost = if t + 1 < top { g.cfg.upgrade_costs[t as usize] } else { 0 };
            }
        }
    }
}

/// Seat 0 starts over from a comp's core cards: they are all it has in hand, its board is empty, and
/// its tavern is at this tier at least.
fn deal(g: &mut Game, c: &comp::Comp, tier: u8) {
    if !g.players[0].alive {
        return;
    }
    g.players[0].tier = g.players[0].tier.max(tier.min(g.cfg.max_regular_tier));
    for zone in ["board", "hand"] {
        let _ = run_debug(g, DebugCmd::ClearZone { p: 0, zone: zone.into() });
    }
    for c in &c.core {
        let card = db().get(*c).id.clone();
        let _ = run_debug(g, DebugCmd::AddMinion { p: 0, zone: "hand".into(), card, pos: None, golden: false, atk: None, hp: None });
    }
}

/// When a seat takes up a guide, and leaves it for another (taverncompass.session.Session).
const ADOPT: f32 = 1.5;
const SWITCH: f32 = 1.0;

/// The guide seat `p` plays by now (an index into `book`), kept in `held`.
fn take_up(g: &Game, p: usize, book: &[(Arc<comp::Comp>, Races)], held: &mut Option<usize>) -> Option<usize> {
    let fits = book.iter().enumerate().filter(|(_, b)| b.0.core.len() > 1 && b.1.0 & !g.lobby_races.0 == 0 && b.0.possible(g, p)).map(|(i, b)| (i, b.0.fit(g, p, b.1)));
    let need = held.map_or(ADOPT, |i| book[i].0.fit(g, p, book[i].1) + SWITCH);
    let best = fits.fold(None, |b: Option<(usize, f32)>, x| if b.is_none_or(|b| x.1 > b.1) { Some(x) } else { b });
    if let Some((i, f)) = best && f >= need - 1e-4 {
        *held = Some(i);
    }
    *held
}

/// One real player's boards, by turn, and what `privy` tells of each.
type Track = Vec<(u32, side::SideIn, [f32; BOARD_F])>;

/// What `privy` tells of a board: the log of its stats added up and of its largest Attack, its minions, how many
/// of them have Divine Shield, Venomous or Poisonous, Reborn, and its tavern tier.
const BOARD_F: usize = 7;
/// Of the boards a seat has this turn and on the turns after it, so many in all.
const AHEAD: usize = 8;
const PRIVY_F: usize = BOARD_F * AHEAD;
/// The numbers of an observation in a sample: the network's, and the critic's.
const FLOATS: usize = NET_FLOATS + (SEATS - 1) * PRIVY_F;

fn facts(tier: u8, minions: impl Iterator<Item = (i32, i32, Kw)>) -> [f32; BOARD_F] {
    let (mut sum, mut top, mut n) = (0i64, 0, [0f32; 4]);
    for (atk, hp, kw) in minions {
        sum += atk as i64 + hp as i64;
        top = top.max(atk);
        let has = [true, kw.has(Kw::DIVINE_SHIELD), kw.has(Kw::VENOMOUS) || kw.has(Kw::POISONOUS), kw.has(Kw::REBORN)];
        n.iter_mut().zip(has).for_each(|(n, x)| *n += f32::from(x) / N_BOARD as f32);
    }
    [(sum as f32).ln_1p() / 4.0, (top as f32).ln_1p() / 4.0, n[0], n[1], n[2], n[3], tier as f32 / 6.0]
}

/// A real board's `facts`.
fn facts_of(s: &side::SideIn) -> [f32; BOARD_F] {
    let named = [("DIVINE_SHIELD", Kw::DIVINE_SHIELD), ("POISONOUS", Kw::POISONOUS), ("VENOMOUS", Kw::VENOMOUS), ("REBORN", Kw::REBORN)];
    let kw = |m: &side::MinionIn| Kw(named.iter().filter(|(k, _)| m.kw.get(*k).is_some_and(|&x| x > 0)).fold(0, |all, (_, flag)| all | flag.0));
    facts(s.tier, s.minions.iter().map(|m| (m.atk, m.hp, kw(m))))
}

/// The opponents' boards from this turn on, in the order of seat `p`'s observation: the ones laid down for a seat
/// that follows a real player, a network's only as it is now.
fn privy(g: &Game, p: usize, track: [Option<&Track>; SEATS]) -> Vec<f32> {
    let mut out = vec![0.0; (SEATS - 1) * PRIVY_F];
    for (k, to) in out.chunks_exact_mut(PRIVY_F).enumerate() {
        let o = (p + 1 + k) % SEATS;
        let x = &g.players[o];
        if !x.alive {
            continue;
        }
        match track[o] {
            Some(t) => {
                for (a, to) in to.chunks_exact_mut(BOARD_F).enumerate() {
                    if let Some(b) = t.iter().rev().find(|b| b.0 <= g.turn + a as u32) {
                        to.copy_from_slice(&b.2);
                    }
                }
            }
            None => to[..BOARD_F].copy_from_slice(&facts(x.tier, x.board.iter().map(|m| (m.atk, m.hp, m.kw)))),
        }
    }
    out
}

fn sight(o: &hsbg_engine::obs::Observation, g: &Game, p: usize, track: [Option<&Track>; SEATS]) -> Vec<f16> {
    let mut x = halves(&o.floats);
    x.extend(halves(&privy(g, p, track)));
    x
}

/// Every seat's (tavern tier, board, its minions' stats added up).
type Marked = Vec<(u8, Vec<String>, i64)>;

fn boards(g: &Game) -> Marked {
    let ids = |b: &[Minion]| b.iter().map(|m| db().get(m.card).id.clone()).collect();
    g.players.iter().map(|p| (p.tier, ids(&p.board), p.board.iter().map(|m| (m.atk + m.hp) as i64).sum())).collect()
}

/// Actions a seat may take in one turn. Some pairs undo each other for free (freeze twice),
/// and a search that cannot tell them from waiting would loop on them. Real players take more than 40
/// on half of their turns from turn 9 on; one turn in ten of turn 12 has 98 or more.
const MAX_ACTS: u16 = 100;

fn health(g: &Game) -> [i32; SEATS] {
    let mut h = [0; SEATS];
    for (p, x) in h.iter_mut().enumerate() {
        *x = g.players[p].health.max(0) + g.players[p].armor;
    }
    h
}

/// The auxiliary target: damage taken in a turn's combat, in the bins model.py names.
fn damage_bin(d: i32) -> u8 {
    match d {
        i32::MIN..=0 => 0,
        1..=3 => 1,
        4..=6 => 2,
        7..=10 => 3,
        11..=15 => 4,
        _ => 5,
    }
}

/// A seat that must act now.
struct Root {
    seat: usize,
    floats: Vec<f16>,
    cards: Vec<u16>,
    mask: Vec<bool>,
    /// The comp it plays by, and what `set_tactics` adds to its logits.
    comp: Option<Arc<comp::Comp>>,
    bias: Vec<f32>,
}

/// A decision of a finished game.
struct Done {
    rec: Rec,
    placement: u8,
    damage: u8,
    /// TD(lambda) return: the values of the seat's next decisions, then its placement.
    ret: f32,
    /// The game's number in this arena (all its samples share it).
    game: u32,
}

/// What each placement is worth, unless `set_utility` says otherwise: 1 for first evenly down to -1
/// for eighth (tcai.model.UTILITY).
fn by_place() -> [f32; SEATS] {
    std::array::from_fn(|k| 1.0 - 2.0 * k as f32 / 7.0)
}

#[pyclass]
struct Arena {
    cfg: RulesConfig,
    seed: u64,
    slots: Vec<Slot>,
    bots: [bool; SEATS],
    /// The guides the network's seats play by (`set_book`), as the overlay does, and what they play by before one fits.
    book: Vec<(Arc<comp::Comp>, Races)>,
    pace: Option<Arc<comp::Comp>>,
    /// Turns whose boards each game keeps for `take_marks`.
    marks: Vec<u32>,
    marks_done: Vec<Vec<Marked>>,
    explore: bool,
    learn: bool,
    lam: f32,
    stray: f32,
    utility: [f32; SEATS],
    order_fights: u32,
    pool: Arc<rayon::ThreadPool>,
    /// Who must act (`ask`), by game.
    roots: Vec<Vec<Root>>,
    done: Vec<Done>,
    placements: Vec<[u8; SEATS]>,
    /// Games finished so far: the next one's number (`Done::game`).
    games_done: u32,
    stuck: u64,
    /// Seats that follow real players, and the players (`set_real_seats`).
    real_seats: [bool; SEATS],
    tracks: Vec<Track>,
    /// The share of the other seats given tavern tiers for free (`set_gifts`).
    gifts: f32,
    /// Real players' sides by turn, and the share of the other seats that take one over (`set_starts`).
    starts: BTreeMap<u32, Vec<side::SideIn>>,
    start_share: f32,
    /// The comps seat 0 is dealt the core cards of (`set_deals`), and the turn and tavern tier.
    deals: Vec<Arc<comp::Comp>>,
    deal_at: (u32, u8),
    /// The deal of each finished game, in the order of `placements` (None: not a slot's first).
    dealt: Vec<Option<usize>>,
    /// What sim/src/tactics.rs adds to the network's logits (`set_tactics`).
    tactics: tactics::Tactics,
}

/// tactics::Pieces on the arena's threads.
#[derive(Clone, Copy)]
struct Spread;

impl tactics::Pieces for Spread {
    fn work<S>(self, n: usize, start: impl Fn() -> S + Sync + Send, piece: impl Fn(&mut S, usize) -> f32 + Sync + Send) -> Vec<f32> {
        (0..n).into_par_iter().with_min_len(n.div_ceil(24)).map_init(start, piece).collect()
    }
}

/// One pool of threads for every arena that asks for as many: the arenas of a run take turns, and a pool
/// each kept eight times the processor's threads in each other's way.
fn threads(n: usize) -> PyResult<Arc<rayon::ThreadPool>> {
    static POOLS: Mutex<BTreeMap<usize, Arc<rayon::ThreadPool>>> = Mutex::new(BTreeMap::new());
    let mut pools = POOLS.lock().unwrap();
    if let Some(p) = pools.get(&n) {
        return Ok(p.clone());
    }
    let started = |_| hsbg_engine::guard::thread_started(hsbg_engine::guard::STACK);
    let p = rayon::ThreadPoolBuilder::new().num_threads(n).stack_size(hsbg_engine::guard::STACK).start_handler(started);
    let p = p.build().map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(pools.entry(n).or_insert(Arc::new(p)).clone())
}

impl Arena {
    fn fresh(&self, i: usize, episode: u64) -> Slot {
        let s = mix(mix(self.seed, i as u64), episode);
        Slot {
            game: Game::new(s, self.cfg.clone()),
            episode,
            recs: vec![],
            rng: Rng::new(s ^ 0xA5A5),
            hp: vec![],
            acts: [(0, 0); SEATS],
            marked: vec![],
            track: self.pick_tracks(s),
            guide: [None; SEATS],
            gift: self.pick_gifts(s),
            deal: (!self.deals.is_empty()).then(|| i % self.deals.len()),
            start: self.pick_starts(s),
        }
    }

    /// The seats that take over a real player's game in the game of seed `s`, on the turn after one of
    /// those `set_starts` has boards of.
    fn pick_starts(&self, s: u64) -> [Option<(u32, u64)>; SEATS] {
        let turns: Vec<u32> = self.starts.keys().map(|t| t + 1).collect();
        std::array::from_fn(|p| {
            let r = mix(s, 0x57A7 + p as u64);
            let given = (r % 10_000) as f32 / 10_000.0 < self.start_share && !self.real_seats[p] && !turns.is_empty();
            given.then(|| (turns[(r >> 20) as usize % turns.len()], mix(r, 1)))
        })
    }

    /// The free tiers of the game of seed `s`: 1 or 2, on turn 3 to 10.
    fn pick_gifts(&self, s: u64) -> [Option<(u32, u8)>; SEATS] {
        std::array::from_fn(|p| {
            let r = mix(s, 0x61F7 + p as u64);
            let given = (r % 10_000) as f32 / 10_000.0 < self.gifts && !self.real_seats[p];
            given.then(|| (3 + (r >> 20) as u32 % 8, 1 + (r >> 40) as u8 % 2))
        })
    }

    /// The real player each seat that follows one follows in the game of seed `s`.
    fn pick_tracks(&self, s: u64) -> [Option<usize>; SEATS] {
        std::array::from_fn(|p| {
            (self.real_seats[p] && !self.tracks.is_empty()).then(|| mix(s, 0x7E41 + p as u64) as usize % self.tracks.len())
        })
    }
}

/// A seat that follows a real player buys nothing: when it ends its turn, its side becomes the
/// player's latest board up to this turn. That is
/// after its end of turn effects (real boards are taken at combat), unless its turn ending starts
/// the combat. While the player's game went on, the seat has their health and armor too: it lives
/// as long as they did, unless one fight here kills it. With the arena's own, the network seats'
/// strong early boards (they beat three real ones in four up to turn 9) killed these seats before
/// their boards were strong: they placed 5.5 beside 4 network seats' 3.2 (2026-12-22). After the
/// player's last combat the seat keeps the arena's, and the network seats must outlast it,
/// a winner's last board included. The choices it is offered (its hero, a Discover) are the bot's.
fn real_turn(g: &mut Game, p: usize, track: &Track) -> bool {
    if g.phase != Phase::Recruit {
        return bot::play_turn(g, p);
    }
    let mut guard = 0;
    while !g.players[p].pending.is_empty() && guard < 50 {
        guard += 1;
        let a = bot::choose_action(g, p);
        if g.apply(p, a).is_err() {
            g.players[p].pending.clear();
        }
    }
    if !g.needs_action(p) {
        return guard > 0;
    }
    let side = track.iter().rev().find(|b| b.0 <= g.turn).map(|b| &b.1);
    let theirs = track.last().is_some_and(|b| b.0 >= g.turn);
    let last = g.players.iter().enumerate().all(|(q, pl)| q == p || !pl.alive || pl.ended_turn);
    if let (Some(s), true) = (side, last) {
        put_real(g, p, s, theirs);
    }
    if g.apply(p, Action::EndTurn).is_err() {
        return false;
    }
    if let (Some(s), false) = (side, last) {
        put_real(g, p, s, theirs);
    }
    true
}

/// Seat `p`'s minions come out of the shared pool, a golden one's three copies too: what a real
/// player holds is not there for the others to find.
fn hold(g: &mut Game, p: usize) {
    let mut board = std::mem::take(&mut g.players[p].board);
    for m in &mut board {
        let n = hsbg_engine::cards::db().normal_of(m.card);
        m.pool_parts.clear();
        m.pool_copies = (0..if m.golden { 3 } else { 1 }).filter(|_| g.pool.take(n)).count() as _;
    }
    g.players[p].board = board;
}

/// `health`: keep the real player's health and armor, else the arena's.
fn put_real(g: &mut Game, p: usize, s: &side::SideIn, health: bool) {
    let pl = &mut g.players[p];
    let (hp, armor) = (pl.health, pl.armor);
    let mut returned = vec![];
    for m in pl.board.iter().chain(pl.hand.iter().filter_map(|h| match &h.item {
        Item::Minion(m) => Some(m),
        _ => None,
    })) {
        m.visit_pool_parts(|c, n| returned.push((c, n)));
    }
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
    pl.secrets.clear();
    pl.owed.clear();
    pl.deity = None;
    for (c, n) in returned {
        g.pool.put(c, n);
    }
    let (mut unknown, mut unmatched) = (vec![], vec![]);
    side::set_side(g, p, s, &mut unknown, &mut unmatched);
    hold(g, p);
    let pl = &mut g.players[p];
    if !health || s.health.is_none() {
        pl.health = hp;
        pl.armor = armor;
    }
    pl.last_board = pl.board.clone();
}

fn over(g: &Game) -> bool {
    g.is_over() || g.stopped_reason.is_some()
}

/// Board order before a turn ends: move minions while that wins more simulated fights against
/// the next opponent's board as this seat last saw it (what a player sees, not their board now).
fn order_board(g: &mut Game, p: usize, fights: u32, seed: u64) {
    let Some(opp) = g.players[p].next_opponent else { return };
    let n = g.players[p].board.len();
    let known = g.known_board(p, opp).0.to_vec();
    if opp == p || n < 2 || known.is_empty() {
        return;
    }
    let tier = g.players[opp].tier;
    // Fights won, a tie a half; `None` as soon as the ones left cannot bring it above `beat`.
    let score = |c: &Game, beat: f32| -> Option<f32> {
        let (mut won, mut x) = (0.0, c.clone());
        for i in 0..fights {
            if won + (fights - i) as f32 <= beat {
                return None;
            }
            x.back_to(c);
            x.rng = Rng::new(mix(seed, i as u64));
            won += match x.simulate_combat(p, None, Some((known.clone(), tier))).winner {
                0 => 1.0,
                2 => 0.5,
                _ => 0.0,
            };
        }
        (won > beat).then_some(won)
    };
    let mut best = score(g, -1.0).unwrap_or(0.0);
    for _ in 0..2 {
        if best + 0.5 >= fights as f32 {
            return;
        }
        // One place to the left is the same board as its neighbour one place to the right.
        let moves: Vec<(usize, usize)> = (0..n).flat_map(|from| (0..n).filter(move |&t| t != from && t + 1 != from).map(move |to| (from, to))).collect();
        let at_least = best + 0.5;
        let tried = |&(from, to): &(usize, usize)| {
            let mut c = g.clone();
            c.apply_index(p, A_MOVE + from * N_BOARD + to).ok().and_then(|_| score(&c, at_least))
        };
        let scores: Vec<Option<f32>> = moves.par_iter().map(tried).collect();
        let mut better = None;
        for (m, s) in moves.iter().zip(scores) {
            if let Some(s) = s.filter(|&s| s > best + 0.5) {
                (best, better) = (s, Some(m));
            }
        }
        let Some((from, to)) = better else { return };
        let _ = g.apply_index(p, A_MOVE + from * N_BOARD + to);
    }
}

/// The bot seats act until a network's seat must act or the game is over (`track`: the real
/// player a seat follows, see `real_turn`).
fn advance_bots(g: &mut Game, bots: &[bool; SEATS], track: [Option<&Track>; SEATS]) {
    for _ in 0..10_000 {
        if over(g) {
            return;
        }
        let mut progressed = false;
        for p in 0..g.players.len() {
            if bots[p] && g.needs_action(p) {
                progressed |= match track[p] {
                    Some(t) => real_turn(g, p, t),
                    None => bot::play_turn(g, p),
                };
            }
        }
        if !progressed {
            return;
        }
    }
}

/// The samples of a finished game's decisions: TD(lambda) returns, backwards per seat: G = (1-l) v' + l G',
/// the last G being the placement's utility. What comes of a stray action is laid to it alone: the decisions before it look
/// as far as the value there.
fn learned(recs: Vec<Rec>, hp: &[(u32, [i32; SEATS])], last: [i32; SEATS], place: [u8; SEATS], lam: f32, utility: &[f32; SEATS]) -> Vec<Done> {
    let mut ret = vec![0f32; recs.len()];
    let mut next: [Option<(f32, f32)>; SEATS] = [None; SEATS];
    for (i, rec) in recs.iter().enumerate().rev() {
        let p = rec.seat as usize;
        ret[i] = next[p].map_or(utility[place[p].max(1) as usize - 1], |(g, v)| (1.0 - lam) * v + lam * g);
        next[p] = Some((if rec.stray { rec.value } else { ret[i] }, rec.value));
    }
    let sample = |(rec, ret): (Rec, f32)| {
        let p = rec.seat as usize;
        let i = hp.iter().position(|x| x.0 == rec.turn as u32);
        let before = i.map_or(last[p], |i| hp[i].1[p]);
        let after = i.and_then(|i| hp.get(i + 1)).map_or(last[p], |x| x.1[p]);
        Done { rec, placement: place[p], damage: damage_bin(before - after), ret, game: 0 }
    };
    recs.into_iter().zip(ret).map(sample).collect()
}

#[pymethods]
impl Arena {
    /// `n_games` lobbies; `bots`: seats the engine's scripted bot plays; `learn`: keep the decisions to
    /// learn from, with TD(`lam`) returns; `explore`: draw the actions from the policy (what is learnt from
    /// must be); `order_fights`: fights per board order tried before a network's seat ends its turn (0: off).
    #[new]
    #[pyo3(signature = (n_games, seed, config_json=None, bots=vec![], learn=false, explore=None, lam=0.99, order_fights=8, threads=0))]
    #[allow(clippy::too_many_arguments)]
    fn new(n_games: usize, seed: u64, config_json: Option<&str>, bots: Vec<usize>, learn: bool, explore: Option<bool>, lam: f32, order_fights: u32, threads: usize) -> PyResult<Self> {
        let cfg = match config_json {
            None => RulesConfig::default(),
            Some(s) => RulesConfig::from_json(s).map_err(PyValueError::new_err)?,
        };
        let mut b = [false; SEATS];
        for s in bots {
            *b.get_mut(s).ok_or_else(|| PyValueError::new_err("seat out of range"))? = true;
        }
        let mut a = Arena {
            cfg,
            seed,
            slots: vec![],
            bots: b,
            book: vec![],
            pace: None,
            marks: vec![],
            marks_done: vec![],
            explore: explore.unwrap_or(learn),
            learn,
            lam,
            stray: 0.0,
            utility: by_place(),
            order_fights,
            pool: self::threads(threads)?,
            roots: vec![],
            done: vec![],
            placements: vec![],
            games_done: 0,
            stuck: 0,
            real_seats: [false; SEATS],
            tracks: vec![],
            gifts: 0.0,
            starts: BTreeMap::new(),
            start_share: 0.0,
            deals: vec![],
            deal_at: (0, 0),
            dealt: vec![],
            tactics: Default::default(),
        };
        a.slots = (0..n_games).map(|i| a.fresh(i, 0)).collect();
        Ok(a)
    }

    /// Step 1: the seats that must act now: {"n", "game" u32 [n], "seat" u8 [n], "count" u8 [n]: the cards
    /// in the columns `present` (first, end) of each one's observation}.
    fn ask<'py>(&mut self, py: Python<'py>, present: Vec<(usize, usize)>) -> PyResult<Bound<'py, PyDict>> {
        let (bots, tracks, book, pace) = (self.bots, &self.tracks, &self.book, &self.pace);
        let (deals, deal_at, tac, seed) = (&self.deals, self.deal_at, &self.tactics, self.seed);
        let slots = &mut self.slots;
        self.roots = py.detach(|| {
            self.pool.install(|| {
                slots
                    .par_iter_mut()
                    .map(|s| {
                        let track = s.track.map(|k| k.map(|k| &tracks[k]));
                        advance_bots(&mut s.game, &bots, track);
                        let g = &s.game;
                        if over(g) {
                            return vec![];
                        }
                        (0..g.players.len())
                            .filter(|&p| !bots[p] && g.needs_action(p))
                            .map(|p| {
                                let mut mask = choices(g, p);
                                let (t, k) = s.acts[p];
                                if t == g.turn as u32 && k >= MAX_ACTS && mask[A_END] {
                                    mask = vec![false; N_ACTIONS];
                                    mask[A_END] = true;
                                }
                                let dealt = s.deal.filter(|_| p == 0 && g.turn >= deal_at.0).map(|i| deals[i].clone());
                                let comp = dealt.or_else(|| take_up(g, p, book, &mut s.guide[p]).map(|i| book[i].0.clone()).or_else(|| pace.clone()));
                                let o = observe(g, p, comp.as_deref());
                                let mut bias = vec![0.0; N_ACTIONS];
                                if !tactics::aims(g, p) {
                                    tactics::lean(tac, g, p, comp.as_deref(), 0, &mut bias, &mask, Spread);
                                }
                                Root { seat: p, floats: sight(&o, g, p, track), cards: o.cards.iter().map(|&x| x as u16).collect(), mask, comp, bias }
                            })
                            .collect()
                    })
                    .collect()
            })
        });
        // The fights apart, once every game has got here: on a game's own thread they kept the round waiting.
        let (slots, roots) = (&self.slots, &mut self.roots);
        py.detach(|| {
            self.pool.install(|| {
                let aiming = |(gi, r): &(usize, &mut Root)| tac.target != 0.0 && tactics::aims(&slots[*gi].game, r.seat);
                let of_game = |(gi, x): (usize, _)| std::iter::repeat(gi).zip(x);
                let hard: Vec<(usize, &mut Root)> = roots.iter_mut().enumerate().flat_map(of_game).filter(aiming).collect();
                hard.into_par_iter().for_each(|(gi, r)| {
                    let g = &slots[gi].game;
                    let k = mix(seed ^ 0x7AC, (gi as u64) << 32 ^ (g.turn as u64) << 8 ^ r.seat as u64);
                    tactics::lean(tac, g, r.seat, r.comp.as_deref(), k, &mut r.bias, &r.mask, Spread);
                })
            })
        });
        let (mut game, mut seat, mut count) = (vec![], vec![], vec![]);
        for (gi, r) in self.roots.iter().enumerate().flat_map(|(gi, x)| x.iter().map(move |r| (gi, r))) {
            game.push(gi as u32);
            seat.push(r.seat as u8);
            count.push(present.iter().map(|&(a, b)| r.cards[a..b].iter().filter(|&&c| c > 0).count()).sum::<usize>() as u8);
        }
        let d = PyDict::new(py);
        d.set_item("n", game.len())?;
        d.set_item("game", PyBytes::new(py, as_bytes(&game)))?;
        d.set_item("seat", PyBytes::new(py, &seat))?;
        d.set_item("count", PyBytes::new(py, &count))?;
        Ok(d)
    }

    /// Step 2: the observations, the i-th seat's into row `rows[i]` (i64) of `floats` (f16) and `cards` (i16).
    fn fill(&self, py: Python<'_>, rows: PyBuffer<u8>, floats: PyBuffer<u8>, cards: PyBuffer<u8>) -> PyResult<()> {
        let (rows, floats, cards) = (numbers::<i64>(&rows)?, numbers::<f16>(&floats)?, numbers::<u16>(&cards)?);
        let mut from: Vec<Option<&Root>> = vec![None; floats.len() / FLOATS];
        for (r, &at) in self.roots.iter().flatten().zip(rows.iter()) {
            *from.get_mut(at as usize).ok_or_else(|| PyValueError::new_err("no such row"))? = Some(r);
        }
        py.detach(|| {
            self.pool.install(|| {
                floats.par_chunks_exact_mut(FLOATS).zip(cards.par_chunks_exact_mut(NET_CARDS)).zip(from).for_each(|((f, c), r)| {
                    if let Some(r) = r {
                        f.copy_from_slice(&r.floats);
                        c.copy_from_slice(&r.cards);
                    }
                })
            })
        });
        Ok(())
    }

    /// Step 3: each seat plays by row `rows[i]` of `logits` (f32) and `values` (f32: the position's expected
    /// utility, -1 to 1). `learn` u8 [n]: 0 for a seat whose decisions are not kept (an older network's).
    #[pyo3(signature = (rows, logits, values, learn=None))]
    fn play(&mut self, py: Python<'_>, rows: PyBuffer<u8>, logits: PyBuffer<u8>, values: PyBuffer<u8>, learn: Option<PyBuffer<u8>>) -> PyResult<()> {
        let (rows, logits, values) = (numbers::<i64>(&rows)?, numbers::<f32>(&logits)?, numbers::<f32>(&values)?);
        let learn = learn.as_ref().map(numbers::<u8>).transpose()?;
        let mut by_game = std::mem::take(&mut self.roots);
        by_game.resize_with(self.slots.len(), Vec::new);
        let first: Vec<usize> = by_game.iter().scan(0, |n, r| Some(std::mem::replace(n, *n + r.len()))).collect();
        let n: usize = by_game.iter().map(Vec::len).sum();
        if rows.len() != n || learn.as_ref().is_some_and(|l| l.len() != n) || rows.iter().any(|&r| r as usize >= values.len() || (r as usize + 1) * N_ACTIONS > logits.len()) {
            return Err(PyValueError::new_err("the answers do not match who was asked"));
        }
        let (rows, logits, values, learn) = (&*rows, &*logits, &*values, learn.as_deref());
        let (order_fights, seed, lam, keep, explore) = (self.order_fights, self.seed, self.lam, self.learn, self.explore);
        let stray = if keep && explore { self.stray } else { 0.0 };
        let (marks, utility, deals, deal_at, starts) = (&self.marks, self.utility, &self.deals, self.deal_at, &self.starts);
        let slots = &mut self.slots;
        let finished: Vec<(Vec<Done>, Option<[u8; SEATS]>, bool)> = py.detach(|| {
            self.pool.install(|| {
                slots
                    .par_iter_mut()
                    .zip(by_game.into_par_iter().zip(first))
                    .map(|(s, (roots, first))| {
                        // Every seat of the game decides on what it was asked, before any of them acts.
                        let mut plays = Vec::with_capacity(roots.len());
                        for (i, mut r) in roots.into_iter().enumerate() {
                            let row = rows[first + i] as usize;
                            if let Some(c) = &r.comp {
                                c.bias(&s.game, r.seat, &mut r.bias, &r.mask);
                            }
                            let l: Vec<f32> = logits[row * N_ACTIONS..(row + 1) * N_ACTIONS].iter().zip(&r.bias).map(|(l, b)| l + b).collect();
                            let legal = (0..N_ACTIONS).filter(|&a| r.mask[a]);
                            let mut action = best(legal.clone().map(|a| (a, l[a] + if explore { gumbel(&mut s.rng) } else { 0.0 })));
                            let mut strayed = false;
                            if stray > 0.0 && learn.is_none_or(|x| x[first + i] != 0) && (s.rng.next_u64() >> 40) as f32 / (1u64 << 24) as f32 <= stray {
                                if let Some(a) = other_kind(&l, &r.mask, action, &mut s.rng) {
                                    (action, strayed) = (a, true);
                                }
                            }
                            // A forced move teaches nothing.
                            if keep && legal.count() > 1 && learn.is_none_or(|x| x[first + i] != 0) {
                                s.recs.push(Rec { seat: r.seat as u8, turn: s.game.turn as u16, floats: r.floats, cards: r.cards, bias: halves(&r.bias),
                                                  action: action as u8, logp: log_prob(&l, &r.mask, action), value: values[row], stray: strayed, mask: r.mask });
                            }
                            plays.push((r.seat, action));
                        }
                        for (seat, action) in plays {
                            if action == A_END && order_fights > 0 {
                                let k = mix(seed, s.episode << 32 ^ (s.game.turn as u64) << 8 ^ seat as u64);
                                order_board(&mut s.game, seat, order_fights, k);
                            }
                            let turn = s.game.turn as u32;
                            let (t, k) = s.acts[seat];
                            s.acts[seat] = (turn, if t == turn { k + 1 } else { 1 });
                            if s.game.apply_index(seat, action).is_err() {
                                let _ = s.game.apply_index(seat, A_END);
                            }
                        }
                        if s.hp.last().is_none_or(|x| x.0 != s.game.turn) {
                            give(&mut s.game, &s.gift);
                            for p in take_over(&mut s.game, &s.start, starts) {
                                // What the seat did before has nothing to do with how this game ends.
                                s.recs.retain(|r| r.seat as usize != p);
                            }
                            if s.game.turn == deal_at.0 && let Some(i) = s.deal {
                                deal(&mut s.game, &deals[i], deal_at.1);
                            }
                            s.hp.push((s.game.turn, health(&s.game)));
                            if marks.contains(&s.game.turn) {
                                s.marked.push(boards(&s.game));
                            }
                        }
                        let g = &s.game;
                        let ended = over(g);
                        let nobody = !ended && !(0..g.players.len()).any(|p| g.needs_action(p));
                        let stuck = nobody || g.stopped_reason.is_some();
                        if stuck || !ended {
                            return (vec![], None, stuck);
                        }
                        let place: [u8; SEATS] = std::array::from_fn(|p| g.players[p].placement);
                        (learned(std::mem::take(&mut s.recs), &s.hp, health(g), place, lam, &utility), Some(place), false)
                    })
                    .collect()
            })
        });
        for (i, (mut done, result, stuck)) in finished.into_iter().enumerate() {
            if !done.is_empty() {
                done.iter_mut().for_each(|d| d.game = self.games_done);
                self.games_done = self.games_done.wrapping_add(1);
            }
            self.done.extend(done);
            if let Some(place) = result {
                self.placements.push(place);
                if !self.deals.is_empty() {
                    self.dealt.push(self.slots[i].deal.filter(|_| self.slots[i].episode == 0));
                }
                if !self.marks.is_empty() {
                    self.marks_done.push(std::mem::take(&mut self.slots[i].marked));
                }
            }
            self.stuck += stuck as u64;
            if result.is_some() || stuck {
                let ep = self.slots[i].episode + 1;
                self.slots[i] = self.fresh(i, ep);
            }
        }
        Ok(())
    }

    /// Decisions of finished games that wait for `take`.
    fn finished(&self) -> usize {
        self.done.len()
    }

    /// Those decisions, into rows `at`.. of arrays (as bytes): floats f16 [OBS_FLOATS], cards i16 [OBS_CARDS],
    /// mask u8 and bias f16 [N_ACTIONS], action u8, logp f32, value f32, ret f32, place u8 (1 to 8), damage u8
    /// (damage_bin), stray u8 (`set_stray`), turn u16, seat u8, game u32 (the finished game's number in this arena).
    fn take(&mut self, py: Python<'_>, into: BTreeMap<String, PyBuffer<u8>>, at: usize) -> PyResult<()> {
        let done = std::mem::take(&mut self.done);
        let n = done.len();
        fn part<'a, T: Sync + Send>(into: &'a BTreeMap<String, PyBuffer<u8>>, k: &str, at: usize, n: usize, each: usize) -> PyResult<&'a mut [T]> {
            let all = numbers::<T>(into.get(k).ok_or_else(|| PyValueError::new_err(format!("no array {k}")))?)?;
            all.get_mut(at * each..(at + n) * each).ok_or_else(|| PyValueError::new_err(format!("no room in {k}")))
        }
        macro_rules! column {
            ($name:literal, $t:ty, $get:expr) => {
                let get: fn(&Done) -> $t = $get;
                part::<$t>(&into, $name, at, n, 1)?.iter_mut().zip(&done).for_each(|(x, d)| *x = get(d));
            };
        }
        column!("action", u8, |d| d.rec.action);
        column!("logp", f32, |d| d.rec.logp);
        column!("value", f32, |d| d.rec.value);
        column!("ret", f32, |d| d.ret);
        column!("place", u8, |d| d.placement);
        column!("damage", u8, |d| d.damage);
        column!("stray", u8, |d| d.rec.stray as u8);
        column!("turn", u16, |d| d.rec.turn);
        column!("seat", u8, |d| d.rec.seat);
        column!("game", u32, |d| d.game);
        let (floats, cards) = (part::<f16>(&into, "floats", at, n, FLOATS)?, part::<u16>(&into, "cards", at, n, NET_CARDS)?);
        let (mask, bias) = (part::<bool>(&into, "mask", at, n, N_ACTIONS)?, part::<f16>(&into, "bias", at, n, N_ACTIONS)?);
        py.detach(|| {
            self.pool.install(|| {
                let rows = floats.par_chunks_exact_mut(FLOATS).zip(cards.par_chunks_exact_mut(NET_CARDS));
                let rows = rows.zip(mask.par_chunks_exact_mut(N_ACTIONS).zip(bias.par_chunks_exact_mut(N_ACTIONS)));
                rows.zip(done).for_each(|(((f, c), (m, b)), d)| {
                    f.copy_from_slice(&d.rec.floats);
                    c.copy_from_slice(&d.rec.cards);
                    m.copy_from_slice(&d.rec.mask);
                    b.copy_from_slice(&d.rec.bias);
                })
            })
        });
        Ok(())
    }

    /// Bot seats that follow real players from now on (each new game one player a seat, see
    /// `real_turn`): JSON lines {"who", "turn", "side"}, a player's boards those with one "who";
    /// players with fewer than `min_boards` are left out.
    #[pyo3(signature = (lines, seats, min_boards=6))]
    fn set_real_seats(&mut self, lines: &str, seats: Vec<usize>, min_boards: usize) -> PyResult<usize> {
        let mut by: BTreeMap<String, Track> = BTreeMap::new();
        for l in lines.lines().filter(|l| !l.trim().is_empty()) {
            let v: serde_json::Value = serde_json::from_str(l).map_err(|e| PyValueError::new_err(e.to_string()))?;
            let (Some(who), Some(turn)) = (v["who"].as_str(), v["turn"].as_u64()) else {
                return Err(PyValueError::new_err("a board without its player or turn"));
            };
            let side = serde_json::from_value(v["side"].clone()).map_err(|e| PyValueError::new_err(e.to_string()))?;
            let known = facts_of(&side);
            by.entry(who.to_string()).or_default().push((turn as u32, side, known));
        }
        self.tracks = by.into_values().filter(|t| t.len() >= min_boards).collect();
        for t in &mut self.tracks {
            t.sort_by_key(|x| x.0);
        }
        for p in seats {
            if p >= SEATS {
                return Err(PyValueError::new_err(format!("no seat {p}")));
            }
            self.real_seats[p] = true;
            self.bots[p] = true;
        }
        for i in 0..self.slots.len() {  // the games already begun follow them too
            let t = self.pick_tracks(mix(mix(self.seed, i as u64), self.slots[i].episode));
            self.slots[i].track = t;
        }
        Ok(self.tracks.len())
    }

    /// At this share of the decisions learnt from, an action of another kind than the policy drew is tried. A policy learns
    /// about what it does: with a full board it sold a minion, as real players did there, less than once in a hundred
    /// times in half of those positions, and so never found out what that is worth (2026-12-25).
    fn set_stray(&mut self, share: f32) {
        self.stray = share;
    }

    /// Turns whose boards `take_marks` is to give from now on.
    fn set_marks(&mut self, turns: Vec<u32>) {
        self.marks = turns;
    }

    /// The weights of sim/src/tactics.rs on the network seats' logits (all 0 at first).
    #[pyo3(signature = (gold=0.0, hand=0.0, target=0.0, save=0.0))]
    fn set_tactics(&mut self, gold: f32, hand: f32, target: f32, save: f32) {
        self.tactics = tactics::Tactics { gold, hand, target, save };
    }

    /// The network's seats play as the overlay plays (session.Session._chosen): by the
    /// guide that fits their cards at least ADOPT, kept until another fits SWITCH better, and by
    /// `pace` (a comp, json) before one does. `book`: a JSON list of comps, each with its "tribes"
    /// (all in the lobby, or the guide is not for it). Returns the ids the engine does not have.
    fn set_book(&mut self, book: &str, pace: &str) -> PyResult<Vec<String>> {
        let bad = |e: serde_json::Error| PyValueError::new_err(e.to_string());
        let v: Vec<serde_json::Value> = serde_json::from_str(book).map_err(bad)?;
        let mut unknown = vec![];
        self.book = v
            .iter()
            .map(|c| {
                let (comp, u) = comp::Comp::from_json(c);
                unknown.extend(u);
                let names = c["tribes"].as_array().into_iter().flatten().filter_map(|t| t.as_str());
                (Arc::new(comp), names.fold(Races::NONE, |r, t| Races(r.0 | Races::from_name(t).0)))
            })
            .collect();
        self.pace = Some(Arc::new(comp::Comp::from_json(&serde_json::from_str(pace).map_err(bad)?).0));
        Ok(unknown)
    }

    /// Let this share of the network's seats, each game anew, go on from a real player's side (`lines`:
    /// boards.jsonl) on the turn after one they are of: at tier 3-4 with the larger boards up to turn 12, the
    /// network never saw the tier 6 boards that outgrow it after. Starts the arena's games over.
    fn set_starts(&mut self, lines: &str, share: f32) -> PyResult<usize> {
        self.starts.clear();
        for l in lines.lines().filter(|l| !l.trim().is_empty()) {
            let v: serde_json::Value = serde_json::from_str(l).map_err(|e| PyValueError::new_err(e.to_string()))?;
            let Some(turn) = v["turn"].as_u64() else { return Err(PyValueError::new_err("a board without its turn")) };
            let side = serde_json::from_value(v["side"].clone()).map_err(|e| PyValueError::new_err(e.to_string()))?;
            self.starts.entry(turn as u32).or_default().push(side);
        }
        self.start_share = share;
        for i in 0..self.slots.len() {
            self.slots[i] = self.fresh(i, 0);
        }
        Ok(self.starts.values().map(Vec::len).sum())
    }

    /// What each placement is worth, first to eighth, in the samples' returns.
    fn set_utility(&mut self, values: [f32; SEATS]) {
        self.utility = values;
    }

    /// Give this share of the network's seats, each game anew, 1 or 2 tavern tiers for free on a turn
    /// from 3 to 10: a network that never levels never learns to play the higher tiers, so levelling
    /// never pays for it. Starts the arena's games over.
    fn set_gifts(&mut self, share: f32) {
        self.gifts = share;
        for i in 0..self.slots.len() {
            self.slots[i] = self.fresh(i, 0);
        }
    }

    /// To test comps (tcai.audit): on turn `turn` seat 0 is at tavern tier `tier` with a comp's core
    /// cards in hand and nothing else, and plays by it from then on; the slots take `comps` (a JSON list) in turn.
    /// Starts the arena's games over. Returns the ids the engine does not have.
    fn set_deals(&mut self, comps: &str, turn: u32, tier: u8) -> PyResult<Vec<String>> {
        let v: Vec<serde_json::Value> = serde_json::from_str(comps).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let mut unknown = vec![];
        self.deals = v
            .iter()
            .map(|c| {
                let (c, u) = comp::Comp::from_json(c);
                unknown.extend(u);
                Arc::new(c)
            })
            .collect();
        self.deal_at = (turn, tier);
        for i in 0..self.slots.len() {
            self.slots[i] = self.fresh(i, 0);
        }
        Ok(unknown)
    }

    /// The deal of each game of `take_placements`, in its order; None for a game that was not its
    /// slot's first (those that end early would count more).
    fn take_dealt(&mut self) -> Vec<Option<usize>> {
        std::mem::take(&mut self.dealt)
    }

    /// For each game of `take_placements`, in its order: the `set_marks` turns the game reached, each
    /// every seat's (tavern tier, board, its minions' stats added up) at the start of that turn's recruit phase.
    fn take_marks(&mut self) -> Vec<Vec<Marked>> {
        std::mem::take(&mut self.marks_done)
    }

    /// Placements of the games finished since the last call, one row of eight per game.
    fn take_placements(&mut self) -> Vec<Vec<u8>> {
        std::mem::take(&mut self.placements).into_iter().map(|p| p.to_vec()).collect()
    }

    #[getter]
    fn stuck(&self) -> u64 {
        self.stuck
    }

}

/// Sizes the network needs to cut an observation into tokens.
#[pyfunction]
fn layout(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    use hsbg_engine::actions::{N_BOARD, N_CHOICE, N_HAND, N_POWERS, N_SHOP};
    use hsbg_engine::obs::{GLOBAL_F, ITEM_F, MINION_F, N_OPP, N_QUESTS, N_SECRETS, OPP_F, PENDING_KINDS, QUEST_F};
    let d = PyDict::new(py);
    for (k, v) in [
        ("OBS_FLOATS", FLOATS),
        ("NET_FLOATS", NET_FLOATS),
        ("PRIVY_F", PRIVY_F),
        ("OBS_CARDS", NET_CARDS),
        ("GOAL_G", comp::GOAL_G),
        ("GOAL_C", comp::GOAL_C),
        ("N_GIFT", comp::N_GIFT),
        ("GROWN_F", grown::GROWN_F),
        ("TALLY_F", grown::TALLY_F),
        ("N_MORE", comp::N_MORE),
        ("THEIRS_F", grown::THEIRS_F),
        ("N_ACTIONS", N_ACTIONS),
        ("GLOBAL_F", GLOBAL_F),
        ("N_QUESTS", N_QUESTS),
        ("QUEST_F", QUEST_F),
        ("PENDING_KINDS", PENDING_KINDS),
        ("MINION_F", MINION_F),
        ("ITEM_F", ITEM_F),
        ("OPP_F", OPP_F),
        ("N_OPP", N_OPP),
        ("N_BOARD", N_BOARD),
        ("N_HAND", N_HAND),
        ("N_SHOP", N_SHOP),
        ("N_CHOICE", N_CHOICE),
        ("N_POWERS", N_POWERS),
        ("N_SECRETS", N_SECRETS),
        ("N_CARDS", db().len() + 1),
    ] {
        d.set_item(k, v)?;
    }
    // The version of the rules, and the live game's configuration in it (engine/data/cards.json).
    d.set_item("RULES", &db().rules)?;
    d.set_item("LIVE", &db().live)?;
    Ok(d)
}

/// Every card the engine knows, in embedding-row order (row 0 is "no card"): (id, name, text).
#[pyfunction]
fn cards() -> Vec<(String, String, String)> {
    let d = db();
    std::iter::once((String::new(), String::new(), String::new()))
        .chain((0..d.len()).map(|i| {
            let c = d.get(hsbg_engine::cards::CardId(i as u32));
            (c.id.clone(), c.name_zh.clone(), c.text_zh.clone())
        }))
        .collect()
}

#[pymodule]
fn tcarena(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Arena>()?;
    m.add_function(wrap_pyfunction!(layout, m)?)?;
    m.add_function(wrap_pyfunction!(cards, m)?)?;
    Ok(())
}
