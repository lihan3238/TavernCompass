//! What the network sees of a position beside the engine's observation (`observe`), and what it chooses from (`choices`):
//! the same in the overlay's advice (advise.rs), in what is learnt from real games (replay.rs) and in ai/arena.
//!
//! It is told facts, never what to build: the guides are for the player alone.

use std::sync::LazyLock;

use hsbg_engine::Game;
use hsbg_engine::actions::{A_CANCEL, A_FREEZE, A_MOVE, N_BOARD, N_CHOICE, N_HAND, N_SHOP};
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::state::{Item, Minion, Pending};

use crate::grown;

/// What the network sees after the engine's observation (`observe`): how many normal copies are owned of each card it can act
/// on (board, hand, shop, choice options; a third makes a triple), then `TAVERN_G` numbers (`tavern`); and what is attached to each
/// of the same cards (its Dark Gifts, magnetized cards; the engine's observation only counts them), and the rest of
/// what is attached to those on the board. Then what has grown (grown.rs).
pub const TAVERN_G: usize = 12;
const N_OWN: usize = N_BOARD + N_HAND + N_SHOP + N_CHOICE;
/// Attachments seen of each card.
pub const N_GIFT: usize = 2;
/// More of them on the board, Deathrattles and Rallies got from others too: real boards had more than two on a
/// minion in 13% of the positions, more than eight in 4% (2026-12-26).
pub const N_MORE: usize = 10;
/// The network's observation: the engine's, these and what has grown.
pub const NET_FLOATS: usize = hsbg_engine::obs::OBS_FLOATS + N_OWN + TAVERN_G + grown::ALL_F;
pub const NET_CARDS: usize = hsbg_engine::obs::OBS_CARDS + N_OWN * N_GIFT + N_BOARD * N_MORE;

/// The pace of real players: up to this tavern tier by this turn, one tier less for every two turns before.
const PACE: (u8, u32) = (6, 10);

/// The tier to be at on `turn` to keep that pace.
pub fn tier_for(turn: u32) -> u8 {
    PACE.0.saturating_sub(PACE.1.saturating_sub(turn).div_ceil(2) as u8).max(1)
}

/// What the network sees when it plays seat `p`.
pub fn observe(g: &Game, p: usize) -> hsbg_engine::obs::Observation {
    let mut o = hsbg_engine::obs::observe(g, p);
    let (nf, nc) = (o.floats.len(), o.cards.len());
    o.floats.resize(NET_FLOATS, 0.0);
    grown::observe(g, p, &mut o.floats[nf + N_OWN + TAVERN_G..]);
    o.cards.resize(NET_CARDS, 0);
    // As the engine's observation names cards (obs.rs): 0 is no card.
    let on = &mut o.cards[nc..];
    each_minion(g, p, |i, m| {
        m.attached.iter().take(N_GIFT).enumerate().for_each(|(k, x)| on[i * N_GIFT + k] = x.idx() as i32 + 1);
        if i < N_BOARD {
            let more = m.attached.iter().skip(N_GIFT).chain(&m.gained_dr).chain(&m.temp_dr).chain(&m.gained_rally);
            more.take(N_MORE).enumerate().for_each(|(k, x)| on[N_OWN * N_GIFT + i * N_MORE + k] = x.idx() as i32 + 1);
        }
    });
    let (copies, f) = o.floats[nf..nf + N_OWN + TAVERN_G].split_at_mut(N_OWN);
    each_card(g, p, |i, c| copies[i] = normal_copies(g, p, c) as f32);
    tavern(g, p, f);
    o
}

