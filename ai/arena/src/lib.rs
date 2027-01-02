//! Self-play arena for training a Battlegrounds recruit policy on engine/.
//!
//! Many eight-player games run at once. Every seat that follows no real player (`set_real_seats`) is played by a
//! network, which Python runs between the calls (tcai/play.py), one round at a time:
//!
//!  1. `ask()`: every seat that must act now, in every game: which it is and how much its observation holds;
//!  2. `fill(rows, floats, cards)`: their observations, written where the caller wants them;
//!  3. `play(rows, logits, values)`: each seat plays an action drawn from the policy, or, without `learn`, the
//!     policy's first choice.
//!
//! With `learn` every decision with more than one legal action is kept until its game ends, with what
//! policy gradients need: the action, its log-probability and the value of the position when it was made,
//! and then the seat's placement, its advantage, a TD(lambda) return of those values and the damage it took that turn.
//! `finished()` of them wait for `take()`. A game that ends starts again with a new seed; with `once`, for exams,
//! it does not: two networks then have played the same games, slot by slot.
//!
//! Move actions (board order) are never chosen: they change nothing the recruit policy should learn, and
//! an entropy bonus drifts into them (HSBRSIM's PPO notes). Before a seat ends its turn its board is put in
//! the order that wins most fights against the next opponent's board as last seen (tactics.rs `order_board`).
//!
//! `set_tactics` adds what sim/src/tactics.rs works out to the network's logits, as the overlay does. It is a fixed part of
//! the policy that acts: a sample carries it, and the network learns to play with it. What to build nobody tells it.
//!
//! `set_real_seats` makes seats follow real players (tcai.human's boards.jsonl, "who"): each game such a
//! seat follows one player's boards, turn by turn (`real_turn`). Lobbies of networks alone stay at tavern
//! tier 3, and their boards from turn 10 on lose to real ones of the same turn (13+: 92% of fights,
//! 2026-12-22).

#[path = "../../../sim/src/side.rs"]
#[allow(dead_code)]
mod side;

#[path = "../../../sim/src/view.rs"]
mod view;

#[path = "../../../sim/src/grown.rs"]
mod grown;

#[path = "../../../sim/src/tactics.rs"]
mod tactics;

#[path = "../../../sim/src/recruit.rs"]
#[allow(dead_code)]
mod recruit;
mod packed;

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

use half::f16;
use half::slice::HalfFloatSliceExt;
use hsbg_engine::actions::{A_END, N_ACTIONS};
use hsbg_engine::cards::db;
use view::{NET_CARDS, NET_FLOATS, choices, observe};
use packed::Packed;
use hsbg_engine::rng::Rng;
use hsbg_engine::engine::Phase;
use hsbg_engine::state::{Item, Minion};
use hsbg_engine::types::Races;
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

/// A decision kept to learn from.
#[derive(Clone)]
struct Rec {
    seat: u8,
    turn: u16,
    /// What it saw, what was legal, and what the tactics added to the logits: the learner adds it too.
    seen: Packed,
    action: u8,
    logp: f32,
    value: f32,
}

/// A game that goes on from another's position, to see what an action there comes to (`Arena::branch`).
#[derive(Clone)]
struct Trial {
    /// The action to begin with, until it is played.
    first: Option<usize>,
    turn: u32,
    /// The values at that position, at the seat's next decision, at its last of that turn, and at its first of a later turn; NaN: there was none.
    seen: [f32; 4],
    /// The last value seen and its turn, and the advantage of the first action by each of the ways asked for: (the lambda inside a turn, the one
    /// from turn to turn, the share of what follows the turn's last decision), what the next surprise counts, the advantage so far. As `learned` has it.
    at: (u32, f32),
    ways: Vec<([f32; 3], f32, f32)>,
    /// It ends at the seat's first decision of a later turn, by what the network foretells there.
    short: bool,
}

impl Trial {
    /// The next value of the game, or what its end is worth (`turn` 0).
    fn judge(&mut self, turn: u32, value: f32) {
        let (before, last) = self.at;
        if !last.is_nan() {
            for ([inside, across, beyond], counts, sum) in &mut self.ways {
                let ends = turn != before;
                if ends && before == self.turn {
                    *counts *= *beyond;
                }
                *sum += *counts * (value - last);
                *counts *= if ends { *across } else { *inside };
            }
        }
        self.at = (turn, value);
    }

    fn see(&mut self, turn: u32, value: f32) {
        self.judge(turn, value);
        let [now, next, end, later] = &mut self.seen;
        if now.is_nan() {
            (self.turn, *now, *end) = (turn, value, value);
            return;
        }
        if next.is_nan() {
            *next = value;
        }
        if turn == self.turn {
            *end = value;
        } else if later.is_nan() {
            *later = value;
        }
    }
}

#[derive(Clone)]
struct Slot {
    game: Game,
    episode: u64,
    recs: Vec<Rec>,
    rng: Rng,
    /// Health + armor of every seat when each turn's recruit phase was first seen.
    hp: Vec<(u32, [i32; SEATS])>,
    /// ln(1 + Attack and Health of the board) of every seat at the same moments; no number for one that is out.
    size: Vec<(u32, [f32; SEATS])>,
    /// (turn, actions taken that turn) per seat: a turn longer than MAX_ACTS may only end.
    acts: [(u32, u16); SEATS],
    /// Every seat's (tavern tier, board, stats) when the recruit phase of each of the arena's `marks`
    /// turns was first seen (the boards that fought the turn before), for `take_games`.
    marked: Vec<Marked>,
    /// Per seat: the real player it follows (an index into Arena::tracks), if any; a seat with a `start` until then.
    track: [Option<usize>; SEATS],
    /// Per seat: the turn it is given tavern tiers for free, and how many (`set_gifts`).
    gift: [Option<(u32, u8)>; SEATS],
    /// Per seat: the turn it takes over a real player's game, and the draw of which (`set_starts`).
    start: [Option<(u32, u64)>; SEATS],
    /// Of the cards of this game, the share that shows no number (`set_strange`), and the draw of which.
    strange: (f64, u64),
    /// Its one game has ended (`once`).
    over: bool,
    trial: Option<Trial>,
}

