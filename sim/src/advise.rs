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
//! opponent's last seen board say whether moving a minion first wins more of them (tactics.rs
//! `order_board`). When the best action asks for a target, the same search picks it (`aim`). The
//! logits it starts from carry what a few moves are worth in the engine (tactics.rs).

use std::time::Instant;

use hsbg_engine::actions::{A_CHOOSE, A_END, A_FREEZE, A_REFRESH, Action, N_BOARD};
use hsbg_engine::Game;
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Continuation, Item, Pending};
use serde_json::{Value, json};

use crate::view::{choices, observe};
use crate::net::{Input, Net};
use crate::recruit::Built;
use crate::tactics::{OneByOne, TRAINED, Tactics, lean, order_board};

/// Weight of Q against the logits: 32 and 100 placed worse (the value head cannot tell close actions apart).
const C_Q: f32 = 8.0;

/// A lead that ends the search: before anything was looked at, what no Q can make up for (Q is in [-1, 1]);
/// after a round, more than any later round ever took back.
const SURE: f32 = 2.0 * C_Q;
const AHEAD: f32 = 2.0;

pub struct Budget {
    pub ms: u64,
    pub seed: u64,
    /// What tactics.rs adds to the logits.
    pub tactics: Tactics,
    /// Candidates of the first round.
    pub width: usize,
    /// Simulated fights per board order tried before the turn ends.
    pub fights: u32,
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

/// What seat 0 may choose (view.rs `choices`).
pub(crate) fn legal(g: &Game) -> Vec<bool> {
    choices(g, 0)
}

/// Takes out the actions that kill our own hero: a Demon played next to Wrath Weaver, a Refresh paid with
/// Health (cards that would kill are refused by the game itself). All stay when nothing else is left.
fn spare_life(g: &Game, mask: &mut [bool]) {
    let life = |g: &Game| g.players[0].health + g.players[0].armor;
    if life(g) > 10 {
        return; // no action takes this much
    }
    let safe: Vec<bool> = (0..mask.len())
        .map(|a| {
            let mut c = g.clone();
            mask[a] && (a == A_END || c.apply_index(0, a).is_err() || life(&c) > 0)
        })
        .collect();
    if safe.iter().any(|&x| x) {
        mask.copy_from_slice(&safe);
    }
}

fn best_legal(logits: &[f32], mask: &[bool]) -> Option<usize> {
    (0..mask.len()).filter(|&a| mask[a]).max_by(|&a, &b| logits[a].total_cmp(&logits[b]))
}

/// Whether the network would refresh a Tavern it has just frozen: then freezing only puts the Refresh
/// off (free, so it scores no worse), and the advice said freeze, then refresh (2026-12-23).
fn refreshes_next(net: &Net, g: &Game) -> bool {
    let mut c = g.clone();
    if c.apply_index(0, A_FREEZE).is_err() {
        return false;
    }
    let (mask, o) = (legal(&c), observe(&c, 0));
    let logits = net.forward(&[Input { floats: &o.floats, cards: &o.cards, legal: Some(&mask) }], true).remove(0).logits;
    best_legal(&logits, &mask) == Some(A_REFRESH)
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

/// The different ones among observations (the copies of an action without chance are all alike) and, for
/// each observation, which of those it is.
fn alike<T: PartialEq>(xs: &[T]) -> (Vec<usize>, Vec<usize>) {
    let mut first: Vec<usize> = vec![];
    let of = (0..xs.len())
        .map(|i| {
            first.iter().position(|&k| xs[k] == xs[i]).unwrap_or_else(|| {
                first.push(i);
                first.len() - 1
            })
        })
        .collect();
    (first, of)
}

/// Plays each job's look-ahead with the network's best action, in lockstep
/// so that each step is one batched evaluation; returns the evaluations made.
fn run(net: &Net, jobs: &mut [Job]) -> usize {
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
            let obs: Vec<_> = end.iter().map(|&i| observe(&jobs[i].g, 0)).map(|o| (o.floats, o.cards)).collect();
            let (first, of) = alike(&obs);
            let xs: Vec<Input> = first.iter().map(|&k| Input { floats: &obs[k].0, cards: &obs[k].1, legal: None }).collect();
            let out = net.forward(&xs, false);
            for (&i, &u) in end.iter().zip(&of) {
                jobs[i].value = Some(out[u].value);
            }
            evals += xs.len();
        }
        if !step.is_empty() {
            let obs: Vec<_> = step
                .iter()
                .map(|&i| (observe(&jobs[i].g, 0), legal(&jobs[i].g)))
                .map(|(o, mask)| (o.floats, o.cards, mask))
                .collect();
            let (first, of) = alike(&obs);
            let xs: Vec<Input> = first.iter().map(|&k| &obs[k]).map(|o| Input { floats: &o.0, cards: &o.1, legal: Some(&o.2) }).collect();
            let outs = net.forward(&xs, true);
            for ((&i, &u), (_, _, mask)) in step.iter().zip(&of).zip(&obs) {
                let (j, out) = (&mut jobs[i], &outs[u]);
                let mut logits = out.logits.clone();
                lean(&TRAINED, &j.g, 0, mix(j.cand as u64, j.steps as u64), &mut logits, mask, OneByOne);
                match best_legal(&logits, mask) {
                    Some(a) if a != A_END && j.g.apply_index(0, a).is_ok() => j.steps -= 1,
                    _ => j.value = Some(out.value), // it would end the turn here, or can do nothing more
                }
            }
            evals += xs.len();
        }
    }
}

