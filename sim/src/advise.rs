//! The advisor's search: which action to take now, from the network's policy and value and the
//! real engine, within a time budget.
//!
//! Sequential halving over the policy's top candidates (Gumbel MuZero's root, without the noise:
//! advice should not flicker). Each round keeps the better half by logit + c·Q, the score the
//! training target is made of (ai/arena), and looks at them more closely: more copies of the
//! game with fresh random seeds (the search never sees the real game's future), and a longer
//! look ahead, the network's own best action after the candidate, up to the end of the turn.
//! Q is the mean value of the copies of the latest round. Ending the turn is valued before the
//! fight it starts, as ai/arena trains: its Q is the root's value, and a look-ahead stops at the
//! state the network would end its turn in (a fight's outcome next to values taken before fights
//! skews the comparison; in the arena that cost half a place against the bots). Move actions are
//! never candidates; when the best is to end the turn, simulated fights against the next
//! opponent's last seen board say whether moving a minion first wins more of them (ai/arena's
//! `order_board`).

use std::time::Instant;

use hsbg_engine::actions::{A_CANCEL, A_END, A_MOVE, Action, N_BOARD};
use hsbg_engine::Game;
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Item, Pending};
use serde_json::{Value, json};

use crate::comp::{Comp, observe};
use crate::net::{Input, Net};
use crate::recruit::Built;

pub struct Budget {
    pub ms: u64,
    pub seed: u64,
    /// Weight of Q against the logits (ai/arena's c_q).
    pub c_q: f32,
    /// Candidates of the first round.
    pub width: usize,
    /// Simulated fights per board order tried before the turn ends.
    pub fights: u32,
    /// The comp the player follows: its bias on the logits, at the root and in the look-ahead.
    pub comp: Option<Comp>,
}

/// (candidates kept, copies of each, actions looked ahead after it) per round.
const ROUNDS: [(usize, usize, usize); 4] = [(16, 1, 0), (8, 2, 1), (4, 3, 3), (2, 4, 6)];

