//! Self-play arena for training a Battlegrounds recruit policy on engine/.
//!
//! Many eight-player games run at once. Every seat not given to the engine's bot is played by
//! the network, and each of its decisions is improved by a one-step Gumbel search (Gumbel
//! MuZero's root, Danihelka et al. 2022, with the real simulator instead of a learned model).
//! Python drives one round at a time and runs the network between the calls:
//!
//!  1. `roots()`: every seat that must act now, in every game: its observation and legal mask.
//!  2. `expand(logits, root_values)`: per root, k candidate actions by Gumbel top-k on the policy
//!     logits, each applied to copies of the game with fresh random seeds (several copies when the
//!     action's outcome is random: a refresh, a Discover...), so the search never sees the real
//!     game's future. Ending the turn is never copied (its Q is the root's value): the last seat to
//!     end it would fight the next opponent's real board in the copy, and see the outcome.
//!     Returns the copies' observations from the same seat; `refine(values)` takes
//!     their values, keeps the better half of the candidates (sequential halving) and returns the
//!     next round's copies, until there are none. With a `depth` for the seat, each copy then plays
//!     on by the policy's first choice until it would end the turn (at most `depth` more actions)
//!     and its value is that of the board it would end the turn with: `refine(values, logits)`
//!     plays the next action of every copy still going and returns their observations, and the
//!     round's values are complete once none is.
//!  3. `commit(learn)`: a candidate's Q is the mean value of its copies; the improved policy
//!     softmax(logit + c·Q), with the root value standing in for the Q of actions not tried, is
//!     the training target, and the candidate with the best Gumbel + logit + c·Q is played in the
//!     real game.
//!
//! Decisions are kept until the game ends, with the seat's placement, the damage it took that
//! turn and a TD(lambda) return as targets; `take_samples()` hands the finished ones over. An
//! arena with no search and `value_only` keeps a share of its decisions with an all-zero policy:
//! samples for the value alone, from games the network plays by its policy (one forward pass a
//! decision instead of dozens). A game that ends starts again with a new seed. Move actions (board order) are never chosen: they
//! change nothing the recruit policy should learn and an entropy bonus drifts into them
//! (HSBRSIM's PPO notes); positions come from where minions are played.
//!
//! With `on_policy` (no search; `explore` samples the action from the policy) every decision with
//! more than one legal action is kept with what policy gradients need (tcai.ppo): the action, its
//! log-probability and the value of the position when it was made; `ret` is then the TD(lambda)
//! return of those values.
//!
//! `set_comps` gives seats a comp to follow (sim/src/comp.rs, the bias the overlay's advice and plan
//! put on a comp the player follows): its bias on their logits, at the root and in the look-ahead,
//! to measure a guide played by the network; `take_finals()` then gives each finished game's final
//! boards. `set_book` makes the other network seats play as the overlay plays: by the guide that
//! fits their cards, at a player's pace before one does. With `on_policy` each sample carries the
//! bias, a fixed part of the policy that acted, and the network learns to play with it; a searched
//! decision made with a bias is the value's only.
//!
//! `set_real_boards` gives an arena real boards by turn (tcai.human's boards.jsonl): each time a
//! network seat ends a turn, its board fights some of that turn's, and `take_real()` counts the
//! results (how the boards it builds compare with real players' at the same point of a game).
//!
//! `set_real_seats` makes bot seats follow real players (boards.jsonl's "who"): each game such a
//! seat follows one player's boards, turn by turn (`real_turn`). The self-play lobbies stay at
//! tavern tier 3 and their boards from turn 10 on lose to real ones of the same turn (13+: 92% of
//! fights, 2026-12-22); nothing else in training is as strong as a real lobby late.

#[path = "../../../sim/src/side.rs"]
#[allow(dead_code)]
mod side;

#[path = "../../../sim/src/comp.rs"]
mod comp;

#[path = "../../../sim/src/tactics.rs"]
mod tactics;

use std::collections::BTreeMap;
use std::ops::Range;
use std::sync::Arc;

use half::f16;
use hsbg_engine::actions::{A_CANCEL, A_END, A_MOVE, N_ACTIONS, N_BOARD};
use hsbg_engine::cards::db;
use comp::{NET_CARDS, NET_FLOATS, choices, observe};
use hsbg_engine::debug::{DebugCmd, run_debug};
use hsbg_engine::rng::Rng;
use hsbg_engine::engine::Phase;
use hsbg_engine::state::Item;
use hsbg_engine::types::Races;
use hsbg_engine::{Action, Game, RulesConfig, bot};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use rayon::prelude::*;

const SEATS: usize = 8;

fn as_bytes<T: Copy>(v: &[T]) -> &[u8] {
    // Plain numbers laid out as numpy expects them (little-endian on every target we build).
    unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, std::mem::size_of_val(v)) }
}

fn f32s(b: &[u8]) -> Vec<f32> {
    b.chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect()
}

