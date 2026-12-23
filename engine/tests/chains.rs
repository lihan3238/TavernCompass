//! Effects of one card that set another off, as real games show them (tools/enginecheck.py).

mod common;

use common::*;
use hsbg_engine::event::Event;
use hsbg_engine::state::Pending;

/// How much Attack the minion at `at` gained from activating the minion at 0 on it.
fn activated(board: &[&str], at: usize) -> i32 {
    let mut g = game(91);
    g.players[0].gold = 10;
    set_board(&mut g, 0, board);
    let (target, before) = (g.players[0].board[at].eid, g.players[0].board[at].atk);
    g.apply(0, Action::Activate(0)).expect("activate");
    let Some(Pending::Target { options, .. }) = g.players[0].pending.last() else { panic!("no target asked") };
    let i = options.iter().position(|e| *e == target).expect("a legal target");
    g.apply(0, Action::Choose(i)).expect("target");
    g.players[0].board[at].atk - before
}

#[test]
fn drakkari_doubles_what_an_engineer_triggers() {
    // Emerald Proto-Whelp: at the end of your turn, gain +1/+1.
    let whelp = db().iter().find(|d| d.name_zh == "翡翠始祖雏龙" && !d.is_golden()).unwrap().id.clone();
    let one = activated(&["BG31_301", &whelp], 1);
    assert!(one > 0);
    assert_eq!(activated(&["BG31_301", &whelp, "BG26_ICC_901"], 1), 2 * one);
    assert_eq!(activated(&["BG31_301_G", &whelp], 1), 2 * one);
    assert_eq!(activated(&["BG31_301_G", &whelp, "BG26_ICC_901"], 1), 4 * one);
}

#[test]
fn a_golden_inquisitor_hurts_its_hero_twice() {
    for (card, hits) in [("BG32_892", 1), ("BG32_892_G", 2)] {
        let mut g = game(92);
        set_board(&mut g, 0, &[card, "BG26_523"]); // Tichondrius: +2/+2 each time
        let before = g.players[0].board[1].atk;
        g.with_recruit(0, |c| {
            c.emit(Event::SpellCast { side: 0, card: cid("BG28_897"), target: 0, tavern: true, data: 0, opt: 0 });
        });
        assert_eq!(g.players[0].board[1].atk - before, hits * (1 + 2), "{card}");
    }
}