pub(crate) fn mix(a: u64, b: u64) -> u64 {
    let mut z = a ^ b.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

/// Whether an action's outcome depends on the random generator (ai/arena's `random_outcome`).
fn random_outcome(a: usize) -> bool {
    !matches!(
        Action::decode(a),
        Some(Action::EndTurn | Action::Freeze | Action::Upgrade | Action::Sell(_) | Action::Cancel | Action::Move { .. })
    )
}

/// The legal actions of seat 0 without Move (board order is advised apart) and without Cancel,
/// as ai/arena trains the network.
pub(crate) fn legal(g: &Game) -> Vec<bool> {
    let mut m = g.legal_mask(0);
    let full = m.clone();
    m[A_MOVE..].iter_mut().for_each(|x| *x = false);
    m[A_CANCEL] = false;
    if m.iter().any(|&x| x) { m } else { full }
}

fn best_legal(logits: &[f32], mask: &[bool]) -> Option<usize> {
    (0..mask.len()).filter(|&a| mask[a]).max_by(|&a, &b| logits[a].total_cmp(&logits[b]))
}

struct Cand {
    action: usize,
    logit: f32,
    q: f32,
    n: usize,
    depth: usize,
}

/// One copy of the game after a candidate, looked ahead `steps` more actions.
struct Job {
    g: Game,
    cand: usize,
    steps: usize,
    value: Option<f32>,
}

/// Plays each job's look-ahead with the network's best action (biased toward `comp`), in lockstep
/// so that each step is one batched evaluation; returns the evaluations made.
fn run(net: &Net, jobs: &mut [Job], comp: Option<&Comp>) -> usize {
    let mut evals = 0;
    loop {
        let (mut step, mut end) = (vec![], vec![]);
        for (i, j) in jobs.iter().enumerate().filter(|(_, j)| j.value.is_none()) {
            if j.steps > 0 && j.g.needs_action(0) { step.push(i) } else { end.push(i) }
        }
        if step.is_empty() && end.is_empty() {
            return evals;
        }
        if !end.is_empty() {
            let obs: Vec<_> = end.iter().map(|&i| observe(&jobs[i].g, 0, comp)).collect();
            let xs: Vec<Input> = obs.iter().map(|o| Input { floats: &o.floats, cards: &o.cards, legal: None }).collect();
            for (k, out) in net.forward(&xs, false).into_iter().enumerate() {
                jobs[end[k]].value = Some(out.value);
            }
            evals += end.len();
        }
        if !step.is_empty() {
            let obs: Vec<_> = step.iter().map(|&i| observe(&jobs[i].g, 0, comp)).collect();
            let masks: Vec<_> = step.iter().map(|&i| legal(&jobs[i].g)).collect();
            let xs: Vec<Input> =
                obs.iter().zip(&masks).map(|(o, m)| Input { floats: &o.floats, cards: &o.cards, legal: Some(m) }).collect();
            for (k, out) in net.forward(&xs, true).into_iter().enumerate() {
                let j = &mut jobs[step[k]];
                let mut logits = out.logits;
                if let Some(c) = comp {
                    c.bias(&j.g, 0, &mut logits, &masks[k]);
                }
                match best_legal(&logits, &masks[k]) {
                    Some(a) if a != A_END && j.g.apply_index(0, a).is_ok() => j.steps -= 1,
                    _ => j.value = Some(out.value), // it would end the turn here, or can do nothing more
                }
            }
            evals += step.len();
        }
    }
}

/// The action in the overlay's terms: indices into the snapshot's lists, and the cards involved.
fn describe(b: &Built, g: &Game, a: usize) -> Value {
    let pl = &g.players[0];
    let card = |c: hsbg_engine::cards::CardId| hsbg_engine::cards::db().get(c).id.clone();
    let ix = |v: &[usize], i: usize| v.get(i).copied().unwrap_or(i);
    match Action::decode(a) {
        Some(Action::EndTurn) => json!({"kind": "end"}),
        Some(Action::Refresh) => json!({"kind": "refresh"}),
        Some(Action::Freeze) => json!({"kind": "freeze", "frozen": pl.is_frozen()}),
        Some(Action::Upgrade) => json!({"kind": "upgrade"}),
        Some(Action::HeroPower(s)) => json!({"kind": "power", "card": pl.powers.get(s).map(|h| card(h.card))}),
        Some(Action::DarkGift) => json!({"kind": "gift"}),
        Some(Action::Cancel) => json!({"kind": "cancel"}),
        Some(Action::Buy(i)) => json!({"kind": "buy", "i": ix(&b.shop_ix, i), "card": pl.shop.get(i).map(|s| card(s.item.card()))}),
        Some(Action::Sell(i)) => json!({"kind": "sell", "i": ix(&b.board_ix, i), "card": pl.board.get(i).map(|m| card(m.card))}),
        Some(Action::Activate(i)) => json!({"kind": "activate", "i": ix(&b.board_ix, i), "card": pl.board.get(i).map(|m| card(m.card))}),
        Some(Action::Choose(i)) => match pl.pending.last() {
            Some(Pending::Timewarp { options, .. }) if i == options.len() => json!({"kind": "leave"}),
            Some(Pending::Timewarp { options, .. }) => json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(x.0.card()))}),
            Some(Pending::Discover { options, .. }) => json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(x.card()))}),
            _ => json!({"kind": "choose", "i": i}),
        },
        Some(Action::Play { hand, pos }) => {
            let spell = pl.hand.get(hand).is_some_and(|h| !matches!(h.item, Item::Minion(_)));
            json!({"kind": "play", "i": ix(&b.hand_ix, hand), "card": pl.hand.get(hand).map(|h| card(h.item.card())),
                   "pos": if spell { Value::Null } else { json!(b.board_ix.get(pos).copied().unwrap_or(b.board_len)) },
                   "board": b.board_len})
        }
        Some(Action::Magnetize { hand, board }) => json!({"kind": "magnetize", "i": ix(&b.hand_ix, hand),
            "card": pl.hand.get(hand).map(|h| card(h.item.card())), "j": ix(&b.board_ix, board),
            "target": pl.board.get(board).map(|m| card(m.card))}),
        Some(Action::Move { from, to }) => json!({"kind": "move", "i": ix(&b.board_ix, from), "to": ix(&b.board_ix, to),
            "card": pl.board.get(from).map(|m| card(m.card))}),
        None => json!({"kind": "?"}),
    }
}

/// Board order before the turn ends: move minions while that wins more simulated fights against
/// the next opponent's board as we last saw it (ai/arena `order_board`). The moves, in order.
fn order_board(g: &Game, fights: u32, seed: u64) -> Vec<usize> {
    let Some(opp) = g.players[0].next_opponent else { return vec![] };
    let n = g.players[0].board.len();
    let known = g.known_board(0, opp).0.to_vec();
    if n < 2 || known.is_empty() {
        return vec![];
    }
    let tier = g.players[opp].tier;
    let score = |c: &Game| -> f32 {
        (0..fights)
            .map(|i| {
                let mut x = c.clone();
                x.rng = Rng::new(mix(seed, i as u64));
                match x.simulate_combat(0, None, Some((known.clone(), tier))).winner {
                    0 => 1.0,
                    2 => 0.5,
                    _ => 0.0,
                }
            })
            .sum()
    };
    let mut g = g.clone();
    let mut best = score(&g);
    let mut moves = vec![];
    for _ in 0..2 {
        let mut better = None;
        for from in 0..n {
            for to in (0..n).filter(|&t| t != from) {
                let a = A_MOVE + from * N_BOARD + to;
                let mut c = g.clone();
                if c.apply_index(0, a).is_err() {
                    continue;
                }
                let s = score(&c);
                if s > best + fights as f32 / 16.0 {
                    (best, better) = (s, Some(a));
                }
            }
        }
        match better {
            Some(a) => {
                let _ = g.apply_index(0, a);
                moves.push(a);
            }
            None => break,
        }
    }
    moves
}

