//! 37.2: Timewarped spells (they have no golden form).


use super::*;

// ------------------------------------------------------------------ BG37_Giant_880 Piggy Bank

/// "Gain 2 Gold. (Improves each turn!)": its number grows by 2 at the end of each turn it is in the hand (5 real
/// cards opponents kept: 4 after one turn, 6 after two).
pub const PIGGY_BANK: &str = "BG37_Giant_880";

fn piggy_bank_gold(card: CardId, data: i32) -> i32 {
    if data > 0 { data } else { db().num(card, 0) }
}

/// What the spells in the hand do as the turn ends.
pub fn hand_end_of_turn(c: &mut Ctx, side: Side) {
    let bank = cid(PIGGY_BANK);
    if let Some(p) = c.player(side) {
        for h in &mut p.hand {
            if let Item::Spell { card, data } = &mut h.item
                && *card == bank
            {
                *data = piggy_bank_gold(bank, *data) + db().num(bank, 0);
            }
        }
    }
}

// ------------------------------------------------------------------ BG34_Treasure_610 Scroll

/// "Each turn this is in your hand, transform into a random 2-Cost card from the Minor Timewarp." What it becomes
/// goes on so (the card's own enchantment, "Timewarped Evolving").
pub const SCROLL: &str = "BG34_Treasure_610";

pub fn scrolls(c: &mut Ctx, side: Side) {
    let scroll = cid(SCROLL);
    let Some(p) = c.owner[side] else { return };
    for i in 0..c.g.players[p].hand.len() {
        let h = &c.g.players[p].hand[i];
        if !h.evolves && h.item.card() != scroll {
            continue;
        }
        let cands: Vec<CardId> = super::timewarp::pool_cards(c, false, |d| d.cost == 2).into_iter().map(|x| x.0).collect();
        if let Some(&card) = c.g.rng.pick(&cands) {
            let item = c.new_item(side, card);
            let h = &mut c.g.players[p].hand[i];
            if let Item::Minion(m) = &item {
                h.hid = m.eid;
            }
            (h.item, h.evolves) = (item, true);
        }
    }
}

// ------------------------------------------------------- BG37_Giant_882 Telescope / 885 Fuel

/// "Discover a minion of your most common type with a Dark Gift." (Telescope; the same kind of
/// own-type Discover as Wallow's: in the pool, able to carry a Dark Gift, matching the most common type).
fn telescope(c: &mut Ctx, me: Me, _t: EntityId) {
    let race = c.most_common_race(me.side).unwrap_or(Races::NONE);
    let gifts = window_gifts(c);
    let turn = c.g.turn;
    let cands: Vec<CardId> = c
        .g
        .universe
        .iter()
        .copied()
        .filter(|x| {
            let d = db().get(*x);
            d.is_minion()
                && c.g.pool.get(*x) > 0
                && crate::recruit::gift_discoverable(d, turn)
                && (race.is_none() || d.races.intersects(race))
        })
        .collect();
    let options = gifted_options(c, me.side, &cands, true, 3, &gifts, race, false);
    if !options.is_empty() {
        c.offer_discover(me.side, me.card, options);
    }
}

/// "Discover two Tier 6 minions with Dark Gifts." (Fuel)
fn fuel(c: &mut Ctx, me: Me, _t: EntityId) {
    for _ in 0..2 {
        super::heroes_special::discover_with_gift(c, me.side, me.card, me.num(0) as u8, me.num(0) as u8);
    }
}

// ------------------------------------------------- BG37_Giant_886 Rite of Atrocity / 889 Story

/// "Choose a minion to get a plain copy of. Then choose a Dark Gift to give it.": the plain form of the
/// target makes 3 Discover options with different Dark Gifts; picking a card is picking its Gift, and the
/// plain copy goes to hand with the Gift (the normal Discover path, taking no extra hand space).
fn rite_of_atrocity(c: &mut Ctx, me: Me, target: EntityId) {
    let Some(m) = c.find_any(target) else { return };
    let card = db().normal_of(m.card);
    let def = db().get(card);
    let gifts = window_gifts(c);
    let lowest = def.tier;
    // The Gift weight function is private to gifts.rs; here 3 Gifts that fit the minion are picked with equal weights.
    let fit: Vec<(CardId, u64)> = gifts
        .iter()
        .copied()
        .filter(|g| gift_fits(c, me.side, *g, def, lowest))
        .map(|g| (g, 1u64))
        .collect();
    let picks = c.weighted_distinct(fit, 3);
    if picks.is_empty() {
        return;
    }
    let turn = c.g.turn;
    let mut options = Vec::new();
    for g in picks {
        let mut x = c.new_minion(me.side, card);
        x.attached.push(g);
        gift_init(&mut x, g, turn);
        options.push(Item::Minion(x));
    }
    c.offer_discover(me.side, me.card, options);
}

/// "Give a minion every Bonus Keyword." (Story; 37.2's Bonus Keywords = Kw::BONUS)
fn story(c: &mut Ctx, _me: Me, target: EntityId) {
    if c.find_any(target).is_none() {
        return;
    }
    for k in Kw::BONUS {
        c.give_kw(target, k);
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        (
            PIGGY_BANK,
            Script {
                spell: Some(|c, me, _| c.gain_gold(me.side, piggy_bank_gold(me.card, me.data))),
                shown: Some(|_, sh| vec![piggy_bank_gold(sh.card, sh.data)]),
                ..E
            },
        ),
        (SCROLL, Script { flags: flag::UNPLAYABLE, ..E }),
        // Timewarped Telescope: Discover a minion of your most common type with a Dark Gift.
        (
            "BG37_Giant_882",
            Script {
                spell: Some(telescope),
                ..E
            },
        ),
        // Timewarped Fuel: Discover two Tier 6 minions with Dark Gifts.
        (
            "BG37_Giant_885",
            Script {
                spell: Some(fuel),
                ..E
            },
        ),
        // Timewarped Rite of Atrocity: choose a minion, then choose the Dark Gift its plain
        // copy gets.
        (
            "BG37_Giant_886",
            Script {
                spell: Some(rite_of_atrocity),
                spell_target: TargetSpec::Friendly,
                ..E
            },
        ),
        // Timewarped Story: give a minion every Bonus Keyword.
        (
            "BG37_Giant_889",
            Script {
                spell: Some(story),
                spell_target: TargetSpec::Friendly,
                ..E
            },
        ),
        // Timewarped Wisdomball: arm the helpful-Refresh source for the rest of this turn.
        (
            "BG37_Giant_887",
            Script {
                spell: Some(|c, me, _| {
                    super::helpful::arm_helpful_turn(c, me.side);
                }),
                ..E
            },
        ),
    ]
}
