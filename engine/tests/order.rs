//! What follows a choice waits for it, and what an action sets off comes when all of it is done: the order of
//! the client's own log (98 of 99 real games have such a case).

mod common;
#[allow(unused_imports)]
use common::*;

use hsbg_engine::state::{Item, Pending};

const TELESCOPE: &str = "BG28_521"; // Planar Telescope: Discover a minion of your most common type
const AMALGAM: &str = "BG37_Giant_911"; // Timewarped Amalgam of the Deep: Activate (1): Discover

fn hand(g: &Game) -> Vec<&str> {
    g.players[0].hand.iter().map(|h| db().get(h.item.card()).id.as_str()).collect()
}

#[test]
fn after_you_cast_and_after_you_play_wait_for_the_discover() {
    // Timewarped Terrorguard: after you cast a Tavern spell, 2 Fodders. Primitive Painter: after you play a card.
    let mut g = game(501);
    set_board(&mut g, 0, &["BG37_Giant_503", "BG33_893"]);
    let before = stats(&g, 0);
    give(&mut g, 0, TELESCOPE);
    play_last(&mut g, 0);
    assert!(matches!(g.players[0].pending.as_slice(), [Pending::Discover { .. }]));
    assert!(g.players[0].fodder_queue.is_empty());
    assert_eq!(stats(&g, 0), before);
    g.apply(0, Action::Choose(0)).unwrap();
    assert_eq!(g.players[0].fodder_queue, vec![2]);
    assert!(g.players[0].waiting.is_empty());
}

#[test]
fn after_you_spend_gold_comes_last() {
    // Sky Admiral Rogers, 1 Gold short of a Bounty: it comes after the Amalgam's Discover, and the count goes
    // on at once (the client logs [10, 1, 10, 0] meanwhile).
    let mut g = game(502);
    set_board(&mut g, 0, &["BG33_823", AMALGAM]);
    g.players[0].board[0].counter = 9;
    g.players[0].gold = 5;
    g.apply(0, Action::Activate(1)).unwrap();
    if let Some(Pending::Target { .. }) = g.players[0].pending.last() {
        g.apply(0, Action::Choose(0)).unwrap();
    }
    assert!(matches!(g.players[0].pending.as_slice(), [Pending::Discover { .. }]));
    assert_eq!((g.players[0].board[0].counter, g.players[0].spend_due.len(), g.players[0].hand.len()), (0, 1, 0));
    g.apply(0, Action::Choose(0)).unwrap();
    assert!(g.players[0].spend_due.is_empty());
    assert_eq!(g.players[0].hand.len(), 2);
    assert!(hsbg_engine::content::is_bounty(g.players[0].hand[1].item.card()), "{:?}", hand(&g));
}

#[test]
fn what_is_due_acts_after_the_triple_of_a_bought_minion() {
    // Two Rogers and a third bought with the last Gold that was missing: the two are one by then, and its
    // count starts anew.
    let mut g = game(503);
    g.cfg.triple_copies = 3;
    set_board(&mut g, 0, &["BG33_823", "BG33_823"]);
    for m in &mut g.players[0].board {
        m.counter = 7;
    }
    g.players[0].gold = 3;
    let third = g.with_recruit(0, |c| Item::Minion(c.new_minion(0, cid("BG33_823"))));
    let sid = g.alloc_eid();
    g.players[0].shop = vec![hsbg_engine::state::ShopSlot::new(sid, third)];
    g.apply(0, Action::Buy(0)).unwrap();
    assert_eq!(hand(&g), ["BG33_823_G"]);
    assert!(g.players[0].spend_due.is_empty());
}

#[test]
fn a_visit_to_the_timewarp_comes_before_the_turn() {
    let mut g = game(504);
    g.cfg.timewarp_enabled = true;
    let first = g.cfg.timewarp_turns[0];
    while g.turn < first {
        end_turn_all(&mut g);
    }
    assert!(matches!(g.players[0].pending.last(), Some(Pending::Timewarp { .. })));
    assert!(g.players[0].turn_due && g.players[0].tavern().is_empty());
    leave_timewarp(&mut g, 0);
    assert!(!g.players[0].turn_due && !g.players[0].tavern().is_empty());
    assert!(g.players[0].gold > 0);
}

