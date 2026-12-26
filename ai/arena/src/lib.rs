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
//! `set_book` makes the network's seats play as the overlay plays: by no guide, at a player's pace, or by one picked at the
//! start and followed (sim/src/comp.rs), and `set_tactics` adds what sim/src/tactics.rs works
//! out. Both are a fixed part of the policy that acts: a sample carries them, and the network learns to
//! play with them.
//!
//! After each observation come `PRIVY_F` numbers about each opponent that a player does not know (`privy`): the
//! boards the seats that follow real players are going to have. Only the critic reads them (tcai.model.critic_of).
//! They are drawn before the game and nothing done in it changes them, so a value that knows them is a fair
//! measure of what an action added, and a far less noisy one (Mao et al., arXiv 1807.02264).
//!
//! `set_real_seats` makes seats follow real players (tcai.human's boards.jsonl, "who"): each game such a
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
use hsbg_engine::setup::Zone;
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
#[derive(Clone)]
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
    /// How far the guide it plays by was foretold to be kept to (`Arena::set_heed`); none when it plays by none.
    heed: Option<f32>,
    /// A buff's target, each tried out in the engine: `bias` says what they came to.
    tried: bool,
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
    /// (turn, actions taken that turn) per seat: a turn longer than MAX_ACTS may only end.
    acts: [(u32, u16); SEATS],
    /// Every seat's (tavern tier, board, stats) when the recruit phase of each of the arena's `marks`
    /// turns was first seen (the boards that fought the turn before), for `take_games`.
    marked: Vec<Marked>,
    /// Per seat: the real player it follows (an index into Arena::tracks), if any; a seat with a `start` until then.
    track: [Option<usize>; SEATS],
    /// Per seat: the guide of the arena's book it plays by, and the turn it is picked on (`set_book`).
    guide: [Option<(usize, u32)>; SEATS],
    /// Per seat that takes over a real player's game: whether it goes on by the guide that suits it (`suits`).
    suited: [bool; SEATS],
    /// Per seat: how much of the guide's core its boards had, added up, and of how many turns (`HEEDED_FROM`).
    kept: [(f32, u32); SEATS],
    /// Per seat: the turn it is given tavern tiers for free, and how many (`set_gifts`).
    gift: [Option<(u32, u8)>; SEATS],
    /// The deal seat 0 is given in this game (`set_deals`).
    deal: Option<usize>,
    /// Per seat: the turn it takes over a real player's game, and the draw of which (`set_starts`).
    start: [Option<(u32, u64)>; SEATS],
    /// Of the cards of this game, the share that shows no number (`set_strange`), and the draw of which.
    strange: (f64, u64),
    /// Its one game has ended (`once`).
    over: bool,
    trial: Option<Trial>,
}