/// The action in the overlay's terms: indices into the snapshot's lists, and the cards involved.
fn describe(b: &Built, g: &Game, a: usize) -> Value {
    let pl = &g.players[0];
    let card = |c: hsbg_engine::cards::CardId| hsbg_engine::cards::db().get(c).id.clone();
    let ix = |v: &[usize], i: usize| v.get(i).copied().unwrap_or(i);
    let twin = |i: usize| nth(pl.board.iter().map(|m| m.card), i);
    match Action::decode(a) {
        Some(Action::EndTurn) => json!({"kind": "end"}),
        Some(Action::Refresh) => json!({"kind": "refresh"}),
        Some(Action::Freeze) => json!({"kind": "freeze"}),
        Some(Action::Upgrade) => json!({"kind": "upgrade"}),
        Some(Action::HeroPower(s)) => json!({"kind": "power", "card": pl.powers.get(s).map(|h| card(h.card))}),
        Some(Action::DarkGift) => json!({"kind": "gift"}),
        Some(Action::Cancel) => json!({"kind": "cancel"}),
        Some(Action::Buy(i)) => json!({"kind": "buy", "i": ix(&b.shop_ix, i), "card": pl.shop.get(i).map(|s| card(s.item.card()))}),
        Some(Action::Sell(i)) => json!({"kind": "sell", "i": ix(&b.board_ix, i), "card": pl.board.get(i).map(|m| card(m.card)), "twin": twin(i)}),
        Some(Action::Activate(i)) => json!({"kind": "activate", "i": ix(&b.board_ix, i), "card": pl.board.get(i).map(|m| card(m.card)), "twin": twin(i)}),
        Some(Action::Choose(i)) => match pl.pending.last() {
            Some(Pending::Timewarp { options, .. }) if i == options.len() => json!({"kind": "leave"}),
            Some(Pending::Timewarp { options, .. }) => json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(x.0.card()))}),
            Some(Pending::Discover { options, .. }) => json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(x.card()))}),
            Some(Pending::HeroPowerChoice { options, .. } | Pending::Trinket { options, .. }) => {
                json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(*x))})
            }
            Some(Pending::Quest { options, .. }) => json!({"kind": "choose", "i": i, "card": options.get(i).map(|x| card(x.0))}),
            // The second minion of a Hero Power that takes two.
            Some(Pending::Target { options, cont: Continuation::Followup { card: c, .. } }) => {
                json!({"kind": "power", "card": card(*c), "on": options.get(i).and_then(|&eid| place(b, g, eid))})
            }
            _ => json!({"kind": "choose", "i": i}),
        },
        Some(Action::Play { hand, pos }) => {
            let spell = pl.hand.get(hand).is_some_and(|h| !matches!(h.item, Item::Minion(_)));
            json!({"kind": "play", "i": ix(&b.hand_ix, hand), "card": pl.hand.get(hand).map(|h| card(h.item.card())),
                   "pos": if spell { Value::Null } else { json!(b.board_ix.get(pos).copied().unwrap_or(b.board_len)) }})
        }
        Some(Action::Magnetize { hand, board }) => json!({"kind": "magnetize", "i": ix(&b.hand_ix, hand),
            "card": pl.hand.get(hand).map(|h| card(h.item.card())), "j": ix(&b.board_ix, board),
            "target": pl.board.get(board).map(|m| card(m.card)), "twin": twin(board)}),
        Some(Action::Move { from, to }) => json!({"kind": "move", "i": ix(&b.board_ix, from), "to": ix(&b.board_ix, to),
            "card": pl.board.get(from).map(|m| card(m.card))}),
        None => json!({"kind": "?"}),
    }
}