#[test]
fn eternus_visits_the_timewarp_and_skips_the_first_turn() {
    // One visit, then a turn without Gold (six logged games).
    let mut g = game(509);
    g.set_hero_power(0, 0, cid("BG37_HERO_301p"));
    g.turn = 0;
    g.start_turn();
    assert!(matches!(g.players[0].pending.as_slice(), [Pending::Timewarp { major: true, .. }]));
    leave_timewarp(&mut g, 0);
    assert!(g.players[0].pending.is_empty() && !g.players[0].tavern().is_empty());
    assert_eq!((g.players[0].gold, g.players[0].skipping), (0, true));
}

#[test]
fn a_slinger_gilds_the_murloc_you_choose() {
    // Brann repeats the Battlecry: the chosen one is Golden already, no other is touched.
    let mut g = game(505);
    set_board(&mut g, 0, &["BG_LOE_077", "BG37_862", "BG37_022"]);
    give(&mut g, 0, "BG37_Giant_801");
    play_last(&mut g, 0);
    let Some(Pending::Target { options, .. }) = g.players[0].pending.last().cloned() else { panic!("a target") };
    assert_eq!(options.len(), 2);
    g.apply(0, Action::Choose(1)).unwrap();
    assert_eq!(g.players[0].board.iter().map(|m| m.golden).collect::<Vec<_>>(), [false, false, true, false]);
}

#[test]
fn a_traverser_gives_the_dragon_and_its_battlecry_on_a_full_board() {
    let mut stats_moved = false;
    for seed in 0..12 {
        let mut g = game(520 + seed);
        set_board(&mut g, 0, &["BG37_Giant_307", "BG37_012", "BG36_345", "BG36_345", "BG36_345", "BG36_345", "BG36_345"]);
        g.players[0].board.remove(1);
        let two = g.players[0].board[0].clone();
        g.players[0].board.insert(1, Minion { eid: 9001, ..two });
        let before = stats(&g, 0);
        g.with_recruit(0, |c| c.run_board_hook(0, |s| s.end_of_turn, 1, "end of turn"));
        // Beside what the Battlecries give.
        let drakes = hand(&g).iter().filter(|x| db().get(cid(x)).name.ends_with("Chromadrake")).count();
        assert!(drakes >= 2, "one for each Traverser: {:?}", hand(&g));
        assert_eq!(g.players[0].board.len(), 7);
        stats_moved |= stats(&g, 0) != before;
    }
    assert!(stats_moved, "a Bronze or Green Chromadrake among 24");
}

#[test]
fn a_wildcard_elemental_joins_the_pair_with_the_lowest_client_number() {
    let mut g = game(506);
    g.cfg.triple_copies = 3;
    set_board(&mut g, 0, &["BG37_886", "BG37_886", "BGS_121", "BGS_121"]);
    give(&mut g, 0, "BG26_175");
    let golden: Vec<_> = g.players[0].hand.iter().map(|h| db().normal_of(h.item.card())).collect();
    assert_eq!(golden, [cid("BGS_121")], "{:?}", hand(&g));
    assert_eq!(g.players[0].board.iter().map(|m| m.card).collect::<Vec<_>>(), [cid("BG37_886"); 2]);
}

#[test]
fn a_card_without_a_tier_gives_the_tour_group_nothing() {
    let mut g = game(507);
    set_board(&mut g, 0, &["BG37_Giant_902", "BG36_345"]);
    give(&mut g, 0, "BG20_GEM");
    let before = stats(&g, 0);
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0), vec![(before[0].0 + 1, before[0].1 + 1), before[1]]);
}

#[test]
fn a_winners_bread_gives_later_what_it_said_when_cast() {
    let mut g = game(508);
    set_board(&mut g, 0, &["BG36_345"]);
    (g.players[0].stats.spell_atk, g.players[0].stats.spell_hp) = (1, 3);
    give(&mut g, 0, "BG36_883");
    cast_on(&mut g, 0, 0);
    let due = &g.players[0].scheduled[0];
    assert_eq!((due.a, due.b, due.if_won), (5, 9, true));
}
