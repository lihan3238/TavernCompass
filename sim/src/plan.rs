//! The plan: where this game can go from here, from the network's own play.
//!
//! Rollouts from the recruit snapshot (recruit.rs) to the end of the game: our seat plays the
//! network's policy as it learnt it (sampled at a low temperature, with what tactics.rs adds, no search), the others the engine's bot from
//! what the snapshot knows of them. Each thread plays some of them side by side, its network calls
//! batched, and takes up the next when one is over. A rollout the time budget stops before our seat
//! is out takes the value head's placement distribution at that point.
//!
//! The answer: the placement distribution, and what the rollouts that place well end with: each
//! card's share of their final boards (pool minions, golden counted as normal), whether we own it
//! now, its tier; the core cards among them; the main tribes; and the turn by which their boards
//! held their core cards.
//! Deterministic given the seed while the time budget is not reached.

use std::sync::Mutex;
use std::time::Instant;

use hsbg_engine::{Game, guard};
use hsbg_engine::actions::{A_END, Action, N_ACTIONS};
use hsbg_engine::bot;
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::rng::Rng;
use hsbg_engine::state::Item;
use hsbg_engine::types::Races;
use serde_json::{Value, json};

use crate::advise::{legal, mix};
use crate::comp::{Comp, observe};
use crate::net::{Input, Net, threads};
use crate::recruit::Built;
use crate::tactics::{OneByOne, TRAINED, lean, order_board};

pub struct Budget {
    pub ms: u64,
    pub rollouts: usize,
    pub seed: u64,
    /// The comp the player follows: our seat's policy is biased toward it (comp.rs).
    pub comp: Option<Comp>,
}

/// Softmax temperature of our seat's policy.
const TEMP: f32 = 0.25;

/// Rollouts a thread plays at a time.
const SIDE_BY_SIDE: usize = 4;

/// Our actions in one turn: past this the turn only ends (a policy can loop on free actions).
const MAX_ACTS: u32 = 30;

/// Cards with at least this share of the good final boards are listed.
const MIN_SHARE: f32 = 0.1;

/// Core cards: those on half the good final boards, or failing three such, the three commonest
/// on a quarter of them; at most seven.
const CORE_SHARE: f32 = 0.5;
const CORE_MIN: usize = 3;
const CORE_LOW: f32 = 0.25;

struct Roll {
    g: Game,
    rng: Rng,
    acts: (u32, u32),
    /// The value head's placement distribution at our last decision.
    places: [f32; 8],
    /// Our board (base card ids) at the end of each of our turns.
    boards: Vec<(u32, Vec<CardId>)>,
    /// The placement once our seat is out or the game is over.
    end: Option<u8>,
}

/// The card a board holds, golden counted as the normal one.
fn base(c: CardId) -> CardId {
    db().get(c).normal.unwrap_or(c)
}

fn is_pool_minion(c: CardId) -> bool {
    let d = db().get(c);
    d.kind == CardKind::Minion && (d.pools.minion || d.pools.tier7)
}

/// This turn's pairs with the opponent the snapshot names (the built game has none yet, and the
/// engine would draw them): us against the next opponent (or the ghost), the rest at random.
pub fn pair_now(g: &mut Game, rng: &mut Rng) {
    let me = &g.players[0];
    let first = match (me.next_opponent, me.next_is_ghost) {
        (Some(k), _) if g.players[k].alive => (0, Some(k)),
        (_, true) => (0, None),
        _ => return,
    };
    let mut rest: Vec<usize> = (1..g.players.len()).filter(|&p| g.players[p].alive && Some(p) != first.1).collect();
    rng.shuffle(&mut rest);
    let mut pairs = vec![first];
    for two in rest.chunks(2) {
        pairs.push((two[0], two.get(1).copied()));
    }
    for &(a, b) in &pairs {
        g.players[a].next_opponent = b;
        g.players[a].next_is_ghost = b.is_none();
        if let Some(b) = b {
            g.players[b].next_opponent = Some(a);
        }
    }
    g.pairs = pairs;
}

