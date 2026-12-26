//! `Script::shown` (the numbers a card's text shows right now, display only).

use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, CardKind, cid, db};
use hsbg_engine::script::{Shown, script};
use hsbg_engine::state::Pending;
use hsbg_engine::{Game, RulesConfig};

fn game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    for p in 0..g.players.len() {
        if matches!(
            g.players[p].pending.last(),
            Some(Pending::HeroSelect { .. })
        ) {
            g.apply(p, Action::Choose(0)).unwrap();
        }
        g.leave_visit(p); // Eternus's
        g.players[p].pending.clear();
    }
    g
}

/// What the text of a card of player 0 says now.
fn text(g: &mut Game, card: CardId) -> String {
    let sh = Shown { side: 0, card, golden: false, minion: None, data: 0 };
    g.with_recruit(0, |c| crate::common::live_text(c, &sh)).unwrap_or_else(|| db().get(card).text.clone())
}

/// A card in its initial state shows exactly its printed numbers: this catches a hook that
/// returns the wrong count, the wrong order, or wrong base values (golden cards included).
#[test]
fn fresh_cards_show_their_printed_numbers() {
    let mut bad = vec![];
    let mut hooks = 0;
    for d in db().iter() {
        let Some(f) = script(d.cid).and_then(|s| s.shown) else {
            continue;
        };
        hooks += 1;
        let mut g = game(1);
        // Put the card where its state lives. A failure here (no room, wrong lobby) just
        // leaves the hook to its defaults.
        match d.kind {
            CardKind::HeroPower => g.set_hero_power(0, 0, d.cid),
            CardKind::TrinketLesser | CardKind::TrinketGreater | CardKind::QuestReward => g.own(0, d.cid),
            _ => {}
        }
        g.players[0].pending.clear();
        let shown = g.with_recruit(0, |c| {
            let m = (d.kind == CardKind::Minion).then(|| c.new_minion(0, d.cid));
            let sh = Shown {
                side: 0,
                card: d.cid,
                golden: d.normal.is_some(),
                minion: m.as_ref(),
                data: 0,
            };
            f(c, &sh)
        });
        let printed = d.nums.clone();
        if shown != printed {
            bad.push(format!(
                "{} {}: shows {shown:?}, text has {printed:?}: {}",
                d.id, d.name, d.text
            ));
        }
    }
    assert!(hooks > 0);
    assert!(
        bad.is_empty(),
        "{} of {hooks} hooks disagree with the card text:\n{}",
        bad.len(),
        bad.join("\n")
    );
}

#[test]
fn edwin_shows_his_improved_buff_and_the_cards_left() {
    let mut g = game(2);
    let edwin = cid("TB_BaconShop_HP_001");
    g.set_hero_power(0, 0, edwin);
    assert_eq!(text(&mut g, edwin), db().get(edwin).text, "as printed while nothing changed");
    g.players[0].powers[0].counter = 5; // five cards bought
    assert_eq!(
        text(&mut g, edwin),
        "Give a minion +4/+4. Improves after you buy 4 cards. (3 left!)"
    );
}

#[test]
fn banana_shows_the_tavern_spell_bonus() {
    let mut g = game(3);
    g.players[0].stats.spell_atk = 2;
    g.players[0].stats.spell_hp = 1;
    let banana = cid("BG28_897");
    assert_eq!(text(&mut g, banana), "Give a minion +4/+3.");
}

#[test]
fn saurfang_and_the_cheese_wheel_show_their_improved_bonus() {
    // Saurfang: "+1/+1... Improves after you buy 3 minions. (3 left!)". Buying three minions
    // improves it once.
    let mut g = game(4);
    let saurfang = cid("BG20_HERO_102p");
    g.set_hero_power(0, 0, saurfang);
    for _ in 0..4 {
        g.players[0].gold = 10;
        let i = g.players[0]
            .shop
            .iter()
            .position(|s| s.item.as_minion().is_some())
            .unwrap();
        g.apply(0, Action::Buy(i)).unwrap();
        g.players[0].hand.clear();
        if g.players[0]
            .shop
            .iter()
            .all(|s| s.item.as_minion().is_none())
        {
            g.apply(0, Action::Refresh).unwrap();
        }
    }
    assert_eq!(
        text(&mut g, saurfang),
        "Minions in the Tavern have +2/+2. Improves after you buy 3 minions. (2 left!)"
    );
    assert_eq!(
        g.players[0].stats.tavern_atk, 2,
        "the text matches the effect"
    );

    // Dalaran Cheese Wheel: "+2/+2. Improves every 4 times you Refresh. (4 left!)".
    let mut g = game(5);
    g.own(0, cid("BG30_MagicItem_879t"));
    g.players[0].pending.clear();
    for _ in 0..5 {
        g.players[0].gold = 10;
        g.apply(0, Action::Refresh).unwrap();
    }
    assert_eq!(
        text(&mut g, cid("BG30_MagicItem_879t")),
        "Minions in the Tavern have +4/+4. Improves every 4 times you Refresh. (3 left!)"
    );
    assert_eq!(
        g.players[0].stats.tavern_trinket_bonus, 4,
        "the text matches the effect"
    );
}

#[test]
fn a_dark_gift_shows_its_counter() {
    let mut g = game(6);
    g.players[0].stats.battlecries_triggered = 4;
    assert_eq!(text(&mut g, cid("BG36_MidGameEffect_000t28")), "Has +3/+3 for each Battlecry you've triggered this game. (4)");
}
