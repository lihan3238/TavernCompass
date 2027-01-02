//! What a few candidate moves are worth, worked out in the engine and added to the policy's
//! logits: the network can still prefer something else. They are facts its input does not show: how much
//! stronger the board fights with a buff on one minion or another, and whom the next opponent was seen with. How to play
//! (when to go up, refresh, buy, play a card or keep it) is for the network to learn: a rule of thumb about that only helps
//! a network through its first rounds (`SCAFFOLD` in ai/tcai/lobbies.py). Shared by bgsim and ai/arena, where they were
//! measured (ai/experiments/tactics.md).

use hsbg_engine::Game;
use hsbg_engine::cards::db;
use hsbg_engine::actions::{A_BUY, A_CHOOSE, A_MOVE, A_PLAY, A_REFRESH, A_UPGRADE, Action, N_BOARD, N_POS};
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Item, Minion, Pending, Player};

use crate::view::tier_for;

/// The weights, in logits; 0 leaves that part out.
#[derive(Clone, Copy, Debug, Default)]
pub struct Tactics {
    /// Of the scaffold, as the next three and `save`: for going up a tier while below the pace of real players (view.rs `tier_for`).
    pub level: f32,
    /// For a Refresh.
    pub refresh: f32,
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
    /// For the one of Holmes's two minions that the next opponent was seen with (`guess`).
    pub guess: f32,
    /// How many times each fight of `target` is fought again: more tell the targets apart better.
    pub again: u32,
    /// `target`: the share of the board's stats a smaller buff is raised to (`grown`).
    pub raise: f32,
}

#[allow(dead_code)] // the overlay's; the arena sets its own
impl Tactics {
    /// What the overlay plays with.
    pub const LIVE: Tactics = Tactics { target: 1000.0, again: 11, raise: 0.12, ..TRAINED };
}

/// What the network learnt with (tcai.lobbies TACTICS): where it plays on by itself, in the look-ahead of the advice and
/// in the plan. Left alone it hardly tells one target from another: its first choice is the engine's in 27 of 100
/// (2026-12-26).
#[allow(dead_code)]
pub const TRAINED: Tactics = Tactics { level: 0.0, refresh: 0.0, gold: 0.0, hand: 0.0, save: 0.0, target: 100.0, guess: 30.0, again: 0, raise: 0.25 };

/// How many of the opponents' boards a board is measured against.
const FOES: usize = 3;
/// Each at the strength that makes an even fight, times these. The boards seen are turns old: at
/// their own strength most fights are won or lost whatever the move.
const SCALES: [f32; 5] = [0.6, 0.8, 1.0, 1.25, 1.65];
/// `SCALES` in the order they are fought: every target meets the first of them, the `FINAL` best the others too.
/// Over 1778 aims (2026-12-26) that takes a third off the time, and the target taken is behind the best one by
/// 0.0078 of `strength` where all fights of all targets make it 0.0070; any target is by 0.050.
const ORDER: [usize; 5] = [1, 3, 2, 0, 4];
const FIRST: usize = 3;
const FINAL: usize = 3;
/// See `Foes::strength`.
const SHARE: f32 = 0.87;

fn mix(a: u64, b: u64) -> u64 {
    let mut z = a ^ b.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    z = (z ^ z >> 30).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ z >> 27).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ z >> 31
}

/// How `lean` works through `n` pieces that do not depend on each other: what each comes to. `start` makes
/// what the pieces of one thread use one after another. One by one here; ai/arena spreads them over its
/// threads, where one buff on seven minions kept a whole round of games waiting.
pub trait Pieces: Copy {
    fn work<S>(self, n: usize, start: impl Fn() -> S + Sync + Send, piece: impl Fn(&mut S, usize) -> f32 + Sync + Send) -> Vec<f32>;
}

#[derive(Clone, Copy)]
#[allow(dead_code)] // bgsim's
pub struct OneByOne;

impl Pieces for OneByOne {
    fn work<S>(self, n: usize, start: impl Fn() -> S + Sync + Send, piece: impl Fn(&mut S, usize) -> f32 + Sync + Send) -> Vec<f32> {
        let mut own = start();
        (0..n).map(|i| piece(&mut own, i)).collect()
    }
}