/// The others as they likely are now. The snapshot has their boards as we last fought them,
/// turns ago or never, and no Gold or Tavern this turn: against those our seat placed far better
/// than it did (a game at 15 Health that ended 8th the next turn had 69% in the top four). So each
/// recruits, as the bot would, the turns since we saw its board, with those turns' Gold, its tier
/// rising evenly from 1 on turn 1 to the leaderboard's now and the upgrades paid out of that Gold;
/// then it has this turn's Gold and a Tavern.
fn catch_up(g: &mut Game) {
    let turn = g.turn;
    let cfg = &g.cfg;
    let gold: Vec<i32> = (0..=turn as i32).map(|t| (cfg.start_gold + cfg.gold_increment * (t - 1)).min(cfg.gold_refill_cap)).collect();
    let (costs, discount) = (cfg.upgrade_costs, cfg.upgrade_discount_per_turn);
    for k in 1..g.players.len() {
        if !g.players[k].alive {
            continue;
        }
        let seen = g.players[0].scouted.get(k).map_or(0, |s| s.turn).min(turn);
        let now = g.players[k].tier;
        let span = turn.saturating_sub(1).max(1);
        let tier_at = |t: u32| 1 + ((now as u32 - 1) * t.saturating_sub(1) + span / 2) / span;
        g.players[k].tier = tier_at(seen).min(now as u32) as u8;
        g.players[k].upgrade_cost = 999; // no upgrades but those paid below
        let mut last_up = seen.max(1);
        for t in seen + 1..turn {
            let mut money = gold[t as usize];
            while (g.players[k].tier as u32) < tier_at(t) {
                let tier = g.players[k].tier as usize;
                money -= (costs[(tier - 1).min(5)] - discount * (t - last_up) as i32).max(0);
                g.players[k].tier += 1;
                last_up = t;
            }
            let price = g.refresh_price(k);
            let pl = &mut g.players[k];
            (pl.ended_turn, pl.actions_this_turn, pl.gold) = (false, 0, money.max(0) + price);
            let _ = g.apply(k, Action::Refresh);
            bot::play_turn(g, k);
        }
        let price = g.refresh_price(k);
        let pl = &mut g.players[k];
        (pl.tier, pl.ended_turn, pl.actions_this_turn, pl.gold) = (now, false, 0, gold[turn as usize] + price);
        pl.upgrade_cost = costs.get(now as usize - 1).copied().unwrap_or(999);
        let _ = g.apply(k, Action::Refresh);
    }
}

/// The other seats act until ours must, or our seat is out, or the game is over.
fn advance(r: &mut Roll) {
    let g = &mut r.g;
    for _ in 0..10_000 {
        if g.is_over() || !g.players[0].alive {
            break;
        }
        let mut progressed = false;
        for p in 1..g.players.len() {
            if g.needs_action(p) {
                progressed |= bot::play_turn(g, p);
            }
        }
        if !progressed {
            break;
        }
    }
    if !g.players[0].alive || g.is_over() {
        r.end = Some(g.players[0].placement.clamp(1, 8));
    }
}

/// Plays the others on to our next decision; false when there is none.
fn on(r: &mut Roll) -> bool {
    if r.end.is_none() {
        advance(r);
    }
    r.end.is_none() && r.g.needs_action(0)
}

/// A sample from softmax(logits / temp) over the legal actions.
fn sample(logits: &[f32], mask: &[bool], temp: f32, rng: &mut Rng) -> Option<usize> {
    let legal: Vec<usize> = (0..mask.len()).filter(|&a| mask[a]).collect();
    let mx = legal.iter().map(|&a| logits[a]).fold(f32::NEG_INFINITY, f32::max);
    let w: Vec<f64> = legal.iter().map(|&a| (((logits[a] - mx) / temp.max(1e-3)) as f64).exp()).collect();
    let mut u = (rng.next_u64() >> 11) as f64 / (1u64 << 53) as f64 * w.iter().sum::<f64>();
    for (k, &a) in legal.iter().enumerate() {
        u -= w[k];
        if u <= 0.0 {
            return Some(a);
        }
    }
    legal.last().copied()
}

fn board_cards(g: &Game) -> Vec<CardId> {
    g.players[0].board.iter().map(|m| base(m.card)).collect()
}