/// Every card seat `p` can act on, by its place among the network's (board, hand, shop, choice).
fn each_card(g: &Game, p: usize, mut f: impl FnMut(usize, CardId)) {
    let pl = &g.players[p];
    pl.board.iter().take(N_BOARD).enumerate().for_each(|(i, m)| f(i, m.card));
    pl.hand.iter().take(N_HAND).enumerate().for_each(|(i, h)| f(N_BOARD + i, h.item.card()));
    pl.shop.iter().take(N_SHOP).enumerate().for_each(|(i, s)| f(N_BOARD + N_HAND + i, s.item.card()));
    let at = N_OWN - N_CHOICE;
    match pl.pending.last() {
        Some(Pending::Discover { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| f(at + i, x.card())),
        Some(Pending::Timewarp { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| f(at + i, x.0.card())),
        _ => {}
    }
}

/// Every minion seat `p` can act on, by the same places.
fn each_minion(g: &Game, p: usize, mut f: impl FnMut(usize, &Minion)) {
    let pl = &g.players[p];
    let mut item = |i: usize, x: &Item| {
        if let Some(m) = x.as_minion() {
            f(i, m);
        }
    };
    pl.hand.iter().take(N_HAND).enumerate().for_each(|(i, h)| item(N_BOARD + i, &h.item));
    pl.shop.iter().take(N_SHOP).enumerate().for_each(|(i, s)| item(N_BOARD + N_HAND + i, &s.item));
    let at = N_OWN - N_CHOICE;
    match pl.pending.last() {
        Some(Pending::Discover { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| item(at + i, x)),
        Some(Pending::Timewarp { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| item(at + i, &x.0)),
        _ => {}
    }
    pl.board.iter().take(N_BOARD).enumerate().for_each(|(i, m)| f(i, m));
}

/// The copies of a card seat `p` has that are not golden yet.
fn normal_copies(g: &Game, p: usize, c: CardId) -> usize {
    let (pl, c) = (&g.players[p], normal(c));
    pl.board.iter().filter(|m| m.card == c).count() + pl.hand.iter().filter(|h| h.item.card() == c).count()
}

/// What a player works out from the tavern's rules: a tavern offers cards up to its tier only, each
/// as likely as it has copies left in the pool. Copies left as far as the seat can see (all but its
/// own and the boards it last fought, as taverncompass/pool.py), so the odds are upper bounds.
/// How far the tier is behind the pace of real players, how many tiers and turns are left until the end of it; the chance that a refresh
/// shows the third copy of a pair, now and one tier up; the chance of a card of the highest tier, now and one tier up;
/// refreshes the gold pays for; gold left after levelling, and the cards it buys then. Then the places
/// free in the hand once the turn ends, and the cards that may come before the next (`coming`): with no
/// place left they are lost.
fn tavern(g: &Game, p: usize, f: &mut [f32]) {
    let pl = &g.players[p];
    let mut out: Vec<(CardId, u16)> = vec![];
    let mut take = |m: &hsbg_engine::state::Minion| out.push((normal(m.card), if m.golden { 3 } else { 1 }));
    pl.board.iter().for_each(&mut take);
    pl.hand.iter().filter_map(|h| h.item.as_minion()).for_each(&mut take);
    for q in (0..g.players.len()).filter(|&q| q != p && g.players[q].alive) {
        g.known_board(p, q).0.iter().for_each(&mut take);
    }
    let top = pl.tier;
    // One tier up, or this one at the last.
    let next = top.max((top + 1).min(g.cfg.max_regular_tier + u8::from(pl.tier7)));
    // By tier (this one and the next): copies left in all, of pairs, of the top tier.
    let mut n = [[0u32; 3]; 2];
    for &c in &g.universe {
        let tier = db().get(c).tier;
        if tier == 0 || tier > next {
            continue;
        }
        let gone: u16 = out.iter().filter(|x| x.0 == c).map(|x| x.1).sum();
        let left = (g.cfg.pool_copies_by_tier[(tier as usize - 1).min(6)] as u32).saturating_sub(gone as u32);
        let pair = gone >= 2 && normal_copies(g, p, c) == 2;
        for (up, n) in n.iter_mut().enumerate() {
            let at = if up == 0 { top } else { next };
            if tier <= at {
                n[0] += left;
                n[1] += if pair { left } else { 0 };
                n[2] += if tier == at { left } else { 0 };
            }
        }
    }
    let odds = |up: usize, k: usize| {
        let at = if up == 0 { top } else { next };
        let slots = g.cfg.shop_minion_slots[(at as usize - 1).min(6)] as u32;
        let (all, want) = (n[up][0], n[up][k]);
        1.0 - (0..slots.min(all)).map(|i| (all - want).saturating_sub(i) as f32 / (all - i) as f32).product::<f32>()
    };
    let after = pl.gold - g.upgrade_price(p);
    f.copy_from_slice(&[
        tier_for(g.turn) as f32 - top as f32,
        PACE.0 as f32 - top as f32,
        PACE.1 as f32 - g.turn as f32,
        odds(0, 1),
        odds(1, 1),
        odds(0, 2),
        odds(1, 2),
        (pl.free_refreshes as i32 + pl.gold / g.refresh_price(p).max(1)) as f32,
        after as f32,
        (after.max(0) / g.minion_price(p).max(1)) as f32,
        g.cfg.hand_size as f32 - (pl.hand.iter().filter(|h| !h.temporary).count() + pl.hand_queue.len()) as f32,
        coming(pl) as f32,
    ]);
}

/// Cards that what the player has may bring to its hand between the end of this turn and the first action of the
/// next: each source once, and a Spellcraft spell of each minion that has one.
fn coming(pl: &hsbg_engine::state::Player) -> i32 {
    let gives = |c: &CardId| BRINGS[c.idx()];
    let of = |m: &Minion| {
        let own = if m.mission_done { 0 } else { gives(&m.card) };
        own + m.attached.iter().chain(&m.gained_dr).map(gives).sum::<i32>() + db().get(m.card).spellcraft.is_some() as i32
    };
    pl.board.iter().map(of).sum::<i32>() + pl.trinkets.iter().chain(&pl.rewards).chain(pl.powers.iter().map(|h| &h.card)).map(gives).sum::<i32>()
}

/// By card: how many cards its text gives at the end of the turn, in combat or as a turn starts.
static BRINGS: LazyLock<Vec<i32>> = LazyLock::new(|| db().iter().map(|d| brings(&d.text)).collect());

/// What such a sentence names. In the network's own games these were behind 95% of the cards that came in combat.
const WHEN: [&str; 13] = [
    "deathrattle", "avenge", "rally", "combat", "attack", "divine shield", "dies", " die", "deals ", "of your turn", "of each turn", "of every",
    "next turn",
];

fn brings(text: &str) -> i32 {
    let text = text.to_lowercase().replace('\n', " ");
    let of = |s: &str| {
        let mut words = s.split(' ').skip_while(|w| *w != "get").skip(1);
        match (words.next().unwrap_or(""), words.next().unwrap_or("")) {
            ("", _) => 0,
            (n, what) if n.starts_with('+') || what.starts_with("gold") && what != "golden" => 0,
            ("2" | "two", _) => 2,
            ("3" | "three", _) => 3,
            ("4" | "four", _) => 4,
            _ => 1,
        }
    };
    text.split(['.', '!']).filter(|s| WHEN.iter().any(|w| s.contains(w))).map(of).sum()
}

fn normal(c: CardId) -> CardId {
    db().normal_of(c.base())
}

/// What the network chooses from for seat `p`, here and in ai/arena: the legal actions without
/// Move (board order is settled apart), without Cancel (a Hero Power then Cancel is a free way to
/// wait), and without Freeze once the whole Tavern is frozen: pressing it again only undoes it, and
/// freeze, unfreeze, freeze would go on for as long as the turn does.
pub fn choices(g: &Game, p: usize) -> Vec<bool> {
    let mut m = g.legal_mask(p);
    let full = m.clone();
    m[A_MOVE..A_MOVE + N_BOARD * N_BOARD].iter_mut().for_each(|x| *x = false);
    m[A_CANCEL] = false;
    let shop = &g.players[p].shop;
    if !shop.is_empty() && shop.iter().all(|s| s.frozen) {
        m[A_FREEZE] = false;
    }
    if m.iter().any(|&x| x) { m } else { full }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_a_card_may_bring_is_told_by_its_text() {
        let of = |id: &str| brings(&db().get(db().id(id)).text);
        // Flying Monkey, golden: "Deathrattle: Get 4 ..."; Bot Launcher: a Mission of the combat gives two;
        // Patient Scout only when it is sold.
        assert_eq!((of("BG37_326"), of("BG37_326_G"), of("BG37_180"), of("BG24_715")), (2, 4, 2, 0));
        assert_eq!(brings("After you sell a minion, get a Tavern Coin. Your minions attack twice."), 0);
        assert_eq!(brings("At the start of your turn, get 2 Gold."), 0);
    }

    #[test]
    fn the_odds_of_a_third_copy_and_of_the_top_tier() {
        let mut g = Game::new(7, Default::default());
        let facts = |g: &Game| {
            let mut f = vec![0.0; TAVERN_G];
            tavern(g, 0, &mut f);
            f
        };
        g.players[0].tier = 3;
        g.turn = 7;
        let f = facts(&g);
        assert_eq!(f[..3], [1.0, 3.0, 3.0], "tier 4 on turn 7, tier 6 on turn 10");
        assert_eq!(f[3..5], [0.0, 0.0], "no pair");
        // Four draws without replacement from the copies at or below tier 3 (nobody holds any yet).
        let copies = |t: u8| g.cfg.pool_copies_by_tier[t as usize - 1] as f32;
        let of = |most: u8| g.universe.iter().map(|&c| db().get(c).tier).filter(|&t| (1..=most).contains(&t)).map(copies).sum::<f32>();
        let (all, top) = (of(3), of(3) - of(2));
        let none: f32 = (0..4).map(|i| (all - top - i as f32) / (all - i as f32)).product();
        assert!((f[5] - (1.0 - none)).abs() < 1e-5);
        // A pair of tier 4 minions: its third copy cannot show, and can one tier up.
        let c = *g.universe.iter().find(|&&c| db().get(c).tier == 4).unwrap();
        for _ in 0..2 {
            let m = hsbg_engine::state::Minion::new(g.alloc_eid(), c);
            g.players[0].board.push(m);
        }
        let f = facts(&g);
        assert!(f[3] == 0.0 && f[4] > 0.0);
        // The last tier has no next one.
        g.players[0].tier = g.cfg.max_regular_tier;
        let f = facts(&g);
        assert_eq!((f[3], f[5]), (f[4], f[6]));
    }

    #[test]
    fn the_pace_of_real_players() {
        assert_eq!([1, 2, 3, 4, 6, 8, 9, 10, 15].map(tier_for), [1, 2, 2, 3, 4, 5, 5, 6, 6]);
    }
}