/// The opponents' boards seat `p` has seen last, each at several strengths about its own.
struct Foes(Vec<(Vec<Minion>, u8)>);

impl Foes {
    fn of(g: &Game, p: usize, seed: u64, pieces: impl Pieces) -> Foes {
        let mut seen: Vec<(u32, usize)> = (0..g.players.len())
            .filter(|&q| q != p && g.players[q].alive)
            .map(|q| (g.known_board(p, q).1, q))
            .filter(|&(turn, q)| turn > 0 && !g.known_board(p, q).0.is_empty())
            .collect();
        seen.sort_by(|a, b| b.cmp(a));
        seen.truncate(FOES);
        let at = |q: usize, k: f32| {
            let mut b = g.known_board(p, q).0.to_vec();
            for m in &mut b {
                m.atk = (m.atk as f32 * k).round().max(1.0) as i32;
                m.hp = (m.hp as f32 * k).round().max(1.0) as i32;
                m.max_hp = m.hp;
            }
            (b, g.players[q].tier)
        };
        let size = |b: &[Minion]| {
            let sum = |f: fn(&Minion) -> i32| b.iter().map(|m| f(m).max(1) as f32).sum::<f32>();
            (sum(|m| m.atk) * sum(|m| m.hp)).sqrt()
        };
        let own = size(&g.players[p].board);
        let even = pieces.work(seen.len(), || g.clone(), |x, i| {
            // As large as the board, then up while the board wins, down while it loses, by smaller and smaller steps.
            let mut k = (own / size(g.known_board(p, seen[i].1).0)).clamp(0.05, 200.0);
            let mut step = 1.6f32;
            for j in 0..4 {
                let won = fight(x, g, p, &at(seen[i].1, k), mix(seed, j)).0;
                k = (k * step.powf(2.0 * won - 1.0)).clamp(0.05, 200.0);
                step = step.powf(0.7);
            }
            k
        });
        Foes(seen.iter().zip(even).flat_map(|(&(_, q), k)| SCALES.map(|x| at(q, k * x))).collect())
    }

    /// How much of seat `p`'s board outlasts them in each of `games`, less how much of theirs outlasts it:
    /// -1 to 1, `SHARE` of it a share of the fights won. On 920 real choices this told the better target as
    /// well as twice the fights did when only who won counted (2026-12-24). Only the best few fight them all
    /// (`ORDER`); the others are as far behind those as they were when they dropped out.
    fn strength(&self, games: &[Option<Game>], p: usize, seed: u64, again: usize, pieces: impl Pieces) -> Vec<f32> {
        let foes = self.0.len() / SCALES.len();
        // The mean of the fights of the games `who` at the scales `at`.
        let left = |who: &[usize], at: &[usize]| -> Vec<f32> {
            let n = foes * at.len() * (1 + again);
            let one = |x: &mut Option<(usize, Game)>, i: usize| {
                let Some(g) = &games[who[i / n]] else { return 0.0 };
                if x.as_ref().is_none_or(|x| x.0 != i / n) {
                    *x = Some((i / n, g.clone()));
                }
                let (j, foe) = (i % n, i % n % (foes * at.len()));
                let k = foe / at.len() * SCALES.len() + at[foe % at.len()];
                x.as_mut().map_or(0.0, |(_, x)| fight(x, g, p, &self.0[k], mix(seed, (at[0] * 1000 + j) as u64)).1)
            };
            pieces.work(who.len() * n, || None, one).chunks(n).map(|x| SHARE * x.iter().sum::<f32>() / n as f32).collect()
        };
        let mut by: Vec<usize> = (0..games.len()).collect();
        let first = left(&by, &ORDER[..FIRST]);
        by.sort_by(|&a, &b| first[b].total_cmp(&first[a]));
        by.truncate(FINAL);
        let then = left(&by, &ORDER[FIRST..]);
        let share = FIRST as f32 / SCALES.len() as f32;
        let mut all: Vec<f32> = by.iter().zip(then).map(|(&i, x)| share * first[i] + (1.0 - share) * x).collect();
        let mean = |x: &mut dyn Iterator<Item = f32>| x.sum::<f32>() / by.len().max(1) as f32;
        let ahead = mean(&mut all.iter().copied()) - mean(&mut by.iter().map(|&i| first[i]));
        let worst = all.iter().copied().fold(f32::INFINITY, f32::min);
        let mut out: Vec<f32> = first.iter().map(|x| (x + ahead).min(worst)).collect();
        by.iter().zip(all.drain(..)).for_each(|(&i, x)| out[i] = x);
        out
    }
}

