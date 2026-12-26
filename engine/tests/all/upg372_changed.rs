//! Behaviour and card text assertions for the 50 cards changed in 37.2.0.258741.
//!
//! Each card's values are pinned to the 37.2 card text: the normal card's numbers from the normal text, the golden
//! card's from the golden card's own text (the script uses `me.g()`); the final values of the `{0}/{1}` placeholders
//! are in the card table.

#[allow(unused_imports)]
use crate::common::*;

use hsbg_engine::content::{BLOOD_GEM, TENTACLE};
use hsbg_engine::event::Event;
use hsbg_engine::state::{Item, Pending, ShopSlot};

// ---------------------------------------------------------------------------- fixtures

/// Tavern Coin: "Gain 1 Gold." (a Tavern spell with no target)
const COIN: &str = "BG28_810";
/// Tavern Dish Banana: "Give a minion +2/+2."
const DISH_BANANA: &str = "BG28_897";
/// Suspicious Prisonguard: 3/3, no type, no trigger (a quiet target/body).
const GUARD: &str = "BG36_345";
/// 1/1 Imp (Demon, no text).
const IMP: &str = "BG_BRM_006t";
/// 1/1 Beast (no text; not the bat with Rally).
const BEAST: &str = "BG36_200t";
/// 4/4 Magnetic Mech (no text).
const MECH: &str = "BG34_Giant_610t";
/// 1/1 Pirate (no text).
const PIRATE: &str = "BGS_061t";
/// 1/1 Elemental (no text).
const ELEMENTAL: &str = "BG22_HERO_001p_t1et";
/// Repair Job: "Give a minion +4/+8."
const REPAIR_JOB: &str = "BG36_624";

/// Replace player 0's Tavern with `ids` (as the existing fixtures do).
fn shop(g: &mut Game, ids: &[&str]) {
    g.players[0].shop.clear();
    for id in ids {
        let m = minion(g, 0, id);
        g.players[0]
            .shop
            .push(ShopSlot::new(m.eid, Item::Minion(m)));
    }
}

fn shop_stats(g: &Game) -> Vec<(i32, i32)> {
    g.players[0]
        .shop
        .iter()
        .filter_map(|s| s.item.as_minion())
        .map(|m| (m.atk, m.max_hp))
        .collect()
}

/// Give player 0 a card and play it (the last card in hand).
fn cast(g: &mut Game, id: &str) {
    give(g, 0, id);
    play_last(g, 0);
}

fn hand_count(g: &Game, p: PlayerId, id: &str) -> usize {
    g.players[p]
        .hand
        .iter()
        .filter(|h| h.item.card() == cid(id))
        .count()
}

fn has_kw(g: &Game, p: PlayerId, idx: usize, k: Kw) -> bool {
    g.players[p].board[idx].has(k)
}

/// Run player 0's `script.end_of_turn` once (without ending the turn or fighting).
fn end_of_turn(g: &mut Game) {
    g.with_recruit(0, |c| {
        c.run_board_hook(0, |s| s.end_of_turn, 1, "end of turn");
    });
}

/// A synthetic 15/15 golden body (put it on the board, then mark it golden by hand).
fn golden_body(g: &mut Game) -> Minion {
    let mut m = minion(g, 0, "BG29_864_Gt"); // 10/10 token with no text
    m.golden = true;
    m
}

// ------------------------------------------------------------------ numeric-keyword 14

#[test]
fn sanguine_champion_battlecry_and_deathrattle_give_one_one() {
    // "Battlecry and Deathrattle: Your Blood Gems give an extra +1/+1 this game."
    for (card, k) in [("BG23_017", 1), ("BG23_017_G", 2)] {
        let mut g = game(37_201);
        g.players[0].gold = 10;
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        let st = &g.players[0].stats;
        assert_eq!((st.gem_atk, st.gem_hp), (k, k), "{card}");
        // The golden text is +2/+2, not +4/+2.
        assert_eq!(
            db().get(cid(card)).text.contains(&format!("+{k}/+{k}")),
            true,
            "{card} 卡面"
        );
    }
}

#[test]
fn felboar_consumes_after_four_spells() {
    // "After you cast 4 spells, consume a minion in the Tavern to gain its stats. (4 left!)"
    for (felboar, mult) in [("BG28_633", 1), ("BG28_633_G", 2)] {
        let mut g = game(37_202);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[felboar]);
        shop(&mut g, &[GUARD]);
        let before = stats(&g, 0)[0];
        for i in 1..=3 {
            cast(&mut g, COIN);
            assert_eq!(
                g.players[0].board[0].counter, i,
                "{felboar}: counter after {i} spells"
            );
            assert_eq!(stats(&g, 0)[0], before, "{felboar}: not yet");
            assert_eq!(shop_stats(&g), vec![(3, 3)], "{felboar}: tavern untouched");
        }
        cast(&mut g, COIN);
        assert_eq!(
            stats(&g, 0)[0],
            (before.0 + 3 * mult, before.1 + 3 * mult),
            "{felboar}: 4th spell consumes"
        );
        assert!(shop_stats(&g).is_empty(), "{felboar}: consumed");
        assert_eq!(g.players[0].board[0].counter, 0, "{felboar}: 4 left again");
        // shown: the card numbers by the 37.2 text = [4, 4-counter]
        let shown = g.with_recruit(0, |c| {
            let m = c.new_minion(0, cid(felboar));
            let sh = hsbg_engine::script::Shown {
                side: 0,
                card: cid(felboar),
                golden: db().get(cid(felboar)).is_golden(),
                minion: Some(&m),
                data: 0,
            };
            hsbg_engine::script::script(cid(felboar))
                .and_then(|s| s.shown)
                .map(|f| f(c, &sh))
        });
        assert_eq!(shown, Some(vec![4, 4]), "{felboar}: shown");
    }
}

