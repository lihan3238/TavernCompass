//! `legal_mask`'s `A_CANCEL` escape: open only for "not one option of a paid trinket offer is affordable".
//!
//! Contract: an action `legal_mask` allows is always accepted by `apply`. `recruit.rs::cancel` returns `Ok` only for
//! paid trinket offers and `nothing to cancel` for everything else, so the escape matches it exactly (otherwise a hero
//! choice with no option would be "legal by the mask, an error from `apply`"). This file pins both sides down:
//!
//! 1. a "no option" pending choice that is not a trinket → the mask is all False and `apply(Cancel)` errors (both
//!    agree); 2. a paid trinket offer with nothing affordable (ordinary or replacing) → the mask has `A_CANCEL`,
//!    `apply` succeeds and the offer is removed; 3. affordable or free trinket offers, and a Timewarp that can be
//!    "left" when nothing is affordable → no `A_CANCEL`; 4. cancellable target choices (spell / hero power /
//!    activation) stay cancellable; 5. whole bot games, at every pending decision: each action the mask allows is
//!    accepted by `apply` on a copy.

use hsbg_engine::RulesConfig;
use hsbg_engine::actions::{A_CANCEL, A_CHOOSE, Action, N_ACTIONS};
use hsbg_engine::bot;
use hsbg_engine::cards::{CardId, cid, db};
use hsbg_engine::engine::{Game, Phase};
use hsbg_engine::state::{Continuation, Item, Pending};

/// A game past hero selection (every seat takes hero 0), in the recruit phase of turn 1.
fn recruit_game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    for p in 0..8 {
        g.apply(p, Action::Choose(0)).unwrap();
    }
    assert_eq!(g.phase, Phase::Recruit);
    assert_eq!(g.turn, 1);
    g
}

/// A trinket with a positive cost (the first in this lobby's trinket universe).
fn dear_trinket(g: &Game) -> CardId {
    *g.trinket_universe
        .iter()
        .find(|t| db().get(**t).cost > 0)
        .expect("饰品宇宙里应有有费用的饰品")
}

/// Contract check: each action `p`'s mask allows (`A_CANCEL` included) is accepted by `apply` on a copy of the game.
/// The original is not changed. Returns the mask for further assertions.
fn check_mask_matches_apply(g: &Game, p: usize, what: &str) -> Vec<bool> {
    let mask = g.legal_mask(p);
    assert_eq!(mask.len(), N_ACTIONS);
    let mut h = g.clone();
    assert_eq!(
        mask[A_CANCEL],
        h.apply(p, Action::Cancel).is_ok(),
        "{what}: mask 与 apply 对 A_CANCEL 不一致"
    );
    for (a, ok) in mask.iter().enumerate() {
        if *ok {
            let mut h = g.clone();
            let r = h.apply_index(p, a);
            assert!(r.is_ok(), "{what}: mask 允许动作 {a}，apply 却拒绝：{r:?}");
        }
    }
    mask
}

#[test]
fn hero_choice_without_options_is_an_all_false_mask_not_a_cancel() {
    let mut g = crate::common::stuck_game(4601);
    assert!(matches!(
        g.players[0].pending.last(),
        Some(Pending::HeroSelect { options }) if options.is_empty()
    ));
    assert!(g.needs_action(0));
    let mask = check_mask_matches_apply(&g, 0, "空英雄选择");
    assert!(
        mask.iter().all(|v| !*v),
        "无可选项的英雄选择：mask 应如实全 False，而不是放行一个会被拒绝的 A_CANCEL"
    );
    assert!(g.apply(0, Action::Cancel).is_err());
    assert!(g.apply(0, Action::Choose(0)).is_err());
}

