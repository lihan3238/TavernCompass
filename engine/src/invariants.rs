//! State invariants for fuzzing and tests. Not used on the RL hot path.

use crate::actions::Action;
use crate::cards::db;
use crate::engine::Game;
use crate::rng::Rng;
use crate::state::Item;

/// Random legal actions in every seat from here on, at most `steps`: how many were taken, and the first thing that went
/// wrong: an action refused, `check`, or what `sound` says. Each seat has habits, some kinds of actions it seldom takes:
/// one that hardly plays comes to a full hand, one that hardly sells to a full board, as no even choice does.
pub fn play_on(g: &mut Game, seed: u64, steps: u64, mut sound: impl FnMut(&Game) -> Option<String>) -> (u64, Option<String>) {
    let mut rng = Rng::new(seed);
    let kind = |a: usize| Action::decode(a).map(|a| std::mem::discriminant(&a));
    let mut habits: Vec<std::collections::HashMap<_, usize>> = vec![Default::default(); g.players.len()];
    for step in 0..steps {
        if g.is_over() {
            return (step, None);
        }
        let seats: Vec<usize> = (0..g.players.len()).filter(|p| g.needs_action(*p)).collect();
        if seats.is_empty() {
            return (step, Some("nobody can act but the game is not over".into()));
        }
        let p = seats[rng.below(seats.len())];
        let legal = g.legal_actions(p);
        if legal.is_empty() {
            return (step, Some(format!("p{p} needs an action but none is legal")));
        }
        let end = Action::EndTurn.encode();
        let mut a = legal[rng.below(legal.len())];
        for _ in 0..8 {
            let often = *habits[p].entry(kind(a)).or_insert_with(|| [1, 3, 10, 10][rng.below(4)]);
            if rng.below(10) < often {
                break;
            }
            a = legal[rng.below(legal.len())];
        }
        if legal.contains(&end) && rng.chance(1, 10) {
            a = end;
        }
        if let Err(e) = g.apply_index(p, a) {
            return (step, Some(format!("p{p}: legal action {:?} rejected: {e}", Action::decode(a))));
        }
        let bad = check(g);
        if let Some(what) = (!bad.is_empty()).then(|| bad.join("; ")).or_else(|| sound(g)) {
            return (step + 1, Some(format!("after p{p} {:?}: {what}", Action::decode(a))));
        }
    }
    (steps, None)
}