#[test]
fn surfing_sylvar_gives_two_attack_per_repeat() {
    // "At the end of your turn, give adjacent minions +2 Attack. Repeat for each friendly
    // Golden minion." (normal: +2 once; golden: it counts itself as 1 Golden minion → +4 twice = +8)
    for (card, per_repeat, repeats) in [("BG32_235", 2, 1), ("BG32_235_G", 4, 2)] {
        let mut g = game(37_203);
        set_board(&mut g, 0, &[GUARD, card, GUARD]);
        let before = stats(&g, 0);
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        assert_eq!(
            after[0],
            (before[0].0 + per_repeat * repeats, before[0].1),
            "{card}: left neighbour"
        );
        assert_eq!(
            after[2],
            (before[2].0 + per_repeat * repeats, before[2].1),
            "{card}: right neighbour"
        );
        assert_eq!(after[1], before[1], "{card}: itself unchanged");
    }
}

#[test]
fn intrepid_botanist_gives_two_attack_or_health() {
    // "Choose One - Your Tavern spells give an extra +2 Attack this game; or +2 Health."
    for (card, k) in [("BG32_237", 2), ("BG32_237_G", 4)] {
        let mut g = game(37_204);
        g.players[0].gold = 10;
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        g.apply(0, Action::Choose(0)).unwrap();
        assert_eq!(g.players[0].stats.spell_atk, k, "{card}: +Attack");
        assert_eq!(g.players[0].stats.spell_hp, 0, "{card}");

        let mut g = game(37_204);
        g.players[0].gold = 10;
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        g.apply(0, Action::Choose(1)).unwrap();
        assert_eq!(g.players[0].stats.spell_atk, 0, "{card}");
        assert_eq!(g.players[0].stats.spell_hp, k, "{card}: +Health");
    }
}

#[test]
fn timewarp_hooktail_three_three_and_nomi_five_five() {
    // Hooktail: "Whenever you cast a Tavern spell, give your minions +3/+3."
    for (hooktail, k) in [("BG34_Giant_015", 3), ("BG34_Giant_015_G", 6)] {
        let mut g = game(37_205);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[hooktail, GUARD]);
        let before = stats(&g, 0);
        cast(&mut g, COIN);
        let after = stats(&g, 0);
        for i in 0..2 {
            assert_eq!(
                after[i],
                (before[i].0 + k, before[i].1 + k),
                "{hooktail}: minion {i}"
            );
        }
    }
    // Nomi: "After you play an Elemental, give minions in the Tavern +6/+6 this game."
    for (nomi, k) in [("BG34_Giant_032", 6), ("BG34_Giant_032_G", 12)] {
        let mut g = game(37_205);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[nomi]);
        shop(&mut g, &[GUARD]);
        give(&mut g, 0, ELEMENTAL);
        play_last(&mut g, 0);
        assert_eq!(
            shop_stats(&g),
            vec![(3 + k, 3 + k)],
            "{nomi}: Tavern this game"
        );
    }
}

#[test]
fn timewarp_lubber_spell_aura_is_two_two() {
    // "Your Tavern spells give an extra +2/+2." (golden +4/+4; the engine's spell_extra bonus)
    for (lubber, extra) in [("BG34_Giant_066", 2), ("BG34_Giant_066_G", 4)] {
        let mut g = game(37_206);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[lubber, GUARD]);
        give(&mut g, 0, DISH_BANANA);
        cast_on(&mut g, 0, 1);
        assert_eq!(
            stats(&g, 0)[1],
            (3 + 2 + extra, 3 + 2 + extra),
            "{lubber}: +2/+2 from the spell plus the aura"
        );
    }
}