/// What to answer when `action` asks for a target (a spell, a Battlecry, a Hero Power) or a mode
/// (Choose One), which the log never shows: the client only sends the finished action. `on` is the
/// target in the snapshot's terms, `twin` as `nth` has it; `mode`
/// the option; `pos` null when any place will do.
fn aim(net: &Net, b: &Built, g: &Game, action: usize, budget: &Budget) -> Value {
    let mut out = json!({});
    if let Some(Action::Play { hand, .. }) = Action::decode(action)
        && !place_matters(g, hand)
    {
        out["pos"] = Value::Null;
    }
    let mut c = g.clone();
    c.rng = Rng::new(mix(budget.seed, action as u64));
    if c.apply_index(0, action).is_err() {
        return out;
    }
    for _ in 0..2 {
        let options = match c.players[0].pending.last() {
            Some(Pending::Target { options, .. }) if out.get("on").is_none() => Some(options.clone()),
            Some(Pending::ChooseOne { .. }) => None,
            _ => break, // a second target is advised once the first is clicked
        };
        let Some(found) = search(net, &c, budget, budget.ms / 4) else { break };
        let a = found.cands[found.best].action;
        let i = a.saturating_sub(A_CHOOSE);
        match options {
            None => out["mode"] = json!(i),
            Some(o) => {
                if let Some(t) = o.get(i).and_then(|&eid| place(b, g, eid)) {
                    out["on"] = t;
                }
            }
        }
        if c.apply_index(0, a).is_err() {
            break;
        }
    }
    out
}

/// Whether it matters where a minion from hand is played (what it does to its neighbours). The board
/// is ordered before each fight in training, so the network's place for a card means nothing else.
fn place_matters(g: &Game, hand: usize) -> bool {
    let mut seen = None;
    for pos in 0..=g.players[0].board.len().min(N_BOARD - 1) {
        let mut c = g.clone();
        if c.apply(0, Action::Play { hand, pos }).is_err() {
            continue;
        }
        let mut now: Vec<_> = c.players[0].board.iter().map(|m| (m.card.0, m.atk, m.hp, m.kw)).collect();
        now.sort_unstable_by_key(|x| (x.0, x.1, x.2, x.3.0));
        match &seen {
            None => seen = Some(now),
            Some(x) if *x != now => return true,
            _ => {}
        }
    }
    false
}

/// Which of the cards of one name (golden or not) the `i`th is, from the left, and how many there
/// are: [2, 3]; null when it is the only one.
fn nth(cards: impl Iterator<Item = hsbg_engine::cards::CardId>, i: usize) -> Value {
    let name: Vec<_> = cards.map(|c| hsbg_engine::cards::db().normal_of(c)).collect();
    let same: Vec<usize> = (0..name.len()).filter(|&k| name.get(i) == Some(&name[k])).collect();
    match same.iter().position(|&k| k == i) {
        Some(k) if same.len() > 1 => json!([k + 1, same.len()]),
        _ => Value::Null,
    }
}

/// Where a card of the snapshot is: its list, its index there and its card id.
fn place(b: &Built, g: &Game, eid: u32) -> Option<Value> {
    let pl = &g.players[0];
    let find = |zone: &str, ix: &[usize], all: Vec<(u32, hsbg_engine::cards::CardId)>| {
        let k = all.iter().position(|x| x.0 == eid)?;
        let id = &hsbg_engine::cards::db().get(all[k].1).id;
        let twin = nth(all.iter().map(|x| x.1), k);
        Some(json!({"zone": zone, "i": ix.get(k).copied().unwrap_or(k), "card": id, "twin": twin}))
    };
    find("board", &b.board_ix, pl.board.iter().map(|m| (m.eid, m.card)).collect())
        .or_else(|| find("shop", &b.shop_ix, pl.shop.iter().map(|s| (s.sid, s.item.card())).collect()))
        .or_else(|| find("hand", &b.hand_ix, pl.hand.iter().map(|h| (h.hid, h.item.card())).collect()))
}

/// A search's outcome: the candidates it looked at and which is best.
struct Found {
    root: crate::net::Output,
    cands: Vec<Cand>,
    best: usize,
    evals: usize,
    rounds: usize,
    /// ln of the policy's normaliser over the legal actions.
    z: f32,
}

