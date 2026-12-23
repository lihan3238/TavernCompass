//! "Permanently" outlasts the fight: what these cards give during a combat stays on the warband.
//! Real games: a Catacomb Crasher warband went from 6/10 to 98/69 in one fight (12-20, turn 11).

mod common;

use common::*;
use hsbg_engine::event::Event;
use hsbg_engine::script::{Me, script};

const SKELETON: &str = "BG_ICC_026t";

/// Stats of the lasting warband after `f` ran in a combat of these boards.
fn after(board: &[&str], f: impl Fn(&mut Ctx, Vec<u32>)) -> Vec<(i32, i32)> {
    let mut g = game(77);
    set_board(&mut g, 0, board);
    set_board(&mut g, 1, &["BGS_115t"]);
    let mut c = combat_ctx(&mut g);
    let e: Vec<u32> = c.boards[0].iter().map(|m| m.eid).collect();
    f(&mut c, e);
    drop(c);
    stats(&g, 0)
}

fn base(card: &str) -> (i32, i32) {
    let d = db().get(cid(card));
    (d.atk, d.hp)
}

fn grown(card: &str, by: (i32, i32)) -> (i32, i32) {
    let b = base(card);
    (b.0 + by.0, b.1 + by.1)
}

fn me(card: &str, eid: u32) -> Me {
    Me { side: 0, eid, card: cid(card), golden: false, opt: 0, pos: 0, data: 0 }
}

#[test]
fn an_excess_summon_in_combat_is_kept() {
    let full = ["BG30_129", "BG30_124", "BG26_800", "BG26_800", "BG26_800", "BG26_800", "BG26_800"];
    let s = after(&full, |c, _| {
        c.summon_card(0, 7, cid(SKELETON), 1);
    });
    assert_eq!(s[0], grown("BG30_129", (3, 2)), "Catacomb Crasher");
    assert_eq!(s[1], grown("BG30_124", (3 + 9, 2 + 9)), "Thundering Abomination: its own +9/+9 too");
    assert_eq!(s[2], grown("BG26_800", (3, 2)));
}

#[test]
fn a_summoned_undead_grows_the_abomination_for_good() {
    let s = after(&["BG30_124"], |c, _| {
        c.summon_card(0, 1, cid(SKELETON), 1);
    });
    assert_eq!(s, vec![grown("BG30_124", (3, 3))]);
}

#[test]
fn timewarped_gains_are_kept() {
    let s = after(&["BG34_Giant_024", "BGS_115t"], |c, e| {
        c.emit(Event::Reborn { side: 0, eid: e[1] });
    });
    assert!(s[1].0 > base("BGS_115t").0 && s[1].1 > base("BGS_115t").1, "Festergut: {s:?}");

    let s = after(&["BG34_Giant_656", "BGS_115t"], |c, e| {
        c.emit(Event::ShieldLost { side: 0, eid: e[0], amount: 1 });
    });
    assert_eq!(s[1], grown("BGS_115t", (3, 3)), "Hologram");

    let s = after(&["BG37_Giant_894", "BG20_100"], |c, e| {
        c.trigger_deathrattles(0, e[0]);
    });
    assert_eq!(s[1], grown("BG20_100", (2, 2)), "Phalanx");
}

#[test]
fn a_mission_done_in_combat_pays_for_good() {
    let six = ["BG37_400", "BG26_800", "BG26_800", "BG26_800", "BG26_800", "BG26_800"];
    let s = after(&six, |c, _| {
        c.summon_card(0, 6, cid(SKELETON), 1);
    });
    assert_eq!(s[1], grown("BG26_800", (2, 1)), "Patron Gatherer");
}

#[test]
fn a_shield_given_by_a_rally_is_kept() {
    let mut g = game(78);
    set_board(&mut g, 0, &["BG34_Giant_068", "BGS_115t"]);
    set_board(&mut g, 1, &["BGS_115t"]);
    let mut c = combat_ctx(&mut g);
    let e = c.boards[0][0].eid;
    script(cid("BG34_Giant_068")).unwrap().rally.unwrap()(&mut c, me("BG34_Giant_068", e), 0);
    drop(c);
    assert!(g.players[0].board[1].kw.has(Kw::DIVINE_SHIELD), "Bodyguard");
}

#[test]
fn a_sergeant_that_gained_attack_in_combat_stays_improved() {
    let mut g = game(79);
    set_board(&mut g, 0, &["BG37_Giant_820"]);
    let mut c = combat_ctx(&mut g);
    let e = c.boards[0][0].eid;
    c.buff(e, 5, 0);
    drop(c);
    assert_eq!(g.players[0].board[0].counter, 1);
}