/// An observation into a row of the output: f16 floats (little-endian bytes) and i16 cards.
fn put_obs(floats: &mut [u8], cards: &mut [i16], o: &hsbg_engine::obs::Observation) {
    for (b, &x) in floats.chunks_exact_mut(2).zip(&o.floats) {
        b.copy_from_slice(&f16::from_f32(x).to_le_bytes());
    }
    for (d, &x) in cards.iter_mut().zip(&o.cards) {
        *d = x as i16;
    }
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

/// Whether an action's outcome depends on the random generator, so that one copy would show
/// one draw of it as if it were certain.
fn random_outcome(a: usize) -> bool {
    !matches!(
        Action::decode(a),
        Some(Action::EndTurn | Action::Freeze | Action::Upgrade | Action::Sell(_) | Action::Cancel | Action::Move { .. })
    )
}

struct Rec {
    seat: u8,
    turn: u16,
    floats: Vec<f16>,
    cards: Vec<u16>,
    mask: Vec<u8>,
    policy: Vec<f16>,
    /// The search's value of the position (the chosen action's Q); NaN for a bot's decision.
    q: f32,
    /// `on_policy`: the action played and its log-probability under the policy that played it.
    action: u8,
    logp: f32,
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
    /// Every seat's (tavern tier, board) when the recruit phase of each of the arena's `marks`
    /// turns was first seen (the boards that fought the turn before), for `take_marks`.
    marked: Vec<Vec<(u8, Vec<String>)>>,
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

/// One real player's boards, by turn.
type Track = Vec<(u32, side::SideIn)>;

fn boards(g: &Game) -> Vec<(u8, Vec<String>)> {
    g.players.iter().map(|p| (p.tier, p.board.iter().map(|m| db().get(m.card).id.clone()).collect())).collect()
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

struct Cand {
    action: usize,
    score: f32, // Gumbel noise + logit
    sum: f32,   // values of its copies so far
    n: u32,
    alive: bool,
    rows: Range<usize>, // its copies in the current round
}

/// A copy still playing out its turn (a `depth` search): its row in the round and its root.
struct Pend {
    row: usize,
    root: u32,
    game: Game,
    steps: usize,
}

struct Root {
    game: usize,
    seat: usize,
    floats: Vec<f32>,
    cards: Vec<i32>,
    mask: Vec<bool>,
    logits: Vec<f32>,
    cands: Vec<Cand>,
    value: f32,
    learn: bool,
    searched: bool,
    /// The comp this decision is played by, and its bias on the logits (`expand`).
    comp: Option<Arc<comp::Comp>>,
    bias: Vec<f32>,
}

struct Done {
    rec: Rec,
    placement: u8,
    damage: u8,
    /// TD(lambda) return: the search values of the seat's next positions, then its placement.
    ret: f32,
    /// The finished game's number in this arena (all its samples share it).
    game: u32,
}

/// A placement as a utility, 1 for first to -1 for eighth (tcai.model.UTILITY).
fn utility(placement: u8) -> f32 {
    1.0 - 2.0 * (placement.max(1) - 1) as f32 / 7.0
}

#[pyclass]
struct Arena {
    cfg: RulesConfig,
    seed: u64,
    slots: Vec<Slot>,
    bots: [bool; SEATS],
    phases: Vec<(usize, usize)>,
    phase: usize,
    /// Per seat: actions a copy plays on by the policy before its value is taken (0: none).
    depth: [usize; SEATS],
    pending: Vec<Pend>,
    /// The values of the round's rows so far (a `depth` search).
    vals: Vec<f32>,
    /// Per seat: the comp it follows (`set_comps`), and the final boards kept since then.
    comps: Vec<Option<Arc<comp::Comp>>>,
    /// The guides the network seats without a comp of their own play by (`set_book`), as the overlay
    /// does, and what they play by before one fits.
    book: Vec<(Arc<comp::Comp>, Races)>,
    pace: Option<Arc<comp::Comp>>,
    finals: Option<Vec<Vec<Vec<String>>>>,
    /// Turns whose boards each game keeps for `take_marks` (set_comps(..., marks)).
    marks: Vec<u32>,
    marks_done: Vec<Vec<Vec<(u8, Vec<String>)>>>,
    c_q: f32,
    explore: bool,
    record: f32,
    teach: bool,
    lam: f32,
    value_only: bool,
    on_policy: bool,
    order_fights: u32,
    pool: rayon::ThreadPool,
    roots: Vec<Root>,
    done: Vec<Done>,
    placements: Vec<[u8; SEATS]>,
    /// Games finished so far: the next one's number (`Done::game`).
    games_done: u32,
    stuck: u64,
    /// Real boards by turn, the fights per turn ended against them, and (wins, ties, fights).
    real: BTreeMap<u32, Vec<side::SideIn>>,
    real_fights: u32,
    real_score: [u64; 3],
    /// Seats that follow real players, and the players (`set_real_seats`).
    real_seats: [bool; SEATS],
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
    tracks: Vec<Track>,
    /// What sim/src/tactics.rs adds to the network seats' logits (`set_tactics`).
    tactics: tactics::Tactics,
}

impl Arena {
    /// The observations of the copies still playing out their turn (a `depth` search).
    fn emit<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let n = self.pending.len();
        let mut cards = vec![0i16; n * NET_CARDS];
        let (roots, pend, pool) = (&self.roots, &self.pending, &self.pool);
        let floats = PyBytes::new_with(py, n * NET_FLOATS * 2, |out| {
            pool.install(|| {
                out.par_chunks_mut(NET_FLOATS * 2).zip(cards.par_chunks_mut(NET_CARDS)).zip(pend).for_each(|((fo, co), p)| {
                    let o = observe(&p.game, roots[p.root as usize].seat, roots[p.root as usize].comp.as_deref());
                    put_obs(fo, co, &o);
                });
            });
            Ok(())
        })?;
        let root: Vec<u32> = pend.iter().map(|p| p.root).collect();
        let d = PyDict::new(py);
        d.set_item("n", n)?;
        d.set_item("floats", floats)?;
        d.set_item("cards", PyBytes::new(py, as_bytes(&cards)))?;
        d.set_item("root", PyBytes::new(py, as_bytes(&root)))?;
        d.set_item("rollout", true)?;
        Ok(d)
    }

    /// The round's values are in: on to the next round of sequential halving.
    fn next<'py>(&mut self, py: Python<'py>, v: &[f32]) -> PyResult<Bound<'py, PyDict>> {
        for r in &mut self.roots {
            for c in &mut r.cands {
                for i in c.rows.clone() {
                    c.sum += v[i];
                    c.n += 1;
                }
                c.rows = 0..0;
            }
        }
        self.phase += 1;
        while self.phase < self.phases.len() {
            let d = self.round(py, false)?;
            if d.get_item("n")?.map(|x| x.extract::<usize>()).transpose()?.unwrap_or(0) > 0 {
                return Ok(d);
            }
            self.phase += 1;
        }
        self.round(py, true) // nothing left: an empty answer
    }

    /// Choose this round's survivors (after the first) and make their copies.
    fn round<'py>(&mut self, py: Python<'py>, first: bool) -> PyResult<Bound<'py, PyDict>> {
        let (c_q, done, depth) = (self.c_q, self.phase >= self.phases.len(), self.depth);
        let (keep, copies) = self.phases.get(self.phase).copied().unwrap_or((0, 0));
        let mut rows = 0;
        for r in &mut self.roots {
            if !r.searched || done {
                continue;
            }
            if !first {
                let mut order: Vec<usize> = (0..r.cands.len()).filter(|&i| r.cands[i].alive).collect();
                order.sort_by(|&a, &b| {
                    let s = |c: &Cand| c.score + c_q * if c.n > 0 { c.sum / c.n as f32 } else { r.value };
                    s(&r.cands[b]).total_cmp(&s(&r.cands[a]))
                });
                for (j, &i) in order.iter().enumerate() {
                    r.cands[i].alive = j < keep.max(1);
                }
            }
            for c in r.cands.iter_mut().filter(|c| c.alive) {
                // A certain outcome needs one copy; a random one gets `copies` more each round. Ending the
                // turn gets none: in a copy where every other seat has ended, it fights the next opponent's
                // real board of now (a bot's, in an evaluation, always), and its value would show the search
                // that fight's outcome. Its Q is the root's value: the observation does not show an ended
                // turn, so a copy that waits for the others shows the root again.
                // A copy that plays on is random whatever the candidate (the rest of its turn is drawn).
                let random = random_outcome(c.action) || depth[r.seat] > 0;
                let n = if c.action == A_END {
                    0
                } else if c.n == 0 {
                    if random { copies.max(1) } else { 1 }
                } else if random {
                    copies
                } else {
                    0
                };
                c.rows = rows..rows + n;
                rows += n;
            }
        }
        // Copies, in parallel, each writing its observation (f16 floats, i16 cards) straight into
        // the output. Rows were numbered in this order: roots, then their candidates.
        let phase = self.phase as u64;
        let jobs: Vec<(u32, usize, usize)> = self
            .roots
            .iter()
            .enumerate()
            .flat_map(|(ri, r)| r.cands.iter().flat_map(move |c| c.rows.clone().map(move |row| (ri as u32, c.action, row))))
            .collect();
        let n = jobs.len();
        let (roots, slots, seed, pool) = (&self.roots, &self.slots, self.seed, &self.pool);
        let copy_of = |ri: u32, a: usize, row: usize| -> Game {
            let r = &roots[ri as usize];
            let g = &slots[r.game].game;
            let mut copy = g.clone();
            copy.rng = Rng::new(mix(seed ^ 0x5EED ^ phase << 56, (row as u64) << 20 ^ g.turn as u64 ^ slots[r.game].episode << 40));
            let _ = copy.apply_index(r.seat, a);
            copy
        };
        if n > 0 && depth.iter().any(|&d| d > 0) {
            // Every copy is kept (the seats without a depth stop at once, in refine).
            let pend: Vec<Pend> = py.detach(|| {
                pool.install(|| jobs.par_iter().map(|&(ri, a, row)| Pend { row, root: ri, game: copy_of(ri, a, row), steps: 0 }).collect())
            });
            self.pending = pend;
            self.vals = vec![0.0; n];
            return self.emit(py);
        }
        let mut cards = vec![0i16; n * NET_CARDS];
        let floats = PyBytes::new_with(py, n * NET_FLOATS * 2, |out| {
            pool.install(|| {
                out.par_chunks_mut(NET_FLOATS * 2).zip(cards.par_chunks_mut(NET_CARDS)).zip(&jobs).for_each(|((fo, co), &(ri, a, row))| {
                    let o = observe(&copy_of(ri, a, row), roots[ri as usize].seat, roots[ri as usize].comp.as_deref());
                    put_obs(fo, co, &o);
                });
            });
            Ok(())
        })?;
        let root: Vec<u32> = jobs.iter().map(|j| j.0).collect();
        let d = PyDict::new(py);
        d.set_item("n", n)?;
        d.set_item("floats", floats)?;
        d.set_item("cards", PyBytes::new(py, as_bytes(&cards)))?;
        d.set_item("root", PyBytes::new(py, as_bytes(&root)))?;
        Ok(d)
    }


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

    /// The seats that take over a real player's game in the game of seed `s`, on turn 6 to 11.
    fn pick_starts(&self, s: u64) -> [Option<(u32, u64)>; SEATS] {
        std::array::from_fn(|p| {
            let r = mix(s, 0x57A7 + p as u64);
            let given = (r % 10_000) as f32 / 10_000.0 < self.start_share && !self.real_seats[p];
            given.then(|| (6 + (r >> 20) as u32 % 6, mix(r, 1)))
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
/// player's latest board up to this turn (as `fight_real` puts a real board in a copy). That is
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
    let side = track.iter().rev().find(|(t, _)| *t <= g.turn).map(|(_, s)| s);
    let theirs = track.last().is_some_and(|(t, _)| *t >= g.turn);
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
    let score = |c: &Game| -> f32 {
        (0..fights)
            .map(|i| {
                let mut x = c.clone();
                x.rng = Rng::new(mix(seed, i as u64));
                match x.simulate_combat(p, None, Some((known.clone(), tier))).winner {
                    0 => 1.0,
                    2 => 0.5,
                    _ => 0.0,
                }
            })
            .sum()
    };
    let mut best = score(g);
    for _ in 0..2 {
        let mut better = None;
        for from in 0..n {
            for to in (0..n).filter(|&t| t != from) {
                let a = A_MOVE + from * N_BOARD + to;
                let mut c = g.clone();
                if c.apply_index(p, a).is_err() {
                    continue;
                }
                let s = score(&c);
                if s > best + 0.5 {
                    (best, better) = (s, Some(a));
                }
            }
        }
        match better {
            Some(a) => {
                let _ = g.apply_index(p, a);
            }
            None => return,
        }
    }
}

/// Seat `p`'s board against `fights` random real boards of `panel` (as tools/complab does: another
/// seat of a copy becomes the real player): (wins, ties, fights).
fn fight_real(g: &Game, p: usize, panel: &[side::SideIn], fights: u32, seed: u64) -> [u64; 3] {
    let opp = (p + 1) % SEATS;
    let mut rng = Rng::new(seed);
    let mut out = [0u64; 3];
    for _ in 0..fights {
        let s = &panel[rng.next_u64() as usize % panel.len()];
        let mut c = g.clone();
        let pl = &mut c.players[opp];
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
        pl.alive = true;
        let (mut unknown, mut unmatched) = (vec![], vec![]);
        side::set_side(&mut c, opp, s, &mut unknown, &mut unmatched);
        c.rng = Rng::new(rng.next_u64());
        match c.simulate_combat(p, Some(opp), None).winner {
            0 => out[0] += 1,
            2 => out[1] += 1,
            _ => {}
        }
        out[2] += 1;
    }
    out
}

/// Where a teaching arena keeps the bots' decisions.
struct Teach<'a> {
    recs: &'a mut Vec<Rec>,
    hp: &'a mut Vec<(u32, [i32; SEATS])>,
    rng: &'a mut Rng,
    record: f32,
}

/// The bot seats act until a network seat must act or the game is over (`track`: the real
/// player a seat follows, see `real_turn`).
fn advance_bots(g: &mut Game, bots: &[bool; SEATS], track: [Option<&Track>; SEATS], mut teach: Option<Teach>) {
    for _ in 0..10_000 {
        if over(g) {
            return;
        }
        let mut progressed = false;
        for p in 0..g.players.len() {
            if bots[p] && g.needs_action(p) {
                progressed |= match (track[p], teach.as_mut()) {
                    (Some(tr), _) => real_turn(g, p, tr),
                    (None, Some(t)) => bot_turn(g, p, t),
                    (None, None) => bot::play_turn(g, p),
                };
            }
        }
        if !progressed {
            return;
        }
    }
}

/// bot::play_turn, keeping a share of the decisions as samples whose policy is the bot's choice
/// (smoothed): imitation data, so the network starts where the bots are and its value head learns
/// from many cheap games.
fn bot_turn(g: &mut Game, p: usize, t: &mut Teach) -> bool {
    let (mut guard, mut acted, t0) = (0, false, g.turn);
    while g.needs_action(p) && guard < 200 {
        guard += 1;
        if g.auto_claim_buddy(p) {
            continue;
        }
        if t.hp.last().is_none_or(|x| x.0 != g.turn) {
            t.hp.push((g.turn, health(g)));
        }
        let keep = ((t.rng.next_u64() >> 40) as f32 / (1u64 << 24) as f32) < t.record;
        let seen = keep.then(|| (observe(g, p, None), choices(g, p)));
        let a = bot::choose_action(g, p);
        if let Some((o, mask)) = seen {
            let i = a.encode();
            let legal = mask.iter().filter(|&&x| x).count() as f32;
            if mask[i] {
                t.recs.push(Rec {
                    seat: p as u8,
                    turn: g.turn as u16,
                    floats: o.floats.iter().map(|&x| f16::from_f32(x)).collect(),
                    cards: o.cards.iter().map(|&x| x as u16).collect(),
                    mask: mask.iter().map(|&x| x as u8).collect(),
                    policy: (0..N_ACTIONS)
                        .map(|j| f16::from_f32(if !mask[j] { 0.0 } else { 0.05 / legal + if j == i { 0.95 } else { 0.0 } }))
                        .collect(),
                    q: f32::NAN,
                    action: i as u8,
                    logp: 0.0,
                });
            }
        }
        if g.apply(p, a).is_err() {
            let fallback = if g.players[p].pending.is_empty() {
                Action::EndTurn
            } else if g.legal_mask(p)[A_CANCEL] {
                Action::Cancel
            } else {
                Action::Choose(0)
            };
            if g.apply(p, fallback).is_err() {
                break;
            }
        }
        acted = true;
        if g.turn != t0 || g.players[p].ended_turn || !g.players[p].alive {
            break;
        }
    }
    acted
}

#[pymethods]
impl Arena {
    /// `n_games` lobbies; `bots`: seats the engine's scripted bot plays (for evaluation);
    /// `phases`: sequential halving, (candidates kept, copies per random action) per round, the
    /// first entry being the number of candidates tried (empty: play the policy's own choice, no
    /// search); `c_q` the weight of Q against the logits; `explore`
    /// adds Gumbel noise to the choice; `record` the share of decisions kept for training;
    /// `order_fights` fights per board order tried before a network seat ends its turn (0: off);
    /// `teach`: keep the bots' decisions as samples too (`record` of them), to imitate; `lam`: the
    /// lambda of the samples' TD(lambda) value targets; `value_only`: keep decisions made without a
    /// search too, with an all-zero policy (they teach only the value: cheap games the network
    /// plays by its policy alone, many more of them than searched games); `depth`: one number for
    /// every seat or one per seat, the actions each copy of that seat's search plays on by the
    /// policy's first choice before its value is taken (0: the value right after the candidate);
    /// `on_policy`: play actions sampled from the policy and keep them for policy gradients.
    #[new]
    #[pyo3(signature = (n_games, seed, config_json=None, bots=vec![], phases=vec![(16, 1), (8, 2), (4, 4)], c_q=8.0, explore=true, record=1.0, order_fights=8, threads=0, teach=false, lam=0.97, value_only=false, depth=vec![], on_policy=false))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        n_games: usize,
        seed: u64,
        config_json: Option<&str>,
        bots: Vec<usize>,
        phases: Vec<(usize, usize)>,
        c_q: f32,
        explore: bool,
        record: f32,
        order_fights: u32,
        threads: usize,
        teach: bool,
        lam: f32,
        value_only: bool,
        depth: Vec<usize>,
        on_policy: bool,
    ) -> PyResult<Self> {
        if on_policy && (!phases.is_empty() || !explore || record < 1.0) {
            return Err(PyValueError::new_err("on_policy: no phases, explore, and record 1"));
        }
        let depth: [usize; SEATS] = match depth.len() {
            0 => [0; SEATS],
            1 => [depth[0]; SEATS],
            SEATS => depth.try_into().unwrap(),
            _ => return Err(PyValueError::new_err("depth: one number, or one per seat")),
        };
        let cfg = match config_json {
            None => RulesConfig::default(),
            Some(s) => RulesConfig::from_json(s).map_err(PyValueError::new_err)?,
        };
        let mut b = [false; SEATS];
        for s in bots {
            *b.get_mut(s).ok_or_else(|| PyValueError::new_err("seat out of range"))? = true;
        }
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(threads)
            .build()
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let mut a = Arena {
            cfg,
            seed,
            slots: vec![],
            bots: b,
            phases,
            phase: 0,
            depth,
            pending: vec![],
            vals: vec![],
            comps: vec![None; SEATS],
            book: vec![],
            pace: None,
            finals: None,
            marks: vec![],
            marks_done: vec![],
            c_q,
            explore,
            record,
            teach,
            lam,
            value_only,
            on_policy,
            order_fights,
            pool,
            roots: vec![],
            done: vec![],
            placements: vec![],
            games_done: 0,
            stuck: 0,
            real: BTreeMap::new(),
            real_fights: 0,
            real_score: [0; 3],
            real_seats: [false; SEATS],
            gifts: 0.0,
            starts: BTreeMap::new(),
            start_share: 0.0,
            deals: vec![],
            deal_at: (0, 0),
            dealt: vec![],
            tracks: vec![],
            tactics: Default::default(),
        };
        a.slots = (0..n_games).map(|i| a.fresh(i, 0)).collect();
        Ok(a)
    }

    /// Step 1: the seats that must act now. Returns (floats f16 [n, OBS_FLOATS], cards i16
    /// [n, OBS_CARDS], masks u8 [n, N_ACTIONS], game index u32 [n], seat u8 [n]).
    fn roots<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let (bots, teach, record, tracks, comps) = (self.bots, self.teach, self.record, &self.tracks, &self.comps);
        let (book, pace) = (&self.book, &self.pace);
        let (deals, deal_at, tac, seed) = (&self.deals, self.deal_at, self.tactics, self.seed);
        let per_game: Vec<Vec<Root>> = py.detach(|| {
            self.pool.install(|| {
                self.slots
                    .par_iter_mut()
                    .enumerate()
                    .map(|(gi, s)| {
                        let t = teach.then(|| Teach { recs: &mut s.recs, hp: &mut s.hp, rng: &mut s.rng, record });
                        let track = s.track.map(|k| k.map(|k| &tracks[k]));
                        advance_bots(&mut s.game, &bots, track, t);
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
                                let comp = dealt.or_else(|| comps[p].clone()).or_else(|| {
                                    take_up(g, p, book, &mut s.guide[p]).map(|i| book[i].0.clone()).or_else(|| pace.clone())
                                });
                                let o = observe(g, p, comp.as_deref());
                                let mut bias = vec![0.0; N_ACTIONS];
                                tactics::lean(&tac, g, p, comp.as_deref(), mix(seed ^ 0x7AC, (gi as u64) << 32 ^ (g.turn as u64) << 8 ^ p as u64), &mut bias, &mask);
                                Root { game: gi, seat: p, floats: o.floats, cards: o.cards, mask, logits: vec![], cands: vec![], value: 0.0, learn: true, searched: false, comp, bias }
                            })
                            .collect()
                    })
                    .collect()
            })
        });
        self.roots = per_game.into_iter().flatten().collect();
        let n = self.roots.len();
        let (mut f, mut c, mut m) = (Vec::with_capacity(n * NET_FLOATS), Vec::with_capacity(n * NET_CARDS), Vec::with_capacity(n * N_ACTIONS));
        let (mut gi, mut seat) = (Vec::with_capacity(n), Vec::with_capacity(n));
        for r in &self.roots {
            f.extend(r.floats.iter().map(|&x| f16::from_f32(x)));
            c.extend(r.cards.iter().map(|&x| x as i16));
            m.extend(r.mask.iter().map(|&x| x as u8));
            gi.push(r.game as u32);
            seat.push(r.seat as u8);
        }
        let d = PyDict::new(py);
        d.set_item("n", n)?;
        d.set_item("floats", PyBytes::new(py, as_bytes(&f)))?;
        d.set_item("cards", PyBytes::new(py, as_bytes(&c)))?;
        d.set_item("masks", PyBytes::new(py, &m))?;
        d.set_item("game", PyBytes::new(py, as_bytes(&gi)))?;
        d.set_item("seat", PyBytes::new(py, &seat))?;
        Ok(d)
    }

    /// Step 2: candidates and the copies of the first round of sequential halving.
    /// `logits` f32 [n_roots, N_ACTIONS], `root_values` f32 [n_roots]. Returns (floats, cards)
    /// of the copies, and `root` u32 [n_children] naming each copy's root; score them, pass the
    /// values to `refine`, and repeat until it returns no copies.
    fn expand<'py>(&mut self, py: Python<'py>, logits: &[u8], root_values: &[u8]) -> PyResult<Bound<'py, PyDict>> {
        let (lg, rv) = (f32s(logits), f32s(root_values));
        if lg.len() != self.roots.len() * N_ACTIONS || rv.len() != self.roots.len() {
            return Err(PyValueError::new_err("logits or values do not match the roots"));
        }
        // Candidates, sequentially (cheap): Gumbel top-k over the legal actions.
        let k0 = self.phases.first().map(|p| p.0).unwrap_or(0);
        for (ri, r) in self.roots.iter_mut().enumerate() {
            r.logits = lg[ri * N_ACTIONS..(ri + 1) * N_ACTIONS].to_vec();
            r.value = rv[ri];
            if let Some(c) = &r.comp {
                c.bias(&self.slots[r.game].game, r.seat, &mut r.bias, &r.mask);
            }
            r.logits.iter_mut().zip(&r.bias).for_each(|(l, b)| *l += b);
            let slot = &mut self.slots[r.game];
            let mut scored: Vec<(usize, f32)> = (0..N_ACTIONS)
                .filter(|&a| r.mask[a])
                .map(|a| (a, r.logits[a] + if self.explore { gumbel(&mut slot.rng) } else { 0.0 }))
                .collect();
            scored.sort_by(|a, b| b.1.total_cmp(&a.1));
            let k = if scored.len() <= 1 { 1 } else { k0.clamp(1, scored.len()) };
            r.searched = scored.len() > 1 && k0 > 0;
            r.cands = scored
                .iter()
                .take(k)
                .map(|&(a, s)| Cand { action: a, score: s, sum: 0.0, n: 0, alive: true, rows: 0..0 })
                .collect();
        }
        self.phase = 0;
        self.round(py, true)
    }

    /// Step 2b: the values of the last copies. Keeps the better half (by Gumbel + logit + c·Q)
    /// and returns the next round's copies; none when the search is done. In a `depth` search
    /// `logits` f32 [n, N_ACTIONS] are the last copies' too: the ones that play on come back first.
    #[pyo3(signature = (values, logits=None))]
    fn refine<'py>(&mut self, py: Python<'py>, values: &[u8], logits: Option<&[u8]>) -> PyResult<Bound<'py, PyDict>> {
        let v = f32s(values);
        if !self.pending.is_empty() {
            let lg = f32s(logits.ok_or_else(|| PyValueError::new_err("a depth search needs the copies' logits"))?);
            if v.len() != self.pending.len() || lg.len() != v.len() * N_ACTIONS {
                return Err(PyValueError::new_err("values or logits do not match the copies"));
            }
            let (roots, depth, pool) = (&self.roots, self.depth, &self.pool);
            let mut pend = std::mem::take(&mut self.pending);
            let going: Vec<bool> = py.detach(|| {
                pool.install(|| {
                    pend.par_iter_mut()
                        .enumerate()
                        .map(|(i, p)| {
                            let seat = roots[p.root as usize].seat;
                            if p.steps >= depth[seat] || over(&p.game) || !p.game.needs_action(seat) {
                                return false;
                            }
                            let mask = choices(&p.game, seat);
                            let mut l = lg[i * N_ACTIONS..(i + 1) * N_ACTIONS].to_vec();
                            if let Some(c) = &roots[p.root as usize].comp {
                                c.bias(&p.game, seat, &mut l, &mask);
                            }
                            let best = (0..N_ACTIONS).filter(|&a| mask[a]).max_by(|&a, &b| l[a].total_cmp(&l[b]));
                            match best {
                                Some(a) if a != A_END => {
                                    let _ = p.game.apply_index(seat, a);
                                    p.steps += 1;
                                    true
                                }
                                _ => false,
                            }
                        })
                        .collect()
                })
            });
            for (i, p) in pend.iter().enumerate() {
                if !going[i] {
                    self.vals[p.row] = v[i];
                }
            }
            self.pending = pend.into_iter().zip(going).filter(|x| x.1).map(|x| x.0).collect();
            if !self.pending.is_empty() {
                return self.emit(py);
            }
            let vals = std::mem::take(&mut self.vals);
            return self.next(py, &vals);
        }
        self.next(py, &v)
    }
    /// Step 3: play the chosen actions (values are expected utilities in [-1, 1] from the
    /// acting seat's view). `learn` u8 [n_roots] (optional): 0 for a root whose decision is not
    /// kept (a seat played by an older network).
    #[pyo3(signature = (learn=None))]
    fn commit(&mut self, py: Python<'_>, learn: Option<&[u8]>) -> PyResult<()> {
        if let Some(l) = learn {
            for (r, &x) in self.roots.iter_mut().zip(l) {
                r.learn = x != 0;
            }
        }
        let mut by_game: Vec<Vec<Root>> = (0..self.slots.len()).map(|_| vec![]).collect();
        for r in std::mem::take(&mut self.roots) {
            by_game[r.game].push(r);
        }
        let (c_q, record, order_fights, seed, lam, value_only, on_policy) =
            (self.c_q, self.record, self.order_fights, self.seed, self.lam, self.value_only, self.on_policy);
        let (real, real_fights, marks) = (&self.real, self.real_fights, &self.marks);
        let (deals, deal_at, starts) = (&self.deals, self.deal_at, &self.starts);
        let finished: Vec<(Vec<Done>, Option<[u8; SEATS]>, bool, [u64; 3])> = py.detach(|| {
            self.pool.install(|| {
                self.slots
                    .par_iter_mut()
                    .zip(by_game.into_par_iter())
                    .map(|(s, roots)| {
                        let mut vs_real = [0u64; 3];
                        for r in roots {
                            let ri_v = r.value;
                            let q = |c: &Cand| -> f32 { if c.n > 0 { c.sum / c.n as f32 } else { ri_v } };
                            let chosen = r
                                .cands
                                .iter()
                                .filter(|c| c.alive)
                                .map(|c| (c.action, c.score + c_q * q(c)))
                                .max_by(|a, b| a.1.total_cmp(&b.1))
                                .map(|x| x.0)
                                .unwrap_or(0);
                            // A forced move teaches nothing.
                            let sampled = on_policy && r.mask.iter().filter(|&&x| x).count() > 1;
                            if (r.searched || value_only || sampled) && r.learn && (record >= 1.0 || ((s.rng.next_u64() >> 40) as f32 / (1u64 << 24) as f32) < record) {
                                // A seat following a comp searched with its bias in the logits: what it chose is
                                // not the network's to learn, but its game is the value's.
                                let policy: Vec<f16> = if sampled {
                                    // The bias is part of the policy that acted: the learner adds it too.
                                    r.bias.iter().map(|&x| f16::from_f32(x)).collect()
                                } else if r.searched && r.comp.is_none() {
                                    let mut z: Vec<f32> = vec![f32::NEG_INFINITY; N_ACTIONS];
                                    for a in (0..N_ACTIONS).filter(|&a| r.mask[a]) {
                                        z[a] = r.logits[a] + c_q * ri_v;
                                    }
                                    for c in r.cands.iter().filter(|c| c.n > 0) {
                                        z[c.action] = r.logits[c.action] + c_q * q(c);
                                    }
                                    let mx = z.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
                                    let sum: f32 = z.iter().map(|x| (x - mx).exp()).sum();
                                    z.iter().map(|x| f16::from_f32((x - mx).exp() / sum)).collect()
                                } else {
                                    vec![f16::ZERO; N_ACTIONS] // a value-only sample (no search, or a comp's seat)
                                };
                                s.recs.push(Rec {
                                    seat: r.seat as u8,
                                    turn: s.game.turn as u16,
                                    floats: r.floats.iter().map(|&x| f16::from_f32(x)).collect(),
                                    cards: r.cards.iter().map(|&x| x as u16).collect(),
                                    mask: r.mask.iter().map(|&x| x as u8).collect(),
                                    policy,
                                    q: r.cands.iter().find(|c| c.action == chosen).map(q).unwrap_or(ri_v),
                                    action: chosen as u8,
                                    logp: if sampled { log_prob(&r.logits, &r.mask, chosen) } else { 0.0 },
                                });
                            }
                            if chosen == A_END && order_fights > 0 {
                                let k = mix(seed, s.episode << 32 ^ (s.game.turn as u64) << 8 ^ r.seat as u64);
                                order_board(&mut s.game, r.seat, order_fights, k);
                            }
                            if chosen == A_END
                                && real_fights > 0
                                && let Some(panel) = real.get(&s.game.turn).filter(|x| !x.is_empty())
                            {
                                let k = mix(seed ^ 0x8EA1, s.episode << 32 ^ (s.game.turn as u64) << 8 ^ r.seat as u64);
                                let x = fight_real(&s.game, r.seat, panel, real_fights, k);
                                (0..3).for_each(|i| vs_real[i] += x[i]);
                            }
                            let turn = s.game.turn as u32;
                            let (t, k) = s.acts[r.seat];
                            s.acts[r.seat] = (turn, if t == turn { k + 1 } else { 1 });
                            if s.game.apply_index(r.seat, chosen).is_err() {
                                let _ = s.game.apply_index(r.seat, 0);
                            }
                        }
                        let mut done = vec![];
                        let mut result = None;
                        let mut stuck = false;
                        if s.hp.last().is_none_or(|x| x.0 != s.game.turn) {
                            give(&mut s.game, &s.gift);
                            for p in take_over(&mut s.game, &s.start, starts) {
                                // What the seat did before has nothing to do with how this game ends.
                                s.recs.retain(|r| r.seat as usize != p);
                            }
                            if s.game.turn == deal_at.0 && let Some(i) = s.deal {
                                deal(&mut s.game, &deals[i], deal_at.1);
                            }
                        }
                        let g = &s.game;
                        if s.hp.last().is_none_or(|x| x.0 != g.turn) {
                            s.hp.push((g.turn, health(g)));
                            if marks.contains(&g.turn) {
                                s.marked.push(boards(g));
                            }
                        }
                        let ended = over(g);
                        let nobody = !ended && !(0..g.players.len()).any(|p| g.needs_action(p));
                        if ended || nobody {
                            stuck = nobody || g.stopped_reason.is_some();
                            if !stuck {
                                let mut pl = [0u8; SEATS];
                                for (p, x) in pl.iter_mut().enumerate() {
                                    *x = g.players[p].placement;
                                }
                                let last = health(g);
                                // TD(lambda) returns, backwards per seat: G = (1-l) v' + l G', the last G
                                // being the placement's utility (a bot's decisions have no v: G = z).
                                let recs: Vec<Rec> = s.recs.drain(..).collect();
                                let mut ret = vec![0f32; recs.len()];
                                let mut next: [Option<(f32, f32)>; SEATS] = [None; SEATS];
                                for (i, rec) in recs.iter().enumerate().rev() {
                                    let p = rec.seat as usize;
                                    let g = match next[p] {
                                        Some((g1, v1)) if !v1.is_nan() => (1.0 - lam) * v1 + lam * g1,
                                        Some((g1, _)) => g1,
                                        None => utility(pl[p]),
                                    };
                                    ret[i] = g;
                                    next[p] = Some((g, rec.q));
                                }
                                for (rec, ret) in recs.into_iter().zip(ret) {
                                    let p = rec.seat as usize;
                                    let placement = pl[p];
                                    let i = s.hp.iter().position(|x| x.0 == rec.turn as u32);
                                    let before = i.map(|i| s.hp[i].1[p]).unwrap_or(last[p]);
                                    let after = i.and_then(|i| s.hp.get(i + 1)).map(|x| x.1[p]).unwrap_or(last[p]);
                                    done.push(Done { rec, placement, damage: damage_bin(before - after), ret, game: 0 });
                                }
                                result = Some(pl);
                            }
                        }
                        (done, result, stuck || nobody, vs_real)
                    })
                    .collect()
            })
        });
        for (i, (mut done, result, stuck, vs_real)) in finished.into_iter().enumerate() {
            (0..3).for_each(|k| self.real_score[k] += vs_real[k]);
            if !done.is_empty() {
                done.iter_mut().for_each(|d| d.game = self.games_done);
                self.games_done = self.games_done.wrapping_add(1);
            }
            self.done.extend(done);
            if let Some(pl) = result {
                self.placements.push(pl);
                if !self.deals.is_empty() {
                    self.dealt.push(self.slots[i].deal.filter(|_| self.slots[i].episode == 0));
                }
                if let Some(f) = &mut self.finals {
                    let b = boards(&self.slots[i].game);
                    f.push(b.into_iter().map(|x| x.1).collect());
                    self.marks_done.push(std::mem::take(&mut self.slots[i].marked));
                }
            }
            let restart = result.is_some() || stuck;
            if stuck {
                self.stuck += 1;
            }
            if restart {
                let ep = self.slots[i].episode + 1;
                self.slots[i] = self.fresh(i, ep);
            }
        }
        Ok(())
    }

    /// Finished decisions as training samples: floats f16 [n, OBS_FLOATS], cards u16
    /// [n, OBS_CARDS], masks u8 [n, N_ACTIONS], policy f16 [n, N_ACTIONS], placement u8 [n],
    /// turn u16 [n], seat u8 [n], damage u8 [n] (damage_bin), ret f16 [n] (TD(lambda) return),
    /// game u32 [n] (the finished game's number: train.py keeps a few of each game's samples for
    /// the value). With `on_policy` the policy is the bias of the seat's comp on the logits instead, and action u8 [n], logp f32 [n] and value
    /// f32 [n] come too.
    fn take_samples<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let done = std::mem::take(&mut self.done);
        let n = done.len();
        let (mut f, mut c, mut m, mut pol) = (Vec::with_capacity(n * NET_FLOATS), Vec::with_capacity(n * NET_CARDS), Vec::with_capacity(n * N_ACTIONS), Vec::with_capacity(n * N_ACTIONS));
        let (mut pl, mut turn, mut seat, mut dmg) = (Vec::with_capacity(n), Vec::with_capacity(n), Vec::with_capacity(n), Vec::with_capacity(n));
        let ret: Vec<f16> = done.iter().map(|d| f16::from_f32(d.ret)).collect();
        for d in &done {
            f.extend_from_slice(&d.rec.floats);
            c.extend_from_slice(&d.rec.cards);
            m.extend_from_slice(&d.rec.mask);
            pol.extend_from_slice(&d.rec.policy);
            pl.push(d.placement);
            turn.push(d.rec.turn);
            seat.push(d.rec.seat);
            dmg.push(d.damage);
        }
        let d = PyDict::new(py);
        d.set_item("n", n)?;
        d.set_item("floats", PyBytes::new(py, as_bytes(&f)))?;
        d.set_item("cards", PyBytes::new(py, as_bytes(&c)))?;
        d.set_item("masks", PyBytes::new(py, &m))?;
        d.set_item("policy", PyBytes::new(py, as_bytes(&pol)))?;
        d.set_item("placement", PyBytes::new(py, &pl))?;
        d.set_item("turn", PyBytes::new(py, as_bytes(&turn)))?;
        d.set_item("seat", PyBytes::new(py, &seat))?;
        d.set_item("damage", PyBytes::new(py, &dmg))?;
        d.set_item("ret", PyBytes::new(py, as_bytes(&ret)))?;
        if self.on_policy {
            let action: Vec<u8> = done.iter().map(|d| d.rec.action).collect();
            let logp: Vec<f32> = done.iter().map(|d| d.rec.logp).collect();
            let value: Vec<f32> = done.iter().map(|d| d.rec.q).collect();
            d.set_item("action", PyBytes::new(py, &action))?;
            d.set_item("logp", PyBytes::new(py, as_bytes(&logp)))?;
            d.set_item("value", PyBytes::new(py, as_bytes(&value)))?;
        }
        let game: Vec<u32> = done.iter().map(|d| d.game).collect();
        d.set_item("game", PyBytes::new(py, as_bytes(&game)))?;
        Ok(d)
    }

    /// Real boards (JSON lines {"turn", "side": bgsim's SIDE, ...}) for the network seats' boards
    /// to fight, `fights` of them each time a turn ends.
    fn set_real_boards(&mut self, lines: &str, fights: u32) -> PyResult<()> {
        let mut real: BTreeMap<u32, Vec<side::SideIn>> = BTreeMap::new();
        for l in lines.lines().filter(|l| !l.trim().is_empty()) {
            let v: serde_json::Value = serde_json::from_str(l).map_err(|e| PyValueError::new_err(e.to_string()))?;
            let turn = v["turn"].as_u64().ok_or_else(|| PyValueError::new_err("a board without its turn"))? as u32;
            let side = serde_json::from_value(v["side"].clone()).map_err(|e| PyValueError::new_err(e.to_string()))?;
            real.entry(turn).or_default().push(side);
        }
        self.real = real;
        self.real_fights = fights;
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
            by.entry(who.to_string()).or_default().push((turn as u32, side));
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

    /// (wins, ties, fights) against the real boards since the last call.
    fn take_real(&mut self) -> (u64, u64, u64) {
        let [w, t, n] = std::mem::take(&mut self.real_score);
        (w, t, n)
    }

    /// Seats' comps: a JSON list, one entry per seat, null or a comp as sim/src/comp.rs reads it
    /// (`Comp::from_json`). Returns the ids the engine does not have. From now on the final boards
    /// are kept for `take_finals`, and the boards of the `marks` turns for `take_marks`.
    #[pyo3(signature = (comps_json, marks=vec![]))]
    fn set_comps(&mut self, comps_json: &str, marks: Vec<u32>) -> PyResult<Vec<String>> {
        self.marks = marks;
        let v: serde_json::Value = serde_json::from_str(comps_json).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let list = v.as_array().filter(|a| a.len() == SEATS).ok_or_else(|| PyValueError::new_err("one entry per seat"))?;
        let mut unknown = vec![];
        self.comps = list
            .iter()
            .map(|c| {
                c.is_object().then(|| {
                    let (comp, u) = comp::Comp::from_json(c);
                    unknown.extend(u);
                    Arc::new(comp)
                })
            })
            .collect();
        self.finals.get_or_insert_with(Vec::new);
        Ok(unknown)
    }

    /// The weights of sim/src/tactics.rs on the network seats' logits (all 0 at first).
    #[pyo3(signature = (gold=0.0, hand=0.0, target=0.0, save=0.0))]
    fn set_tactics(&mut self, gold: f32, hand: f32, target: f32, save: f32) {
        self.tactics = tactics::Tactics { gold, hand, target, save };
    }

    /// The network seats without a comp play as the overlay plays (session.Session._chosen): by the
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
    /// boards.jsonl) on a turn from 6 to 11: at tier 3-4 with the larger boards up to turn 12, the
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

    /// The guide (an index into the book) each seat of each running game has taken up.
    fn guides(&self) -> Vec<Vec<Option<usize>>> {
        self.slots.iter().map(|s| s.guide.to_vec()).collect()
    }

    /// The final boards (card ids, left to right) of every seat of each game finished since the
    /// last call, in the order of `take_placements` (kept once `set_comps` was called).
    fn take_finals(&mut self) -> Vec<Vec<Vec<String>>> {
        self.finals.as_mut().map(std::mem::take).unwrap_or_default()
    }

    /// For each game of `take_finals`, in its order: the `marks` turns the game reached, each
    /// every seat's (tavern tier, board) at the start of that turn's recruit phase.
    fn take_marks(&mut self) -> Vec<Vec<Vec<(u8, Vec<String>)>>> {
        std::mem::take(&mut self.marks_done)
    }

    /// Placements of the games finished since the last call, one row of eight per game.
    fn take_placements(&mut self) -> Vec<Vec<u8>> {
        std::mem::take(&mut self.placements).into_iter().map(|p| p.to_vec()).collect()
    }

    #[getter]
    fn c_q(&self) -> f32 {
        self.c_q
    }

    #[setter]
    fn set_c_q(&mut self, v: f32) {
        self.c_q = v;
    }

    #[getter]
    fn stuck(&self) -> u64 {
        self.stuck
    }

    /// Mean turn of the running games (progress at a glance).
    #[getter]
    fn mean_turn(&self) -> f64 {
        self.slots.iter().map(|s| s.game.turn as f64).sum::<f64>() / self.slots.len().max(1) as f64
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
        ("GOAL_G", comp::GOAL_G),
        ("GOAL_C", comp::GOAL_C),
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