/// What a game needs of its arena while it runs.
struct Rules<'a> {
    tracks: &'a [Track],
    starts: &'a BTreeMap<u32, Vec<side::SideIn>>,
    deals: &'a [Arc<comp::Comp>],
    deal_at: (u32, u8),
    marks: &'a [u32],
    book: &'a [Arc<comp::Comp>],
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
            if self.suited[p] {
                self.guide[p] = suits(&self.game, p, rules.book).map(|i| (i, turn as u32));
            }
        }
        if turn == rules.deal_at.0 && let Some(i) = self.deal {
            deal(&mut self.game, &rules.deals[i], rules.deal_at.1);
        }
        self.hp.push((turn, health(&self.game)));
        for p in 0..SEATS {
            if let Some((i, picked)) = self.guide[p] && self.game.players[p].alive && turn as u32 >= HEEDED_FROM.max(picked + 2) {
                let k = &mut self.kept[p];
                *k = (k.0 + rules.book[i].kept(&self.game, p), k.1 + 1);
            }
        }
        if rules.marks.contains(&turn) {
            self.marked.push(boards(&self.game));
        }
    }

    /// The seats that follow real players act until a network's seat must act or the game is over.
    fn advance(&mut self, rules: &Rules) {
        self.new_turn(rules);
        for _ in 0..10_000 {
            let mut progressed = false;
            for p in 0..self.game.players.len() {
                if let Some(k) = self.follows(p) && !self.game.is_over() && self.game.needs_action(p) {
                    progressed |= real_turn(&mut self.game, p, &rules.tracks[k]);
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
        put_real(g, p, s, true);
        let (t, top) = (g.players[p].tier, g.cfg.max_regular_tier);
        g.players[p].upgrade_cost = if t < top { g.cfg.upgrade_costs[t as usize - 1] - (draw >> 32) as i32 % 3 } else { 0 };
        g.with_recruit(p, |c| c.refresh_shop(0));
        changed.push(p);
    }
    changed
}

/// The guide of `book` that seat `p`'s board is the most like (`Comp::like`), of those its lobby can play: none when it is hardly any's.
fn suits(g: &Game, p: usize, book: &[Arc<comp::Comp>]) -> Option<usize> {
    let playable = |c: &comp::Comp| c.tribes.0 & !g.lobby_races.0 == 0 && c.possible(g, p);
    let fits = book.iter().enumerate().filter(|(_, c)| playable(c)).map(|(i, c)| (i, c.like(g, p)));
    fits.filter(|x| x.1 >= SUITS).max_by(|a, b| a.1.total_cmp(&b.1)).map(|x| x.0)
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
    g.clear(0, Zone::Board);
    g.clear(0, Zone::Hand);
    c.core.iter().for_each(|&card| g.put_minion(0, Zone::Hand, card, None));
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

/// Every seat's (tavern tier, board, each card as the normal one, its minions' stats added up).
type Marked = Vec<(u8, Vec<String>, i64)>;

/// A game finished: its lobby, the placements, the boards of `marks`, its tribes, the guide seat 0 played by.
type Ended = (usize, Vec<u8>, Vec<Marked>, Vec<&'static str>, Option<usize>);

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
    /// The comp it plays by, and what `set_tactics` adds to its logits.
    comp: Option<Arc<comp::Comp>>,
    bias: Vec<f32>,
    /// See `Rec::tried`.
    tried: bool,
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
    /// As `ret`, for how far its guide is kept to; no number when it plays by none.
    heed: f32,
}

/// How far ahead a sample looks: what the surprises of the seat's later decisions count, times this for every decision between
/// that is of the same turn, and for every one that is of the next.
type Lambda = (f32, f32);

/// A guide suits a board that is at least this much its own: three of its tribe in seven places.
const SUITS: f32 = 0.2;

/// The first turn whose board has to be the guide's: until then a game is survived with whatever comes.
const HEEDED_FROM: u32 = 8;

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
    /// The guides the network's seats can pick (`set_book`), the share of the seats that pick one, and what the others
    /// play by.
    book: Vec<Arc<comp::Comp>>,
    guided: f32,
    midway: f32,
    suited: f32,
    heed: f32,
    pace: Option<Arc<comp::Comp>>,
    /// Turns whose boards each game keeps for `take_games`.
    marks: Vec<u32>,
    learn: bool,
    once: bool,
    lam: Lambda,
    value_lam: Lambda,
    stray: f32,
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
    /// How far their guides were kept to, one number a seat of the games that ended (`take_kept`).
    kept: Vec<f32>,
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
    /// What sim/src/tactics.rs adds to the network's logits (`set_tactics`).
    tactics: tactics::Tactics,
    /// The share of the buffs whose targets are tried out (`set_tried`).
    tried: f32,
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
        let (start, game) = (self.pick_starts(s), Game::new(s, self.cfg.clone()));
        let guide = self.pick_guides(s, &game, &start);
        let draw = (mix(s, 0x57A6) >> 11) as f64 / (1u64 << 53) as f64;
        Slot {
            strange: (2.0 * self.strange * draw, mix(s, 0x57A7)),
            game,
            episode,
            recs: vec![],
            rng: Rng::new(s ^ 0xA5A5),
            hp: vec![],
            acts: [(0, 0); SEATS],
            marked: vec![],
            track: self.pick_tracks(s, &start),
            guide,
            kept: [(0.0, 0); SEATS],
            suited: std::array::from_fn(|p| start[p].is_some() && (mix(s, 0x5017 + p as u64) % 10_000) as f32 / 10_000.0 < self.suited),
            gift: self.pick_gifts(s),
            deal: (!self.deals.is_empty()).then(|| i % self.deals.len()),
            start,
            over: false,
            trial: None,
        }
    }

    /// Starts every game over, by what the arena is set to now.
    fn restart(&mut self) {
        self.slots = (0..self.slots.len()).map(|i| self.fresh(i, 0)).collect();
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

    /// The guides picked in the game of seed `s`, and when: any of the book's that its lobby can play. A seat that takes over a
    /// real player's game has cards of its own already: none.
    fn pick_guides(&self, s: u64, g: &Game, start: &[Option<(u32, u64)>; SEATS]) -> [Option<(usize, u32)>; SEATS] {
        std::array::from_fn(|p| {
            let r = mix(s, 0x6D1D + p as u64);
            let picks = (r % 10_000) as f32 / 10_000.0 < self.guided && !self.real_seats[p] && start[p].is_none();
            let fit = if picks { self.playable(g, p) } else { vec![] };
            let late = mix(r, 1);
            let turn = if (late % 10_000) as f32 / 10_000.0 < self.midway { 4 + (late >> 20) as u32 % 6 } else { 1 };
            fit.get((r >> 20) as usize % fit.len().max(1)).map(|&i| (i, turn))
        })
    }

    /// The guides of the book that the lobby of `g` can play.
    fn playable(&self, g: &Game, p: usize) -> Vec<usize> {
        (0..self.book.len()).filter(|&i| self.book[i].tribes.0 & !g.lobby_races.0 == 0 && self.book[i].possible(g, p)).collect()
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

/// The samples of a finished game's decisions, backwards per seat: with v' the value at its next decision (after the last, the
/// placement's utility) and a' what is surprising from there on, a = v' - v + l a', and the return is v' + l a'. What comes of
/// a stray action is laid to it alone: the decisions before it look as far as the value there.
fn learned(recs: Vec<Rec>, hp: &[(u32, [i32; SEATS])], last: [i32; SEATS], place: [u8; SEATS], lam: [Lambda; 2], utility: &[f32; SEATS], kept: &[(f32, u32); SEATS], heed: f32) -> Vec<Done> {
    let mut to = vec![[0f32; 2]; recs.len()];
    let (mut heeded, mut then) = (vec![[0.0, f32::NAN]; recs.len()], [None::<(u16, f32, [f32; 2])>; SEATS]);
    let mut next: [Option<(u16, f32, [f32; 2])>; SEATS] = [None; SEATS];
    for (i, rec) in recs.iter().enumerate().rev() {
        let p = rec.seat as usize;
        let (v, a) = next[p].map_or((utility[place[p].max(1) as usize - 1], [0.0; 2]), |(turn, v, a)| {
            (v, std::array::from_fn(|k| a[k] * if turn == rec.turn { lam[k].0 } else { lam[k].1 }))
        });
        to[i] = [v - rec.value + a[0], v + a[1]];
        next[p] = Some((rec.turn, rec.value, if rec.stray { [0.0; 2] } else { [to[i][0], to[i][1] - rec.value] }));
        // The same once more, for how far the guide is kept to: a stream of its own, so that its weight may change without the
        // values having to learn anew (AlphaStar's pseudo-rewards; Leenders et al., arXiv 2610.11663).
        if let Some(value) = rec.heed {
            let (v, a) = then[p].map_or((kept[p].0 / kept[p].1.max(1) as f32, [0.0; 2]), |(turn, v, a)| {
                (v, std::array::from_fn(|k| a[k] * if turn == rec.turn { lam[k].0 } else { lam[k].1 }))
            });
            heeded[i] = [v - value + a[0], v + a[1]];
            then[p] = Some((rec.turn, value, if rec.stray { [0.0; 2] } else { [heeded[i][0], heeded[i][1] - value] }));
        }
    }
    let sample = |((rec, [adv, ret]), [more, kept]): ((Rec, [f32; 2]), [f32; 2])| {
        let p = rec.seat as usize;
        let i = hp.iter().position(|x| x.0 == rec.turn as u32);
        let before = i.map_or(last[p], |i| hp[i].1[p]);
        let after = i.and_then(|i| hp.get(i + 1)).map_or(last[p], |x| x.1[p]);
        Done { rec, placement: place[p], damage: damage_bin(before - after), adv: adv + heed * more, ret, heed: kept }
    };
    recs.into_iter().zip(to).zip(heeded).map(sample).collect()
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
            book: vec![],
            guided: 0.0,
            midway: 0.0,
            suited: 0.0,
            heed: 0.0,
            pace: None,
            marks: vec![],
            learn,
            once,
            lam,
            value_lam,
            stray: 0.0,
            strange: 0.0,
            utility: by_place(),
            pool: self::threads(threads)?,
            roots: vec![],
            done: vec![],
            games: vec![],
            stuck: 0,
            kept: vec![],
            real_seats: [false; SEATS],
            tracks: vec![],
            gifts: 0.0,
            starts: BTreeMap::new(),
            start_share: 0.0,
            deals: vec![],
            deal_at: (0, 0),
            tactics: Default::default(),
            tried: 1.0,
        };
        a.slots = (0..n_games).map(|i| a.fresh(i, 0)).collect();
        Ok(a)
    }

    /// Step 1: the seats that must act now: {"n", "game" u32 [n], "seat" u8 [n], "count" u8 [n]: the cards
    /// in the columns `present` (first, end) of each one's observation}.
    fn ask<'py>(&mut self, py: Python<'py>, present: Vec<(usize, usize)>) -> PyResult<Bound<'py, PyDict>> {
        let rules = Rules { tracks: &self.tracks, starts: &self.starts, deals: &self.deals, deal_at: self.deal_at, marks: &self.marks, book: &self.book };
        let (book, pace, tac, seed) = (&self.book, &self.pace, &self.tactics, self.seed);
        let slots = &mut self.slots;
        self.roots = py.detach(|| {
            self.pool.install(|| {
                slots
                    .par_iter_mut()
                    .map(|s| {
                        s.advance(&rules);
                        if s.game.is_over() {
                            return vec![];
                        }
                        let who: [Option<usize>; SEATS] = std::array::from_fn(|p| s.follows(p));
                        let track = who.map(|k| k.map(|k| &rules.tracks[k]));
                        let g = &s.game;
                        (0..g.players.len())
                            .filter(|&p| who[p].is_none() && g.needs_action(p))
                            .map(|p| {
                                let mut mask = choices(g, p);
                                let (t, k) = s.acts[p];
                                if t == g.turn as u32 && k >= MAX_ACTS && mask[A_END] {
                                    mask = vec![false; N_ACTIONS];
                                    mask[A_END] = true;
                                }
                                let dealt = s.deal.filter(|_| p == 0 && g.turn >= rules.deal_at.0).map(|i| rules.deals[i].clone());
                                let comp = dealt.or_else(|| s.guide[p].filter(|x| g.turn as u32 >= x.1).map(|x| book[x.0].clone()).or_else(|| pace.clone()));
                                let o = observe(g, p, comp.as_deref());
                                let mut bias = vec![0.0; N_ACTIONS];
                                if !tactics::aims(g, p) {
                                    tactics::lean(tac, g, p, comp.as_deref(), 0, &mut bias, &mask, Spread);
                                }
                                Root { seat: p, floats: sight(&o, g, p, track), cards: o.cards.iter().map(|&x| told(x, s.strange)).collect(), mask, comp, bias, tried: false }
                            })
                            .collect()
                    })
                    .collect()
            })
        });
        // The fights apart, once every game has got here: on a game's own thread they kept the round waiting.
        let (slots, roots, share) = (&self.slots, &mut self.roots, self.tried);
        py.detach(|| {
            self.pool.install(|| {
                let aiming = |(gi, r): &(usize, &mut Root)| tac.target != 0.0 && tactics::aims(&slots[*gi].game, r.seat);
                let of_game = |(gi, x): (usize, _)| std::iter::repeat(gi).zip(x);
                let hard: Vec<(usize, &mut Root)> = roots.iter_mut().enumerate().flat_map(of_game).filter(aiming).collect();
                hard.into_par_iter().for_each(|(gi, r)| {
                    let g = &slots[gi].game;
                    let k = mix(seed ^ 0x7AC, (gi as u64) << 32 ^ (g.turn as u64) << 8 ^ r.seat as u64);
                    let draw = mix(k ^ 0x7E1D, slots[gi].episode << 8 ^ u64::from(slots[gi].acts[r.seat].1));
                    if (draw >> 40) as f32 / (1u64 << 24) as f32 >= share {
                        return;
                    }
                    tactics::lean(tac, g, r.seat, r.comp.as_deref(), k, &mut r.bias, &r.mask, Spread);
                    r.tried = r.bias.iter().any(|&b| b != 0.0);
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

    /// Step 3: each seat plays by row `rows[i]` of `logits` (f32) and `values` (f32 [.., 2]: the position's expected
    /// utility, -1 to 1, and how far the seat's guide will be kept to, 0 to 1). `learn` u8 [n]: 0 for a seat whose decisions are not kept (an older network's).
    #[pyo3(signature = (rows, logits, values, learn=None))]
    fn play(&mut self, py: Python<'_>, rows: PyBuffer<u8>, logits: PyBuffer<u8>, values: PyBuffer<u8>, learn: Option<PyBuffer<u8>>) -> PyResult<()> {
        let (rows, logits, values) = (numbers::<i64>(&rows)?, numbers::<f32>(&logits)?, numbers::<f32>(&values)?);
        let learn = learn.as_ref().map(numbers::<u8>).transpose()?;
        let mut by_game = std::mem::take(&mut self.roots);
        by_game.resize_with(self.slots.len(), Vec::new);
        let first: Vec<usize> = by_game.iter().scan(0, |n, r| Some(std::mem::replace(n, *n + r.len()))).collect();
        let n: usize = by_game.iter().map(Vec::len).sum();
        if rows.len() != n || learn.as_ref().is_some_and(|l| l.len() != n) || rows.iter().any(|&r| 2 * r as usize + 1 >= values.len() || (r as usize + 1) * N_ACTIONS > logits.len()) {
            return Err(PyValueError::new_err("the answers do not match who was asked"));
        }
        let (rows, logits, values, learn) = (&*rows, &*logits, &*values, learn.as_deref());
        let (seed, lam, keep, once, utility) = (self.seed, [self.lam, self.value_lam], self.learn, self.once, self.utility);
        let stray = if keep { self.stray } else { 0.0 };
        let rules = Rules { tracks: &self.tracks, starts: &self.starts, deals: &self.deals, deal_at: self.deal_at, marks: &self.marks, book: &self.book };
        let heed = self.heed;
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
                        for (i, mut r) in roots.into_iter().enumerate() {
                            let row = rows[first + i] as usize;
                            if let Some(c) = &r.comp {
                                c.bias(&s.game, r.seat, &mut r.bias, &r.mask);
                            }
                            let l: Vec<f32> = logits[row * N_ACTIONS..(row + 1) * N_ACTIONS].iter().zip(&r.bias).map(|(l, b)| l + b).collect();
                            let legal = (0..N_ACTIONS).filter(|&a| r.mask[a]);
                            let draw = keep || s.trial.is_some();
                            let mut action = best(legal.clone().map(|a| (a, l[a] + if draw { gumbel(&mut s.rng) } else { 0.0 })));
                            if let Some(t) = &mut s.trial && legal.clone().count() > 1 {
                                t.see(s.game.turn, values[2 * row]);
                                action = t.first.take().unwrap_or(action);
                            }
                            let mut strayed = false;
                            if stray > 0.0 && learn.is_none_or(|x| x[first + i] != 0) && (s.rng.next_u64() >> 40) as f32 / (1u64 << 24) as f32 <= stray {
                                if let Some(a) = other_kind(&l, &r.mask, action, &mut s.rng) {
                                    (action, strayed) = (a, true);
                                }
                            }
                            // A forced move teaches nothing.
                            if keep && legal.count() > 1 && learn.is_none_or(|x| x[first + i] != 0) {
                                s.recs.push(Rec { seat: r.seat as u8, turn: s.game.turn as u16, floats: r.floats, cards: r.cards, bias: halves(&r.bias),
                                                  action: action as u8, logp: log_prob(&l, &r.mask, action), value: values[2 * row], stray: strayed,
                                                  heed: s.guide[r.seat].filter(|x| s.game.turn as u32 >= x.1).map(|_| values[2 * row + 1]), tried: r.tried, mask: r.mask });
                            }
                            plays.push((r.seat, action));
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
                        (learned(std::mem::take(&mut s.recs), &s.hp, health(&s.game), place, lam, &utility, &s.kept, heed), Some(place), false)
                    })
                    .collect()
            })
        });
        for (i, (done, place, stuck)) in finished.into_iter().enumerate() {
            self.done.extend(done);
            if place.is_some() {
                self.kept.extend(self.slots[i].kept.iter().filter(|k| k.1 > 0).map(|k| k.0 / k.1 as f32));
            }
            if let Some(place) = place {
                let s = &mut self.slots[i];
                let tribes = (0..Races::NAMES.len()).filter(|t| s.game.lobby_races.0 >> t & 1 == 1).map(|t| Races::NAMES[t]).collect();
                self.games.push((i, place.to_vec(), std::mem::take(&mut s.marked), tribes, s.guide[0].map(|x| x.0)));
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

    /// Those decisions, into rows `at`.. of arrays (as bytes): floats f16 [OBS_FLOATS], cards i16 [OBS_CARDS],
    /// mask u8 and bias f16 [N_ACTIONS], action u8, logp f32, value f32, adv f32, ret f32, heed f32 (`set_heed`; NaN without a guide), place u8 (1 to 8), damage u8
    /// (damage_bin), stray u8 (`set_stray`), tried u8 (`set_tried`).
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
        column!("adv", f32, |d| d.adv);
        column!("ret", f32, |d| d.ret);
        column!("heed", f32, |d| d.heed);
        column!("place", u8, |d| d.placement);
        column!("damage", u8, |d| d.damage);
        column!("stray", u8, |d| d.rec.stray as u8);
        column!("tried", u8, |d| d.rec.tried as u8);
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

    /// Seats that follow real players from now on (each new game one player a seat, see
    /// `real_turn`): JSON lines {"who", "turn", "side"}, a player's boards those with one "who";
    /// players with fewer than `min_boards` are left out. Starts the arena's games over.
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
        }
        self.restart();
        Ok(self.tracks.len())
    }

    /// At this share of the decisions learnt from, an action of another kind than the policy drew is tried. A policy learns
    /// about what it does: with a full board it sold a minion, as real players did there, less than once in a hundred
    /// times in half of those positions, and so never found out what that is worth (2026-12-25).
    fn set_stray(&mut self, share: f32) {
        self.stray = share;
    }

    /// This share of the cards shows no number: in each game that begins from now on others, and from none of them to twice as
    /// many. They are to be played by what is written on them, as those of a new patch must be: with every number there to be learnt
    /// by heart, a network hardly read the texts (2026-12-26). A game keeps its strangers to the end, for what is learnt from it later.
    fn set_strange(&mut self, share: f64) {
        self.strange = share;
        self.restart();
    }

    /// Seats that play by a guide are also to keep to it: how much of the guide's core their boards have, on average over the turns from
    /// `HEEDED_FROM` on (`Comp::kept`, 0 to 1), counts this much beside what the placement is worth. By the placement alone they
    /// learnt to play against the bias, and to go back to what they knew (2026-12-26).
    fn set_heed(&mut self, weight: f32) {
        self.heed = weight;
    }

    /// How far each seat of the games that ended kept to its guide (`set_heed`), of those that had one and lived to see it count.
    fn take_kept(&mut self) -> Vec<f32> {
        std::mem::take(&mut self.kept)
    }

    /// Turns whose boards `take_games` is to give from now on.
    fn set_marks(&mut self, turns: Vec<u32>) {
        self.marks = turns;
    }

    /// The weights of sim/src/tactics.rs on the network seats' logits (all 0 at first).
    #[pyo3(signature = (gold=0.0, hand=0.0, target=0.0, save=0.0, guess=0.0, again=0, r#raise=0.25))]
    fn set_tactics(&mut self, gold: f32, hand: f32, target: f32, save: f32, guess: f32, again: u32, r#raise: f32) {
        self.tactics = tactics::Tactics { gold, hand, target, save, guess, again, raise: r#raise };
    }

    /// From now on only this share of the buffs have their targets tried out; the others' are the network's to choose.
    fn set_tried(&mut self, share: f32) {
        self.tried = share;
    }

    /// The network's seats play as the overlay plays: `share` of them by a guide of `book` (any their lobby can play) picked on
    /// turn 1, or `midway` of those on turn 4 to 9; the others, and those before they pick, by none, at `pace`. `book`: a JSON list of comps, as taverncompass.sim.comp_request writes them.
    /// `suited`: of the seats that take over a real player's game (`set_starts`), so many go on by the guide their board is the most of.
    /// Starts the arena's games over. Returns the ids the engine does not have.
    #[pyo3(signature = (book, pace, share, midway, suited=0.0))]
    fn set_book(&mut self, book: &str, pace: &str, share: f32, midway: f32, suited: f32) -> PyResult<Vec<String>> {
        let bad = |e: serde_json::Error| PyValueError::new_err(e.to_string());
        let read = |v: &serde_json::Value| comp::Comp::from_json(v);
        let guides: Vec<_> = serde_json::from_str::<Vec<serde_json::Value>>(book).map_err(bad)?.iter().map(read).collect();
        self.pace = Some(Arc::new(read(&serde_json::from_str(pace).map_err(bad)?).0));
        (self.guided, self.midway, self.suited) = (share, midway, suited);
        let unknown = guides.iter().flat_map(|g| g.1.clone()).collect();
        self.book = guides.into_iter().map(|g| Arc::new(g.0)).collect();
        self.restart();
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
        self.restart();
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
        self.restart();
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
        self.restart();
        Ok(unknown)
    }

    /// The games finished since the last call: (its lobby, the placements, for each `set_marks` turn it reached every
    /// seat's (tavern tier, board, its minions' stats added up) as the turn began, its tribes, the guide seat 0 played by).
    fn take_games(&mut self) -> Vec<Ended> {
        std::mem::take(&mut self.games)
    }

    /// Adds games that go on from where games of `from` stand, asked but not answered yet, each [game, action, seed]: the seat asked
    /// plays the action, from there on all luck is the seed's, and the policy draws its actions. An arena made as `from` was, with
    /// `once`; `take_trials` tells what came of them. A game added without an action keeps the position for later. `ways` to reckon the
    /// action's advantage, each (the lambda inside a turn, the one from turn to turn, the share of what follows the turn's last decision).
    #[pyo3(signature = (from, picks, ways=vec![]))]
    fn branch(&mut self, from: PyRef<Self>, picks: Vec<(usize, Option<usize>, u64)>, ways: Vec<[f32; 3]>) -> PyResult<()> {
        if picks.iter().any(|x| x.0 >= from.slots.len() || x.1.is_some_and(|a| a >= N_ACTIONS)) || !self.once {
            return Err(PyValueError::new_err("no such game or action, or an arena not made with `once`"));
        }
        self.slots.extend(picks.into_iter().map(|(i, first, seed)| {
            let mut s = Slot { recs: vec![], marked: vec![], over: false, ..from.slots[i].clone() };
            if first.is_some() {
                s.trial = Some(Trial { first, turn: 0, seen: [f32::NAN; 4], at: (0, f32::NAN), ways: ways.iter().map(|&w| (w, 1.0, 0.0)).collect() });
                (s.game.rng, s.rng, s.episode) = (Rng::new(mix(seed, 0x9A3E)), Rng::new(mix(seed, 0xA5A5)), seed & 0xFFFF_FFFF);
            }
            s
        }));
        Ok(())
    }

    /// Of every game, the guides of the book its lobby can play.
    fn fits(&self) -> Vec<Vec<usize>> {
        self.slots.iter().map(|s| self.playable(&s.game, 0)).collect()
    }

    /// Adds games that go on from where games of `from` stand, each [game, guide, seed]: seat 0 by that guide of the book from this turn
    /// on, or by none, and from here on all luck is the seed's. An arena made as `from` was, with `once`; `take_games` tells how they ended.
    fn led(&mut self, from: PyRef<Self>, picks: Vec<(usize, Option<usize>, u64)>) -> PyResult<()> {
        if picks.iter().any(|x| x.0 >= from.slots.len() || x.1.is_some_and(|i| i >= self.book.len())) || !self.once {
            return Err(PyValueError::new_err("no such game or guide, or an arena not made with `once`"));
        }
        self.slots.extend(picks.into_iter().map(|(i, guide, seed)| {
            let mut s = Slot { recs: vec![], marked: vec![], over: false, trial: None, suited: [false; SEATS], ..from.slots[i].clone() };
            s.guide[0] = guide.map(|k| (k, s.game.turn as u32));
            (s.game.rng, s.rng, s.episode) = (Rng::new(mix(seed, 0x9A3E)), Rng::new(mix(seed, 0xA5A5)), seed & 0xFFFF_FFFF);
            s
        }));
        Ok(())
    }

    /// The two likeliest actions of every seat asked, by the policy it is to play (rows and logits as `play` takes them, the comp's and
    /// the tactics' additions counted): (game, turn, action, its probability, the second, its probability).
    fn leads(&self, rows: PyBuffer<u8>, logits: PyBuffer<u8>) -> PyResult<Vec<(usize, u32, usize, f32, usize, f32)>> {
        let (rows, logits) = (&*numbers::<i64>(&rows)?, &*numbers::<f32>(&logits)?);
        let asked: Vec<(usize, &Root)> = self.roots.iter().enumerate().flat_map(|(i, x)| x.iter().map(move |r| (i, r))).collect();
        if rows.len() != asked.len() || rows.iter().any(|&r| (r as usize + 1) * N_ACTIONS > logits.len()) {
            return Err(PyValueError::new_err("the answers do not match who was asked"));
        }
        let lead = |((i, r), &row): ((usize, &Root), &i64)| {
            let (g, mut bias) = (&self.slots[i].game, r.bias.clone());
            if let Some(c) = &r.comp {
                c.bias(g, r.seat, &mut bias, &r.mask);
            }
            let l: Vec<f32> = logits[row as usize * N_ACTIONS..][..N_ACTIONS].iter().zip(&bias).map(|(l, b)| l + b).collect();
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
