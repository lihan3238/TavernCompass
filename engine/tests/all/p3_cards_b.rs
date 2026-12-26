//! Contract tests of batch B cards (6 pool minions + 2 pool Tavern spells).
//!
//! Each card has at least one test through the real engine path (`Action::Play` / `Action::Activate` / a direct hook),
//! covering how normal and golden differ; random effects are made deterministic by narrowing `Game::spell_universe`
//! (the engine's real source of randomness), without mocking randomness.
//!
//! Run: cargo test --release --test all p3_cards_b


use crate::common::*;
use hsbg_engine::cards::CardKind;
use hsbg_engine::script::{Me, script};

/// Player hand card ids, left to right.
fn hand_cards(g: &Game, p: PlayerId) -> Vec<CardId> {
    g.players[p].hand.iter().map(|h| h.item.card()).collect()
}

/// A `Me` for a minion already on `c`'s board.
fn me_of(c: &hsbg_engine::engine::Ctx, side: usize, eid: u32) -> Me {
    let m = c.minion(eid).unwrap();
    Me {
        side,
        eid,
        card: m.card,
        golden: m.golden,
        opt: 0,
        pos: 0,
        data: 0,
    }
}

// ══════════════════════════════════════════════════════════════════════
// BG33_319 Rimescale Priestess and its Spellcraft spell BG33_319t/_Gt
// ══════════════════════════════════════════════════════════════════════

#[test]
fn rimescale_priestess_gives_its_spellcraft_spell() {
    // Playing the normal minion: the engine gives BG33_319t (a temporary spell) straight from the data's spellcraft
    // field.
    let mut g = game(1101);
    give(&mut g, 0, "BG33_319");
    play_last(&mut g, 0);
    assert_eq!(g.players[0].board.len(), 1);
    assert_eq!(hand_cards(&g, 0), vec![cid("BG33_319t")]);

    // A golden minion gives the golden spell (data spellcraft field = BG33_319_Gt). Playing the golden minion itself
    // also gives the triple reward card (TB_BaconShop_Triples_01) by the rules, so the assertion uses contains.
    let mut g = game(1102);
    give(&mut g, 0, "BG33_319_G");
    play_last(&mut g, 0);
    let hand = hand_cards(&g, 0);
    assert!(
        hand.contains(&cid("BG33_319_Gt")),
        "golden minion gives the golden spell, hand: {hand:?}"
    );
}

#[test]
fn rime_or_reason_gets_a_stat_giving_tavern_spell() {
    // Narrow the spell pool to one "gives stats" Tavern spell: the normal token gives 1, the golden token 2.
    let mut g = game(1103);
    g.spell_universe = vec![cid("BG28_897")].into();
    give(&mut g, 0, "BG33_319t");
    play_last(&mut g, 0);
    assert_eq!(hand_cards(&g, 0), vec![cid("BG28_897")]);

    let mut g = game(1104);
    g.spell_universe = vec![cid("BG28_897")].into();
    give(&mut g, 0, "BG33_319_Gt");
    play_last(&mut g, 0);
    assert_eq!(hand_cards(&g, 0), vec![cid("BG28_897"), cid("BG28_897")]);
}

// ══════════════════════════════════════════════════════════════════════
// BG32_815 Shifting Tide (a pool Tavern spell)
// ══════════════════════════════════════════════════════════════════════

#[test]
fn shifting_tide_repeats_for_a_naga() {
    // A target that is not a Naga: +1/+1 twice = +2/+2.
    let mut g = game(1201);
    set_board(&mut g, 0, &["BG20_100"]);
    let before = stats(&g, 0)[0];
    give(&mut g, 0, "BG32_815");
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0)[0], (before.0 + 2, before.1 + 2));

    // A Naga target (BG23_004 Deep-Sea Angler): the whole thing repeats = 4 times in all.
    let mut g = game(1202);
    set_board(&mut g, 0, &["BG23_004"]);
    let before = stats(&g, 0)[0];
    give(&mut g, 0, "BG32_815");
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0)[0], (before.0 + 4, before.1 + 4));
}

