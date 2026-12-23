//! What a few candidate moves are worth, worked out in the engine and added to the policy's logits
//! like a comp's bias (comp.rs): the network can still prefer something else. They are things its
//! input does not show or it has not learnt: the Gold a card leaves behind, and how much stronger the
//! board fights with a buff on one minion or another. Shared by bgsim and ai/arena, where they were
//! measured (ai/README.md): a rule of thumb that lost places there, or changed nothing on real boards,
//! is not here.

use hsbg_engine::Game;
use hsbg_engine::actions::{A_BUY, A_CHOOSE, A_PLAY, A_REFRESH, Action, N_BOARD, N_POS};
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Item, Minion, Pending, Player};

use crate::comp::Comp;

/// The weights, in logits; 0 leaves that part out.
#[derive(Clone, Copy, Debug, Default)]
pub struct Tactics {
    /// Per Gold a card of the tavern leaves over: a minion bought, played and sold at once, a spell
    /// bought and cast. Less of it the less life is left, when it costs Health (`SAFE`).
    pub gold: f32,
    /// Per Gold the weakest minion in hand leaves over, played and sold while there is room, when the
    /// hand has more of them than the board has places.
    pub hand: f32,
    /// Per unit of strength between the targets of a buff (`grown`).
    pub target: f32,
    /// Against spending a saved free Refresh with no Gold to buy what it shows.
    pub save: f32,
}

#[allow(dead_code)] // the overlay's; the arena sets its own
impl Tactics {
    /// What the overlay plays with.
    pub const LIVE: Tactics = Tactics { gold: 8.0, hand: 2.0, target: 100.0, save: 3.0 };

    /// LIVE, with the weights `v` names in place of its own.
    pub fn from_json(v: &serde_json::Value) -> Tactics {
        let w = |k: &str, live: f32| v[k].as_f64().map_or(live, |x| x as f32);
        let l = Tactics::LIVE;
        Tactics {
            gold: w("gold", l.gold),
            hand: w("hand", l.hand),
            target: w("target", l.target),
            save: w("save", l.save),
        }
    }
}

/// How many of the opponents' boards a board is measured against.
const FOES: usize = 3;
/// Each at the strength that makes an even fight, times these. The boards seen are turns old: at
/// their own strength most fights are won or lost whatever the move.
const SCALES: [f32; 5] = [0.6, 0.8, 1.0, 1.25, 1.65];
/// Fights against each of them.
const ROLLS: u64 = 2;

fn mix(a: u64, b: u64) -> u64 {
    let mut z = a ^ b.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    z = (z ^ z >> 30).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ z >> 27).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ z >> 31
}

/// The opponents' boards seat `p` has seen last, each at several strengths about its own.
struct Foes(Vec<(Vec<Minion>, u8)>);

impl Foes {
    fn of(g: &Game, p: usize, seed: u64) -> Foes {
        let mut seen: Vec<(u32, usize)> = (0..g.players.len())
            .filter(|&q| q != p && g.players[q].alive)
            .map(|q| (g.known_board(p, q).1, q))
            .filter(|&(turn, q)| turn > 0 && !g.known_board(p, q).0.is_empty())
            .collect();
        seen.sort_by(|a, b| b.cmp(a));
        let mut out = vec![];
        for &(_, q) in seen.iter().take(FOES) {
            let at = |k: f32| {
                let mut b = g.known_board(p, q).0.to_vec();
                for m in &mut b {
                    m.atk = (m.atk as f32 * k).round().max(1.0) as i32;
                    m.hp = (m.hp as f32 * k).round().max(1.0) as i32;
                    m.max_hp = m.hp;
                }
                (b, g.players[q].tier)
            };
            // Up while the board wins, down while it loses, by smaller and smaller steps.
            let (mut k, mut step) = (1.0f32, 4.0f32);
            for i in 0..9 {
                let won = fight(g, p, &at(k), mix(seed, i));
                k = (k * step.powf(2.0 * won - 1.0)).clamp(0.05, 200.0);
                step = step.powf(0.7);
            }
            out.extend(SCALES.map(|x| at(k * x)));
        }
        Foes(out)
    }