#[test]
fn timewarp_saurolisk_rewinder_and_hyena_numbers() {
    // Saurolisk: "After you trigger a Deathrattle, gain +5/+4 permanently."
    for (card, gain) in [("BG34_Giant_202", (5, 4)), ("BG34_Giant_202_G", (10, 8))] {
        let mut g = game(37_207);
        set_board(&mut g, 0, &[card, GUARD]);
        let before = stats(&g, 0);
        {
            let mut c = combat_ctx(&mut g);
            c.emit(Event::DeathrattleTriggered { side: 0, eid: 0 });
        }
        let after = stats(&g, 0);
        assert_eq!(
            after[0],
            (before[0].0 + gain.0, before[0].1 + gain.1),
            "{card}"
        );
    }
    // Rewinder: "After your hero takes damage, rewind it and give your Demons +1 Health."
    for (card, k) in [("BG34_Giant_300", 1), ("BG34_Giant_300_G", 2)] {
        let mut g = game(37_207);
        set_board(&mut g, 0, &[card, IMP]);
        let hp = g.players[0].health;
        g.with_recruit(0, |c| c.hero_damage(0, 3));
        assert_eq!(g.players[0].health, hp, "{card}: rewound");
        assert_eq!(stats(&g, 0)[1], (1, 1 + k), "{card}: Demons +Health");
    }
    // Hyena: "Whenever a friendly Beast dies, gain +3/+4 permanently."
    for (card, gain) in [("BG34_Giant_581", (3, 4)), ("BG34_Giant_581_G", (6, 8))] {
        let mut g = game(37_207);
        set_board(&mut g, 0, &[card, BEAST]);
        let before = stats(&g, 0);
        {
            let mut c = combat_ctx(&mut g);
            c.emit(Event::Died {
                side: 0,
                eid: 0,
                card: cid(BEAST),
                races: Races::BEAST,
            });
        }
        let after = stats(&g, 0);
        assert_eq!(
            after[0],
            (before[0].0 + gain.0, before[0].1 + gain.1),
            "{card}"
        );
    }
}

#[test]
fn imp_filtrator_triggers_every_seven_gold() {
    // "After you spend 7 Gold, give minions in the Tavern +4/+4 this game. (7 Gold left!)"
    for (card, k) in [
        ("BG34_PreMadeChamp_013", 4),
        ("BG34_PreMadeChamp_013_G", 8),
    ] {
        let mut g = game(37_208);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card]);
        shop(&mut g, &[GUARD]);
        g.with_recruit(0, |c| c.spend_gold(0, 6));
        assert_eq!(g.players[0].board[0].counter, 6, "{card}: 1 Gold left");
        assert_eq!(g.players[0].stats.tavern_atk, 0, "{card}");
        g.with_recruit(0, |c| c.spend_gold(0, 1)); // 7 = once
        assert_eq!(g.players[0].stats.tavern_atk, k, "{card}");
        assert_eq!(g.players[0].stats.tavern_hp, k, "{card}");
        assert_eq!(shop_stats(&g), vec![(3 + k, 3 + k)], "{card}");
        assert_eq!(g.players[0].board[0].counter, 0, "{card}: 7 Gold left again");
    }
}

#[test]
fn lurking_leviathan_gives_two_attack_and_improves() {
    // "Whenever you summon a Beast, give it +3 Attack and improve this permanently."
    for (card, first, second) in [("BG35_602", 3, 6), ("BG35_602_G", 6, 12)] {
        let mut g = game(37_209);
        set_board(&mut g, 0, &[card]);
        g.with_recruit(0, |c| {
            c.summon_card(0, 1, cid(BEAST), 1);
        });
        assert_eq!(g.players[0].board[1].atk, 1 + first, "{card}: first Beast");
        g.with_recruit(0, |c| {
            c.summon_card(0, 2, cid(BEAST), 1);
        });
        assert_eq!(
            g.players[0].board[2].atk,
            1 + second,
            "{card}: improved Beast"
        );
    }
}

#[test]
fn devilish_distractor_one_one_and_harbinger_one_one() {
    // Devilish Distractor: "Whenever you cast a spell on this, minions in the Tavern +1/+2."
    for (card, k) in [("BG36_762", 1), ("BG36_762_G", 2)] {
        let mut g = game(37_210);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card]);
        shop(&mut g, &[GUARD]);
        give(&mut g, 0, DISH_BANANA);
        cast_on(&mut g, 0, 0);
        assert_eq!(shop_stats(&g), vec![(3 + k, 3 + 2 * k)], "{card}");
    }
    // Harbinger Aph'lass: "Whenever you discard a card, give your Deity +1/+1 and improve this."
    for (card, k) in [("BGFYM_005", 1), ("BGFYM_005_G", 2)] {
        let mut g = game(37_210);
        set_board(&mut g, 0, &[card]);
        let (a, h) = {
            let d = g.players[0].deity.clone().expect("fixture has a Deity");
            (d.atk, d.hp)
        };
        let hid = give(&mut g, 0, GUARD);
        g.with_recruit(0, |c| {
            hsbg_engine::recruit::discard_card(c, 0, hid).unwrap();
        });
        let d = g.players[0].deity.clone().unwrap();
        assert_eq!((d.atk, d.hp), (a + k, h + k), "{card}: Deity");
        assert_eq!(g.players[0].board[0].counter, k, "{card}: improved");
    }
}

// ------------------------------------------------------------------------ redesign 34

