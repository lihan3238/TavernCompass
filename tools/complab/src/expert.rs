//! The look-ahead pilot: a strong player for every comp, so comps are compared and not how well a
//! rule bot happens to play them.
//!
//! At each decision it plays every legal action out by the plan's rule policy, this turn and the
//! next, and values the two boards against boards of real players; it leaves the rule policy's own
//! action only for a gain clear of the noise (all candidates meet the same draws). Before the turn
//! ends it tries other board orders. The plan's seat starts from its card list, dealt on `start`'s
//! turn, and cannot die; how the cards are found is not played.
//!
//! The job is main.rs's, with these fields:
//!   "refs": 5                  the first five plans are the references: every plan meets their boards
//!   "expert": {"screen": 3, "confirm": 8}   playouts per candidate: all of them, then the best four
//!   "keep": true               the pilot never sells the cards it was dealt
//!   "panel" (or "panel_file")   real boards by turn that the pilot measures its choices against
//!   "test" (or "test_file")     real boards by turn that the result is measured against: other players' than
//!                               the pilot's, or it is graded on what it aimed at
//! Writes a line per plan and snapshot turn. `real` (win share against `test`) and `vs` (against each
//! reference's boards of that turn) are per game, in game order: game k has the same lobby and
//! draws for every plan of the same tribes, so plans are compared game by game.
//! `paid` is the health the seat cost itself a turn up to then, on average: it cannot die here, so
//! a comp that hurts its own hero is worth less than it scores.
//!   {"plan": 0, "name": "...", "turn": 12, "games": [0, 1, ...], "stats": [...], "real": [...],
//!    "vs": {"3": [...]}, "cards": {"name": copies per board}, "paid": 1.5, "board": [[name, atk, hp, golden]]}

use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};

use hsbg_engine::state::Player;

use super::*;

#[derive(Deserialize)]
pub struct Job {
    games: u64,
    #[serde(default)]
    seed: u64,
    #[serde(default)]
    threads: usize,
    snap: Vec<u32>,
    #[serde(default)]
    cfg: Value,
    plans: Vec<PlanIn>,
    /// The first this many plans are what the others are compared with (`vs`).
    refs: usize,
    expert: Looks,
    /// The pilot never sells the comp it was dealt: the comp is judged, not what it turns into.
    #[serde(default)]
    keep: bool,
    #[serde(default)]
    panel: Panel,
    #[serde(default)]
    panel_file: Option<String>,
    #[serde(default)]
    test: Panel,
    #[serde(default)]
    test_file: Option<String>,
}

#[derive(Deserialize, Clone, Copy)]
struct Looks {
    screen: u64,
    confirm: u64,
}

/// Real boards as seats ready to fight, by turn.
type Bench = BTreeMap<u32, Vec<Player>>;

const FINALISTS: usize = 4;
const ORDERS: usize = 14; // board orders tried at the end of a turn
const FACED: usize = 12; // boards a value is measured against
const STACK: usize = 64 << 20; // deep Deathrattle chains

/// A seat moved to seat 1, its minions' ids out of the way of seat 0's.
fn across(mut p: Player) -> Player {
    p.id = 1;
    for m in p.board.iter_mut() {
        m.eid += 1 << 28;
    }
    for h in p.hand.iter_mut() {
        if let Item::Minion(m) = &mut h.item {
            m.eid += 1 << 28;
        }
    }
    p
}

fn bench(blank: &Game, panel: &Panel) -> Bench {
    let seat = |s: &side::SideIn| {
        let mut g = blank.clone();
        wipe(&mut g, 1);
        side::set_side(&mut g, 1, s, &mut vec![], &mut vec![]);
        across(g.players[1].clone())
    };
    panel.iter().map(|(t, v)| (t.parse().expect("panel turn"), v.iter().map(seat).collect())).collect()
}

/// The boards of turn `t`: the latest turn up to it that has some.
fn faced(b: &Bench, t: u32) -> &[Player] {
    b.range(..=t).next_back().or(b.iter().next()).map_or(&[], |x| &x.1[..])
}

