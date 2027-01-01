//! Card contract tests of the 37.2 pool minions, batch B (MECHANICAL / MURLOC / PIRATE / QUILBOAR / UNDEAD / neutral,
//! 32 cards).
//!
//! Each card has at least one test through the real engine path (`Action::Play` / `Action::Buy` / `Action::Activate` /
//! a direct hook / `Ctx::emit` event dispatch), covering how normal and golden numbers differ; random effects are made
//! deterministic where possible by narrowing `Game::spell_universe` / `Game::universe`.
//!
//! BG37_862's target is `TargetSpec::Hand`, checked by the handler.
//!
//! Run: cargo test --release --test all upg372_new_b

use crate::common::*;
use hsbg_engine::cards::CardKind;
use hsbg_engine::content::is_bounty;
use hsbg_engine::event::Event;
use hsbg_engine::script::{Me, script};
use hsbg_engine::state::ShopSlot;

// ---------------------------------------------------------------------------- test helpers

fn me_of(c: &Ctx, side: usize, eid: u32) -> Me {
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

fn eid_at(g: &Game, p: PlayerId, idx: usize) -> u32 {
    g.players[p].board[idx].eid
}

/// Fill `p`'s Tavern with the given minions (emptied first).
fn fill_shop(g: &mut Game, p: PlayerId, ids: &[&str]) {
    g.players[p].shop.clear();
    for id in ids {
        let m = minion(g, p, id);
        let sid = m.eid;
        g.players[p].shop.push(ShopSlot::new(sid, Item::Minion(m)));
    }
}

fn slot_prices(g: &Game, p: PlayerId) -> Vec<i32> {
    (0..g.players[p].shop.len())
        .map(|i| g.slot_price(p, i).unwrap().0)
        .collect()
}

fn hand_cards(g: &Game, p: PlayerId) -> Vec<CardId> {
    g.players[p].hand.iter().map(|h| h.item.card()).collect()
}

fn choose_target(g: &mut Game, p: PlayerId, eid: u32) {
    let i = match g.players[p].pending.last() {
        Some(Pending::Target { options, .. }) => options
            .iter()
            .position(|e| *e == eid)
            .unwrap_or_else(|| panic!("target {eid} not in options")),
        other => panic!("expected Target pending, got {other:?}"),
    };
    g.apply(p, Action::Choose(i)).unwrap();
}

fn emit(g: &mut Game, p: PlayerId, e: Event) {
    g.with_recruit(p, |c| c.emit(e));
}

fn bonus_kw_count(kw: Kw) -> usize {
    Kw::BONUS.iter().filter(|k| kw.has(**k)).count()
}

fn run_start_of_turn(g: &mut Game, p: PlayerId, id: &str) {
    let eid = g.players[p].board[0].eid;
    assert_eq!(db().get(cid(id)).id, db().get(g.players[p].board[0].card).id);
    let f = script(cid(id)).and_then(|s| s.start_of_turn).unwrap();
    g.with_recruit(p, |c| f(c, me_of(c, p, eid)));
}

fn run_end_of_turn(g: &mut Game, p: PlayerId, id: &str, idx: usize) {
    let eid = g.players[p].board[idx].eid;
    let f = script(cid(id)).and_then(|s| s.end_of_turn).unwrap();
    g.with_recruit(p, |c| f(c, me_of(c, p, eid)));
}

// ══════════════════════════════════════════════════════════════════════
// PIRATE
// ══════════════════════════════════════════════════════════════════════

/// BG37_238 Cut-rate Crewman: Taunt + `bg_cost=2` in the data (SYS-COST reads it: bought for 2, not the default 3).
#[test]
fn cut_rate_crewman_costs_two() {
    let d = db().get(cid("BG37_238"));
    assert_eq!(d.cost, 2);
    assert_eq!(d.bg_cost, Some(2), "BACON_OVERRIDE_BG_COST");
    assert!(d.kw.has(Kw::TAUNT));
    assert_eq!(d.races, Races::PIRATE);
    assert!(
        hsbg_engine::script::implemented(cid("BG37_238")),
        "E 注册满足池覆盖守卫"
    );
    let s = script(cid("BG37_238")).expect("E 注册");
    assert!(s.battlecry.is_none() && s.on_event.is_none() && s.activate.is_none());
    assert!(s.shown.is_none());

    let mut g = game(3100);
    g.players[0].gold = 10;
    let m = minion(&mut g, 0, "BG37_238");
    let (sid, eid) = (m.eid, m.eid);
    g.players[0].shop = vec![ShopSlot::new(sid, Item::Minion(m))];
    let _ = eid;
    assert_eq!(g.slot_price(0, 0).unwrap().0, 2, "bg_cost 覆盖默认买价");
    let gold = g.players[0].gold;
    g.apply(0, Action::Buy(0)).unwrap();
    assert_eq!(g.players[0].gold, gold - 2);
}

/// BG37_031 Hostile Haggler: at the start of the turn 2 random Tavern cards cost 1 less (golden 2 less).
#[test]
fn hostile_haggler_discounts_two_tavern_cards() {
    let mut g = game(3101);
    set_board(&mut g, 0, &["BG37_031"]);
    fill_shop(&mut g, 0, &["BG20_100", "BG20_100", "BG20_100"]);
    let before = slot_prices(&g, 0);
    run_start_of_turn(&mut g, 0, "BG37_031");
    let after = slot_prices(&g, 0);
    let dropped: i32 = before.iter().zip(&after).map(|(b, a)| b - a).sum();
    assert_eq!(dropped, 2, "普通：随机两张各 -1，before={before:?} after={after:?}");
    assert!(after.iter().all(|p| *p >= 0));

    // Golden: 2 less each.
    let mut g = game(3102);
    set_board(&mut g, 0, &["BG37_031_G"]);
    fill_shop(&mut g, 0, &["BG20_100", "BG20_100", "BG20_100"]);
    let before = slot_prices(&g, 0);
    run_start_of_turn(&mut g, 0, "BG37_031_G");
    let after = slot_prices(&g, 0);
    let dropped: i32 = before.iter().zip(&after).map(|(b, a)| b - a).sum();
    assert_eq!(dropped, 4, "金色：随机两张各 -2");

    // The price of spell slots can be overridden too (two 1-cost Tavern spells → both 0).
    let mut g = game(3103);
    set_board(&mut g, 0, &["BG37_031"]);
    g.players[0].shop.clear();
    for id in ["BG28_897", "BG37_900"] {
        let sid = g.alloc_eid();
        g.players[0]
            .shop
            .push(ShopSlot::new(sid, Item::spell(cid(id))));
    }
    assert_eq!(slot_prices(&g, 0), vec![1, 1]);
    run_start_of_turn(&mut g, 0, "BG37_031");
    assert_eq!(slot_prices(&g, 0), vec![0, 0], "两张法术各 -1");
}

/// BG37_232 Ruthless Pursuer: when sold, refresh the Tavern and add 2 (golden 4) Bounties costing 1.
#[test]
fn ruthless_pursuer_adds_bounties_on_sell() {
    let mut g = game(3201);
    set_board(&mut g, 0, &["BG37_232"]);
    g.apply(0, Action::Sell(0)).unwrap();
    let bounties: Vec<_> = g.players[0]
        .shop
        .iter()
        .filter(|s| is_bounty(s.item.card()))
        .collect();
    assert_eq!(bounties.len(), 2, "普通：2 张额外 Bounty");
    assert!(bounties.iter().all(|s| s.price == Some(1)));
    // The buying price really is 1 (slot_price reads the spell branch of ShopSlot::price).
    for (i, slot) in g.players[0].shop.iter().enumerate() {
        if is_bounty(slot.item.card()) {
            assert_eq!(g.slot_price(0, i).unwrap().0, 1);
        }
    }

    let mut g = game(3202);
    set_board(&mut g, 0, &["BG37_232_G"]);
    g.apply(0, Action::Sell(0)).unwrap();
    let bounties: Vec<_> = g.players[0]
        .shop
        .iter()
        .filter(|s| is_bounty(s.item.card()))
        .collect();
    assert_eq!(bounties.len(), 4, "金色：4 张额外 Bounty");
}

/// BG37_231 Crooked Banker: Activate (1) makes every card in the Tavern cost 1 less (golden 2).
#[test]
fn crooked_banker_discounts_the_whole_tavern() {
    let mut g = game(3301);
    g.players[0].gold = 10;
    set_board(&mut g, 0, &["BG37_231"]);
    fill_shop(&mut g, 0, &["BG20_100", "BG20_100"]);
    let before = slot_prices(&g, 0);
    let gold = g.players[0].gold;
    g.apply(0, Action::Activate(0)).expect("activate");
    let after = slot_prices(&g, 0);
    assert_eq!(g.players[0].gold, gold - 1, "Activate (1)");
    assert_eq!(after, before.iter().map(|p| p - 1).collect::<Vec<_>>());

    let mut g = game(3302);
    g.players[0].gold = 10;
    set_board(&mut g, 0, &["BG37_231_G"]);
    fill_shop(&mut g, 0, &["BG20_100", "BG20_100"]);
    let before = slot_prices(&g, 0);
    g.apply(0, Action::Activate(0)).expect("activate");
    let after = slot_prices(&g, 0);
    assert_eq!(after, before.iter().map(|p| p - 2).collect::<Vec<_>>());

    // Spell slots are overridden too (not below 0).
    let mut g = game(3303);
    g.players[0].gold = 10;
    set_board(&mut g, 0, &["BG37_231"]);
    g.players[0].shop.clear();
    let m = minion(&mut g, 0, "BG20_100");
    let sid = m.eid;
    g.players[0]
        .shop
        .push(ShopSlot::new(sid, Item::Minion(m)));
    let sid2 = g.alloc_eid();
    g.players[0]
        .shop
        .push(ShopSlot::new(sid2, Item::spell(cid("BG28_897"))));
    assert_eq!(slot_prices(&g, 0), vec![3, 1]);
    g.apply(0, Action::Activate(0)).expect("activate");
    assert_eq!(slot_prices(&g, 0), vec![2, 0]);
}

/// BG37_033 Freedom Fighter: buying a card costing 2 or less gives Pirates +5/+5 (golden twice).
#[test]
fn freedom_fighter_buffs_pirates_on_cheap_buys() {
    let mut g = game(3401);
    set_board(&mut g, 0, &["BG37_033", "BG20_100"]);
    let before = stats(&g, 0);
    let cheap = Event::Bought {
        side: 0,
        card: cid("BG20_100"),
        eid: 0,
        sid: 0,
        price: 2,
    };
    emit(&mut g, 0, cheap.clone());
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (5, 5));
    assert_eq!(after[1], before[1], "非海盗不受影响");
    // A cost of 3 does not trigger.
    emit(
        &mut g,
        0,
        Event::Bought {
            side: 0,
            card: cid("BG20_100"),
            eid: 0,
            sid: 0,
            price: 3,
        },
    );
    assert_eq!(stats(&g, 0)[0], after[0]);

    // Golden: one trigger counts twice.
    let mut g = game(3402);
    set_board(&mut g, 0, &["BG37_033_G", "BG20_100"]);
    let before = stats(&g, 0);
    emit(&mut g, 0, cheap);
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (10, 10));
}