#[test]
fn stone_age_slab_is_an_activate_for_the_next_buy() {
    // "Activate (0): Give the next minion you buy this turn +20/+20 and double its stats."
    // The golden one is "triple its stats".
    for (card, mult) in [("BG34_950", 2), ("BG34_950_G", 3)] {
        let mut g = game(37_301);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card]);
        // Not activated: buying adds nothing.
        shop(&mut g, &[GUARD]);
        g.apply(0, Action::Buy(0)).unwrap();
        let plain = g
            .players[0]
            .hand
            .iter()
            .filter_map(|h| h.item.as_minion())
            .last()
            .map(|m| (m.atk, m.max_hp))
            .unwrap();
        assert_eq!(plain, (3, 3), "{card}: not armed");
        // Activated, then buy a 1/1 Imp: (1+20)*mult.
        shop(&mut g, &[IMP]);
        g.apply(0, Action::Activate(0)).unwrap();
        g.apply(0, Action::Buy(0)).unwrap();
        let armed = g
            .players[0]
            .hand
            .iter()
            .filter_map(|h| h.item.as_minion())
            .last()
            .map(|m| (m.atk, m.max_hp))
            .unwrap();
        assert_eq!(armed, ((1 + 30) * mult, (1 + 30) * mult), "{card}");
    }
}

#[test]
fn timewarp_devourer_and_tipper_are_activates() {
    // Devourer: "Activate (0): Consume another friendly minion to gain its stats and 3 Gold."
    for (card, mult) in [("BG34_Giant_583", 1), ("BG34_Giant_583_G", 2)] {
        let mut g = game(37_302);
        g.players[0].gold = 10;
        set_board(&mut g, 0, &[card, GUARD]);
        let base = (db().get(cid(card)).atk, db().get(cid(card)).hp);
        g.apply(0, Action::Activate(0)).unwrap();
        let Some(Pending::Target { options, .. }) = g.players[0].pending.last().cloned() else {
            panic!("{card}: expected a target")
        };
        assert_eq!(options, vec![g.players[0].board[1].eid], "{card}: another minion");
        g.apply(0, Action::Choose(0)).unwrap();
        assert_eq!(
            stats(&g, 0),
            vec![(base.0 + 3 * mult, base.1 + 3 * mult)],
            "{card}: stats"
        );
        assert_eq!(g.players[0].gold, 10 + 3 * mult, "{card}: Gold");
    }
    // Tipper: "Activate (1): Increase your maximum Gold by 1."
    for (card, k) in [("BG34_Giant_604", 1), ("BG34_Giant_604_G", 2)] {
        let mut g = game(37_302);
        g.players[0].gold = 10;
        set_board(&mut g, 0, &[card]);
        let before = g.players[0].max_gold_bonus;
        g.apply(0, Action::Activate(0)).unwrap();
        assert_eq!(g.players[0].gold, 9, "{card}: pays (1)");
        assert_eq!(g.players[0].max_gold_bonus, before + k, "{card}");
    }
}

#[test]
fn bloodbinder_and_bandit_are_activates() {
    // Bloodbinder: "Activate (0): Get 5 Blood Gems. They also count as Tavern spells."
    for (card, n) in [("BG34_PreMadeChamp_076", 5), ("BG34_PreMadeChamp_076_G", 10)] {
        let mut g = game(37_303);
        g.players[0].gold = 10;
        set_board(&mut g, 0, &[card]);
        g.apply(0, Action::Activate(0)).unwrap();
        assert_eq!(g.players[0].hand.len(), n, "{card}");
        for h in &g.players[0].hand {
            assert!(
                matches!(h.item, Item::Spell { card, data } if card == cid(BLOOD_GEM) && data == 4),
                "{card}: Tavern-spell Blood Gem"
            );
        }
    }
    // Bandit: "Activate (0): Discard a card for this to play 3 Blood Gems on all your minions."
    for (card, k) in [("BG34_PreMadeChamp_078", 3), ("BG34_PreMadeChamp_078_G", 6)] {
        let mut g = game(37_303);
        g.players[0].gold = 10;
        set_board(&mut g, 0, &[card, GUARD]);
        let before = stats(&g, 0);
        let hid = give(&mut g, 0, IMP);
        g.apply(0, Action::Activate(0)).unwrap();
        let Some(Pending::Target { options, .. }) = g.players[0].pending.last().cloned() else {
            panic!("{card}: expected a hand target")
        };
        let i = options.iter().position(|e| *e == hid).expect("hand card");
        g.apply(0, Action::Choose(i)).unwrap();
        assert!(hand_count(&g, 0, IMP) == 0, "{card}: discarded");
        let after = stats(&g, 0);
        for j in 0..2 {
            assert_eq!(
                after[j],
                (before[j].0 + k, before[j].1 + k),
                "{card}: minion {j}"
            );
        }
    }
}

#[test]
fn prismscale_casts_azerite_empowerment_twice_at_end_of_turn() {
    // "At the end of your turn, cast Azerite Empowerment twice." (golden: four times)
    // One Azerite Empowerment = +2/+2 on all twice = +4/+4; normal 2 times = +8/+8, golden 4 times = +16/+16.
    for (card, k) in [("BG34_PreMadeChamp_022", 8), ("BG34_PreMadeChamp_022_G", 16)] {
        let mut g = game(37_304);
        set_board(&mut g, 0, &[card, GUARD]);
        let before = stats(&g, 0);
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        for i in 0..2 {
            assert_eq!(
                after[i],
                (before[i].0 + k, before[i].1 + k),
                "{card}: minion {i}"
            );
        }
    }
}