/// One fight of seat `p`'s board: 1 won, 0 lost, a half tied; and what share of its Attack and Health
/// is left at the end, less the share of theirs. `x`: a copy of `g` to fight with.
fn fight(x: &mut Game, g: &Game, p: usize, foe: &(Vec<Minion>, u8), seed: u64) -> (f32, f32) {
    x.back_to(g);
    x.rng = Rng::new(seed);
    let out = x.simulate_combat(p, None, Some(foe.clone()));
    let share = |left: i64, b: &[Minion]| {
        let all: i64 = b.iter().map(|m| i64::from(m.atk) + i64::from(m.hp)).sum();
        (left as f32 / all.max(1) as f32).min(1.0)
    };
    let won = [1.0, 0.0, 0.5][usize::from(out.winner)];
    (won, share(out.stats[0].left, &g.players[p].board) - share(out.stats[1].left, &foe.0))
}

/// Board order before a turn ends: moves minions while that wins more simulated fights (`fights` for each order tried)
/// against the next opponent's board as this seat last saw it (what a player sees, not their board now). The moves made.
pub fn order_board(g: &mut Game, p: usize, fights: u32, seed: u64, pieces: impl Pieces) -> Vec<usize> {
    let Some(opp) = g.players[p].next_opponent else { return vec![] };
    let n = g.players[p].board.len();
    let known = g.known_board(p, opp).0.to_vec();
    if opp == p || n < 2 || known.is_empty() {
        return vec![];
    }
    let foe = (known, g.players[opp].tier);
    let (all, more) = (fights as f32, fights as f32 / 16.0);
    // Fights won, a tie a half; 0 as soon as the ones left cannot bring it above `beat`.
    let score = |c: &Game, beat: f32| -> f32 {
        let (mut won, mut x) = (0.0, c.clone());
        for i in 0..fights {
            if won + (fights - i) as f32 <= beat {
                return 0.0;
            }
            x.back_to(c);
            x.rng = Rng::new(mix(seed, i as u64));
            won += [1.0, 0.0, 0.5][usize::from(x.simulate_combat(p, None, Some(foe.clone())).winner)];
        }
        won
    };
    let (mut best, mut made) = (score(g, -1.0), vec![]);
    for _ in 0..2 {
        if best + more >= all {
            break;
        }
        // One place to the left is the same board as its neighbour one place to the right.
        let moves: Vec<usize> = (0..n).flat_map(|from| (0..n).filter(move |&t| t != from && t + 1 != from).map(move |to| A_MOVE + from * N_BOARD + to)).collect();
        let (now, at_least) = (&*g, best + more);
        let scores = pieces.work(moves.len(), || (), |_, i| {
            let mut c = now.clone();
            c.apply_index(p, moves[i]).map_or(0.0, |_| score(&c, at_least))
        });
        let mut better = None;
        for (&m, s) in moves.iter().zip(scores) {
            if s > best + more {
                (best, better) = (s, Some(m));
            }
        }
        let Some(m) = better else { break };
        let _ = g.apply_index(p, m);
        made.push(m);
    }
    made
}