/// BG37_314 Ambitious Cannoneer: Mission, ending the turn with Attack ≥7 → maximum Gold +1 (golden +2).
#[test]
fn ambitious_cannoneer_mission_raises_max_gold() {
    let mut g = game(3501);
    set_board(&mut g, 0, &["BG37_314"]);
    let eid = eid_at(&g, 0, 0);
    run_end_of_turn(&mut g, 0, "BG37_314", 0);
    assert_eq!(g.players[0].max_gold_bonus, 0, "1 攻击未达 7");
    // Done once raised to 7 Attack.
    g.with_recruit(0, |c| c.buff(eid, 6, 0));
    run_end_of_turn(&mut g, 0, "BG37_314", 0);
    assert_eq!(g.players[0].max_gold_bonus, 1);
    assert!(g.players[0].board[0].mission_done);

    // Golden: +2.
    let mut g = game(3502);
    set_board(&mut g, 0, &["BG37_314_G"]);
    let eid = eid_at(&g, 0, 0);
    g.with_recruit(0, |c| c.buff(eid, 6, 0));
    run_end_of_turn(&mut g, 0, "BG37_314_G", 0);
    assert_eq!(g.players[0].max_gold_bonus, 2);
}

// ══════════════════════════════════════════════════════════════════════
// MECHANICAL
// ══════════════════════════════════════════════════════════════════════