#[test]
fn sindorei_straight_shot_removes_taunt_reborn_and_resilient() {
    // "Rally: Remove Taunt, Reborn, and Resilient from the target."
    let mut g = game(37_305);
    set_board(&mut g, 0, &["BG25_016"]);
    set_board(&mut g, 1, &[GUARD]);
    let mut c = combat_ctx(&mut g);
    let shooter = c.boards[0][0].eid;
    let target = c.boards[1][0].eid;
    for k in Kw::BONUS {
        c.boards[1][0].give(k);
    }
    c.boards[1][0].give(Kw::STEALTH);
    c.boards[1][0].give(Kw::POISONOUS);
    hsbg_engine::combat::run_rally(&mut c, 0, shooter, target);
    let m = c.minion(target).unwrap();
    for k in Kw::BONUS {
        let removed = [Kw::TAUNT, Kw::REBORN, Kw::RESILIENT].contains(&k);
        assert_eq!(m.has(k), !removed, "{k:?}");
    }
    assert!(m.has(Kw::STEALTH));
    assert!(m.has(Kw::POISONOUS));
}

#[test]
fn tichondrius_two_two_and_improves_at_end_of_turn() {
    // "After your hero takes damage, give your Demons +2/+2. At the end of your turn, improve this."
    for (card, first, second) in [("BG26_523", 2, 4), ("BG26_523_G", 4, 8)] {
        let mut g = game(37_306);
        set_board(&mut g, 0, &[card, IMP]);
        let before = stats(&g, 0)[1];
        g.with_recruit(0, |c| c.hero_damage(0, 3));
        assert_eq!(
            stats(&g, 0)[1],
            (before.0 + first, before.1 + first),
            "{card}: first"
        );
        end_of_turn(&mut g);
        g.with_recruit(0, |c| c.hero_damage(0, 3));
        assert_eq!(
            stats(&g, 0)[1],
            (before.0 + first + second, before.1 + first + second),
            "{card}: improved"
        );
    }
}

#[test]
fn hackerfin_repeats_per_distinct_bonus_keyword() {
    // "Battlecry: Give your other minions +3/+2. Repeat for each different Bonus Keyword in
    // your warband." — 1 different keyword → 1 repeat (2 times in all).
    for (card, a, h) in [("BG31_148", 3, 2), ("BG31_148_G", 6, 4)] {
        let mut g = game(37_307);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[GUARD]);
        g.players[0].board[0].give(Kw::TAUNT);
        let before = stats(&g, 0)[0];
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        assert_eq!(
            stats(&g, 0)[0],
            (before.0 + 2 * a, before.1 + 2 * h),
            "{card}: one distinct Bonus Keyword repeats once"
        );

        // With no Bonus Keyword it gives once.
        let mut g = game(37_307);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[GUARD]);
        let before = stats(&g, 0)[0];
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        assert_eq!(
            stats(&g, 0)[0],
            (before.0 + a, before.1 + h),
            "{card}: no keyword, once"
        );
    }
}

#[test]
fn timewarp_nalaa_end_of_turn_and_per_tavern_spell() {
    // "At end of turn, give a friendly minion of each type +3/+3. (Improved by each Tavern
    // spell you've cast this turn!)"
    for (card, k) in [("BG34_Giant_205", 3), ("BG34_Giant_205_G", 6)] {
        let mut g = game(37_308);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card, IMP]); // ALL-type + Demon: one each
        let before = stats(&g, 0);
        cast(&mut g, COIN);
        cast(&mut g, COIN); // 2 Tavern spells this turn
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        let want = k * (1 + 2);
        assert_eq!(
            after[0],
            (before[0].0 + want, before[0].1 + want),
            "{card}: Nalaa"
        );
        assert_eq!(
            after[1],
            (before[1].0 + want, before[1].1 + want),
            "{card}: Demon"
        );
    }
}

#[test]
fn sensei_casts_repair_job_on_adjacent_mechs() {
    // "At the end of your turn, cast Repair Job on adjacent Mechs." (golden: twice each)
    for (card, k) in [("BG34_Giant_209", 1), ("BG34_Giant_209_G", 2)] {
        let mut g = game(37_309);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[MECH, card, MECH]);
        let before = stats(&g, 0);
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        // Repair Job = +4/+8 each cast; golden casts twice.
        assert_eq!(
            after[0],
            (before[0].0 + 4 * k, before[0].1 + 8 * k),
            "{card}: left Mech"
        );
        assert_eq!(
            after[2],
            (before[2].0 + 4 * k, before[2].1 + 8 * k),
            "{card}: right Mech"
        );
        assert_eq!(after[1], before[1], "{card}: the Sensei is not a Mech");
    }
}