pub fn advise(net: &Net, b: &Built, budget: &Budget) -> Value {
    let t0 = Instant::now();
    let g = &b.game;
    let mask = legal(g);
    let o = observe(g, 0, budget.comp.as_ref());
    let mut root = net.forward(&[Input { floats: &o.floats, cards: &o.cards, legal: Some(&mask) }], true).remove(0);
    if let Some(c) = &budget.comp {
        c.bias(g, 0, &mut root.logits, &mask);
    }
    let mut evals = 1;
    let mut order: Vec<usize> = (0..mask.len()).filter(|&a| mask[a]).collect();
    if order.is_empty() {
        return json!({"error": "nothing to do"});
    }
    order.sort_by(|&a, &b| root.logits[b].total_cmp(&root.logits[a]));
    let mx = order.iter().map(|&a| root.logits[a]).fold(f32::NEG_INFINITY, f32::max);
    let z: f32 = order.iter().map(|&a| (root.logits[a] - mx).exp()).sum();
    let prior = |a: usize| (root.logits[a] - mx).exp() / z;
    let mut cands: Vec<Cand> = order
        .iter()
        .take(budget.width)
        .map(|&a| Cand { action: a, logit: root.logits[a], q: root.value, n: 0, depth: 0 })
        .collect();
    let score = |c: &Cand| c.logit + budget.c_q * c.q;
    let mut alive: Vec<usize> = (0..cands.len()).collect();
    let mut rounds = 0;
    let mut per_eval = 0.0f64; // seconds per evaluation, measured
    if cands.len() > 1 {
        for (r, &(keep, copies, depth)) in ROUNDS.iter().enumerate() {
            alive.sort_by(|&x, &y| score(&cands[y]).total_cmp(&score(&cands[x])));
            alive.truncate(keep.min(budget.width).max(2));
            if r > 0 && alive.len() < 2 {
                break;
            }
            let mut jobs = vec![];
            let mut ends = vec![]; // ending the turn: the root's value, at this round's depth once it has run
            for &ci in &alive {
                let a = cands[ci].action;
                if a == A_END {
                    ends.push(ci);
                    continue;
                }
                let n = if depth == 0 && !random_outcome(a) { 1 } else { copies };
                for k in 0..n {
                    let mut c = g.clone();
                    c.rng = Rng::new(mix(budget.seed, (r as u64) << 40 ^ (a as u64) << 16 ^ k as u64));
                    if c.apply_index(0, a).is_err() {
                        continue;
                    }
                    jobs.push(Job { g: c, cand: ci, steps: depth, value: None });
                }
            }
            // Stop before a round that would not fit in the time left.
            let cost = jobs.iter().map(|j| j.steps + 1).sum::<usize>() as f64 * per_eval;
            if r > 0 && t0.elapsed().as_secs_f64() + cost > budget.ms as f64 / 1000.0 {
                break;
            }
            let t = Instant::now();
            let n = run(net, &mut jobs, budget.comp.as_ref());
            evals += n;
            per_eval = t.elapsed().as_secs_f64() / n.max(1) as f64;
            for &ci in &alive {
                let vs: Vec<f32> = jobs.iter().filter(|j| j.cand == ci).filter_map(|j| j.value).collect();
                if !vs.is_empty() {
                    let c = &mut cands[ci];
                    (c.q, c.n, c.depth) = (vs.iter().sum::<f32>() / vs.len() as f32, vs.len(), depth);
                }
            }
            for &ci in &ends {
                let c = &mut cands[ci];
                (c.q, c.n, c.depth) = (root.value, 1, depth);
            }
            rounds = r + 1;
        }
    }
    // The best of the last round's candidates (those looked at most closely).
    let deepest = alive.iter().map(|&i| cands[i].depth).max().unwrap_or(0);
    let best = *alive
        .iter()
        .filter(|&&i| cands[i].depth == deepest)
        .max_by(|&&x, &&y| score(&cands[x]).total_cmp(&score(&cands[y])))
        .unwrap_or(&0);
    let ba = cands[best].action;
    // Before ending the turn: the board order (its own time, outside the budget).
    let moves = if ba == A_END { order_board(g, budget.fights, budget.seed) } else { vec![] };
    let mut ranked: Vec<&Cand> = cands.iter().collect();
    ranked.sort_by(|x, y| (y.depth, score(y)).partial_cmp(&(x.depth, score(x))).unwrap_or(std::cmp::Ordering::Equal));
    let show = |c: &Cand| {
        let mut d = describe(b, g, c.action);
        d["a"] = json!(c.action);
        d["prior"] = json!(prior(c.action));
        d["q"] = json!(c.q);
        d["n"] = json!(c.n);
        d["depth"] = json!(c.depth);
        d
    };
    let mut moved = g.clone();
    let order_out: Vec<Value> = moves
        .iter()
        .map(|&a| {
            let d = describe(b, &moved, a);
            let _ = moved.apply_index(0, a);
            d
        })
        .collect();
    json!({"best": show(&cands[best]), "cands": ranked.iter().map(|c| show(c)).collect::<Vec<_>>(),
           "value": root.value, "places": root.places, "evals": evals, "rounds": rounds,
           "ms": t0.elapsed().as_secs_f64() * 1000.0, "order": order_out,
           "unknown": b.unknown, "unmatched": b.unmatched})
}