/// Seat 0's win share (a tie counts half) against up to `cap` of these boards.
fn versus(g: &Game, opps: &[Player], each: usize, seed: u64, cap: usize) -> f64 {
    let n = opps.len().min(cap);
    if n == 0 {
        return 0.0;
    }
    let from = (seed % opps.len() as u64) as usize;
    let mut won = 0.0;
    for k in 0..n {
        for i in 0..each {
            let mut c = g.clone();
            c.players[1] = opps[(from + k * opps.len() / n) % opps.len()].clone();
            c.rng = Rng::new((seed ^ (k as u64 * 7919 + i as u64 + 1)).wrapping_mul(0x9E37_79B9_7F4A_7C15));
            won += match c.simulate_combat(0, Some(1), None).winner {
                0 => 1.0,
                2 => 0.5,
                _ => 0.0,
            };
        }
    }
    won / (n * each) as f64
}

/// What a board is worth: its win share, and a little for size where all fights are won or lost.
fn worth(g: &Game, b: &Bench, t: u32, each: usize, seed: u64) -> f64 {
    let stats: f64 = g.players[0].board.iter().map(|m| (m.atk as f64).min(1e6) + (m.hp as f64).min(1e6)).sum();
    versus(g, faced(b, t), each, seed, FACED) + 0.05 * (1.0 + stats).ln()
}

/// An action the engine always takes when the chosen one is refused.
fn fallback(g: &Game) -> Action {
    if g.players[0].pending.is_empty() {
        Action::EndTurn
    } else if g.legal_mask(0)[Action::Cancel.encode()] {
        Action::Cancel
    } else {
        Action::Choose(0)
    }
}

/// The rest of the turn by the rule policy, end-of-turn effects included.
fn play_out(g: &mut Game, plan: &Plan, refreshes: &mut u32) -> bool {
    let turn = g.turn;
    for _ in 0..400 {
        if g.turn != turn || !g.needs_action(0) || g.phase != Phase::Recruit {
            return true;
        }
        let a = act(g, 0, plan, refreshes);
        if g.apply(0, a).is_err() && g.apply(0, fallback(g)).is_err() {
            return false;
        }
    }
    g.apply(0, Action::EndTurn).is_ok()
}

/// The value of an action: this turn and the next one played out.
fn look(g: &Game, plan: &Plan, a: Action, refreshes: u32, b: &Bench, seed: u64) -> f64 {
    const LOST: f64 = -9.0;
    let mut c = g.clone();
    c.rng = Rng::new(seed.wrapping_mul(0xD134_2543_DE82_EF95) | 1);
    let mut r = refreshes + u32::from(a == Action::Refresh);
    let t = g.turn;
    if c.apply(0, a).is_err() || (a != Action::EndTurn && !play_out(&mut c, plan, &mut r)) {
        return LOST;
    }
    let now = worth(&c, b, t, 1, seed);
    for q in 1..c.players.len() {
        c.end_turn_silent(q as _);
    }
    if c.turn != t + 1 || c.is_over() || c.phase != Phase::Recruit {
        return now;
    }
    c.players[0].health = UNDYING;
    if !play_out(&mut c, plan, &mut 0) {
        return now;
    }
    0.5 * now + 0.5 * worth(&c, b, t + 1, 1, seed)
}

fn mean(v: &[f64]) -> f64 {
    v.iter().sum::<f64>() / v.len().max(1) as f64
}

/// Is this minion one of the comp's own, with no copy to spare?
fn part_of(g: &Game, plan: &Plan, i: usize) -> bool {
    let Some((_, _, dealt)) = &plan.start else { return false };
    let c = base(g.players[0].board[i].card);
    let needed = dealt.iter().take(7).filter(|x| **x == c).count();
    needed > 0 && (g.players[0].board[i].golden || g.players[0].board.iter().filter(|m| base(m.card) == c).count() <= needed)
}