// ══════════════════════════════════════════════════════════════════════
// BG35_922 Queen's Command (a pool Tavern spell)
// ══════════════════════════════════════════════════════════════════════

#[test]
fn queens_command_gives_nagas_an_extra_buff() {
    let mut g = game(1301);
    // [Naga, Quilboar]
    set_board(&mut g, 0, &["BG23_004", "BG20_100"]);
    let before = stats(&g, 0);
    give(&mut g, 0, "BG35_922");
    play_last(&mut g, 0);
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (4, 4));
    assert_eq!((after[1].0 - before[1].0, after[1].1 - before[1].1), (2, 2));
}

// ══════════════════════════════════════════════════════════════════════
// BG34_925 Seafloor Recruiter
// ══════════════════════════════════════════════════════════════════════

#[test]
fn seafloor_recruiter_casts_chefs_choice_on_the_right_neighbor() {
    let mut g = game(2); // a lobby with Quilboar
    g.players[0].tier = 4;
    // [recruiter, Quilboar]: the Rally casts Chef's Choice on the Quilboar to the right -> a minion of its type goes to
    // hand.
    set_board(&mut g, 0, &["BG34_925", "BG20_100"]);
    let eid = g.players[0].board[0].eid;
    let rally = script(cid("BG34_925")).unwrap().rally.unwrap();
    {
        let mut c = combat_ctx(&mut g);
        let me = me_of(&c, 0, eid);
        rally(&mut c, me, 0);
    }
    let hand = hand_cards(&g, 0);
    assert_eq!(hand.len(), 1, "expected one card from Chef's Choice");
    let d = db().get(hand[0]);
    assert_eq!(d.kind, CardKind::Minion);
    assert!(d.races.intersects(Races::QUILBOAR), "same type as target");
    assert_ne!(
        hand[0],
        cid("BG20_100"),
        "a different minion, not the target"
    );
}

#[test]
fn seafloor_recruiter_does_nothing_when_rightmost() {
    let mut g = game(1402);
    g.players[0].tier = 4;
    set_board(&mut g, 0, &["BG20_100", "BG34_925"]);
    let eid = g.players[0].board[1].eid;
    let rally = script(cid("BG34_925")).unwrap().rally.unwrap();
    {
        let mut c = combat_ctx(&mut g);
        let me = me_of(&c, 0, eid);
        rally(&mut c, me, 0);
    }
    assert!(hand_cards(&g, 0).is_empty());
}

#[test]
fn golden_seafloor_recruiter_casts_twice() {
    let mut g = game(1403);
    g.players[0].tier = 4;
    set_board(&mut g, 0, &["BG34_925_G", "BG20_100"]);
    let eid = g.players[0].board[0].eid;
    let rally = script(cid("BG34_925")).unwrap().rally.unwrap();
    {
        let mut c = combat_ctx(&mut g);
        let me = me_of(&c, 0, eid);
        rally(&mut c, me, 0);
    }
    assert_eq!(hand_cards(&g, 0).len(), 2, "golden: twice");
}

// ══════════════════════════════════════════════════════════════════════
// BG35_921 Abyssal Bruiser
// ══════════════════════════════════════════════════════════════════════

#[test]
fn abyssal_bruiser_grows_with_each_tavern_spell() {
    let mut g = game(1501);
    give(&mut g, 0, "BG35_921");
    play_last(&mut g, 0);
    assert_eq!(stats(&g, 0)[0], (2, 1));
    assert!(
        g.players[0].board[0].has(Kw::DIVINE_SHIELD),
        "printed Divine Shield"
    );
    // Add a dummy minion for the spell to hit (Bruiser takes only the "Tavern spells this game" aura, not this spell's
    // buff).
    let dummy = minion(&mut g, 0, "BG20_100");
    g.players[0].board.push(dummy);
    for _ in 0..2 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 1);
    }
    assert_eq!(stats(&g, 0)[0], (2 + 2 * 2, 1 + 2), "2 spells: +2/+1 each");
    assert_eq!(stats(&g, 0)[1], (2 + 4, 1 + 4), "dummy took both spells");
}