/// Seat `p`'s board of `now` with the stats it gained since `was` raised to the share `raise` of the whole
/// board's: one buff hardly ever turns a fight, a turn's worth of them on the same minion does. Raised too far,
/// one of the two lowest-Attack minions is none of them any more, and what doubles those passes it by.
fn grown(was: &Game, mut now: Game, p: usize, raise: f32) -> Game {
    let old = &was.players[p].board;
    let sum = |b: &[Minion]| b.iter().map(|m| (m.atk + m.hp) as f32).sum::<f32>();
    let (all, gain) = (sum(old), sum(&now.players[p].board) - sum(old));
    if gain > 0.0 && gain < all * raise && now.players[p].board.len() == old.len() {
        let k = all * raise / gain;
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

/// Whether seat `p` is asked for a target, which `lean` answers by fighting: 100 times the work of the rest.
#[allow(dead_code)] // the arena's
pub fn aims(g: &Game, p: usize) -> bool {
    matches!(g.players[p].pending.last(), Some(Pending::Target { .. }))
}

/// Of each option seat `p` has open, whether it saw the next opponent with it, when it is to guess which of two they
/// had last combat (Murloc Holmes, Timewarped Holmes). With one of them seen, up to seven turns ago, that one is
/// right 96-99% of the time (2281 real boards); None when it is no guess.
pub fn guess(g: &Game, p: usize, open: &Pending) -> Option<Vec<bool>> {
    let Pending::Discover { source, options } = open else { return None };
    if !matches!(db().get(db().normal_of(*source)).id.as_str(), "BG23_HERO_303p2" | "BG37_Giant_910") {
        return None;
    }
    let theirs = g.next_met(p).map_or(&[][..], |o| g.known_board(p, o).0);
    let had = |x: &Item| theirs.iter().any(|m| db().normal_of(m.card) == db().normal_of(x.card()));
    Some(options.iter().map(had).collect())
}

/// Adds what the moves are worth to the legal actions' `logits`.
pub fn lean(t: &Tactics, g: &Game, p: usize, seed: u64, logits: &mut [f32], legal: &[bool], pieces: impl Pieces) {
    let pl = &g.players[p];
    match pl.pending.last() {
        Some(Pending::Target { options, .. }) if t.target != 0.0 => {
            let own: Vec<usize> = (0..options.len())
                .filter(|&i| legal.get(A_CHOOSE + i).copied().unwrap_or(false) && pl.board.iter().any(|m| m.eid == options[i]))
                .collect();
            let foes = if own.len() > 1 { Foes::of(g, p, seed, pieces) } else { Foes(vec![]) };
            if foes.0.is_empty() {
                return;
            }
            let games: Vec<Option<Game>> = own
                .iter()
                .map(|&i| {
                    let mut c = g.clone();
                    c.apply(p, Action::Choose(i)).ok().map(|_| grown(g, c, p, t.raise))
                })
                .collect();
            let s = foes.strength(&games, p, seed, t.again as usize, pieces);
            let mean = s.iter().sum::<f32>() / s.len() as f32;
            // Between its own minions the fights decide; whether it is one of them, or one in the Tavern or in hand, stays as likely as the
            // network learnt it, whatever the weight (left out, 12 of 2,734 choices went to its own for the weight alone).
            let all = |w: f32| {
                let l = own.iter().zip(&s).map(|(&i, x)| logits[A_CHOOSE + i] + w * (x - mean));
                let most = l.clone().fold(f32::MIN, f32::max);
                most + l.map(|v| (v - most).exp()).sum::<f32>().ln()
            };
            let even = all(TRAINED.target) - all(t.target);
            own.iter().zip(&s).for_each(|(&i, x)| logits[A_CHOOSE + i] += t.target * (x - mean) + even);
        }
        Some(open) => {
            for (i, _) in guess(g, p, open).unwrap_or_default().iter().enumerate().filter(|x| *x.1) {
                logits[A_CHOOSE + i] += t.guess;
            }
        }
        None => recruit(t, g, p, logits, legal),
    }
}

fn recruit(t: &Tactics, g: &Game, p: usize, logits: &mut [f32], legal: &[bool]) {
    let pl = &g.players[p];
    if legal[A_UPGRADE] && pl.tier < tier_for(g.turn) {
        logits[A_UPGRADE] += t.level;
    }
    if legal[A_REFRESH] {
        logits[A_REFRESH] += t.refresh;
    }
    let room = N_BOARD - pl.board.len().min(N_BOARD);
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
        let weakest = in_hand.iter().copied().min_by_key(size);
        if let Some((i, n)) = weakest.and_then(|i| Some((i, gain(g, p, None, i).filter(|&n| n > 0.0)?))) {
            plays(i).filter(|&a| legal[a]).for_each(|a| logits[a] += t.hand * n);
        }
    }
    if t.save != 0.0 && legal[A_REFRESH] && pl.free_refreshes > 0 && pl.gold < 1 {
        logits[A_REFRESH] -= t.save;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hsbg_engine::RulesConfig;
    use hsbg_engine::state::Scouted;

    #[test]
    fn a_guess_goes_to_the_minion_the_next_opponent_was_seen_with() {
        let mut g = Game::new(1, RulesConfig::live());
        let card = |x: &str| db().find(x).unwrap();
        let mut minion = |x: &str| g.with_recruit(0, |c| c.new_minion(0, card(x)));
        let (seen, other) = (minion("BG25_001"), minion("BG20_100"));
        let options = vec![Item::Minion(other.clone()), Item::Minion(minion("BG25_001_G"))];
        let pl = &mut g.players[0];
        pl.next_opponent = Some(1);
        pl.scouted.resize_with(8, Scouted::default);
        let mut lean_of = |source: &str, board: Vec<Minion>| {
            g.players[0].scouted[1] = Scouted { board: std::sync::Arc::new(board), turn: 3 };
            g.players[0].pending = vec![Pending::Discover { source: card(source), options: options.clone() }].into();
            let (mut logits, legal) = (vec![0.0; A_CHOOSE + 2], vec![true; A_CHOOSE + 2]);
            lean(&Tactics::LIVE, &g, 0, 1, &mut logits, &legal, OneByOne);
            logits[A_CHOOSE..].to_vec()
        };
        for source in ["BG23_HERO_303p2", "BG37_Giant_910", "BG37_Giant_910_G"] {
            assert_eq!(lean_of(source, vec![seen.clone()]), [0.0, Tactics::LIVE.guess], "golden or not, it is the one");
            assert_eq!(lean_of(source, vec![]), [0.0, 0.0], "never met");
        }
        assert_eq!(lean_of("BG25_001", vec![seen.clone()]), [0.0, 0.0], "a Discover is no guess");
    }

    /// Whichever weight the fights have, a target in the Tavern stays as likely as the network has it: only the minions on the board are
    /// told apart by them.
    #[test]
    fn the_fights_choose_among_ones_own_minions_only() {
        let m = |c: &str, atk: i32, hp: i32| serde_json::json!({"card": c, "atk": atk, "hp": hp, "tier": 1, "cost": 3});
        let s = serde_json::json!({"turn": 6, "gold": 9, "tribes": ["DEMON", "MECHANICAL"], "result": "L", "upgrade": 8, "shop": [m("BGS_004", 1, 3)],
            "hand": [{"card": "BG20_GEM", "cost": 1, "spell": true}],
            "opponents": [{"seat": 2, "hero": "TB_BaconShop_HERO_17", "tier": 3, "armor": 0, "health": 30, "dead": false, "place": 0, "triples": 0, "lost": 0,
                           "board": [m("BGS_004", 6, 6), m("BGS_004", 5, 7)], "board_turn": 5}],
            "me": {"hero": "TB_BaconShop_HERO_17", "tier": 4, "health": 30, "minions": [m("BGS_004", 5, 5), m("BGS_004", 1, 1), m("BGS_004", 4, 2)], "player": {}}});
        let mut g = crate::recruit::build(&serde_json::from_value(s).unwrap(), 1).unwrap().game;
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        let Some(Pending::Target { options, .. }) = g.players[0].pending.last() else { panic!("it asks for no target") };
        let own: Vec<bool> = options.iter().map(|e| g.players[0].board.iter().any(|m| m.eid == *e)).collect();
        assert!(own.contains(&true) && own.contains(&false), "{own:?}");
        let n = own.len();
        let of = |t: Tactics| {
            let (mut l, legal) = (vec![0.0; A_CHOOSE + n], vec![true; A_CHOOSE + n]);
            lean(&t, &g, 0, 1, &mut l, &legal, OneByOne);
            let p: Vec<f32> = l[A_CHOOSE..].iter().map(|x| x.exp()).collect();
            let (all, most) = (p.iter().sum::<f32>(), l[A_CHOOSE..].iter().fold(f32::MIN, |a, &b| a.max(b)));
            (p.iter().zip(&own).filter(|x| *x.1).map(|x| x.0).sum::<f32>() / all, most)
        };
        let ((learnt, _), (strong, _)) = (of(TRAINED), of(Tactics { target: 1000.0, ..TRAINED }));
        assert!((learnt - strong).abs() < 1e-3, "{learnt} {strong}");
    }
}