    /// The share of the fights seat `p`'s board wins against them (a tie is half): 0 to 1.
    fn strength(&self, g: &Game, p: usize, seed: u64) -> f32 {
        let fights = self.0.iter().flat_map(|b| (0..ROLLS).map(move |_| b));
        let won: f32 = fights.enumerate().map(|(i, foe)| fight(g, p, foe, mix(seed, i as u64))).sum();
        won / (self.0.len() as u64 * ROLLS).max(1) as f32
    }
}

/// One fight of seat `p`'s board: 1 won, 0 lost, a half tied.
fn fight(g: &Game, p: usize, foe: &(Vec<Minion>, u8), seed: u64) -> f32 {
    let mut x = g.clone();
    x.rng = Rng::new(seed);
    match x.simulate_combat(p, None, Some(foe.clone())).winner {
        0 => 1.0,
        2 => 0.5,
        _ => 0.0,
    }
}

/// Seat `p`'s board of `now` with the stats it gained since `was` raised to a quarter of the whole
/// board's: one buff hardly ever turns a fight, a turn's worth of them on the same minion does.
fn grown(was: &Game, mut now: Game, p: usize) -> Game {
    let old = &was.players[p].board;
    let sum = |b: &[Minion]| b.iter().map(|m| (m.atk + m.hp) as f32).sum::<f32>();
    let (all, gain) = (sum(old), sum(&now.players[p].board) - sum(old));
    if gain > 0.0 && gain < all / 4.0 && now.players[p].board.len() == old.len() {
        let k = all / 4.0 / gain;
        for m in &mut now.players[p].board {
            if let Some(o) = old.iter().find(|o| o.eid == m.eid) {
                m.atk = o.atk + ((m.atk - o.atk) as f32 * k) as i32;
                m.hp = o.hp + ((m.hp - o.hp) as f32 * k) as i32;
                m.max_hp = m.max_hp.max(m.hp);
            }
        }
    }
    now
}

/// Answers what playing a card asks, with the first option.
fn settle(g: &mut Game, p: usize) -> bool {
    for _ in 0..3 {
        if g.players[p].pending.is_empty() {
            return true;
        }
        if g.apply(p, Action::Choose(0)).is_err() {
            return false;
        }
    }
    g.players[p].pending.is_empty()
}

/// Health and Armor at which paying with them is no matter; below it Gold for Health counts in
/// proportion to what is left.
const SAFE: f32 = 15.0;

/// Gold gained by buying (`shop`) or playing (`hand`) a minion and selling it at once, or by casting
/// a spell, the board as good as before and no price raised (a "next one is free" used up), times
/// how well the life it costs can be spared; None when it cannot be done.
fn gain(g: &Game, p: usize, shop: Option<usize>, hand: usize) -> Option<f32> {
    let before = &g.players[p];
    let mut c = g.clone();
    if let Some(i) = shop {
        c.apply(p, Action::Buy(i)).ok()?;
        if c.players[p].hand.len() != before.hand.len() + 1 {
            return None;
        }
    }
    let minion = matches!(c.players[p].hand.get(hand)?.item, Item::Minion(_));
    let pos = if minion { before.board.len() } else { 0 };
    c.apply(p, Action::Play { hand, pos }).ok()?;
    if !settle(&mut c, p) {
        return None;
    }
    if minion {
        let old = |e: u32| before.board.iter().any(|m| m.eid == e);
        let at = c.players[p].board.iter().position(|m| !old(m.eid))?;
        c.apply(p, Action::Sell(at)).ok()?;
    }
    let now = &c.players[p];
    let kept = before.board.iter().all(|m| now.board.iter().any(|x| x.eid == m.eid && x.atk >= m.atk && x.hp >= m.hp));
    let price = |g: &Game, skip: Option<usize>| -> Vec<i32> {
        let cards = (0..g.players[p].shop.len()).filter(|&k| Some(k) != skip).map(|k| g.slot_price(p, k).map_or(0, |x| x.0));
        cards.chain([g.refresh_price(p), g.upgrade_price(p)]).collect()
    };
    let (was, is) = (price(g, shop), price(&c, None));
    let dearer = was.len() == is.len() && is.iter().zip(&was).any(|(a, b)| a > b);
    let life = |x: &Player| (x.health + x.armor) as f32;
    let spared = if life(now) < life(before) { (life(now) / SAFE).clamp(0.0, 1.0) } else { 1.0 };
    (kept && !dearer).then(|| (now.gold - before.gold) as f32 * spared)
}