#[test]
fn painter_buffs_your_minions_and_improves_on_low_tier_cards() {
    // "At the end of your turn, give your minions +1/+1. After you play a card from Tier 3 or
    // below, improve this."
    for (card, first, second) in [("BG34_Giant_319", 1, 2), ("BG34_Giant_319_G", 2, 4)] {
        let mut g = game(37_310);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card, GUARD]);
        let before = stats(&g, 0);
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        for i in 0..2 {
            assert_eq!(
                after[i],
                (before[i].0 + first, before[i].1 + first),
                "{card}: first end of turn, minion {i}"
            );
        }
        // Play a Tier 1 card → it improves.
        give(&mut g, 0, PIRATE);
        play_last(&mut g, 0);
        g.players[0].gold = 20;
        // No selling; end the turn, and all get +second.
        let before = stats(&g, 0);
        end_of_turn(&mut g);
        let after = stats(&g, 0);
        for i in 0..before.len() {
            assert_eq!(
                after[i],
                (before[i].0 + second, before[i].1 + second),
                "{card}: improved, minion {i}"
            );
        }
    }
}

#[test]
fn collector_needs_another_golden_minion() {
    // "Rally: If you control another Golden minion, gain Divine Shield."
    for card in ["BG34_Giant_680", "BG34_Giant_680_G"] {
        // Only one golden minion (besides itself) → it gains Divine Shield.
        let mut g = game(37_311);
        set_board(&mut g, 0, &[card]);
        let body = golden_body(&mut g);
        g.players[0].board.push(body);
        let eid = g.players[0].board[0].eid;
        let mut c = combat_ctx(&mut g);
        c.trigger_rally(0, eid, 0);
        assert!(
            c.minion(eid).unwrap().has(Kw::DIVINE_SHIELD),
            "{card}: another Golden minion"
        );

        // No golden minion (itself not counted) → it gains none.
        let mut g = game(37_311);
        set_board(&mut g, 0, &[card, GUARD]);
        let eid = g.players[0].board[0].eid;
        let mut c = combat_ctx(&mut g);
        c.trigger_rally(0, eid, 0);
        assert!(
            !c.minion(eid).unwrap().has(Kw::DIVINE_SHIELD),
            "{card}: normal minions only"
        );
    }
}

#[test]
fn hooktusk_buffs_other_pirates_two_two() {
    // "After you Discover a card, give your other Pirates +2/+2. (Improved by Golden minions
    // you played this game!)"
    for (card, base) in [("BG36_344", 2), ("BG36_344_G", 4)] {
        let mut g = game(37_312);
        set_board(&mut g, 0, &[card]);
        let pirate = minion(&mut g, 0, PIRATE);
        g.players[0].board.push(pirate);
        let before = stats(&g, 0);
        g.players[0].stats.golden_played = 0;
        g.with_recruit(0, |c| {
            c.emit(Event::Discovered {
                side: 0,
                card: cid(PIRATE),
                hid: 0,
            });
        });
        let after = stats(&g, 0);
        assert_eq!(after[0], before[0], "{card}: Hooktusk itself is not buffed");
        assert_eq!(
            after[1],
            (before[1].0 + base, before[1].1 + base),
            "{card}: other Pirate"
        );

        // Golden minions played this game = 1 → improved by 1 step.
        let before = stats(&g, 0);
        g.players[0].stats.golden_played = 1;
        g.with_recruit(0, |c| {
            c.emit(Event::Discovered {
                side: 0,
                card: cid(PIRATE),
                hid: 0,
            });
        });
        let after = stats(&g, 0);
        assert_eq!(
            after[1],
            (before[1].0 + 2 * base, before[1].1 + 2 * base),
            "{card}: improved"
        );
    }
}

#[test]
fn rescue_bot_battlecry_and_deathrattle_get_repair_jobs() {
    // "Taunt Battlecry and Deathrattle: Get a Repair Job." (golden: 2)
    for (card, n) in [("BG36_854", 1), ("BG36_854_G", 2)] {
        let mut g = game(37_313);
        g.players[0].gold = 20;
        give(&mut g, 0, card);
        play_last(&mut g, 0);
        assert_eq!(hand_count(&g, 0, REPAIR_JOB), n, "{card}: Battlecry");
    }
}

#[test]
fn mukla_gives_tavern_dish_bananas_each_turn() {
    // "At the start of each turn, get 2 Tavern Dish Bananas and give everyone else one."
    let mut g = game(37_314);
    g.set_hero_power(0, 0, cid("TB_BaconShop_HP_038"));
    g.start_turn();
    assert_eq!(hand_count(&g, 0, DISH_BANANA), 2, "the owner gets 2");
    for p in 1..8 {
        assert_eq!(hand_count(&g, p, DISH_BANANA), 1, "player {p} gets one");
    }
}