#[test]
fn choice_without_options_is_an_all_false_mask() {
    let source = cid("BG25_001");
    let menus: Vec<(&str, Pending)> = vec![
        ("HeroSelect", Pending::HeroSelect { options: vec![] }),
        (
            "Discover",
            Pending::Discover {
                source,
                options: vec![],
            },
        ),
        (
            "Target(battlecry)",
            Pending::Target {
                options: vec![],
                cont: Continuation::Battlecry {
                    eid: 0,
                    opt: 0,
                    played: None,
                },
            },
        ),
        (
            "HeroPowerChoice",
            Pending::HeroPowerChoice {
                options: vec![],
                slot: 0,
            },
        ),
        (
            "Quest",
            Pending::Quest {
                options: vec![],
                types: vec![],
            },
        ),
        (
            "Trinket(free)",
            Pending::Trinket {
                options: vec![],
                free: true,
                replace: None,
            },
        ),
    ];
    for (name, menu) in menus {
        let mut g = recruit_game(4700);
        g.players[0].pending = vec![menu];
        assert!(g.needs_action(0), "{name}");
        let mask = check_mask_matches_apply(&g, 0, name);
        assert!(
            mask.iter().all(|v| !*v),
            "{name}: 无可选项的待选 mask 应全 False"
        );
        // Option 0 is not accepted either (`choose` errors on out of range, without a panic).
        assert!(g.apply(0, Action::Choose(0)).is_err(), "{name}");
        assert_eq!(
            g.players[0].pending.len(),
            1,
            "{name}: 被拒绝的动作不改动局面"
        );
    }
}

#[test]
fn unaffordable_paid_trinket_menu_offers_a_cancel_that_succeeds() {
    // Both the ordinary offer and the replacing one (paid offers that "replace a trinket", as from Kiri's Eclipse) must
    // be let through: `cancel` sends both to `drop_unaffordable_trinket_offers`.
    for replace in [None, Some(cid("BG30_MagicItem_703"))] {
        let mut g = recruit_game(4701);
        let dear = dear_trinket(&g);
        g.players[0].gold = 0;
        g.players[0].pending = vec![Pending::Trinket {
            options: vec![dear],
            free: false,
            replace,
        }];
        let what = if replace.is_some() {
            "买不起的付费替换单"
        } else {
            "买不起的付费常规单"
        };
        let mask = check_mask_matches_apply(&g, 0, what);
        assert!(mask[A_CANCEL], "{what}: 必须给出 A_CANCEL 逃生口");
        assert!(!mask[A_CHOOSE], "{what}: 买不起的选项不合法");
        let r = g.apply(0, Action::Cancel);
        assert!(r.is_ok(), "{what}: apply(A_CANCEL) 应成功：{r:?}");
        assert!(g.players[0].pending.is_empty(), "{what}: 该单应被放弃");
        // After giving up the offer the seat goes on acting (it is not stuck).
        assert!(g.needs_action(0));
        assert!(
            g.legal_mask(0).iter().any(|v| *v),
            "{what}: 放弃后必须有合法动作"
        );
    }
}