/// Plays rollouts from `queue` to their ends, `SIDE_BY_SIDE` at a time: how many decisions the network was
/// asked, and whether the time ran out.
fn play(net: &Net, queue: &Mutex<std::slice::IterMut<Roll>>, budget: &Budget, t0: Instant) -> (usize, bool) {
    let (mut evals, mut rolls): (usize, Vec<&mut Roll>) = (0, vec![]);
    loop {
        rolls.retain_mut(|r| on(r));
        while rolls.len() < SIDE_BY_SIDE
            && let Some(r) = queue.lock().unwrap().next()
        {
            if on(r) {
                rolls.push(r);
            }
        }
        if rolls.is_empty() {
            return (evals, false);
        }
        let obs: Vec<_> = rolls.iter().map(|r| observe(&r.g, 0, budget.comp.as_ref())).collect();
        let masks: Vec<Vec<bool>> = rolls
            .iter()
            .map(|r| {
                let mut m = legal(&r.g);
                if r.acts.0 == r.g.turn && r.acts.1 >= MAX_ACTS && m[A_END] {
                    m = vec![false; N_ACTIONS];
                    m[A_END] = true;
                }
                m
            })
            .collect();
        let xs: Vec<Input> = obs.iter().zip(&masks).map(|(o, m)| Input { floats: &o.floats, cards: &o.cards, legal: Some(m) }).collect();
        let outs = net.here(&xs, true);
        evals += rolls.len();
        for ((r, mask), out) in rolls.iter_mut().zip(&masks).zip(outs) {
            r.places = out.places;
            let turn = r.g.turn;
            r.acts = if r.acts.0 == turn { (turn, r.acts.1 + 1) } else { (turn, 1) };
            let mut logits = out.logits;
            if let Some(c) = &budget.comp {
                c.bias(&r.g, 0, &mut logits, mask);
            }
            lean(&TRAINED, &r.g, 0, budget.comp.as_ref(), r.rng.next_u64(), &mut logits, mask, OneByOne);
            let a = sample(&logits, mask, TEMP, &mut r.rng).unwrap_or(A_END);
            if a == A_END {
                order_board(&mut r.g, 0, 8, r.rng.next_u64(), OneByOne);
                r.boards.push((turn, board_cards(&r.g)));
            }
            if r.g.apply_index(0, a).is_err() && r.g.apply_index(0, A_END).is_err() {
                r.end = Some(0); // nothing it can do: stopped where it is
            }
        }
        // Checked after a step, so that every rollout has the value head's estimate.
        if t0.elapsed().as_millis() as u64 > budget.ms {
            return (evals, true);
        }
    }
}

pub fn plan(net: &Net, b: &Built, budget: &Budget) -> Value {
    let t0 = Instant::now();
    let turn0 = b.game.turn;
    let k = budget.rollouts.clamp(1, 256);
    let mut rolls: Vec<Roll> = (0..k)
        .map(|i| {
            let mut g = b.game.clone();
            g.rng = Rng::new(mix(budget.seed, i as u64));
            let mut rng = Rng::new(mix(budget.seed ^ 0x504C_414E, i as u64));
            catch_up(&mut g);
            pair_now(&mut g, &mut rng);
            Roll { g, rng, acts: (0, 0), places: [0.0; 8], boards: vec![], end: None }
        })
        .collect();
    let queue = Mutex::new(rolls.iter_mut());
    let done: Vec<(usize, bool)> = std::thread::scope(|sc| {
        let work = || play(net, &queue, budget, t0);
        let others: Vec<_> = (1..threads().min(k)).map(|_| guard::spawn(sc, work)).collect();
        let first = work();
        others.into_iter().map(|h| h.join().expect("a thread of the plan panicked")).chain([first]).collect()
    });
    let (evals, timed_out) = (done.iter().map(|d| d.0).sum(), done.iter().any(|d| d.1));
    summary(b, &rolls, turn0, evals, timed_out, t0)
}