#[test]
fn zoatroid_and_underrot_spawn_give_one_one_tentacles() {
    // Zoatroid: "When you sell this, get a 1/1 Tentacle."
    for (card, n) in [("BG36_098", 1), ("BG36_098_G", 2)] {
        let mut g = game(37_315);
        g.players[0].gold = 20;
        set_board(&mut g, 0, &[card]);
        g.apply(0, Action::Sell(0)).unwrap();
        assert_eq!(hand_count(&g, 0, TENTACLE), n, "{card}");
        for h in &g.players[0].hand {
            if let Some(m) = h.item.as_minion() {
                assert_eq!((m.atk, m.max_hp), (1, 1), "{card}: 1/1");
                assert!(!m.has(Kw::TAUNT), "{card}: no Taunt on the 1/1");
            }
        }
    }
    // Underrot Spawn: "Deathrattle: Summon a 1/1 Tentacle. Give your minions +1 Attack."
    let mut g = game(37_315);
    set_board(&mut g, 0, &[GUARD, "BG36_116"]);
    let before = stats(&g, 0);
    {
        let mut c = combat_ctx(&mut g);
        let e = c.boards[0][1].eid;
        c.destroy(e);
        c.resolve_deaths();
        let b = &c.boards[0];
        assert_eq!(b.len(), 2, "a Tentacle came back");
        assert_eq!(b[0].atk, before[0].0 + 1, "your minions +1 Attack");
        assert_eq!(db().normal_of(b[1].card), cid(TENTACLE), "1/1 Tentacle");
        assert_eq!((b[1].atk, b[1].max_hp), (2, 1), "1/1 + the +1 Attack");
    }
}

#[test]
fn willbreaker_sells_a_linked_pair_of_tavern_spells() {
    // "When you sell this, get 2 random Tavern spells. When you cast one, discard the other."
    // The two from selling the normal card are a linked pair (casting one discards the other; the engine's
    // `play_hand_spell` settles it).
    let mut g = game(37_316);
    g.players[0].tier = 6;
    g.players[0].gold = 20;
    set_board(&mut g, 0, &["BG36_100"]);
    g.apply(0, Action::Sell(0)).unwrap();
    let spells: Vec<_> = g.players[0]
        .hand
        .iter()
        .filter(|h| h.item.as_minion().is_none())
        .collect();
    assert_eq!(spells.len(), 2, "2 random Tavern spells");
    assert_eq!(spells[0].link, spells[1].hid, "linked pair");
    assert_eq!(spells[1].link, spells[0].hid, "linked pair");
    // Golden: 4 cards in one linked group (cast 2, discard the others).
    let mut g = game(37_316);
    g.players[0].tier = 6;
    g.players[0].gold = 20;
    set_board(&mut g, 0, &["BG36_100_G"]);
    g.apply(0, Action::Sell(0)).unwrap();
    let spells: Vec<_> = g.players[0]
        .hand
        .iter()
        .filter(|h| h.item.as_minion().is_none())
        .collect();
    assert_eq!(spells.len(), 4, "4 random Tavern spells");
    let group = spells[0].group;
    assert_ne!(group, 0, "one linked group");
    assert!(spells.iter().all(|h| h.group == group && h.group_left == 2));
}

// --------------------------------------------------------------- text-only / data-only

#[test]
fn text_only_37_2_changes_are_locked() {
    let text = |id: &str| db().get(cid(id)).text.clone();
    // "When you have space" → "Once you have space" (wording; when_space settles the behaviour once)
    assert!(text("BG22_HERO_000p_Alt").contains("Once you have space next combat"));
    assert!(text("BG22_HERO_002p").contains("Once you have space each combat"));
    assert!(text("BG22_HERO_003p").contains("Once you have space each combat"));
    assert!(text("BG23_HERO_201p").contains("Once you have space each combat"));
    assert!(text("BG25_HERO_103p").contains("Once you have space, resummon"));
    assert!(text("BG27_556").contains("Once you have space each combat"));
    assert!(text("BG28_603").contains("Once you have space in combat"));
    // "twice its stats" → "double its stats"
    assert!(text("BG31_871").contains("gain its stats"));
    assert!(text("BG31_871_G").contains("gain double its stats"));
    // "by (1)" → "by 1"
    assert_eq!(text("BG34_Giant_082"), "Avenge (4): Increase your maximum Gold by 1.");
    // Bold text and wording on the card
    assert!(text("BG34_Giant_684").contains("(except Timewarped Mythrax)"));
    assert_eq!(text("BG36_098"), "When you sell this, get a 1/1 Tentacle.");
    assert_eq!(
        text("BG36_100"),
        "When you sell this, get 2 random Tavern spells. When you cast one, discard the other."
    );
    // In the string, 0/2 Taunt → 1/1
    assert!(text("BG36_116").contains("1/1 Tentacle"));
    assert!(text("BG36_100_G").contains("When you cast two, discard the others"));
    // Keyword only: Taunt added (data)
    assert!(db().get(cid("BG36_113")).kw.has(Kw::TAUNT));
    assert!(text("BG36_113").contains("Taunt, Reborn"));
    // "Pirates" → "other Pirates" (the script is tested elsewhere)
    assert!(text("BG36_344").contains("your other Pirates +2/+2"));
}

#[test]
fn mission_deity_and_rate_data_are_37_2() {
    let text = |id: &str| db().get(cid(id)).text.clone();
    // Became a Mission: same numbers (6 Attack / 35 damage), the text gains Mission:.
    assert!(text("BG35_814").starts_with("Mission:"));
    assert!(text("BG35_814").contains("gain Divine Shield permanently."));
    assert!(text("BG36_763").starts_with("Mission:"));
    assert!(text("BG36_763").contains("(30 left!)"));
    assert!(text("BG36_763_G").contains("get two Golden Touches"));
    // Deity (4): the threshold comes from the data (C'Thun / Y'Shaarj = 4).
    assert_eq!(db().get(cid("BGFYM_000")).deity, 4);
    assert_eq!(db().get(cid("BGFYM_011")).deity, 4);
    assert!(text("BGFYM_000").starts_with("Deity (4)."));
    assert!(text("BGFYM_000_G").contains("give double this minion's stats"));
    assert!(text("BGFYM_011").starts_with("Deity (4)."));
    // Goldrinn gives a permanent +6/+6 this game (wherever they are).
    assert_eq!(
        text("BGS_018"),
        "Deathrattle: Your Beasts have +6/+6 this game (wherever they are)."
    );
}