/// The game of a recruit snapshot (sim/src/recruit.rs, JSON) with nothing of it lost; none if something would be.
fn position(x: &str, seed: u64) -> PyResult<Option<Game>> {
    let snap: recruit::Snapshot = serde_json::from_str(x).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let whole = |b: &recruit::Built| {
        let shown = (snap.me.minions.len().min(7), snap.hand.len(), snap.shop.len().min(b.game.cfg.shop_max_cards));
        (b.board_ix.len(), b.hand_ix.len(), b.shop_ix.len()) == shown
    };
    Ok(recruit::build(&snap, seed).ok().filter(whole).map(|b| b.game))
}

/// What a game needs of its arena while it runs.
struct Rules<'a> {
    tracks: &'a [Track],
    kin: Option<&'a Kin>,
    starts: &'a BTreeMap<u32, Vec<side::SideIn>>,
    marks: &'a [u32],
    bots: [bool; SEATS],
}

/// A card as a network is told of it: its number, or, if it is a stranger in this game (`Arena::set_strange`), the number past
/// all others by which the network finds only what is written on it. A card and its golden form are strangers together.
fn told(x: i32, (share, key): (f64, u64)) -> u16 {
    if x == 0 || share == 0.0 {
        return x as u16;
    }
    let c = db().normal_of(hsbg_engine::cards::CardId(x as u32 - 1));
    let stranger = (mix(key, c.idx() as u64) >> 11) as f64 / (1u64 << 53) as f64;
    (x as usize + if stranger < share { db().len() + 1 } else { 0 }) as u16
}

impl Slot {
    /// The real player seat `p` follows now.
    fn follows(&self, p: usize) -> Option<usize> {
        self.track[p].filter(|_| self.start[p].is_none_or(|(turn, _)| self.game.turn < turn))
    }

    /// The first look at a turn, before any seat acts in it: what is given on it is given, its boards are kept.
    fn new_turn(&mut self, rules: &Rules) {
        let turn = self.game.turn;
        if self.hp.last().is_some_and(|x| x.0 == turn) || self.game.phase != Phase::Recruit {
            return;
        }
        give(&mut self.game, &self.gift);
        for p in take_over(&mut self.game, &self.start, rules.starts) {
            // What the seat did before has nothing to do with how this game ends.
            self.recs.retain(|r| r.seat as usize != p);
        }
        self.hp.push((turn, health(&self.game)));
        self.size.push((turn, std::array::from_fn(|p| {
            let sum = |b: &[Minion]| b.iter().map(|m| m.atk as i64 + m.hp as i64).sum::<i64>();
            self.game.players.get(p).filter(|x| x.alive).map_or(f32::NAN, |x| (sum(&x.board).max(0) as f32).ln_1p())
        })));
        if rules.marks.contains(&turn) {
            self.marked.push(boards(&self.game));
        }
    }

