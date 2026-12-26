//! What can be used, and on what, where the client's own option lists said otherwise once
//! (tools/optioncheck.py compares them with real games).

use crate::common::{self, give, set_board};
use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, cid, db};
use hsbg_engine::script::script;
use hsbg_engine::state::Pending;
use hsbg_engine::Game;

fn game() -> Game {
    let mut g = common::game(31);
    let pl = &mut g.players[0];
    (pl.gold, pl.tier) = (20, 6);
    pl.board.clear();
    pl.hand.clear();
    g
}

/// The cards that can be chosen once the action is taken.
fn targets(g: &Game, a: Action) -> Vec<String> {
    let mut g = g.clone();
    g.apply(0, a).unwrap();
    let Some(Pending::Target { options, .. }) = g.players[0].pending.last() else { panic!("no target asked for") };
    let pl = &g.players[0];
    let card = |e: &u32| -> CardId {
        let shop = || pl.shop.iter().find(|s| s.sid == *e).map(|s| s.item.card());
        pl.board.iter().find(|m| m.eid == *e).map(|m| m.card).or_else(shop).unwrap()
    };
    options.iter().map(|e| db().get(card(e)).id.clone()).collect()
}

fn typed(g: &Game) -> usize {
    g.players[0].shop.iter().filter(|s| s.item.as_minion().is_some_and(|m| !m.races.is_none())).count()
}

#[test]
fn a_type_is_copied_only_from_a_minion_that_has_one() {
    let mut g = game();
    // Timewarped Reflector has none.
    set_board(&mut g, 0, &["BG37_Giant_911", "BG37_Giant_896", "BG35_814"]);
    assert_eq!(targets(&g, Action::Activate(0)), ["BG35_814"]);
    for spell in ["BG34_Giant_324t", "BG34_Treasure_940"] {
        g.players[0].hand.clear();
        give(&mut g, 0, spell);
        let t = targets(&g, Action::Play { hand: 0, pos: 0 });
        assert!(!t.contains(&"BG37_Giant_896".to_string()), "{spell}: {t:?}");
        assert_eq!(t.len(), 2 + typed(&g), "{spell}: {t:?}");
    }
    set_board(&mut g, 0, &["BG37_Giant_911", "BG37_Giant_896"]);
    assert!(!g.can_activate(0, 0));
}

#[test]
fn efficient_engineer_wants_an_end_of_turn_effect() {
    let mut g = game();
    set_board(&mut g, 0, &["BG31_301", "BG37_012", "BG35_814", "BG26_ICC_901"]);
    assert_eq!(targets(&g, Action::Activate(0)), ["BG37_012"]);
}

#[test]
fn reborn_rites_pass_by_who_has_reborn() {
    let mut g = game();
    g.set_hero_power(0, 0, cid("TB_BaconShop_HP_024"));
    set_board(&mut g, 0, &["BG37_012", "BG35_814"]);
    g.players[0].shop.clear();
    g.players[0].board[0].kw.set(hsbg_engine::types::Kw::REBORN);
    assert_eq!(targets(&g, Action::HeroPower(0)), ["BG35_814"]);
}

#[test]
fn madness_needs_a_minion_in_the_tavern() {
    let mut g = game();
    set_board(&mut g, 0, &["BGS_004"]);
    give(&mut g, 0, "BG36_880");
    let play = Action::Play { hand: 0, pos: 0 }.encode();
    assert!(g.legal_mask(0)[play]);
    g.players[0].shop.retain(|s| s.item.as_minion().is_none());
    assert!(!g.legal_mask(0)[play]);
}

#[test]
fn a_full_hand_stops_a_power_that_fills_it() {
    let mut g = game();
    for id in ["TB_BaconShop_HP_064", "BG20_HERO_103p", "BG23_HERO_305p"] {
        g.set_hero_power(0, 0, cid(id));
        g.players[0].hand.clear();
        assert!(g.hero_power_usable(0, 0), "{id}");
        for _ in 0..g.cfg.hand_size {
            give(&mut g, 0, "BG28_810");
        }
        assert!(!g.hero_power_usable(0, 0), "{id}");
    }
}

#[test]
fn health_is_never_paid_to_the_last() {
    let mut g = game();
    let dig = cid("BG28_571");
    let slot = g.players[0].shop.len() - 1;
    g.players[0].shop[slot].item = hsbg_engine::state::Item::spell(dig);
    g.players[0].shop[slot].price = None;
    g.players[0].armor = 0;
    assert!(script(dig).is_some());
    let buy = Action::Buy(slot).encode();
    for (health, armor, can) in [(4, 0, true), (3, 0, false), (1, 0, false), (1, 3, true)] {
        (g.players[0].health, g.players[0].armor) = (health, armor);
        assert_eq!(g.legal_mask(0)[buy], can, "{health} and {armor}");
    }
}