#[test]
fn goldrinn_gives_beasts_six_six_for_the_game_wherever_they_are() {
    // "Deathrattle: Your Beasts have +6/+6 this game (wherever they are)."
    let mut g = game(37_318);
    set_board(&mut g, 0, &["BGS_018", BEAST]);
    let hid = give(&mut g, 0, BEAST);
    let beast_before = stats(&g, 0)[1];
    {
        let mut c = combat_ctx(&mut g);
        let gold = c.boards[0][0].eid;
        c.destroy(gold);
        c.resolve_deaths();
    }
    // The Beast on the battlefield.
    assert_eq!(
        stats(&g, 0)[1],
        (beast_before.0 + 6, beast_before.1 + 6),
        "warband Beast"
    );
    // The Beast in hand.
    let hand = g.players[0]
        .hand
        .iter()
        .find(|h| h.hid == hid)
        .and_then(|h| h.item.as_minion())
        .unwrap();
    assert_eq!((hand.atk, hand.max_hp), (7, 7), "hand Beast");
    // Beasts got later have the bonus too; non-Beasts do not.
    let future = g.with_recruit(0, |c| c.new_minion(0, cid(BEAST)));
    assert_eq!((future.atk, future.max_hp), (7, 7), "future Beast");
    let non_beast = g.with_recruit(0, |c| c.new_minion(0, cid(GUARD)));
    assert_eq!((non_beast.atk, non_beast.max_hp), (3, 3), "non-Beast");
}

#[test]
fn scarlet_survivor_mission_still_gains_permanent_divine_shield() {
    // "Mission: Once this reaches 6 Attack, gain Divine Shield permanently."
    let mut g = game(37_317);
    set_board(&mut g, 0, &["BG35_814"]);
    assert!(!has_kw(&g, 0, 0, Kw::DIVINE_SHIELD));
    g.with_recruit(0, |c| {
        let e = c.boards[0][0].eid;
        c.buff(e, 3, 0); // 3 → 6 Attack
    });
    assert!(has_kw(&g, 0, 0, Kw::DIVINE_SHIELD));
}

#[test]
fn acidmaw_and_route_data_lock() {
    // Some redesigned cards only changed text or mechanic tags; pin their 37.2 card text too, so the data cannot slip
    // back.
    let cases = [
        (
            "BG34_Giant_066",
            "The Tavern always offers 1 extra Tavern spell. Your Tavern spells give an extra +2/+2.",
        ),
        ("BG34_Giant_202", "After you trigger a Deathrattle, gain +5/+4 permanently."),
        (
            "BG34_Giant_300",
            "After your hero takes damage, rewind it and give your Demons +1 Health.",
        ),
        (
            "BG34_Giant_581",
            "Whenever a friendly Beast dies, gain +3/+4 permanently.",
        ),
        (
            "BG34_PreMadeChamp_013",
            "After you spend 7 Gold, give minions in the Tavern +4/+4 this game. (7 Gold left!)",
        ),
        (
            "BG35_602",
            "Whenever you summon a Beast, give it +3 Attack and improve this permanently.",
        ),
        (
            "BG36_762",
            "Whenever you cast a spell on this, give minions in the Tavern +1/+2 this game.",
        ),
        (
            "BGFYM_005",
            "Whenever you discard a card, give your Deity +1/+1 and improve this.",
        ),
        (
            "BG34_Giant_205",
            "At end of turn, give a friendly minion of each type +3/+3. (Improved by each Tavern \
             spell you've cast this turn!)",
        ),
        ("BG34_Giant_209", "At the end of your turn, cast Repair Job on adjacent Mechs."),
        (
            "BG34_Giant_305",
            "Avenge (5): Get a Blood Gem. Your Blood Gems give an extra +1/+1 this game.",
        ),
        (
            "BG34_Giant_319",
            "At the end of your turn, give your minions +1/+1. After you play a card from Tier 3 \
             or below, improve this.",
        ),
        (
            "BG36_344",
            "After you Discover a card, give your other Pirates +2/+2. (Improved by Golden \
             minions you played this game!)",
        ),
        (
            "BG34_Giant_680",
            "Also damages adjacent minions. Rally: If you control another Golden minion, gain \
             Divine Shield.",
        ),
        (
            "BG34_Giant_684",
            "Start of Combat: Gain the stats of 3 friendly minions of different types (except \
             Timewarped Mythrax).",
        ),
    ];
    for (id, want) in cases {
        assert_eq!(db().get(cid(id)).text, want, "{id}");
    }
}