/// The best action of seat 0 in `g` within `ms`; None when nothing is legal.
fn search(net: &Net, g: &Game, budget: &Budget, ms: u64) -> Option<Found> {
    let t0 = Instant::now();
    let mut mask = legal(g);
    spare_life(g, &mut mask);
    let o = observe(g, 0);
    let mut root = net.forward(&[Input { floats: &o.floats, cards: &o.cards, legal: Some(&mask) }], true).remove(0);
    lean(&budget.tactics, g, 0, budget.seed, &mut root.logits, &mask, OneByOne);
    let mut evals = 1;
    let mut order: Vec<usize> = (0..mask.len()).filter(|&a| mask[a]).collect();
    if mask[A_FREEZE] && order.len() > 1 {
        evals += 1;
        if refreshes_next(net, g) {
            order.retain(|&a| a != A_FREEZE);
        }
    }
    if order.is_empty() {
        return None;
    }
    order.sort_by(|&a, &b| root.logits[b].total_cmp(&root.logits[a]));
    let mx = order.iter().map(|&a| root.logits[a]).fold(f32::NEG_INFINITY, f32::max);
    let z = mx + order.iter().map(|&a| (root.logits[a] - mx).exp()).sum::<f32>().ln();
    let mut cands: Vec<Cand> = order
        .iter()
        .take(budget.width)
        .map(|&a| Cand { action: a, logit: root.logits[a], q: root.value, n: 0, depth: 0 })
        .collect();
    let score = |c: &Cand| c.logit + C_Q * c.q;
    let mut alive: Vec<usize> = (0..cands.len()).collect();
    let mut rounds = 0;
    let mut per_eval = 0.0f64; // seconds per evaluation, measured
    if cands.len() > 1 {
        for (r, &(keep, copies, depth)) in ROUNDS.iter().enumerate() {
            alive.sort_by(|&x, &y| score(&cands[y]).total_cmp(&score(&cands[x])));
            alive.truncate(keep.min(budget.width).max(2));
            let ahead = if alive.len() < 2 { f32::INFINITY } else { score(&cands[alive[0]]) - score(&cands[alive[1]]) };
            if ahead > if r == 0 { SURE } else { AHEAD } {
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
            if r > 0 && t0.elapsed().as_secs_f64() + cost > ms as f64 / 1000.0 {
                break;
            }
            let t = Instant::now();
            let n = run(net, &mut jobs);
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
    Some(Found { root, cands, best, evals, rounds, z })
}

pub fn advise(net: &Net, b: &Built, budget: &Budget) -> Value {
    let t0 = Instant::now();
    let g = &b.game;
    let Some(Found { root, cands, best, evals, rounds, z }) = search(net, g, budget, budget.ms) else {
        return json!({"error": "nothing to do"});
    };
    let prior = |a: usize| (root.logits[a] - z).exp();
    let score = |c: &Cand| c.logit + C_Q * c.q;
    let ba = cands[best].action;
    // Before ending the turn: the board order (its own time, outside the budget).
    let moves = if ba == A_END { order_board(&mut g.clone(), 0, budget.fights, budget.seed, OneByOne) } else { vec![] };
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
    let mut first = show(&cands[best]);
    if let Value::Object(x) = aim(net, b, g, ba, budget) {
        x.into_iter().for_each(|(k, v)| first[k] = v);
    }
    json!({"best": first, "cands": ranked.iter().map(|c| show(c)).collect::<Vec<_>>(),
           "value": root.value, "places": root.places, "evals": evals, "rounds": rounds,
           "ms": t0.elapsed().as_secs_f64() * 1000.0, "order": order_out,
           "unknown": b.unknown, "unmatched": b.unmatched})
}

#[cfg(test)]
mod tests {
    use super::*;
    use hsbg_engine::actions::{A_BUY, A_UPGRADE};
    use hsbg_engine::cards::db;

    /// Turn 6, Tavern Tier 4, `gold` Gold after a loss (or a win), these cards in the Tavern, in hand
    /// and on the board.
    fn state(gold: i32, result: &str, shop: &[&str], hand: &[&str], board: &[&str]) -> Game {
        let cards = |ids: &[&str]| -> Vec<Value> {
            let spell = |c: &str| db().find(c).is_some_and(|c| db().get(c).kind == hsbg_engine::cards::CardKind::TavernSpell);
            ids.iter().map(|c| json!({"card": c, "atk": 3, "hp": 3, "tier": 1, "cost": 3, "spell": spell(c)})).collect()
        };
        let s = json!({"turn": 6, "gold": gold, "tribes": ["DEMON", "MECHANICAL"], "result": result, "upgrade": 8, "refresh": 1,
                       "shop": cards(shop), "hand": cards(hand), "opponents": [],
                       "me": {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": cards(board), "player": {}}});
        crate::recruit::build(&serde_json::from_value(s).unwrap(), 1).unwrap().game
    }

    /// What tactics.rs adds to the action, with these weights.
    fn added(g: &Game, t: Tactics, a: usize) -> f32 {
        let mut l = vec![0.0; hsbg_engine::actions::N_ACTIONS];
        lean(&t, g, 0, 1, &mut l, &choices(g, 0), OneByOne);
        l[a]
    }

    #[test]
    fn a_minion_that_pays_for_itself() {
        let (shell, plain) = ("BG24_018", "BGS_004");
        let t = Tactics { gold: 1.0, hand: 1.0, ..Default::default() };
        let buy = |g: &Game, i: usize| added(g, t, A_BUY + i);
        let g = state(3, "L", &[plain, shell], &[], &[plain]);
        assert_eq!((buy(&g, 0), buy(&g, 1)), (0.0, 2.0));
        assert_eq!(buy(&state(3, "W", &[plain, shell], &[], &[plain]), 1), 0.0, "sells for 1 after a win");
        assert_eq!(buy(&state(3, "L", &[plain, shell], &[], &[plain; 7]), 1), 0.0, "no room to play it");
        // More in hand than there is room for: the first is played to be sold.
        let play = hsbg_engine::actions::A_PLAY;
        let others = ["BG26_146", "BG24_003", "BG26_802", "BG35_883", "BG32_820", "BG37_051", "BG33_825"];
        let hand = |n: usize| added(&state(0, "W", &[], &[plain, "BGS_018"], &others[..n]), t, play);
        assert_eq!((hand(5), hand(6), hand(7)), (0.0, 1.0, 0.0));
    }

    #[test]
    fn the_pace_of_the_tavern_tier() {
        let t = Tactics { level: 6.0, refresh: 2.0, ..Default::default() };
        let mut g = state(9, "W", &["BGS_004"], &[], &[]);
        assert_eq!((added(&g, t, A_UPGRADE), added(&g, t, A_REFRESH)), (0.0, 2.0), "tier 4 on turn 6: in time");
        g.players[0].tier = 3;
        assert_eq!(added(&g, t, A_UPGRADE), 6.0);
        g.players[0].gold = 0;
        assert_eq!((added(&g, t, A_UPGRADE), added(&g, t, A_REFRESH)), (0.0, 0.0), "nothing to pay with");
    }

    #[test]
    fn gold_for_health() {
        let t = Tactics { gold: 1.0, ..Default::default() };
        let mut g = state(0, "W", &["BG28_571"], &[], &["BGS_004"]); // 3 Health for 1 Gold
        let buy = |g: &Game| added(g, t, A_BUY);
        assert_eq!(buy(&g), 1.0);
        (g.players[0].health, g.players[0].armor) = (8, 0);
        assert!((buy(&g) - 1.0 / 3.0).abs() < 1e-6, "5 left of the 15 that make it safe");
        g.players[0].health = 3;
        assert!(!legal(&g)[A_BUY], "the game refuses what would kill us");
    }

    #[test]
    fn a_demon_beside_wrath_weaver_does_not_kill_us() {
        let play = hsbg_engine::actions::A_PLAY;
        let mut g = state(0, "W", &[], &["BG21_029"], &["BGS_004"]);
        let left = |g: &Game| {
            let mut m = legal(g);
            spare_life(g, &mut m);
            m[play]
        };
        (g.players[0].health, g.players[0].armor) = (2, 0);
        assert!(left(&g));
        g.players[0].health = 1;
        assert!(legal(&g)[play] && !left(&g), "it would kill us");
    }

    #[test]
    fn a_frozen_tavern_is_not_unfrozen() {
        let mut g = state(3, "L", &["BGS_004", "BG24_018"], &[], &["BGS_004"]);
        assert!(choices(&g, 0)[A_FREEZE]);
        g.apply_index(0, A_FREEZE).unwrap();
        assert!(g.legal_mask(0)[A_FREEZE] && !choices(&g, 0)[A_FREEZE]);
        g.players[0].shop[1].frozen = false; // a card added since
        assert!(choices(&g, 0)[A_FREEZE]);
    }

    #[test]
    fn a_place_is_said_only_when_it_matters() {
        let adjacent = db().iter().find(|d| {
            d.text.starts_with("Battlecry: Give adjacent minions") && d.normal.is_none() && hsbg_engine::script::implemented(d.cid)
        });
        let g = state(3, "L", &[], &["BGS_004"], &["BGS_004", "BG24_018"]);
        assert!(!place_matters(&g, 0));
        if let Some(d) = adjacent {
            let g = state(3, "L", &[], &[d.id.as_str()], &["BGS_004", "BG24_018", "BG26_146"]);
            assert!(place_matters(&g, 0), "{}", d.name);
        }
    }
}