/// Adds what the moves are worth to the legal actions' `logits`. `comp`: what the seat plays by (its
/// cards are not to spare).
pub fn lean(t: &Tactics, g: &Game, p: usize, comp: Option<&Comp>, seed: u64, logits: &mut [f32], legal: &[bool]) {
    let pl = &g.players[p];
    match pl.pending.last() {
        Some(Pending::Target { options, .. }) if t.target != 0.0 => {
            let own: Vec<usize> = (0..options.len())
                .filter(|&i| legal.get(A_CHOOSE + i).copied().unwrap_or(false) && pl.board.iter().any(|m| m.eid == options[i]))
                .collect();
            let foes = if own.len() > 1 { Foes::of(g, p, seed) } else { Foes(vec![]) };
            if foes.0.is_empty() {
                return;
            }
            let s: Vec<f32> = own
                .iter()
                .map(|&i| {
                    let mut c = g.clone();
                    if c.apply(p, Action::Choose(i)).is_err() { 0.0 } else { foes.strength(&grown(g, c, p), p, seed) }
                })
                .collect();
            let mean = s.iter().sum::<f32>() / s.len() as f32;
            own.iter().zip(&s).for_each(|(&i, x)| logits[A_CHOOSE + i] += t.target * (x - mean));
        }
        Some(_) => {}
        None => recruit(t, g, p, comp, logits, legal),
    }
}

fn recruit(t: &Tactics, g: &Game, p: usize, comp: Option<&Comp>, logits: &mut [f32], legal: &[bool]) {
    let pl = &g.players[p];
    let room = N_BOARD - pl.board.len().min(N_BOARD);
    let spare = |m: &Minion| comp.is_none_or(|c| c.worth(m.card, g.turn) <= 0.0);
    let in_hand: Vec<usize> = (0..pl.hand.len()).filter(|&i| matches!(pl.hand[i].item, Item::Minion(_))).collect();
    let plays = |i: usize| A_PLAY + i * N_POS..A_PLAY + (i + 1) * N_POS;
    if t.gold != 0.0 {
        for i in (0..pl.shop.len()).filter(|&i| legal[A_BUY + i] && (room > 0 || !matches!(pl.shop[i].item, Item::Minion(_)))) {
            if let Some(n) = gain(g, p, Some(i), pl.hand.len()).filter(|&n| n > 0.0) {
                logits[A_BUY + i] += t.gold * n;
            }
        }
    }
    if t.hand != 0.0 && room > 0 && in_hand.len() > room {
        let size = |i: &usize| pl.hand[*i].item.as_minion().map_or(i32::MAX, |m| m.atk + m.hp);
        let weakest = in_hand.iter().copied().filter(|&i| pl.hand[i].item.as_minion().is_some_and(&spare)).min_by_key(size);
        if let Some((i, n)) = weakest.and_then(|i| Some((i, gain(g, p, None, i).filter(|&n| n > 0.0)?))) {
            plays(i).filter(|&a| legal[a]).for_each(|a| logits[a] += t.hand * n);
        }
    }
    if t.save != 0.0 && legal[A_REFRESH] && pl.free_refreshes > 0 && pl.gold < 1 {
        logits[A_REFRESH] -= t.save;
    }
}