fn decide(g: &mut Game, plan: &Plan, refreshes: &mut u32, b: &Bench, job: &Job, seed: u64) -> Action {
    let looks = job.expert;
    let before = *refreshes;
    let usual = act(g, 0, plan, refreshes);
    if g.phase != Phase::Recruit || g.players[0].actions_this_turn > 90 {
        return usual;
    }
    let mask = g.legal_mask(0);
    let (size, held) = (g.players[0].board.len(), plan.held(&g.players[0]));
    let spell = |h: usize| matches!(g.players[0].hand[h].item, Item::Spell { .. });
    let mut cands: Vec<Action> = (0..mask.len())
        .filter(|i| mask[*i])
        .filter_map(Action::decode)
        .filter(|a| match *a {
            Action::Move { .. } | Action::Freeze | Action::DarkGift => false, // the order is set at the end
            Action::Sell(i) => !(job.keep && part_of(g, plan, i)),
            Action::Play { hand, pos } => Some(hand) != held && (pos == size || (pos == 0 && spell(hand))),
            _ => true,
        })
        .collect();
    if !cands.contains(&usual) {
        cands.push(usual);
    }
    if cands.len() == 1 {
        return usual;
    }
    let run = |a: Action, from: u64, to: u64| -> Vec<f64> {
        (from..to).map(|k| look(g, plan, a, before, b, seed.wrapping_add(k * 104_729))).collect()
    };
    let mut first: Vec<(Action, f64)> = cands.iter().map(|a| (*a, mean(&run(*a, 0, looks.screen)))).collect();
    first.sort_by(|x, y| y.1.total_cmp(&x.1));
    // Fresh draws: the first ones picked the finalists.
    let again = |a: Action| run(a, looks.screen, looks.screen + looks.confirm);
    let own = again(usual);
    let (mut best, mut gain) = (usual, 0.0);
    for (a, _) in first.iter().take(FINALISTS).filter(|x| x.0 != usual) {
        let d: Vec<f64> = again(*a).iter().zip(&own).map(|(x, y)| x - y).collect();
        let (m, n) = (mean(&d), d.len() as f64);
        let sd = (d.iter().map(|x| (x - m).powi(2)).sum::<f64>() / (n - 1.0).max(1.0)).sqrt();
        if m - sd / n.sqrt() > gain {
            gain = m - sd / n.sqrt();
            best = *a;
        }
    }
    *refreshes = before + u32::from(best == Action::Refresh);
    best
}

/// Board order: moves that are worth more, end-of-turn effects included.
fn arrange(g: &mut Game, b: &Bench, seed: u64) {
    let value = |g: &Game| {
        let mut c = g.clone();
        c.rng = Rng::new(seed | 1);
        if c.apply(0, Action::EndTurn).is_err() { f64::MIN } else { worth(&c, b, g.turn, 2, seed) }
    };
    let n = g.players[0].board.len();
    if n < 2 {
        return;
    }
    let mut r = Rng::new(seed ^ 0xABCDEF);
    let mut cur = value(g);
    for _ in 0..ORDERS {
        let (from, to) = (r.below(n), r.below(n));
        let a = Action::Move { from, to };
        let mut c = g.clone();
        if from == to || !g.legal_mask(0)[a.encode()] || c.apply(0, a).is_err() {
            continue;
        }
        let v = value(&c);
        if v > cur + 0.01 {
            (cur, *g) = (v, c);
        }
    }
}

struct Snap {
    game: Game,
    paid: f64,
}

/// One game of a plan; its boards as they go to combat on the snapshot turns.
fn play(job: &Job, cfg: &RulesConfig, pi: usize, plan: &Plan, b: &Bench, seed: u64) -> Vec<(u32, Snap)> {
    let last = job.snap.iter().copied().max().unwrap_or(14);
    let mut cfg = cfg.clone();
    cfg.lobby_types = job.plans[pi].tribes.clone();
    cfg.continue_until_turn = last + 1;
    let (start, tier, cards) = plan.start.clone().expect("an expert plan starts from its cards");
    let mut tr = Track { snaps: Default::default(), taken: vec![], health: UNDYING, turn: 0 };
    let mut g = prefix(Game::new(seed, cfg), 0, start, &mut tr);
    let left = |g: &Game| g.players[0].health + g.players[0].armor;
    let (mut turn, mut refreshes, mut out, mut paid, mut had) = (0, 0, vec![], 0, 0);
    for step in 0..100_000u64 {
        if g.is_over() || g.stopped_reason.is_some() {
            break;
        }
        if g.turn != turn {
            (turn, refreshes) = (g.turn, 0);
            if turn > last {
                break;
            }
            for q in g.players.iter_mut().filter(|q| q.alive) {
                q.health = UNDYING; // the lobby stays full: every plan meets the same pool to the end
            }
            had = left(&g);
            if turn == start && g.phase == Phase::Recruit {
                assemble(&mut g, 0, tier, &cards, &plan.hold);
            }
        }
        if g.needs_action(0) {
            let sd = seed.wrapping_mul(1_000_003) ^ (step << 20);
            let a = decide(&mut g, plan, &mut refreshes, b, job, sd);
            let ends = a == Action::EndTurn && g.phase == Phase::Recruit;
            if ends {
                arrange(&mut g, b, sd);
                if turn >= start {
                    paid += (had - left(&g)).max(0);
                }
            }
            if g.apply(0, a).is_err() && g.apply(0, fallback(&g)).is_err() {
                break;
            }
            if ends && job.snap.contains(&turn) && g.turn == turn {
                out.push((turn, Snap { game: g.clone(), paid: paid as f64 / (turn + 1 - start) as f64 }));
            }
            continue;
        }
        let mut moved = false;
        for q in 1..g.players.len() {
            if g.needs_action(q) {
                moved |= bot::play_turn(&mut g, q);
            }
        }
        if !moved && !g.needs_action(0) {
            break;
        }
    }
    out
}