/// Structural checks that must hold between any two actions. Returns the violations.
pub fn check(g: &Game) -> Vec<String> {
    let mut bad = vec![];
    let mut eids = std::collections::HashSet::new();
    for p in &g.players {
        let who = p.id;
        if p.board.len() > g.cfg.board_size {
            bad.push(format!("p{who}: {} minions on the board", p.board.len()));
        }
        if p.hand.len() > g.cfg.hand_size {
            bad.push(format!("p{who}: {} cards in hand", p.hand.len()));
        }
        // Everything the player can act on fits the action space and the observation.
        use crate::actions::{N_CHOICE, N_POWERS, N_SHOP};
        use crate::obs::{N_QUESTS, N_SECRETS};
        let options = p.pending.last().map_or(0, |x| x.len());
        for (what, n, max) in [
            (
                "Tavern cards",
                p.shop.len(),
                g.cfg.shop_max_cards.min(N_SHOP),
            ),
            ("options", options, N_CHOICE),
            ("hero powers", p.powers.len(), N_POWERS),
            ("quests", p.quests.len(), N_QUESTS),
            ("secrets", p.secrets.len(), N_SECRETS),
            ("trinkets", p.trinkets.len(), 8),
        ] {
            if n > max {
                bad.push(format!("p{who}: {n} {what} (the interface shows {max})"));
            }
        }
        // Every card the player meets has its effect, if only to say that another card has it (`E`): at one that has
        // not, the overlay gives no advice. (Those a patch left behind are marked, and tools/patch.py names them.)
        let items = p.hand.iter().map(|h| &h.item).chain(p.shop.iter().map(|s| &s.item));
        let cards = p.board.iter().map(|m| m.card).chain(items.map(Item::card)).chain(p.pending.iter().flat_map(|x| x.cards()));
        for c in cards.chain(p.trinkets.iter().chain(&p.rewards).copied()).chain(p.powers.iter().map(|h| h.card)) {
            if !crate::script::implemented(c) && !db().get(c).stale {
                bad.push(format!("p{who}: {} ({}) has no script", db().get(c).id, db().get(c).name));
            }
        }
        if !(1..=7).contains(&p.tier) {
            bad.push(format!("p{who}: tier {}", p.tier));
        }
        if p.gold < 0 {
            bad.push(format!("p{who}: gold {}", p.gold));
        }
        if p.alive && p.health <= 0 {
            bad.push(format!("p{who}: alive with {} Health", p.health));
        }
        let waiting = p.hand_queue.iter().filter_map(|x| x.as_minion());
        let hand = p.hand.iter().filter_map(|h| h.item.as_minion());
        let shop = p.shop.iter().filter_map(|s| s.item.as_minion());
        for (zone, m) in p
            .board
            .iter()
            .map(|m| ("board", m))
            .chain(hand.map(|m| ("hand", m)))
            .chain(shop.map(|m| ("tavern", m)))
            .chain(waiting.map(|m| ("waiting", m)))
        {
            // "Until next turn" is over when that turn starts (an eliminated player has none), which is after a
            // visit to the Timewarp: a Graverobber still wore its enchantment there.
            let over = |until: u32| p.alive && !p.turn_due && until != 0 && until <= g.turn;
            if (!m.temp_dr.is_empty() && over(m.temp_dr_until)) || m.summon_dr.iter().any(|d| over(d.until)) {
                bad.push(format!("p{who} {zone}: {} keeps a Deathrattle that has run out", m.name()));
            }
            if !eids.insert(m.eid) {
                bad.push(format!("p{who}: duplicate eid {} ({})", m.eid, m.name()));
            }
            if m.atk < 0 || m.max_hp <= 0 || m.hp > m.max_hp {
                bad.push(format!(
                    "p{who} {zone}: {} is {}/{} (max {})",
                    m.name(),
                    m.atk,
                    m.hp,
                    m.max_hp
                ));
            }
            if zone == "board" && m.hp <= 0 {
                bad.push(format!("p{who}: dead {} on the board", m.name()));
            }
        }
    }
    let mut places: Vec<u8> = g
        .players
        .iter()
        .filter(|p| !p.alive)
        .map(|p| p.placement)
        .collect();
    places.sort_unstable();
    if places.windows(2).any(|w| w[0] == w[1]) {
        bad.push(format!("duplicate placements {places:?}"));
    }
    bad
}

/// Pool copies, card by card: those in the pool and in every living player's zones are those the lobby started with,
/// whenever no choice is pending (options of an open Discover hold copies outside these zones).
pub fn pool_species_violations(g: &Game) -> Vec<String> {
    let mut held: Vec<u64> = g.pool.counts.iter().map(|n| *n as u64).collect();
    for p in g.players.iter().filter(|p| p.alive) {
        for m in p
            .board
            .iter()
            .chain(p.hand.iter().filter_map(|h| h.item.as_minion()))
            .chain(p.shop.iter().filter_map(|s| s.item.as_minion()))
            .chain(p.hand_queue.iter().filter_map(Item::as_minion))
        {
            m.visit_pool_parts(|c, n| held[c.idx()] += n as u64);
        }
    }
    g.universe
        .iter()
        .filter_map(|c| {
            let initial = g.cfg.pool_copies_by_tier[(db().get(*c).tier as usize - 1).min(6)] as u64;
            (held[c.idx()] != initial)
                .then(|| format!("{}: pool {} != {initial}", db().get(*c).id, held[c.idx()]))
        })
        .collect()
}
