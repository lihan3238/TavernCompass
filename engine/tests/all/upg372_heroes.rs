//! Behaviour tests of the 37.2.0 heroes (upg372_heroes).
//!
//! - two real heroes are pure data: check the `hero_power` link;
//! - BG37_HERO_300p Strategic Edge: registered in upg372_sys (with the raised count of buys per turn);
//! - BG37_HERO_301p Dawn of the Infinite: registered in upg372_sys; this file only pins the data and the link.

use hsbg_engine::actions::Action;
use hsbg_engine::cards::{cid, db};
use hsbg_engine::script::script;
use hsbg_engine::state::{Item, Pending};
use hsbg_engine::{Game, RulesConfig};

fn game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    for p in 0..g.players.len() {
        if matches!(g.players[p].pending.last(), Some(Pending::HeroSelect { .. })) {
            g.apply(p, Action::Choose(0)).unwrap();
        }
    }
    (0..g.players.len()).for_each(|p| g.leave_visit(p)); // Eternus's
    for p in 0..g.players.len() {
        let pl = &mut g.players[p];
        pl.hero = Some(cid("TB_BaconShop_HERO_34"));
        pl.pending.clear();
        pl.hand.clear();
        pl.shop.clear();
        pl.stats = Default::default();
        pl.effects.clear();
        pl.powers.clear();
        pl.board.clear();
        pl.gold = 99;
        pl.set_hero_power(0, cid("TB_BaconShop_HP_035"));
    }
    g
}

#[test]
fn new_heroes_link_to_their_hero_powers() {
    assert_eq!(
        db().get(cid("BG37_HERO_300")).hero_power,
        Some(cid("BG37_HERO_300p"))
    );
    assert_eq!(
        db().get(cid("BG37_HERO_301")).hero_power,
        Some(cid("BG37_HERO_301p"))
    );
    // Both powers are in the hero pool / data table, and neither is an ordinary minion.
    assert_eq!(db().get(cid("BG37_HERO_300p")).kind, hsbg_engine::cards::CardKind::HeroPower);
    assert_eq!(db().get(cid("BG37_HERO_301p")).kind, hsbg_engine::cards::CardKind::HeroPower);
}

#[test]
fn strategic_edge_discovers_a_tier_1_minion() {
    let mut g = game(37301);
    g.set_hero_power(0, 0, cid("BG37_HERO_300p"));
    g.players[0].pending.clear();
    g.apply(0, Action::HeroPower(0)).unwrap();
    assert!(matches!(
        g.players[0].pending.last(),
        Some(Pending::Discover { .. })
    ));
    g.apply(0, Action::Choose(0)).unwrap();
    let minion = g.players[0]
        .hand
        .iter()
        .find_map(|h| match &h.item {
            Item::Minion(m) => Some(m),
            _ => None,
        })
        .expect("discovered minion in hand");
    assert_eq!(db().get(minion.card).tier, 1);
}

#[test]
fn dawn_of_the_infinite_is_registered_by_sys() {
    // Data: the power exists and its text says 45 Gold.
    let d = db().get(cid("BG37_HERO_301p"));
    assert_eq!(d.nums, [45, 45]);
    // The power is registered by upg372_sys (this file does not register it again).
    assert!(script(cid("BG37_HERO_301p")).is_some());
}
