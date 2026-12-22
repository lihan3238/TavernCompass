//! Self-play arena for training a Battlegrounds recruit policy on HSBRSIM's engine.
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
//! `set_comps` gives seats a comp to follow (sim/src/comp.rs, the bias the overlay's advice and plan
//! put on a comp the player follows): its bias on their logits, at the root and in the look-ahead,
//! to measure a guide played by the network; `take_finals()` then gives each finished game's final
//! boards. The bias is in the logits a sample's policy target is made of: not for training.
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

use std::collections::BTreeMap;
use std::ops::Range;

use half::f16;
use hsbg_engine::actions::{A_CANCEL, A_END, A_MOVE, N_ACTIONS, N_BOARD};
use hsbg_engine::cards::db;
use hsbg_engine::obs::{OBS_CARDS, OBS_FLOATS, observe};
use hsbg_engine::rng::Rng;
use hsbg_engine::engine::Phase;
use hsbg_engine::state::Item;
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
}

/// One real player's boards, by turn.
type Track = Vec<(u32, side::SideIn)>;

fn boards(g: &Game) -> Vec<(u8, Vec<String>)> {
    g.players.iter().map(|p| (p.tier, p.board.iter().map(|m| db().get(m.card).id.clone()).collect())).collect()
}

/// Actions a seat may take in one turn. Some pairs undo each other for free (freeze twice),
/// and a search that cannot tell them from waiting would loop on them.
const MAX_ACTS: u16 = 40;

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
    comps: Vec<Option<comp::Comp>>,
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
    tracks: Vec<Track>,
}

impl Arena {
    /// The observations of the copies still playing out their turn (a `depth` search).
    fn emit<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let n = self.pending.len();
        let mut cards = vec![0i16; n * OBS_CARDS];
        let (roots, pend, pool) = (&self.roots, &self.pending, &self.pool);
        let floats = PyBytes::new_with(py, n * OBS_FLOATS * 2, |out| {
            pool.install(|| {
                out.par_chunks_mut(OBS_FLOATS * 2).zip(cards.par_chunks_mut(OBS_CARDS)).zip(pend).for_each(|((fo, co), p)| {
                    let o = observe(&p.game, roots[p.root as usize].seat);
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
        let mut cards = vec![0i16; n * OBS_CARDS];
        let floats = PyBytes::new_with(py, n * OBS_FLOATS * 2, |out| {
            pool.install(|| {
                out.par_chunks_mut(OBS_FLOATS * 2).zip(cards.par_chunks_mut(OBS_CARDS)).zip(&jobs).for_each(|((fo, co), &(ri, a, row))| {
                    let o = observe(&copy_of(ri, a, row), roots[ri as usize].seat);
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
        }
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

/// What the network may choose for `p`: no moves (the board is ordered before the turn ends) and
/// no backing out of targeting (a hero power then Cancel is a free way to wait); everything legal
/// if that leaves nothing.
fn net_mask(g: &Game, p: usize) -> Vec<bool> {
    let full = g.legal_mask(p);
    let mut mask = full.clone();
    for m in &mut mask[A_MOVE..A_MOVE + 49] {
        *m = false;
    }
    mask[A_CANCEL] = false;
    if mask.iter().any(|&x| x) { mask } else { full }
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
        let seen = keep.then(|| (observe(g, p), net_mask(g, p)));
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
    /// policy's first choice before its value is taken (0: the value right after the candidate).
    #[new]
    #[pyo3(signature = (n_games, seed, config_json=None, bots=vec![], phases=vec![(16, 1), (8, 2), (4, 4)], c_q=8.0, explore=true, record=1.0, order_fights=8, threads=0, teach=false, lam=0.97, value_only=false, depth=vec![]))]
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
    ) -> PyResult<Self> {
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
            finals: None,
            marks: vec![],
            marks_done: vec![],
            c_q,
            explore,
            record,
            teach,
            lam,
            value_only,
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
            tracks: vec![],
        };
        a.slots = (0..n_games).map(|i| a.fresh(i, 0)).collect();
        Ok(a)
    }

    /// Step 1: the seats that must act now. Returns (floats f16 [n, OBS_FLOATS], cards i16
    /// [n, OBS_CARDS], masks u8 [n, N_ACTIONS], game index u32 [n], seat u8 [n]).
    fn roots<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let (bots, teach, record, tracks) = (self.bots, self.teach, self.record, &self.tracks);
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
                                let o = observe(g, p);
                                let mut mask = net_mask(g, p);
                                let (t, k) = s.acts[p];
                                if t == g.turn as u32 && k >= MAX_ACTS && mask[A_END] {
                                    mask = vec![false; N_ACTIONS];
                                    mask[A_END] = true;
                                }
                                Root { game: gi, seat: p, floats: o.floats, cards: o.cards, mask, logits: vec![], cands: vec![], value: 0.0, learn: true, searched: false }
                            })
                            .collect()
                    })
                    .collect()
            })
        });
        self.roots = per_game.into_iter().flatten().collect();
        let n = self.roots.len();
        let (mut f, mut c, mut m) = (Vec::with_capacity(n * OBS_FLOATS), Vec::with_capacity(n * OBS_CARDS), Vec::with_capacity(n * N_ACTIONS));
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
            if let Some(c) = &self.comps[r.seat] {
                c.bias(&self.slots[r.game].game, r.seat, &mut r.logits, &r.mask);
            }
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
            let (roots, depth, pool, comps) = (&self.roots, self.depth, &self.pool, &self.comps);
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
                            let mask = net_mask(&p.game, seat);
                            let mut l = lg[i * N_ACTIONS..(i + 1) * N_ACTIONS].to_vec();
                            if let Some(c) = &comps[seat] {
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
        let (c_q, record, order_fights, seed, lam, value_only) = (self.c_q, self.record, self.order_fights, self.seed, self.lam, self.value_only);
        let (real, real_fights, marks, comps) = (&self.real, self.real_fights, &self.marks, &self.comps);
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
                            if (r.searched || value_only) && r.learn && (record >= 1.0 || ((s.rng.next_u64() >> 40) as f32 / (1u64 << 24) as f32) < record) {
                                // A seat following a comp searched with its bias in the logits: what it chose is
                                // not the network's to learn, but its game is the value's.
                                let policy: Vec<f16> = if r.searched && comps[r.seat].is_none() {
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
    /// the value).
    fn take_samples<'py>(&mut self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let done = std::mem::take(&mut self.done);
        let n = done.len();
        let (mut f, mut c, mut m, mut pol) = (Vec::with_capacity(n * OBS_FLOATS), Vec::with_capacity(n * OBS_CARDS), Vec::with_capacity(n * N_ACTIONS), Vec::with_capacity(n * N_ACTIONS));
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
                    comp
                })
            })
            .collect();
        self.finals.get_or_insert_with(Vec::new);
        Ok(unknown)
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
        ("OBS_FLOATS", OBS_FLOATS),
        ("OBS_CARDS", OBS_CARDS),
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