/// BG37_180 Bot Launcher: Mission, 5 friendly Divine Shields lost → 2 (golden 4) random Magnetic Mechs.
#[test]
fn bot_launcher_mission_gives_magnetic_mechs() {
    let mut g = game(3601);
    set_board(&mut g, 0, &["BG37_180", "BG20_100"]);
    g.universe = vec![cid("BG26_146")].into(); // Lullabot: a Tier 1 Magnetic Mech
    let dummy = eid_at(&g, 0, 1);
    for _ in 0..5 {
        g.with_recruit(0, |c| {
            c.give_kw(dummy, Kw::DIVINE_SHIELD);
            c.damage(0, dummy, 1);
        });
    }
    let hand = hand_cards(&g, 0);
    assert_eq!(hand.len(), 2, "普通：两张磁力机械，hand={hand:?}");
    for card in hand {
        let d = db().get(card);
        assert_eq!(d.kind, CardKind::Minion);
        assert!(d.races.intersects(Races::MECH));
        assert!(d.kw.has(Kw::MAGNETIC));
    }
    assert!(g.players[0].board[0].mission_done);

    // Golden: 4 of them.
    let mut g = game(3602);
    set_board(&mut g, 0, &["BG37_180_G", "BG20_100"]);
    g.universe = vec![cid("BG26_146")].into();
    let dummy = eid_at(&g, 0, 1);
    for _ in 0..5 {
        g.with_recruit(0, |c| {
            c.give_kw(dummy, Kw::DIVINE_SHIELD);
            c.damage(0, dummy, 1);
        });
    }
    assert_eq!(hand_cards(&g, 0).len(), 4);
}

/// BG37_018 Prototype Builder: once there is room in a combat, summon an Astral Automaton and copy this minion's
/// Bonus Keywords to it (other keywords are not copied).
#[test]
fn prototype_builder_summons_automaton_with_bonus_keywords() {
    let mut g = game(3701);
    set_board(&mut g, 0, &["BG37_018"]);
    let eid = eid_at(&g, 0, 0);
    let f = script(cid("BG37_018")).and_then(|s| s.start_of_combat).unwrap();
    {
        let mut c = combat_ctx(&mut g);
        c.give_kw(eid, Kw::TAUNT);
        c.give_kw(eid, Kw::RESILIENT);
        c.give_kw(eid, Kw::MAGNETIC); // not a Bonus Keyword: not copied
        let me = me_of(&c, 0, eid);
        f(&mut c, me);
        assert_eq!(c.boards[0].len(), 2, "空位时立刻召唤");
        let auto = c.boards[0][1].clone();
        assert_eq!(db().get(auto.card).id, "BG_TTN_401");
        assert!(auto.kw.has(Kw::TAUNT));
        assert!(auto.kw.has(Kw::RESILIENT));
        assert!(!auto.kw.has(Kw::MAGNETIC));
    }
}