/// Run `f` on 0..n over the job's threads; a panic in the engine loses that item only.
pub fn spread(threads: usize, n: usize, f: impl Fn(usize) + Sync) {
    let next = AtomicUsize::new(0);
    std::thread::scope(|sc| {
        for _ in 0..if threads > 0 { threads } else { 4 }.min(n.max(1)) {
            let work = || {
                hsbg_engine::guard::thread_started(STACK);
                loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    if i >= n {
                        break;
                    }
                    if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(i))).is_err() {
                        eprintln!("engine panic in task {i}");
                    }
                }
            };
            std::thread::Builder::new().stack_size(STACK).spawn_scoped(sc, work).expect("thread");
        }
    });
}

fn round3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

pub fn run_job(mut job: Job) {
    if let Some(f) = &job.panel_file {
        job.panel = read_panel(f);
    }
    if let Some(f) = &job.test_file {
        job.test = read_panel(f);
    }
    let cfg = rules(&job.cfg);
    let (plans, unknown) = read_plans(&job.plans);
    if !unknown.is_empty() {
        eprintln!("unknown cards: {unknown:?}");
    }
    let blank = Game::new(1, cfg.clone());
    let (pilot, test) = (bench(&blank, &job.panel), bench(&blank, &job.test));

    let snaps: Mutex<BTreeMap<(usize, u32), BTreeMap<u64, Snap>>> = Default::default();
    spread(job.threads, plans.len() * job.games as usize, |i| {
        let (pi, k) = (i % plans.len(), (i / plans.len()) as u64);
        for (t, g) in play(&job, &cfg, pi, &plans[pi], &pilot, job.seed + k + 1) {
            snaps.lock().unwrap().entry((pi, t)).or_default().insert(k, g);
        }
    });

    let snaps = snaps.into_inner().unwrap();
    let keys: Vec<(usize, u32)> = snaps.keys().copied().collect();
    let out = Mutex::new(std::io::stdout());
    spread(job.threads, keys.len(), |i| {
        let (pi, t) = keys[i];
        let games = &snaps[&(pi, t)];
        let share = |opps: &[Player], cap: usize, salt: u64| -> Vec<f64> {
            games.iter().map(|(k, s)| round3(versus(&s.game, opps, 2, salt + k, cap))).collect()
        };
        let mut vs = serde_json::Map::new();
        for q in (0..job.refs.min(plans.len())).filter(|q| *q != pi) {
            if let Some(theirs) = snaps.get(&(q, t)) {
                let opps: Vec<Player> = theirs.values().map(|s| across(s.game.players[0].clone())).collect();
                vs.insert(q.to_string(), json!(share(&opps, FACED, 97 * q as u64)));
            }
        }
        let mut cards: BTreeMap<&str, f64> = BTreeMap::new();
        for m in games.values().flat_map(|s| &s.game.players[0].board) {
            *cards.entry(&db().get(base(m.card)).name_zh).or_default() += 1.0 / games.len() as f64;
        }
        let stats: Vec<i64> =
            games.values().map(|s| s.game.players[0].board.iter().map(|m| m.atk as i64 + m.hp as i64).sum()).collect();
        let line = json!({"plan": pi, "name": job.plans[pi].name, "turn": t, "games": games.keys().collect::<Vec<_>>(),
                          "stats": stats, "real": share(faced(&test, t), usize::MAX, 31), "vs": vs, "cards": cards,
                          "paid": round3(games.values().map(|s| s.paid).sum::<f64>() / games.len() as f64),
                          "board": board_json(&games.values().next().expect("a game").game, 0)});
        let _ = writeln!(out.lock().unwrap(), "{line}");
    });
}