#[test]
fn menus_with_a_legal_option_have_no_cancel() {
    let mut g = recruit_game(4702);
    let t = dear_trinket(&g);

    // An affordable paid trinket offer: it must be chosen from, not given up.
    g.players[0].gold = 99;
    g.players[0].pending = vec![Pending::Trinket {
        options: vec![t],
        free: false,
        replace: None,
    }];
    let mask = check_mask_matches_apply(&g, 0, "买得起的付费饰品单");
    assert!(mask[A_CHOOSE] && !mask[A_CANCEL]);

    // A free trinket offer (Mystery Cube's free replacement): the options can always be chosen, so no giving up.
    g.players[0].gold = 0;
    g.players[0].pending = vec![Pending::Trinket {
        options: vec![t],
        free: true,
        replace: None,
    }];
    let mask = check_mask_matches_apply(&g, 0, "免费饰品单");
    assert!(mask[A_CHOOSE] && !mask[A_CANCEL]);

    // Timewarp: when nothing is affordable the "leave" option (index = number of options) can be chosen; no escape
    // needed.
    g.players[0].pending = vec![Pending::Timewarp {
        options: vec![(Item::spell(source_card()), 5)],
        chronum: 0,
        major: false,
    }];
    let mask = check_mask_matches_apply(&g, 0, "Timewarp（买不起任何卡）");
    assert!(!mask[A_CHOOSE], "买不起的卡不合法");
    assert!(mask[A_CHOOSE + 1], "都买不起时「离开」项合法");
    assert!(!mask[A_CANCEL]);

    // While something is affordable it cannot be left: in real logs players always spend until nothing is affordable.
    g.players[0].pending = vec![Pending::Timewarp {
        options: vec![
            (Item::spell(source_card()), 1),
            (Item::spell(source_card()), 2),
        ],
        chronum: 1,
        major: false,
    }];
    let mask = check_mask_matches_apply(&g, 0, "Timewarp（还买得起一张）");
    assert!(mask[A_CHOOSE] && !mask[A_CHOOSE + 1] && !mask[A_CHOOSE + 2]);

    // Choose One: both modes are always legal (only the mask is looked at; a made-up continuation is not resolved on a
    // copy).
    g.players[0].pending = vec![Pending::ChooseOne {
        card: source_card(),
        cont: Continuation::Spell {
            card: source_card(),
            data: 0,
            opt: 0,
        },
    }];
    let mask = g.legal_mask(0);
    assert!(mask[A_CHOOSE] && mask[A_CHOOSE + 1] && !mask[A_CANCEL]);
}

#[test]
fn cancellable_target_menu_keeps_its_cancel() {
    // A spell / hero power / activation target choice can be backed out of before a target is chosen: this comes from
    // `cancellable()`, not from the escape, and the escape's narrowness must leave it as it is.
    for (name, cont) in [
        ("法术", Continuation::HandSpell { hid: 0, opt: 0 }),
        ("英雄技能", Continuation::HeroPower { opt: 0, slot: 0 }),
        ("激活", Continuation::Activate { eid: 0 }),
    ] {
        let mut g = recruit_game(4703);
        g.players[0].pending = vec![Pending::Target {
            options: vec![],
            cont,
        }];
        let mask = check_mask_matches_apply(&g, 0, name);
        assert!(mask[A_CANCEL], "{name}：可取消的目标选择应放行 A_CANCEL");
        assert!(g.apply(0, Action::Cancel).is_ok(), "{name}");
        assert!(g.players[0].pending.is_empty(), "{name}");
    }
}

#[test]
fn every_legal_action_of_a_pending_menu_is_accepted() {
    // Every pending decision in whole bot games: each action the mask allows is accepted by `apply` on a copy
    // (`games.rs::random_play_keeps_invariants` only samples random actions; here each one is checked).
    let mut checked = 0usize;
    for seed in 0..12u64 {
        let mut g = Game::new(seed, RulesConfig::default());
        let mut guard = 0;
        while !g.is_over() && guard < 20_000 {
            guard += 1;
            for p in 0..8usize {
                if !g.needs_action(p) {
                    continue;
                }
                if g.players[p].pending.last().is_some() {
                    check_mask_matches_apply(&g, p, &format!("seed {seed} turn {}", g.turn));
                    checked += 1;
                }
                assert!(
                    bot::play_turn(&mut g, p),
                    "seed {seed} turn {}：座位 {p} 需要动作，但没有被接受的动作",
                    g.turn
                );
            }
        }
        assert_eq!(g.phase, Phase::GameOver, "seed {seed} 没有正常结束");
    }
    // At least 8 hero choices per game.
    assert!(checked >= 12 * 8, "只检查了 {checked} 个待选决策点");
}

/// A card id that really exists (only to fill the "source card" field of a pending choice; it is never resolved).
fn source_card() -> CardId {
    cid("BG25_001")
}