    /// The seats that follow real players, and the bot's, act until a network's seat must act or the game is over.
    fn advance(&mut self, rules: &Rules) {
        self.new_turn(rules);
        for _ in 0..10_000 {
            let mut progressed = false;
            for p in 0..self.game.players.len() {
                if let Some(k) = self.follows(p) && !self.game.is_over() && self.game.needs_action(p) {
                    let board = board_of(rules.tracks, rules.kin, k, self.game.turn, self.game.lobby_races);
                    progressed |= real_turn(&mut self.game, p, board);
                    self.new_turn(rules);
                } else if rules.bots[p] && !self.game.is_over() && self.game.needs_action(p) {
                    progressed |= bot::play_turn(&mut self.game, p);
                    self.new_turn(rules);
                }
            }
            if !progressed {
                return;
            }
        }
    }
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
        g.leave_visit(p); // its turn begins first: one held up by a visit to the Timewarp hides the Tavern
        put_real(g, p, s, true);
        g.players[p].hand.iter_mut().for_each(|h| h.locked = h.locked.saturating_sub(1)); // the hand is of the turn before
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

/// One real player's boards, by turn.
type Track = Vec<Fought>;

/// A board a real player fought with.
struct Fought {
    turn: u32,
    side: side::SideIn,
    /// How many the player had made as that turn began: the leaderboard shows it to everybody.
    triples: i32,
}

/// Every seat's (tavern tier, board, each card as the normal one, its minions' stats added up).
type Marked = Vec<(u8, Vec<String>, i64)>;

/// A game finished: its lobby, the placements, the boards of `marks`, its tribes.
type Ended = (usize, Vec<u8>, Vec<Marked>, Vec<&'static str>);

fn boards(g: &Game) -> Marked {
    let ids = |b: &[Minion]| b.iter().map(|m| db().get(db().normal_of(m.card.base())).id.clone()).collect();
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
    /// What `set_tactics` adds to its logits.
    bias: Vec<f32>,
}

/// A decision of a finished game.
struct Done {
    rec: Rec,
    placement: u8,
    damage: u8,
    /// How much better than its value the position turned out, and what the value is to be: the values of the seat's next
    /// decisions, then its placement, each weighed by a lambda of its own (`Lambda`).
    adv: f32,
    ret: f32,
    /// The seat's board when the next turn began, as `Slot::size`; no number where it was not there.
    size: f32,
}

/// How far ahead a sample looks: what the surprises of the seat's later decisions count, times this for every decision between
/// that is of the same turn, and for every one that is of the next.
type Lambda = (f32, f32);

/// What each placement is worth, unless `set_utility` says otherwise: 1 for first evenly down to -1
/// for eighth (tcai.model.UTILITY).
fn by_place() -> [f32; SEATS] {
    std::array::from_fn(|k| 1.0 - 2.0 * k as f32 / 7.0)
}

/// What the decisions of a round saw (`Arena::take`), read back a few rows at a time.
#[pyclass(frozen)]
struct Kept(std::sync::RwLock<Vec<Option<Packed>>>);

#[pymethods]
impl Kept {
    #[new]
    fn new() -> Self {
        Self(Default::default())
    }

    fn clear(&self) {
        self.0.write().unwrap().clear();
    }

    /// The decisions `rows` (i64), in order, into arrays (as bytes) of as many rows, those that are asked for: floats f16 [OBS_FLOATS],
    /// cards i16 [OBS_CARDS], mask u8 and bias f16 [N_ACTIONS]. On the caller's thread, which other Python threads need not wait for.
    #[pyo3(signature = (rows, floats=None, cards=None, mask=None, bias=None))]
    fn gather(&self, py: Python<'_>, rows: PyBuffer<u8>, floats: Option<PyBuffer<u8>>, cards: Option<PyBuffer<u8>>, mask: Option<PyBuffer<u8>>,
              bias: Option<PyBuffer<u8>>) -> PyResult<()> {
        let rows = numbers::<i64>(&rows)?;
        fn part<T>(b: &Option<PyBuffer<u8>>, n: usize, each: usize) -> PyResult<&mut [T]> {
            let x: &mut [T] = b.as_ref().map_or(Ok(&mut [][..]), |b| numbers(b))?;
            if b.is_some() && x.len() != n * each { Err(PyValueError::new_err("another number of rows")) } else { Ok(x) }
        }
        let (floats, cards) = (part::<u16>(&floats, rows.len(), NET_FLOATS)?, part::<u16>(&cards, rows.len(), NET_CARDS)?);
        let (mask, bias) = (part::<bool>(&mask, rows.len(), N_ACTIONS)?, part::<u16>(&bias, rows.len(), N_ACTIONS)?);
        let rows = &*rows;
        py.detach(|| {
            let kept = self.0.read().unwrap();
            let (mut f, mut c) = (floats.chunks_exact_mut(NET_FLOATS), cards.chunks_exact_mut(NET_CARDS));
            let (mut m, mut b) = (mask.chunks_exact_mut(N_ACTIONS), bias.chunks_exact_mut(N_ACTIONS));
            for &i in rows {
                let x = kept.get(i as usize).and_then(Option::as_ref).ok_or_else(|| PyValueError::new_err("no such row"))?;
                f.next().into_iter().for_each(|to| x.floats(to));
                c.next().into_iter().for_each(|to| x.cards(to));
                m.next().into_iter().for_each(|to| x.mask(to));
                b.next().into_iter().for_each(|to| x.bias(to));
            }
            Ok(())
        })
    }
}

#[pyclass]
struct Arena {
    cfg: RulesConfig,
    seed: u64,
    slots: Vec<Slot>,
    /// Turns whose boards each game keeps for `take_games`.
    marks: Vec<u32>,
    learn: bool,
    once: bool,
    lam: Lambda,
    value_lam: Lambda,
    /// `set_bots`.
    bots: [bool; SEATS],
    /// The share of the cards that show no number, on average over the games (`set_strange`).
    strange: f64,
    utility: [f32; SEATS],
    pool: Arc<rayon::ThreadPool>,
    /// Who must act (`ask`), by game.
    roots: Vec<Vec<Root>>,
    done: Vec<Done>,
    /// Games finished, for `take_games`.
    games: Vec<Ended>,
    stuck: u64,
    /// Seats that follow real players, and the players (`set_real_seats`).
    real_seats: [bool; SEATS],
    tracks: Vec<Track>,
    kin: Option<Kin>,
    /// The share of the other seats given tavern tiers for free (`set_gifts`).
    gifts: f32,
    /// Real players' sides by turn, and the share of the other seats that take one over (`set_starts`).
    starts: BTreeMap<u32, Vec<side::SideIn>>,
    start_share: f32,
    /// Real players' whole positions that games begin from (`set_positions`).
    positions: Vec<Game>,
    /// What sim/src/tactics.rs adds to the network's logits (`set_tactics`); none until it is told.
    tactics: Option<tactics::Tactics>,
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
        let position = self.pick_position(s);
        let (start, game) = match position {
            Some(k) => ([None; SEATS], Game { rng: Rng::new(mix(s, 0x9052)), ..self.positions[k].clone() }),
            None => (self.pick_starts(s), Game::new(s, self.cfg.clone())),
        };
        let draw = (mix(s, 0x57A6) >> 11) as f64 / (1u64 << 53) as f64;
        Slot {
            strange: (2.0 * self.strange * draw, mix(s, 0x57A7)),
            episode,
            recs: vec![],
            rng: Rng::new(s ^ 0xA5A5),
            hp: vec![],
            size: vec![],
            acts: [(0, 0); SEATS],
            marked: vec![],
            track: self.pick_tracks(s, &start),
            gift: if position.is_some() { [None; SEATS] } else { self.pick_gifts(s) },
            start,
            over: false,
            trial: None,
            game,
        }
    }

    /// Starts every game over, by what the arena is set to now.
    fn restart(&mut self) {
        self.slots = (0..self.slots.len()).map(|i| self.fresh(i, 0)).collect();
    }

    /// The position the game of seed `s` begins from, each as likely as the next; none without any.
    fn pick_position(&self, s: u64) -> Option<usize> {
        let at = (mix(s, 0x9051) >> 11) as f64 / (1u64 << 53) as f64;
        (!self.positions.is_empty()).then(|| ((at * self.positions.len() as f64) as usize).min(self.positions.len() - 1))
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

    /// The real player each seat that follows one follows in the game of seed `s`: also a seat that is to take over a
    /// real player's game, until then. What it played itself up to there would be thrown away.
    fn pick_tracks(&self, s: u64, start: &[Option<(u32, u64)>; SEATS]) -> [Option<usize>; SEATS] {
        std::array::from_fn(|p| {
            ((self.real_seats[p] || start[p].is_some()) && !self.tracks.is_empty()).then(|| mix(s, 0x7E41 + p as u64) as usize % self.tracks.len())
        })
    }
}

/// The boards of all tracks by turn, weakest first, for a seat that needs one its lobby's tribes allow (`set_real_seats`, `kin`).
struct Kin {
    /// Of each turn: (the track, the board's place in it).
    order: BTreeMap<u32, Vec<(usize, usize)>>,
    of: Vec<Vec<KinBoard>>,
}

struct KinBoard {
    /// Where `order` has it.
    at: usize,
    /// The types of its minions, those with none left out.
    races: Vec<Races>,
    /// How likely it is to be taken where it fits, beside the others.
    weight: f64,
}

/// A lobby's tribes are drawn from the first so many types, all alike (`Game::new`; Naga are in none now).
const TRIBES: usize = Races::COUNT - 1;

impl KinBoard {
    fn strangers(&self, lobby: Races) -> usize {
        self.races.iter().filter(|r| !r.intersects(lobby)).count()
    }
}

impl Kin {
    /// For lobbies with `many` tribes.
    fn new(tracks: &[Track], many: usize) -> Self {
        let power = |s: &side::SideIn| s.minions.iter().map(|m| m.atk as i64 + m.hp as i64).sum::<i64>();
        let races = |s: &side::SideIn| {
            let of = |m: &side::MinionIn| db().find(&m.card).map(|c| db().get(c).races).filter(|r| *r != Races::NONE);
            s.minions.iter().filter_map(of).collect::<Vec<_>>()
        };
        let mut order: BTreeMap<u32, Vec<(usize, usize)>> = BTreeMap::new();
        let mut of: Vec<Vec<_>> = tracks.iter().map(|t| t.iter().map(|b| KinBoard { at: 0, races: races(&b.side), weight: 0.0 }).collect()).collect();
        for (k, t) in tracks.iter().enumerate() {
            t.iter().enumerate().for_each(|(i, b)| order.entry(b.turn).or_default().push((k, i)));
        }
        let lobbies: Vec<Races> = (0..1u16 << TRIBES).filter(|l| l.count_ones() as usize == many.min(TRIBES)).map(Races).collect();
        for boards in order.values_mut() {
            boards.sort_by_key(|&(k, i)| (power(&tracks[k][i].side), k));
            let fits: Vec<Vec<bool>> = lobbies.iter().map(|l| boards.iter().map(|&(k, i)| of[k][i].strangers(*l) == 0).collect()).collect();
            for (at, (&(k, i), weight)) in boards.iter().zip(Self::weights(&fits, boards.len())).enumerate() {
                (of[k][i].at, of[k][i].weight) = (at, weight);
            }
        }
        Self { order, of }
    }

    /// The boards of `n` near the one at `at`, and how likely each is by its distance alone.
    fn near(n: usize, at: usize) -> impl Iterator<Item = (usize, f64)> + Clone {
        let reach = n / 8;
        (at.saturating_sub(reach)..(at + reach + 1).min(n)).map(move |j| (j, (reach + 1 - j.abs_diff(at)) as f64))
    }

    /// A board of many tribes fits few lobbies, so where it does it has to be taken more often, or the seats would hold boards of one tribe
    /// more often than players do. The weights with which over all lobbies every board is taken about as often as every other: each round
    /// those taken too seldom gain, up to a thousand times what the others have. `fits`: of each lobby, which of the `n` boards do.
    fn weights(fits: &[Vec<bool>], n: usize) -> Vec<f64> {
        let mut weight = vec![1.0; n];
        for _ in 0..40 {
            let taken = fits.par_iter().map(|fit| {
                let mut taken = vec![0.0; n];
                for at in 0..n {
                    let all: f64 = Self::near(n, at).filter(|x| fit[x.0]).map(|(j, w)| w * weight[j]).sum();
                    Self::near(n, at).filter(|x| fit[x.0]).for_each(|(j, w)| taken[j] += w * weight[j] / all);
                }
                taken
            });
            let taken = taken.reduce(|| vec![0.0; n], |a, b| a.iter().zip(&b).map(|(x, y)| x + y).collect());
            let even = taken.iter().sum::<f64>() / n as f64;
            weight.iter_mut().zip(&taken).filter(|x| *x.1 > 0.0).for_each(|(w, t)| *w = (*w * even / t).clamp(1e-3, 1e3));
        }
        weight
    }

    /// Instead of board `i` of track `k`: one of its turn about as strong (an eighth of them to either side, the nearer the likelier) whose
    /// minions all have a type of `lobby`, one or many, or the one with the fewest that have none. The same each time it is asked.
    fn instead(&self, turn: u32, k: usize, i: usize, lobby: Races) -> (usize, usize) {
        let (boards, at) = (&self.order[&turn], self.of[k][i].at);
        let of = |j: usize| &self.of[boards[j].0][boards[j].1];
        let near = Self::near(boards.len(), at);
        let fit = near.clone().filter(|x| of(x.0).strangers(lobby) == 0).map(|(j, w)| (j, w * of(j).weight));
        let draw = (mix(mix(k as u64, turn as u64), lobby.0 as u64) >> 11) as f64 / (1u64 << 53) as f64;
        let mut left = draw * fit.clone().map(|x| x.1).sum::<f64>();
        let taken = fit.clone().find(|x| {
            left -= x.1;
            left < 0.0
        });
        let fewest = || near.map(|x| x.0).min_by_key(|&j| (of(j).strangers(lobby), j.abs_diff(at)));
        boards[taken.map(|x| x.0).or_else(fewest).unwrap_or(at)]
    }
}

/// The board a seat that follows track `k` has on `turn`, and whether the player's own game went on so long.
fn board_of<'a>(tracks: &'a [Track], kin: Option<&Kin>, k: usize, turn: u32, lobby: Races) -> Option<(&'a Fought, bool)> {
    let (t, theirs) = (&tracks[k], tracks[k].last().is_some_and(|b| b.turn >= turn));
    let i = t.iter().rposition(|b| b.turn <= turn)?;
    let (k, i) = kin.filter(|_| t[i].side.health.is_none()).map_or((k, i), |x| x.instead(t[i].turn, k, i, lobby));
    Some((&tracks[k][i], theirs))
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
fn real_turn(g: &mut Game, p: usize, board: Option<(&Fought, bool)>) -> bool {
    if g.phase != Phase::Recruit {
        return bot::play_turn(g, p);
    }
    let mut guard = 0;
    while !g.players[p].pending.is_empty() && guard < 50 {
        guard += 1;
        let a = bot::choose_action(g, p);
        if g.apply(p, a).is_err() {
            g.leave_visit(p); // clears the choice too, and starts the turn it held up
            g.players[p].pending.clear();
        }
    }
    if !g.needs_action(p) {
        return guard > 0;
    }
    let last = g.players.iter().enumerate().all(|(q, pl)| q == p || !pl.alive || pl.ended_turn);
    if let (Some((b, theirs)), true) = (board, last) {
        follow(g, p, b, theirs);
    }
    if g.apply(p, Action::EndTurn).is_err() {
        return false;
    }
    if let (Some((b, theirs)), false) = (board, last) {
        follow(g, p, b, theirs);
    }
    true
}

/// Seat `p`'s minions come out of the shared pool: what a real player holds is not there for the others to find. Two copies for a
/// golden one, which does not say where it came from: made of three it keeps three, given it has one at most (17,282 real Refreshes, 2027-01-02).
fn hold(g: &mut Game, p: usize) {
    let mut board = std::mem::take(&mut g.players[p].board);
    for m in &mut board {
        let n = hsbg_engine::cards::db().normal_of(m.card);
        m.pool_parts.clear();
        m.pool_copies = (0..if m.golden { 2 } else { 1 }).filter(|_| g.pool.take(n)).count() as _;
    }
    g.players[p].board = board;
}

/// Seat `p` has the board `b` from here on, and what the leaderboard shows of it: its triples, and the health its last fight cost
/// it. Left out, they are 0 here and not in real games, where 16% of the network's first choices then depend on what it never learnt.
fn follow(g: &mut Game, p: usize, b: &Fought, theirs: bool) {
    let left = |g: &Game| g.players[p].health + g.players[p].armor;
    let before = left(g) + (-g.players[p].stats.last_damage).max(0);
    put_real(g, p, &b.side, theirs);
    let lost = if g.turn > 1 { (before - left(g)).max(0) } else { 0 };
    let stats = &mut g.players[p].stats;
    (stats.triples, stats.last_damage) = (b.triples, -lost);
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
    pl.scheduled.clear();
    pl.waiting.clear();
    pl.levels.clear();
    pl.hats.clear();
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

/// The samples of a finished game's decisions, backwards per seat: with v' the value at its next decision (after the last, the
/// placement's utility) and a' what is surprising from there on, a = v' - v + l a', and the return is v' + l a'.
fn learned(s: &mut Slot, place: [u8; SEATS], lam: [Lambda; 2], utility: &[f32; SEATS]) -> Vec<Done> {
    let (recs, last) = (std::mem::take(&mut s.recs), health(&s.game));
    let (hp, size) = (&s.hp, &s.size);
    let mut to = vec![[0f32; 2]; recs.len()];
    let mut next: [Option<(u16, f32, [f32; 2])>; SEATS] = [None; SEATS];
    for (i, rec) in recs.iter().enumerate().rev() {
        let p = rec.seat as usize;
        let (v, a) = next[p].map_or((utility[place[p].max(1) as usize - 1], [0.0; 2]), |(turn, v, a)| {
            (v, std::array::from_fn(|k| a[k] * if turn == rec.turn { lam[k].0 } else { lam[k].1 }))
        });
        to[i] = [v - rec.value + a[0], v + a[1]];
        next[p] = Some((rec.turn, rec.value, [to[i][0], to[i][1] - rec.value]));
    }
    let sample = |(rec, [adv, ret]): (Rec, [f32; 2])| {
        let p = rec.seat as usize;
        let i = hp.iter().position(|x| x.0 == rec.turn as u32);
        let before = i.map_or(last[p], |i| hp[i].1[p]);
        let after = i.and_then(|i| hp.get(i + 1)).map_or(last[p], |x| x.1[p]);
        let size = i.and_then(|i| size.get(i + 1)).map_or(f32::NAN, |x| x.1[p]);
        Done { placement: place[p], damage: damage_bin(before - after), adv, ret, size, rec }
    };
    recs.into_iter().zip(to).map(sample).collect()
}

#[pymethods]
impl Arena {
    /// `n_games` lobbies under the rules `config_json`; `learn`: draw the actions from the policy, and keep the
    /// decisions to learn from, their advantages looking ahead by `lam`, their returns by `value_lam`; `once`: each lobby plays
    /// one game.
    #[new]
    #[pyo3(signature = (n_games, seed, config_json, learn=false, once=false, lam=(0.99, 0.99), value_lam=(0.99, 0.99), threads=0))]
    fn new(n_games: usize, seed: u64, config_json: &str, learn: bool, once: bool, lam: Lambda, value_lam: Lambda, threads: usize) -> PyResult<Self> {
        let mut a = Arena {
            cfg: RulesConfig::from_json(config_json).map_err(PyValueError::new_err)?,
            seed,
            slots: vec![],
            marks: vec![],
            learn,
            once,
            lam,
            value_lam,
            bots: [false; SEATS],
            strange: 0.0,
            utility: by_place(),
            pool: self::threads(threads)?,
            roots: vec![],
            done: vec![],
            games: vec![],
            stuck: 0,
            real_seats: [false; SEATS],
            tracks: vec![],
            kin: None,
            gifts: 0.0,
            starts: BTreeMap::new(),
            start_share: 0.0,
            positions: vec![],
            tactics: None,
        };
        a.slots = (0..n_games).map(|i| a.fresh(i, 0)).collect();
        Ok(a)
    }

    /// Step 1: the seats that must act now: {"n", "game" u32 [n], "seat" u8 [n], "count" u8 [n]: the cards
    /// in the columns `present` (first, end) of each one's observation}.
    fn ask<'py>(&mut self, py: Python<'py>, present: Vec<(usize, usize)>) -> PyResult<Bound<'py, PyDict>> {
        let tac = &self.tactics.ok_or_else(|| PyValueError::new_err("call set_tactics first: a network plays far worse without what it learnt with"))?;
        let rules = Rules { tracks: &self.tracks, kin: self.kin.as_ref(), starts: &self.starts, marks: &self.marks, bots: self.bots };
        let seed = self.seed;
        let slots = &mut self.slots;
        self.roots = py.detach(|| {
            self.pool.install(|| {
                slots
                    .par_iter_mut()
                    .map(|s| {
                        if s.over {
                            return vec![]; // it need not have been played to its end
                        }
                        s.advance(&rules);
                        if s.game.is_over() {
                            return vec![];
                        }
                        let g = &s.game;
                        (0..g.players.len())
                            .filter(|&p| s.follows(p).is_none() && g.needs_action(p))
                            .map(|p| {
                                let mut mask = choices(g, p);
                                let (t, k) = s.acts[p];
                                if t == g.turn as u32 && k >= MAX_ACTS && mask[A_END] {
                                    mask = vec![false; N_ACTIONS];
                                    mask[A_END] = true;
                                }
                                let o = observe(g, p);
                                let mut bias = vec![0.0; N_ACTIONS];
                                if !tactics::aims(g, p) {
                                    tactics::lean(tac, g, p, 0, &mut bias, &mask, Spread);
                                }
                                Root { seat: p, floats: halves(&o.floats), cards: o.cards.iter().map(|&x| told(x, s.strange)).collect(), mask, bias }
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
                    tactics::lean(tac, g, r.seat, k, &mut r.bias, &r.mask, Spread);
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
        let mut from: Vec<Option<&Root>> = vec![None; floats.len() / NET_FLOATS];
        for (r, &at) in self.roots.iter().flatten().zip(rows.iter()) {
            *from.get_mut(at as usize).ok_or_else(|| PyValueError::new_err("no such row"))? = Some(r);
        }
        py.detach(|| {
            self.pool.install(|| {
                floats.par_chunks_exact_mut(NET_FLOATS).zip(cards.par_chunks_exact_mut(NET_CARDS)).zip(from).for_each(|((f, c), r)| {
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
        let (seed, lam, keep, once, utility) = (self.seed, [self.lam, self.value_lam], self.learn, self.once, self.utility);
        let rules = Rules { tracks: &self.tracks, kin: self.kin.as_ref(), starts: &self.starts, marks: &self.marks, bots: self.bots };
        let slots = &mut self.slots;
        let finished: Vec<(Vec<Done>, Option<[u8; SEATS]>, bool)> = py.detach(|| {
            self.pool.install(|| {
                slots
                    .par_iter_mut()
                    .zip(by_game.into_par_iter().zip(first))
                    .map(|(s, (roots, first))| {
                        if s.over {
                            return (vec![], None, false);
                        }
                        // Every seat of the game decides on what it was asked, before any of them acts.
                        let mut plays = Vec::with_capacity(roots.len());
                        for (i, r) in roots.into_iter().enumerate() {
                            let row = rows[first + i] as usize;
                            let l: Vec<f32> = logits[row * N_ACTIONS..(row + 1) * N_ACTIONS].iter().zip(&r.bias).map(|(l, b)| l + b).collect();
                            let legal = (0..N_ACTIONS).filter(|&a| r.mask[a]);
                            let draw = keep || s.trial.is_some();
                            let mut action = best(legal.clone().map(|a| (a, l[a] + if draw { gumbel(&mut s.rng) } else { 0.0 })));
                            if let Some(t) = &mut s.trial && legal.clone().count() > 1 {
                                t.see(s.game.turn, values[row]);
                                action = t.first.take().unwrap_or(action);
                            }
                            if keep && r.mask.iter().filter(|&&m| m).count() > 1 && learn.is_none_or(|x| x[first + i] != 0) {
                                s.recs.push(Rec { seat: r.seat as u8, turn: s.game.turn as u16, seen: Packed::new(&r.floats, &r.cards, &halves(&r.bias), &r.mask),
                                                  action: action as u8, logp: log_prob(&l, &r.mask, action), value: values[row] });
                            }
                            plays.push((r.seat, action));
                        }
                        if s.trial.as_ref().is_some_and(|t| t.short && !t.seen[3].is_nan()) {
                            s.over = true;
                            return (vec![], None, false);
                        }
                        for (seat, action) in plays {
                            if action == A_END {
                                let k = mix(seed, s.episode << 32 ^ (s.game.turn as u64) << 8 ^ seat as u64);
                                tactics::order_board(&mut s.game, seat, 8, k, Spread);
                            }
                            let turn = s.game.turn as u32;
                            let (t, k) = s.acts[seat];
                            s.acts[seat] = (turn, if t == turn { k + 1 } else { 1 });
                            if s.game.apply_index(seat, action).is_err() {
                                let _ = s.game.apply_index(seat, A_END);
                            }
                        }
                        s.new_turn(&rules);
                        let g = &s.game;
                        if !g.is_over() {
                            return (vec![], None, !(0..g.players.len()).any(|p| g.needs_action(p)));
                        }
                        let place: [u8; SEATS] = std::array::from_fn(|p| g.players[p].placement);
                        s.over = once;
                        (learned(s, place, lam, &utility), Some(place), false)
                    })
                    .collect()
            })
        });
        for (i, (done, place, stuck)) in finished.into_iter().enumerate() {
            self.done.extend(done);
            if let Some(place) = place {
                let s = &mut self.slots[i];
                let tribes = (0..Races::NAMES.len()).filter(|t| s.game.lobby_races.0 >> t & 1 == 1).map(|t| Races::NAMES[t]).collect();
                self.games.push((i, place.to_vec(), std::mem::take(&mut s.marked), tribes));
            }
            self.stuck += stuck as u64;
            if stuck && self.slots[i].trial.is_some() {
                self.slots[i].over = true; // with no place
            } else if stuck || place.is_some() && !self.once {
                self.slots[i] = self.fresh(i, self.slots[i].episode + 1);
            }
        }
        Ok(())
    }

    /// Decisions of finished games that wait for `take`.
    fn finished(&self) -> usize {
        self.done.len()
    }

    /// Those decisions, into rows `at`.. of `kept`, and of arrays (as bytes): action u8, logp f32, value f32, adv f32, ret f32,
    /// size f32 (`Done::size`), place u8 (1 to 8), damage u8 (damage_bin).
    fn take(&mut self, kept: &Kept, into: BTreeMap<String, PyBuffer<u8>>, at: usize) -> PyResult<()> {
        let done = std::mem::take(&mut self.done);
        let n = done.len();
        fn part<'a, T: Sync + Send>(into: &'a BTreeMap<String, PyBuffer<u8>>, k: &str, at: usize, n: usize) -> PyResult<&'a mut [T]> {
            let all = numbers::<T>(into.get(k).ok_or_else(|| PyValueError::new_err(format!("no array {k}")))?)?;
            all.get_mut(at..at + n).ok_or_else(|| PyValueError::new_err(format!("no room in {k}")))
        }
        macro_rules! column {
            ($name:literal, $t:ty, $get:expr) => {
                let get: fn(&Done) -> $t = $get;
                part::<$t>(&into, $name, at, n)?.iter_mut().zip(&done).for_each(|(x, d)| *x = get(d));
            };
        }
        column!("turn", u8, |d| d.rec.turn as u8);
        column!("action", u8, |d| d.rec.action);
        column!("logp", f32, |d| d.rec.logp);
        column!("value", f32, |d| d.rec.value);
        column!("adv", f32, |d| d.adv);
        column!("ret", f32, |d| d.ret);
        column!("size", f32, |d| d.size);
        column!("place", u8, |d| d.placement);
        column!("damage", u8, |d| d.damage);
        let mut rows = kept.0.write().unwrap();
        if rows.len() < at + n {
            rows.resize_with(at + n, || None);
        }
        rows[at..at + n].iter_mut().zip(done).for_each(|(x, d)| *x = Some(d.rec.seen));
        Ok(())
    }

    /// Seats that follow real players from now on (each new game one player a seat, see
    /// `real_turn`): JSON lines {"who", "turn", "side"}, a player's boards those with one "who";
    /// players with fewer than `min_boards` are left out. `kin`: a board without a health of its own is not taken as it is, but
    /// one about as strong whose minions' tribes, one or many, are all in the lobby: real opponents hold, and take out of the pool, nothing else. Starts the arena's games over.
    #[pyo3(signature = (lines, seats, min_boards, kin=false))]
    fn set_real_seats(&mut self, lines: &str, seats: Vec<usize>, min_boards: usize, kin: bool) -> PyResult<usize> {
        let mut by: BTreeMap<String, Track> = BTreeMap::new();
        for l in lines.lines().filter(|l| !l.trim().is_empty()) {
            let v: serde_json::Value = serde_json::from_str(l).map_err(|e| PyValueError::new_err(e.to_string()))?;
            let (Some(who), Some(turn), Some(triples)) = (v["who"].as_str(), v["turn"].as_u64(), v["triples"].as_i64()) else {
                return Err(PyValueError::new_err("a board without its player, turn or triples"));
            };
            let side = serde_json::from_value(v["side"].clone()).map_err(|e| PyValueError::new_err(e.to_string()))?;
            by.entry(who.to_string()).or_default().push(Fought { turn: turn as u32, side, triples: triples as i32 });
        }
        self.tracks = by.into_values().filter(|t| t.len() >= min_boards).collect();
        for t in &mut self.tracks {
            t.sort_by_key(|x| x.turn);
        }
        self.kin = kin.then(|| Kin::new(&self.tracks, self.cfg.lobby_races));
        for p in seats {
            if p >= SEATS {
                return Err(PyValueError::new_err(format!("no seat {p}")));
            }
            self.real_seats[p] = true;
        }
        self.restart();
        Ok(self.tracks.len())
    }

    /// These seats are played by the engine's scripted bot: something to measure the networks by. Starts the arena's games over.
    fn set_bots(&mut self, seats: Vec<usize>) {
        self.bots = std::array::from_fn(|p| seats.contains(&p));
        self.restart();
    }

    /// This share of the cards shows no number: in each game that begins from now on others, and from none of them to twice as
    /// many. They are to be played by what is written on them, as those of a new patch must be: with every number there to be learnt
    /// by heart, a network hardly read the texts (2026-12-26). A game keeps its strangers to the end, for what is learnt from it later.
    fn set_strange(&mut self, share: f64) {
        self.strange = share;
        self.restart();
    }

    /// Turns whose boards `take_games` is to give from now on.
    fn set_marks(&mut self, turns: Vec<u32>) {
        self.marks = turns;
    }

    /// The weights of sim/src/tactics.rs on the network seats' logits.
    #[pyo3(signature = (level=0.0, refresh=0.0, gold=0.0, hand=0.0, target=0.0, save=0.0, guess=0.0, again=0, r#raise=0.25))]
    fn set_tactics(&mut self, level: f32, refresh: f32, gold: f32, hand: f32, target: f32, save: f32, guess: f32, again: u32, r#raise: f32) {
        self.tactics = Some(tactics::Tactics { level, refresh, gold, hand, target, save, guess, again, raise: r#raise });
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
        self.restart();
        Ok(self.starts.values().map(Vec::len).sum())
    }

    /// Every game begins from a real player's position instead of from turn 1, seat 0 theirs: each a recruit snapshot as `resume` takes
    /// them, one that cannot be built left out. The other seats follow real players (`set_real_seats`), from the health it shows. No
    /// gifts or starts in these games. Starts the arena's games over.
    fn set_positions(&mut self, states: Vec<String>) -> PyResult<()> {
        let all = states.iter().enumerate().map(|(i, x)| position(x, mix(self.seed, i as u64))).collect::<PyResult<Vec<_>>>()?;
        self.positions = all.into_iter().flatten().collect();
        self.restart();
        Ok(())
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
        self.restart();
    }

    /// The games finished since the last call: (its lobby, the placements, for each `set_marks` turn it reached every
    /// seat's (tavern tier, board, its minions' stats added up) as the turn began, its tribes).
    fn take_games(&mut self) -> Vec<Ended> {
        std::mem::take(&mut self.games)
    }

    /// Adds games that go on from where games of `from` stand, asked but not answered yet, each [game, action, seed]: the seat asked
    /// plays the action, from there on all luck is the seed's, and the policy draws its actions. An arena made as `from` was, with
    /// `once`; `take_trials` tells what came of them. A game added without an action keeps the position for later. `ways` to reckon the
    /// action's advantage, each (the lambda inside a turn, the one from turn to turn, the share of what follows the turn's last decision).
    /// `short`: they end at the seat's first decision of a later turn, for what it foretells there (`take_trials`): one of these says
    /// as much as fifty played to the end, as far as the network's word is good. The action N_ACTIONS: the policy draws the first too.
    /// `anew`: the seats that follow real players follow others from here on, drawn by the seed, the boards they stand with now too.
    #[pyo3(signature = (from, picks, ways=vec![], short=false, anew=false))]
    fn branch(&mut self, from: PyRef<Self>, picks: Vec<(usize, Option<usize>, u64)>, ways: Vec<[f32; 3]>, short: bool, anew: bool) -> PyResult<()> {
        if picks.iter().any(|x| x.0 >= from.slots.len() || x.1.is_some_and(|a| a > N_ACTIONS)) || !self.once {
            return Err(PyValueError::new_err("no such game or action, or an arena not made with `once`"));
        }
        self.slots.extend(picks.into_iter().map(|(i, first, seed)| {
            let mut s = Slot { recs: vec![], marked: vec![], over: false, ..from.slots[i].clone() };
            if first.is_some() {
                let (first, ways) = (first.filter(|&a| a < N_ACTIONS), ways.iter().map(|&w| (w, 1.0, 0.0)).collect());
                s.trial = Some(Trial { first, turn: 0, seen: [f32::NAN; 4], at: (0, f32::NAN), ways, short });
                (s.game.rng, s.rng, s.episode) = (Rng::new(mix(seed, 0x9A3E)), Rng::new(mix(seed, 0xA5A5)), seed & 0xFFFF_FFFF);
                if anew {
                    s.track = from.pick_tracks(mix(seed, 0x0A4E), &s.start);
                    for p in 0..SEATS {
                        let now = s.game.turn;
                        if let Some(k) = s.follows(p)
                            && s.game.players[p].alive
                            && s.game.players[p].ended_turn
                            && let Some((b, theirs)) = board_of(&from.tracks, from.kin.as_ref(), k, now, s.game.lobby_races)
                        {
                            follow(&mut s.game, p, b, theirs);
                        }
                    }
                }
            }
            s
        }));
        Ok(())
    }

    /// Adds games that go on from real players' positions, seat 0 theirs: each a recruit snapshot (sim/src/recruit.rs, JSON), whole, with
    /// hand, Tavern and Gold, where `set_starts` has the board alone. The others follow real players as `set_real_seats` says, from the
    /// health the snapshot shows. For an arena with `once`; `branch` tries actions there. Returns which could be built; those that could not are over.
    fn resume(&mut self, states: Vec<String>) -> PyResult<Vec<bool>> {
        if !self.once {
            return Err(PyValueError::new_err("an arena not made with `once`"));
        }
        let mut built = vec![];
        for x in &states {
            let i = self.slots.len();
            let b = position(x, mix(self.seed, i as u64))?;
            let mut s = Slot { start: [None; SEATS], gift: [None; SEATS], ..self.fresh(i, 0) };
            built.push(b.is_some());
            match b {
                Some(g) => s.game = g,
                None => s.over = true,
            }
            self.slots.push(s);
        }
        Ok(built)
    }

    /// The two likeliest actions of every seat asked, by the policy it is to play (rows and logits as `play` takes them, the
    /// tactics' additions counted): (game, turn, action, its probability, the second, its probability).
    fn leads(&self, rows: PyBuffer<u8>, logits: PyBuffer<u8>) -> PyResult<Vec<(usize, u32, usize, f32, usize, f32)>> {
        let (rows, logits) = (&*numbers::<i64>(&rows)?, &*numbers::<f32>(&logits)?);
        let asked: Vec<(usize, &Root)> = self.roots.iter().enumerate().flat_map(|(i, x)| x.iter().map(move |r| (i, r))).collect();
        if rows.len() != asked.len() || rows.iter().any(|&r| (r as usize + 1) * N_ACTIONS > logits.len()) {
            return Err(PyValueError::new_err("the answers do not match who was asked"));
        }
        let lead = |((i, r), &row): ((usize, &Root), &i64)| {
            let g = &self.slots[i].game;
            let l: Vec<f32> = logits[row as usize * N_ACTIONS..][..N_ACTIONS].iter().zip(&r.bias).map(|(l, b)| l + b).collect();
            let legal = |not: usize| (0..N_ACTIONS).filter(move |&a| r.mask[a] && a != not).map(|a| (a, l[a]));
            let a = best(legal(N_ACTIONS));
            let b = if legal(a).next().is_some() { best(legal(a)) } else { a };
            (i, g.turn, a, log_prob(&l, &r.mask, a).exp(), b, log_prob(&l, &r.mask, b).exp())
        };
        Ok(asked.into_iter().zip(rows).map(lead).collect())
    }

    /// Games not over yet.
    #[getter]
    fn running(&self) -> usize {
        self.slots.iter().filter(|s| !s.over).count()
    }

    /// Of every game begun by `branch`, in their order: (seat 0's place, 0 if it got stuck, the values its `Trial` saw, the advantage
    /// of its first action by each of the ways).
    fn take_trials(&self) -> Vec<(u8, [f32; 4], Vec<f32>)> {
        let of = |s: &Slot| {
            let (mut t, place) = (s.trial.clone()?, s.game.players[0].placement);
            if place > 0 {
                t.judge(0, self.utility[place as usize - 1]);
            }
            Some((place, t.seen, t.ways.iter().map(|w| w.2).collect()))
        };
        self.slots.iter().filter_map(of).collect()
    }

    #[getter]
    fn lobbies(&self) -> usize {
        self.slots.len()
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
        ("OBS_FLOATS", NET_FLOATS),
        ("OBS_CARDS", NET_CARDS),
        ("TAVERN_G", view::TAVERN_G),
        ("N_GIFT", view::N_GIFT),
        ("GROWN_F", grown::GROWN_F),
        ("TALLY_F", grown::TALLY_F),
        ("N_MORE", view::N_MORE),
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
    m.add_class::<Kept>()?;
    m.add_function(wrap_pyfunction!(layout, m)?)?;
    m.add_function(wrap_pyfunction!(cards, m)?)?;
    Ok(())
}