/// The placement distribution and what the good rollouts end with.
fn summary(b: &Built, rolls: &[Roll], turn0: u32, evals: usize, timed_out: bool, t0: Instant) -> Value {
    let k = rolls.len();
    // Each rollout's placement distribution: certain once it ended, else the value head's.
    let dist: Vec<[f32; 8]> = rolls
        .iter()
        .map(|r| match r.end {
            Some(p @ 1..=8) => {
                let mut d = [0.0; 8];
                d[p as usize - 1] = 1.0;
                d
            }
            _ => r.places,
        })
        .collect();
    let mut places = [0.0f32; 8];
    for d in &dist {
        (0..8).for_each(|i| places[i] += d[i] / k as f32);
    }
    // How much each rollout counts as a good one: its chance of the top four; when few get there,
    // the better half by expected placement.
    let mut w: Vec<f32> = dist.iter().map(|d| d[..4].iter().sum()).collect();
    if w.iter().sum::<f32>() < k as f32 / 4.0 {
        let expect = |d: &[f32; 8]| d.iter().enumerate().map(|(i, p)| (i + 1) as f32 * p).sum::<f32>();
        let mut order: Vec<usize> = (0..k).collect();
        order.sort_by(|&x, &y| expect(&dist[x]).total_cmp(&expect(&dist[y])));
        w = vec![0.0; k];
        order.iter().take(k.div_ceil(2)).for_each(|&i| w[i] = 1.0);
    }
    let total: f32 = w.iter().sum::<f32>().max(1e-6);
    let finals: Vec<&[CardId]> = rolls.iter().map(|r| r.boards.last().map_or(&[][..], |x| &x.1[..])).collect();

    // Cards by their share of the good final boards.
    let mut share: std::collections::BTreeMap<CardId, f32> = Default::default();
    for (i, board) in finals.iter().enumerate() {
        let mut seen: Vec<CardId> = board.iter().copied().filter(|&c| is_pool_minion(c)).collect();
        seen.sort();
        seen.dedup();
        for c in seen {
            *share.entry(c).or_default() += w[i] / total;
        }
    }
    let g = &b.game;
    let owned: Vec<CardId> = g.players[0]
        .board
        .iter()
        .map(|m| base(m.card))
        .chain(g.players[0].hand.iter().filter(|h| matches!(h.item, Item::Minion(_))).map(|h| base(h.item.card())))
        .collect();
    let mut cards: Vec<(CardId, f32)> = share.into_iter().filter(|e| e.1 >= MIN_SHARE).collect();
    cards.sort_by(|x, y| y.1.total_cmp(&x.1).then(x.0.cmp(&y.0)));
    let many = cards.iter().filter(|c| c.1 >= CORE_SHARE).count();
    let core: Vec<CardId> = cards.iter().take(many.clamp(CORE_MIN, 7)).filter(|c| c.1 >= CORE_LOW).map(|c| c.0).collect();

    // Tribes: the mean count on a good final board (Amalgams, of every tribe, left out).
    let mut tribes = [0.0f32; Races::NAMES.len()];
    for (i, board) in finals.iter().enumerate() {
        for &c in board.iter() {
            let r = db().get(c).races;
            if r == Races::ALL {
                continue;
            }
            for (t, x) in tribes.iter_mut().enumerate() {
                if r.0 >> t & 1 == 1 {
                    *x += w[i] / total;
                }
            }
        }
    }
    let mut tribe_list: Vec<(usize, f32)> = tribes.iter().copied().enumerate().filter(|t| t.1 >= 1.0).collect();
    tribe_list.sort_by(|x, y| y.1.total_cmp(&x.1));

    // The turn by which a good rollout's board held the core cards its final board has: the
    // weighted median over the good rollouts.
    let mut done: Vec<(u32, f32)> = vec![];
    for (i, r) in rolls.iter().enumerate().filter(|(i, _)| w[*i] > 0.0) {
        let want: Vec<CardId> = core.iter().copied().filter(|c| finals[i].contains(c)).collect();
        if want.is_empty() {
            continue;
        }
        if let Some((t, _)) = r.boards.iter().find(|(_, bd)| want.iter().all(|c| bd.contains(c))) {
            done.push((*t, w[i]));
        }
    }
    done.sort_by_key(|x| x.0);
    let half = done.iter().map(|x| x.1).sum::<f32>() / 2.0;
    let mut acc = 0.0;
    let complete = done.iter().find(|x| {
        acc += x.1;
        acc >= half
    });

    let id = |c: CardId| db().get(c).id.clone();
    json!({
        "n": k,
        "turn": turn0,
        "places": places,
        "good": w.iter().sum::<f32>(),
        "cards": cards.iter().map(|&(c, s)| json!({"card": id(c), "tier": db().get(c).tier, "share": s, "have": owned.contains(&c)}))
            .collect::<Vec<_>>(),
        "core": core.iter().map(|&c| id(c)).collect::<Vec<_>>(),
        "tribes": tribe_list.iter().map(|&(t, m)| json!([Races::NAMES[t], m])).collect::<Vec<_>>(),
        "complete": complete.map(|x| x.0),
        "ended": rolls.iter().filter(|r| matches!(r.end, Some(1..=8))).count(),
        "last_turn": rolls.iter().map(|r| r.g.turn).max(),
        "timed_out": timed_out,
        "evals": evals,
        "ms": t0.elapsed().as_secs_f64() * 1000.0,
        "unknown": b.unknown,
        "unmatched": b.unmatched,
    })
}