#[test]
fn abyssal_bruiser_counts_spells_cast_before_it_was_played() {
    let mut g = game(1502);
    set_board(&mut g, 0, &["BG20_100"]);
    // Cast 2 Tavern spells before it arrives (the count is player-level, so they must be counted afterwards).
    for _ in 0..2 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    give(&mut g, 0, "BG35_921");
    play_last(&mut g, 0);
    let bruiser = g.players[0].board.last().unwrap();
    assert_eq!((bruiser.atk, bruiser.hp), (2 + 4, 1 + 2));
}

// ══════════════════════════════════════════════════════════════════════
// BG36_622 Torrential Ruiner
// ══════════════════════════════════════════════════════════════════════

#[test]
fn torrential_ruiner_buffs_only_for_spells_on_a_naga() {
    // [Ruiner (Naga), Quilboar, Naga]
    let mut g = game(1601);
    set_board(&mut g, 0, &["BG36_622", "BG20_100", "BG23_004"]);
    let before = stats(&g, 0);
    // Cast on a non-Naga (slot 2): no trigger.
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 1);
    let mid = stats(&g, 0);
    assert_eq!(mid[0], before[0], "non-Naga target: no Ruiner buff");
    // Cast on a Naga (slot 3): all minions +2/+3 (the target also gets the spell's own +2/+2).
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 2);
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - mid[0].0, after[0].1 - mid[0].1), (2, 3));
    assert_eq!((after[1].0 - mid[1].0, after[1].1 - mid[1].1), (2, 3));
    assert_eq!(
        (after[2].0 - mid[2].0, after[2].1 - mid[2].1),
        (2 + 2, 3 + 2)
    );
}

// ══════════════════════════════════════════════════════════════════════
// BG36_921 Fleeing Fugitive
// ══════════════════════════════════════════════════════════════════════

#[test]
fn fleeing_fugitive_gains_health_only_when_aimed_at() {
    let mut g = game(1701);
    set_board(&mut g, 0, &["BG36_921", "BG20_100"]);
    let before = stats(&g, 0);
    // A spell on this minion: +2/+2 (the spell) + 0/+1 (the trigger).
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0)[0], (before[0].0 + 2, before[0].1 + 3));
    // A spell on another minion: no more Health.
    let after = stats(&g, 0);
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 1);
    assert_eq!(stats(&g, 0)[0], after[0]);

    // Golden: +2 Health.
    let mut g = game(1702);
    set_board(&mut g, 0, &["BG36_921_G"]);
    let before = stats(&g, 0)[0];
    assert_eq!(before, (10, 4));
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0)[0], (12, 4 + 2 + 2));
}

// ══════════════════════════════════════════════════════════════════════
// BG36_508 Cagey Conjurer
// ══════════════════════════════════════════════════════════════════════

#[test]
fn cagey_conjurer_activate_casts_two_tavern_spells_at_itself() {
    // Narrow the spell pool to one targeted stat spell: both casts must land on this minion.
    let mut g = game(1801);
    g.spell_universe = vec![cid("BG28_897")].into();
    set_board(&mut g, 0, &["BG36_508"]);
    let gold = g.players[0].gold;
    g.apply(0, Action::Activate(0)).expect("activate");
    assert_eq!(g.players[0].gold, gold - 1, "Activate (1)");
    assert_eq!(g.players[0].stats.tavern_spells_cast, 2);
    let after = stats(&g, 0)[0];
    assert_eq!(after, (5 + 2 * 2, 3 + 2 * 2), "both casts target this");
}

#[test]
fn golden_cagey_conjurer_casts_four_tavern_spells() {
    let mut g = game(1802);
    g.spell_universe = vec![cid("BG28_897")].into();
    set_board(&mut g, 0, &["BG36_508_G"]);
    g.apply(0, Action::Activate(0)).expect("activate");
    assert_eq!(g.players[0].stats.tavern_spells_cast, 4);
    let after = stats(&g, 0)[0];
    assert_eq!(after, (10 + 4 * 2, 6 + 4 * 2));
}