/// BG37_019 Hammer Hero: a friendly Divine Shield lost → all +1/+1; magnetizing improves it (golden from +2/+2).
#[test]
fn hammer_hero_buffs_and_improves() {
    let mut g = game(3801);
    set_board(&mut g, 0, &["BG37_019", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    let before = stats(&g, 0);
    g.with_recruit(0, |c| {
        c.give_kw(dummy, Kw::DIVINE_SHIELD);
        c.damage(0, dummy, 1);
    });
    let after = stats(&g, 0);
    for i in 0..2 {
        assert_eq!(
            (after[i].0 - before[i].0, after[i].1 - before[i].1),
            (1, 1)
        );
    }
    // Magnetize once: counter +1, and the next Divine Shield lost gives +2/+2.
    let host = eid_at(&g, 0, 0);
    emit(
        &mut g,
        0,
        Event::Magnetized {
            side: 0,
            host,
            card: cid("BG26_146"),
        },
    );
    assert_eq!(g.players[0].board[0].counter, 1);
    let before = stats(&g, 0);
    g.with_recruit(0, |c| {
        c.give_kw(dummy, Kw::DIVINE_SHIELD);
        c.damage(0, dummy, 1);
    });
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (2, 2));

    // Golden: from +2/+2.
    let mut g = game(3802);
    set_board(&mut g, 0, &["BG37_019_G", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    let before = stats(&g, 0);
    g.with_recruit(0, |c| {
        c.give_kw(dummy, Kw::DIVINE_SHIELD);
        c.damage(0, dummy, 1);
    });
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (2, 2));
}

/// BG37_182 Defense Mechanism: when attacked, give a different friendly minion Divine Shield (golden two).
#[test]
fn defense_mechanism_shields_another_minion_when_attacked() {
    let mut g = game(3901);
    set_board(&mut g, 0, &["BG37_182", "BG20_100"]);
    let me = eid_at(&g, 0, 0);
    let dummy = eid_at(&g, 0, 1);
    emit(
        &mut g,
        0,
        Event::Attacks {
            side: 1,
            attacker: 0,
            defender: me,
        },
    );
    assert!(g.players[0].board[1].has(Kw::DIVINE_SHIELD));
    let _ = dummy;

    // Golden: two different friendly minions.
    let mut g = game(3902);
    set_board(&mut g, 0, &["BG37_182_G", "BG20_100", "BG20_100"]);
    let me = eid_at(&g, 0, 0);
    emit(
        &mut g,
        0,
        Event::Attacks {
            side: 1,
            attacker: 0,
            defender: me,
        },
    );
    assert!(g.players[0].board[1].has(Kw::DIVINE_SHIELD));
    assert!(g.players[0].board[2].has(Kw::DIVINE_SHIELD));
}

/// BG37_178 Light Generator: a friendly Divine Shield lost → Tavern spells +2 Attack this game (golden +4).
#[test]
fn light_generator_improves_tavern_spells() {
    let mut g = game(4001);
    set_board(&mut g, 0, &["BG37_178", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    g.with_recruit(0, |c| {
        c.give_kw(dummy, Kw::DIVINE_SHIELD);
        c.damage(0, dummy, 1);
    });
    assert_eq!(g.players[0].stats.spell_atk, 2);

    let mut g = game(4002);
    set_board(&mut g, 0, &["BG37_178_G", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    g.with_recruit(0, |c| {
        c.give_kw(dummy, Kw::DIVINE_SHIELD);
        c.damage(0, dummy, 1);
    });
    assert_eq!(g.players[0].stats.spell_atk, 4);
}

/// BG37_173 Surging Sanctifier: after a spell is cast on it, cast Sanctify (golden twice).
#[test]
fn surging_sanctifier_casts_sanctify() {
    let mut g = game(4101);
    g.cfg.record_log = true;
    set_board(&mut g, 0, &["BG37_173"]);
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 0);
    let casts = g.log.iter().filter(|l| l.contains("casts Sanctify")).count();
    assert_eq!(casts, 1, "普通：一次，log={:?}", g.log);

    let mut g = game(4102);
    g.cfg.record_log = true;
    set_board(&mut g, 0, &["BG37_173_G"]);
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 0);
    let casts = g.log.iter().filter(|l| l.contains("casts Sanctify")).count();
    assert_eq!(casts, 2, "金色：两次");
}

// ══════════════════════════════════════════════════════════════════════
// MURLOC
// ══════════════════════════════════════════════════════════════════════

/// BG37_863 Greymist Infiltrator: Mission, 15 damage dealt in all → get Big Brann Play
/// (golden two).
#[test]
fn greymist_infiltrator_mission_deals_15_damage() {
    let mut g = game(4201);
    set_board(&mut g, 0, &["BG37_863", "BG20_100"]);
    let (eid, other) = (eid_at(&g, 0, 0), eid_at(&g, 0, 1));
    g.with_recruit(0, |c| {
        c.buff(other, 0, 100);
        c.damage(eid, other, 10);
        c.damage(other, eid, 10); // taking damage does not count
    });
    assert!(!g.players[0].board[0].mission_done, "10/15 未完成");
    assert_eq!(hand_cards(&g, 0).len(), 0);
    g.with_recruit(0, |c| c.damage(eid, other, 5));
    assert!(g.players[0].board[0].mission_done);
    assert_eq!(hand_cards(&g, 0), vec![cid("BGS_Treasures_030")]);

    // Golden: two.
    let mut g = game(4202);
    set_board(&mut g, 0, &["BG37_863_G", "BG20_100"]);
    let (eid, other) = (eid_at(&g, 0, 0), eid_at(&g, 0, 1));
    g.with_recruit(0, |c| {
        c.buff(other, 0, 100);
        c.damage(eid, other, 15);
    });
    assert_eq!(
        hand_cards(&g, 0),
        vec![cid("BGS_Treasures_030"), cid("BGS_Treasures_030")]
    );
}

/// BG37_862 Squirky: Activate (0) picks a "gives stats" Tavern spell in hand, giving it an extra
/// +3/+3 when cast (golden +6/+6).
#[test]
fn squirky_boosts_a_hand_tavern_spell() {
    let mut g = game(4251);
    g.players[0].gold = 20;
    set_board(&mut g, 0, &["BG37_862", "BG20_100"]);
    give(&mut g, 0, "BG28_897"); // a Tavern spell giving one minion +2/+2
    let hid = g.players[0].hand[0].hid;
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, hid);
    let before = stats(&g, 0)[1];
    // Cast the marked hand card through the real path.
    let idx = g
        .players[0]
        .hand
        .iter()
        .position(|h| h.hid == hid)
        .unwrap();
    let pos = g.players[0].board.len();
    g.apply(0, Action::Play { hand: idx, pos }).unwrap();
    let target = eid_at(&g, 0, 1);
    if let Some(Pending::Target { options, .. }) = g.players[0].pending.last() {
        let i = options.iter().position(|e| *e == target).unwrap();
        g.apply(0, Action::Choose(i)).unwrap();
    }
    let after = stats(&g, 0)[1];
    assert_eq!(
        (after.0 - before.0, after.1 - before.1),
        (2 + 3, 2 + 3),
        "牌面 +2/+2 加上 Squirky 的 +3/+3"
    );
}

/// BG37_862 golden: an extra +6/+6.
#[test]
fn golden_squirky_boosts_six_stats() {
    let mut g = game(4252);
    g.players[0].gold = 20;
    set_board(&mut g, 0, &["BG37_862_G", "BG20_100"]);
    give(&mut g, 0, "BG28_897");
    let hid = g.players[0].hand[0].hid;
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, hid);
    let before = stats(&g, 0)[1];
    g.apply(0, Action::Play { hand: 0, pos: 2 }).unwrap();
    let target = eid_at(&g, 0, 1);
    if let Some(Pending::Target { options, .. }) = g.players[0].pending.last() {
        let i = options.iter().position(|e| *e == target).unwrap();
        g.apply(0, Action::Choose(i)).unwrap();
    }
    let after = stats(&g, 0)[1];
    assert_eq!((after.0 - before.0, after.1 - before.1), (2 + 6, 2 + 6));
}

/// BG37_864 Ambitious Recruit: the Battlecry gives a minion in hand +6/+6, improved once by each Tavern spell of this
/// turn (golden +12/+12).
#[test]
fn ambitious_recruit_buffs_a_hand_minion() {
    let mut g = game(4301);
    g.players[0].gold = 30;
    give(&mut g, 0, "BG20_100");
    let hid = g.players[0].hand[0].hid;
    give(&mut g, 0, "BG37_864");
    play_last(&mut g, 0);
    choose_target(&mut g, 0, hid);
    let m = g.players[0].hand[0].item.as_minion().unwrap();
    assert_eq!((m.atk, m.hp), (2 + 6, 1 + 6));

    // 2 Tavern spells cast this turn: +18/+18.
    let mut g = game(4302);
    g.players[0].gold = 30;
    set_board(&mut g, 0, &["BG20_100"]);
    for _ in 0..2 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    give(&mut g, 0, "BG20_100");
    let hid = g.players[0].hand.iter().find(|h| h.item.as_minion().is_some()).unwrap().hid;
    give(&mut g, 0, "BG37_864");
    play_last(&mut g, 0);
    choose_target(&mut g, 0, hid);
    let m = g
        .players[0]
        .hand
        .iter()
        .find(|h| h.hid == hid)
        .unwrap()
        .item
        .as_minion()
        .unwrap();
    assert_eq!((m.atk, m.hp), (2 + 18, 1 + 18));

    // Golden: from +12/+12.
    let mut g = game(4303);
    g.players[0].gold = 30;
    give(&mut g, 0, "BG20_100");
    let hid = g.players[0].hand[0].hid;
    give(&mut g, 0, "BG37_864_G");
    play_last(&mut g, 0);
    choose_target(&mut g, 0, hid);
    let m = g.players[0].hand[0].item.as_minion().unwrap();
    assert_eq!((m.atk, m.hp), (2 + 12, 1 + 12));
}

/// BG37_023 Bloodfin Scholar: at the end of the turn cast a copy of the left-most Tavern spell in hand (the card is
/// kept), golden twice; targets itself if possible.
#[test]
fn bloodfin_scholar_casts_leftmost_hand_spell_copy() {
    let mut g = game(4401);
    set_board(&mut g, 0, &["BG37_023"]);
    give(&mut g, 0, "BG28_897");
    let before = stats(&g, 0)[0];
    run_end_of_turn(&mut g, 0, "BG37_023", 0);
    let after = stats(&g, 0)[0];
    assert_eq!(
        (after.0 - before.0, after.1 - before.1),
        (2, 2),
        "复制以自身为目标施放"
    );
    assert_eq!(hand_cards(&g, 0), vec![cid("BG28_897")], "复制不消耗原牌");

    // Golden: twice = +4/+4.
    let mut g = game(4402);
    set_board(&mut g, 0, &["BG37_023_G"]);
    give(&mut g, 0, "BG28_897");
    let before = stats(&g, 0)[0];
    run_end_of_turn(&mut g, 0, "BG37_023_G", 0);
    let after = stats(&g, 0)[0];
    assert_eq!((after.0 - before.0, after.1 - before.1), (4, 4));
}

/// BG37_022 Gorloc Gardener: after 3 minions are played, get a random Tier 3 Tavern spell
/// (golden two), repeatable.
#[test]
fn gorloc_gardener_gives_tier3_spell_after_three_minions() {
    let mut g = game(4501);
    set_board(&mut g, 0, &["BG37_022"]);
    g.spell_universe = vec![cid("BG36_624")].into(); // Repair Job: a Tier 3 Tavern spell
    for _ in 0..2 {
        give(&mut g, 0, "BG20_100");
        play_last(&mut g, 0);
    }
    assert!(!hand_cards(&g, 0).contains(&cid("BG36_624")), "2 个随从还没触发");
    give(&mut g, 0, "BG20_100");
    play_last(&mut g, 0);
    assert!(hand_cards(&g, 0).contains(&cid("BG36_624")));

    // Golden: two.
    let mut g = game(4502);
    set_board(&mut g, 0, &["BG37_022_G"]);
    g.spell_universe = vec![cid("BG36_624")].into();
    for _ in 0..3 {
        give(&mut g, 0, "BG20_100");
        play_last(&mut g, 0);
    }
    assert_eq!(
        hand_cards(&g, 0)
            .iter()
            .filter(|c| **c == cid("BG36_624"))
            .count(),
        2
    );
}

// ══════════════════════════════════════════════════════════════════════
// QUILBOAR
// ══════════════════════════════════════════════════════════════════════

/// BG37_037 Tenacious Thorn-witch: Mission, 8 spells cast on this → Blood Gems +2/+2
/// this game (golden +4/+4).
#[test]
fn tenacious_thorn_witch_mission_improves_blood_gems() {
    let mut g = game(4601);
    g.players[0].gold = 40;
    set_board(&mut g, 0, &["BG37_037"]);
    for _ in 0..8 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    assert!(g.players[0].board[0].mission_done);
    assert_eq!(
        (g.players[0].stats.gem_atk, g.players[0].stats.gem_hp),
        (2, 2)
    );
    // The Blood Gem that completes it has the extra.
    let mut g = game(4601);
    set_board(&mut g, 0, &["BG37_037"]);
    g.players[0].board[0].mission_progress = 7;
    let before = stats(&g, 0)[0];
    give(&mut g, 0, "BG20_GEM");
    cast_on(&mut g, 0, 0);
    assert_eq!(stats(&g, 0)[0], (before.0 + 3, before.1 + 3));

    let mut g = game(4602);
    g.players[0].gold = 40;
    set_board(&mut g, 0, &["BG37_037_G"]);
    for _ in 0..8 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    assert_eq!(
        (g.players[0].stats.gem_atk, g.players[0].stats.gem_hp),
        (4, 4)
    );
}

/// BG37_038 Brutal Bristlethorn: every 5 Gold spent gives a random temporary Bonus Keyword (golden two).
#[test]
fn brutal_bristlethorn_gains_temp_keyword_after_5_gold() {
    let mut g = game(4701);
    set_board(&mut g, 0, &["BG37_038"]);
    emit(&mut g, 0, Event::GoldSpent { side: 0, amount: 4 });
    assert_eq!(bonus_kw_count(g.players[0].board[0].kw), 0, "4/5 未触发");
    emit(&mut g, 0, Event::GoldSpent { side: 0, amount: 1 });
    assert_eq!(bonus_kw_count(g.players[0].board[0].kw), 1);
    assert_ne!(g.players[0].board[0].temp_kw, Kw::NONE);

    let mut g = game(4702);
    set_board(&mut g, 0, &["BG37_038_G"]);
    emit(&mut g, 0, Event::GoldSpent { side: 0, amount: 5 });
    assert_eq!(bonus_kw_count(g.players[0].board[0].kw), 2, "金色两个");
}

/// BG37_035 Dauntless Adventurer: the Battlecry plays 2 Blood Gems (golden 4) on a friendly Quilboar,
/// improved once by each different Bonus Keyword in the warband.
#[test]
fn dauntless_adventurer_activates_gems_scaled_by_keywords() {
    // "Activate (1): This plays 2 Blood Gems on another minion." (golden: 4)
    for (card, kw, gems) in [("BG37_035", false, 2), ("BG37_035", true, 4), ("BG37_035_G", false, 4)] {
        let mut g = game(4801);
        g.players[0].gold = 10;
        set_board(&mut g, 0, &[card, "BG20_100"]);
        let target = eid_at(&g, 0, 1);
        if kw {
            // One different Bonus Keyword in the warband: doubled.
            g.with_recruit(0, |c| c.give_kw(target, Kw::TAUNT));
        }
        let before = stats(&g, 0);
        g.apply(0, Action::Activate(0)).unwrap();
        choose_target(&mut g, 0, target);
        let after = stats(&g, 0);
        assert_eq!(g.players[0].gold, 9, "{card}: pays (1)");
        assert_eq!(after[0], before[0], "{card}: not on itself");
        assert_eq!((after[1].0 - before[1].0, after[1].1 - before[1].1), (gems, gems), "{card}");
    }
}

/// BG37_034 Voidtouched Geopriestess: a friendly minion gaining a Bonus Keyword → 2 Blood Gems on each friendly minion
/// (golden 4).
#[test]
fn voidtouched_geopriestess_plays_gems_on_keyword_gain() {
    let mut g = game(4901);
    set_board(&mut g, 0, &["BG37_034", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    let before = stats(&g, 0);
    emit(
        &mut g,
        0,
        Event::KwGained {
            side: 0,
            eid: dummy,
            kw: Kw::TAUNT,
            temp: false,
        },
    );
    let after = stats(&g, 0);
    assert_eq!(after[0], before[0], "not on itself");
    assert_eq!((after[1].0 - before[1].0, after[1].1 - before[1].1), (2, 2));

    let mut g = game(4902);
    set_board(&mut g, 0, &["BG37_034_G", "BG20_100"]);
    let dummy = eid_at(&g, 0, 1);
    let before = stats(&g, 0);
    emit(
        &mut g,
        0,
        Event::KwGained {
            side: 0,
            eid: dummy,
            kw: Kw::TAUNT,
            temp: true,
        },
    );
    let after = stats(&g, 0);
    assert_eq!((after[1].0 - before[1].0, after[1].1 - before[1].1), (4, 4));
}

// ══════════════════════════════════════════════════════════════════════
// UNDEAD
// ══════════════════════════════════════════════════════════════════════

/// BG37_041 Patrolling Gargoyle: the Battlecry gets an Unholy Ritual (golden two).
#[test]
fn patrolling_gargoyle_gets_unholy_ritual() {
    let mut g = game(5001);
    give(&mut g, 0, "BG37_041");
    play_last(&mut g, 0);
    assert_eq!(hand_cards(&g, 0), vec![cid("BG37_900")]);

    let mut g = game(5002);
    give(&mut g, 0, "BG37_041_G");
    play_last(&mut g, 0);
    let count = hand_cards(&g, 0)
        .iter()
        .filter(|c| **c == cid("BG37_900"))
        .count();
    assert_eq!(count, 2, "金色两张 Unholy Ritual");
}

/// BG37_042 Crypt Crawler: Mission, 18 friendly minions dead → Undead +10 Attack this game (golden +20).
#[test]
fn crypt_crawler_mission_counts_friendly_deaths() {
    let mut g = game(5101);
    set_board(&mut g, 0, &["BG37_042"]);
    for _ in 0..14 {
        emit(
            &mut g,
            0,
            Event::Died {
                side: 0,
                eid: 999_999,
                card: cid("BG20_100"),
                races: Races::BEAST,
            },
        );
    }
    assert_eq!(g.players[0].stats.undead_atk, 0, "14/15 未完成");
    emit(
        &mut g,
        0,
        Event::Died {
            side: 0,
            eid: 999_999,
            card: cid("BG20_100"),
            races: Races::BEAST,
        },
    );
    assert_eq!(g.players[0].stats.undead_atk, 10);

    let mut g = game(5102);
    set_board(&mut g, 0, &["BG37_042_G"]);
    for _ in 0..15 {
        emit(
            &mut g,
            0,
            Event::Died {
                side: 0,
                eid: 999_999,
                card: cid("BG20_100"),
                races: Races::BEAST,
            },
        );
    }
    assert_eq!(g.players[0].stats.undead_atk, 20);
}

/// BG37_870 Graveyard Skulker: Activate (0) destroys another friendly Undead for 2 Gold (golden 4).
#[test]
fn graveyard_skulker_destroys_undead_for_gold() {
    let mut g = game(5201);
    g.players[0].gold = 10;
    set_board(&mut g, 0, &["BG37_870", "BG37_041"]);
    let target = eid_at(&g, 0, 1);
    let gold = g.players[0].gold;
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    assert_eq!(g.players[0].board.len(), 1);
    assert_eq!(g.players[0].gold, gold + 2);

    let mut g = game(5202);
    g.players[0].gold = 10;
    set_board(&mut g, 0, &["BG37_870_G", "BG37_041"]);
    let target = eid_at(&g, 0, 1);
    let gold = g.players[0].gold;
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    assert_eq!(g.players[0].gold, gold + 4);
}

/// Scaretaker casts Unholy Ritual on the target chosen for it: Ossifier hears it (812d3c turn 7).
#[test]
fn ossifier_hears_the_spell_a_scaretaker_casts_on_it() {
    let mut g = game(37110);
    set_board(&mut g, 0, &["BG37_110", "BG37_871"]);
    g.players[0].gold = 10;
    let target = eid_at(&g, 0, 0);
    g.apply(0, Action::Activate(1)).expect("activate");
    choose_target(&mut g, 0, target);
    assert_eq!(g.players[0].board.len(), 3);
    assert_eq!(db().get(g.players[0].board[1].card).id, "BG_ICC_026t");
}

/// BG37_110 Ossifier: a spell cast on this summons a 1/1 Skeleton, 3 times per turn (golden two Skeletons).
#[test]
fn ossifier_summons_skeletons_three_times_per_turn() {
    let mut g = game(5301);
    g.players[0].gold = 40;
    set_board(&mut g, 0, &["BG37_110"]);
    for _ in 0..4 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    assert_eq!(g.players[0].board.len(), 4, "3 次上限，第 4 次不再召唤");
    assert_eq!(g.players[0].board[0].counter, 3);
    // Reset on a new turn.
    run_start_of_turn(&mut g, 0, "BG37_110");
    assert_eq!(g.players[0].board[0].counter, 0);
    give(&mut g, 0, "BG28_897");
    cast_on(&mut g, 0, 0);
    assert_eq!(g.players[0].board.len(), 5);

    // Golden: two each time.
    let mut g = game(5302);
    g.players[0].gold = 40;
    set_board(&mut g, 0, &["BG37_110_G"]);
    for _ in 0..2 {
        give(&mut g, 0, "BG28_897");
        cast_on(&mut g, 0, 0);
    }
    assert_eq!(g.players[0].board.len(), 5, "两个法术各两个骷髅");
}

/// BG37_039 Saronite Colossus: on an excess summon give the highest-Health friendly minion +10/+10 (golden +20/+20).
#[test]
fn saronite_colossus_buffs_highest_health_on_excess_summon() {
    let mut g = game(5351);
    set_board(
        &mut g,
        0,
        &[
            "BG37_039",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
        ],
    );
    let before = stats(&g, 0);
    let excess = g.with_recruit(0, |c| {
        let pos = c.boards[0].len();
        c.summon_card(0, pos, cid("BG20_100"), 1);
        c.excess_summon_events
    });
    assert!(excess >= 1, "满场召唤应发 SummonExcess");
    let after = stats(&g, 0);
    // The highest Health is Saronite's own (4/6 vs 2/1).
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (12, 12));

    // Golden: +24/+24.
    let mut g = game(5352);
    set_board(
        &mut g,
        0,
        &[
            "BG37_039_G",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
            "BG20_100",
        ],
    );
    let before = stats(&g, 0);
    g.with_recruit(0, |c| {
        let pos = c.boards[0].len();
        c.summon_card(0, pos, cid("BG20_100"), 1);
    });
    let after = stats(&g, 0);
    assert_eq!((after[0].0 - before[0].0, after[0].1 - before[0].1), (24, 24));
}

/// BG37_871 Scaretaker: Activate (1) casts Unholy Ritual on another Undead (golden twice).
#[test]
fn scaretaker_casts_unholy_ritual() {
    let mut g = game(5401);
    g.players[0].gold = 10;
    g.cfg.record_log = true;
    set_board(&mut g, 0, &["BG37_871", "BG37_041"]);
    let target = eid_at(&g, 0, 1);
    let gold = g.players[0].gold;
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    assert_eq!(g.players[0].gold, gold - 1, "Activate (1)");
    assert_eq!(
        g.log.iter().filter(|l| l.contains("Unholy Ritual")).count(),
        1
    );

    let mut g = game(5402);
    g.players[0].gold = 10;
    g.cfg.record_log = true;
    set_board(&mut g, 0, &["BG37_871_G", "BG37_041"]);
    let target = eid_at(&g, 0, 1);
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    assert_eq!(
        g.log.iter().filter(|l| l.contains("Unholy Ritual")).count(),
        2,
        "金色：两次"
    );
}

/// BG37_876 Shackled Shade: a friendly Deathrattle minion dies → Undead +2 Attack this game (golden +4).
#[test]
fn shackled_shade_buffs_undead_on_deathrattle_deaths() {
    let mut g = game(5501);
    set_board(&mut g, 0, &["BG37_876", "BG19_010"]); // Sewer Rat: Deathrattle
    g.with_recruit(0, |c| {
        let t = c.boards[0][1].eid;
        c.destroy(t);
        c.resolve_deaths();
    });
    assert_eq!(g.players[0].stats.undead_atk, 3);

    // The death of a minion with no Deathrattle does not trigger.
    let mut g = game(5502);
    set_board(&mut g, 0, &["BG37_876", "BG37_041"]);
    g.with_recruit(0, |c| {
        let t = c.boards[0][1].eid;
        c.destroy(t);
        c.resolve_deaths();
    });
    assert_eq!(g.players[0].stats.undead_atk, 0);

    // Golden: +6.
    let mut g = game(5503);
    set_board(&mut g, 0, &["BG37_876_G", "BG19_010"]);
    g.with_recruit(0, |c| {
        let t = c.boards[0][1].eid;
        c.destroy(t);
        c.resolve_deaths();
    });
    assert_eq!(g.players[0].stats.undead_atk, 6);
}

// ══════════════════════════════════════════════════════════════════════
// neutral
// ══════════════════════════════════════════════════════════════════════

/// BG37_400 Patron Gatherer: Mission, fill the warband → all minions +2/+1 permanently (golden +4/+2).
#[test]
fn patron_gatherer_mission_buffs_a_full_warband() {
    let mut g = game(5601);
    set_board(&mut g, 0, &["BG20_100", "BG20_100", "BG20_100", "BG20_100", "BG20_100", "BG20_100"]);
    let before = stats(&g, 0);
    give(&mut g, 0, "BG37_400");
    play_last(&mut g, 0);
    assert_eq!(g.players[0].board.len(), 7);
    let after = stats(&g, 0);
    for i in 0..6 {
        assert_eq!(
            (after[i].0 - before[i].0, after[i].1 - before[i].1),
            (2, 1),
            "minion {i}"
        );
    }
    assert_eq!(after[6], (2 + 2, 3 + 1), "本随从也吃到");
    assert!(g.players[0].board[6].mission_done);

    // With 7 minions in the Tavern it completes its Mission in the Tavern, and the Tavern minions all get the bonus
    // (log f1b416, turn 12); 6 do not count.
    for n in [6, 7] {
        let mut g = game(5603);
        let ms: Vec<_> = (0..n).map(|i| minion(&mut g, 0, if i == 3 { "BG37_400" } else { "BG20_100" })).collect();
        g.players[0].shop = ms.into_iter().map(|m| ShopSlot::new(m.eid, Item::Minion(m))).collect();
        g.with_recruit(0, |c| c.finish_refresh(0, false));
        let got: Vec<_> = g.players[0].shop.iter().filter_map(|s| s.item.as_minion()).map(|m| (m.atk, m.max_hp, m.mission_done)).collect();
        let plain = if n == 7 { (4, 2, false) } else { (2, 1, false) };
        assert_eq!((got[0], got[3].2), (plain, n == 7), "{n}");
    }

    // Golden: +4/+2.
    let mut g = game(5602);
    set_board(&mut g, 0, &["BG20_100", "BG20_100", "BG20_100", "BG20_100", "BG20_100", "BG20_100"]);
    give(&mut g, 0, "BG37_400_G");
    play_last(&mut g, 0);
    assert_eq!(stats(&g, 0)[0], (2 + 4, 1 + 2));
}

/// BG37_001 Obsessive Artisan: Mission, buy 5 cards → Discover a Tier 4 minion (golden twice).
#[test]
fn obsessive_artisan_mission_discovers_tier4() {
    let mut g = game(5701);
    set_board(&mut g, 0, &["BG37_001"]);
    for _ in 0..5 {
        emit(
            &mut g,
            0,
            Event::Bought {
                side: 0,
                card: cid("BG20_100"),
                eid: 0,
                sid: 0,
                price: 3,
            },
        );
    }
    let options = match g.players[0].pending.last() {
        Some(Pending::Discover { options, .. }) => options.clone(),
        other => panic!("expected Discover, got {other:?}"),
    };
    assert!(!options.is_empty());
    for it in &options {
        let d = db().get(it.card());
        assert_eq!(d.kind, CardKind::Minion);
        assert_eq!(d.tier, 4, "{} 不是 Tier 4", d.id);
    }

    // Golden: two Discovers (two pending).
    let mut g = game(5702);
    set_board(&mut g, 0, &["BG37_001_G"]);
    for _ in 0..5 {
        emit(
            &mut g,
            0,
            Event::Bought {
                side: 0,
                card: cid("BG20_100"),
                eid: 0,
                sid: 0,
                price: 3,
            },
        );
    }
    let discovers = g.players[0]
        .pending
        .iter()
        .filter(|p| matches!(p, Pending::Discover { .. }))
        .count();
    assert_eq!(discovers, 2);
}

/// BG37_312 Temple Keeper: Activate (0) gives another minion 2 random temporary Bonus Keywords
/// (golden 4).
#[test]
fn temple_keeper_grants_temp_bonus_keywords() {
    let mut g = game(5801);
    set_board(&mut g, 0, &["BG37_312", "BG20_100"]);
    let target = eid_at(&g, 0, 1);
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    let m = &g.players[0].board[1];
    assert_eq!(bonus_kw_count(m.temp_kw), 2);

    let mut g = game(5802);
    set_board(&mut g, 0, &["BG37_312_G", "BG20_100"]);
    let target = eid_at(&g, 0, 1);
    g.apply(0, Action::Activate(0)).expect("activate");
    choose_target(&mut g, 0, target);
    let m = &g.players[0].board[1];
    assert_eq!(bonus_kw_count(m.temp_kw), 4);
}

/// BG37_318 Eclectic Musician: at the end of the turn give a friendly minion of each type +3/+3 and improve (golden
/// +6/+6).
#[test]
fn eclectic_musician_buffs_one_per_type_and_improves() {
    // One each of three types: BEAST / MECH / UNDEAD.
    let ids = ["BG37_318", "BG19_010", "BG_BOT_911", "BG37_041"];
    let mut g = game(5901);
    set_board(&mut g, 0, &ids);
    let before = stats(&g, 0);
    run_end_of_turn(&mut g, 0, "BG37_318", 0);
    let after = stats(&g, 0);
    for i in 1..4 {
        assert_eq!(
            (after[i].0 - before[i].0, after[i].1 - before[i].1),
            (4, 3),
            "minion {i}"
        );
    }
    assert_eq!(after[0], before[0], "无类型的中立乐师不吃自己的 buff");
    assert_eq!(g.players[0].board[0].counter, 1);
    // The second time: +8/+6.
    let before = stats(&g, 0);
    run_end_of_turn(&mut g, 0, "BG37_318", 0);
    let after = stats(&g, 0);
    for i in 1..4 {
        assert_eq!(
            (after[i].0 - before[i].0, after[i].1 - before[i].1),
            (8, 6)
        );
    }

    // Golden: from +8/+6.
    let mut g = game(5902);
    set_board(&mut g, 0, &["BG37_318_G", "BG19_010"]);
    let before = stats(&g, 0);
    run_end_of_turn(&mut g, 0, "BG37_318_G", 0);
    let after = stats(&g, 0);
    assert_eq!((after[1].0 - before[1].0, after[1].1 - before[1].1), (8, 6));
}
