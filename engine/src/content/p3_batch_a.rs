//! 37.0.0 pool minions of batch A.
//!
//! Batch A cards (8, all Naga/Spellcraft):
//! - `BG23_002` Shell Collector (Battlecry: Get a Tavern Coin; golden: 2)
//! - `BG26_505` Zesty Shaker (once per turn: a Spellcraft spell cast on this → get a new copy of it; golden: 2)
//! - `BG27_514` Sea Witch Zar'jira (Spellcraft: copy another minion in the Tavern; golden: 2) T7
//! - `BG31_035` Groundbreaker (after you play a Naga +1/+1; Improves every 3 spells)
//! - `BG31_920` Darkcrest Strategist (Spellcraft: a random Tier N Naga, N+1 each turn)
//! - `BG31_925` Showy Cyclist (Deathrattle: all your Naga +2/+1; Improves every 3 spells)
//! - `BG32_835` Tranquil Meditative (Spellcraft: Tavern spells give an extra +1/+1 this game; golden +2/+2)
//! - `BG32_837` Fauna Whisperer (end of turn: cast Natural Blessing on adjacent minions; golden twice)
//!
//! "Improved by every 3 spells you've cast this game" counts `PlayerStats::spells_cast` (every cast that counts,
//! Spellcraft included), as the card text "every 3 spells you've cast this game" says.

use super::*;

/// "Improved by every 3 spells you've cast this game": multiplier 1,2,3…
fn spell_improve(c: &Ctx, side: Side) -> i32 {
    1 + c.player_ref(side).map_or(0, |p| p.stats.spells_cast).max(0) / 3
}

fn is_naga(d: &crate::cards::CardDef) -> bool {
    d.races.contains(Races::NAGA)
}

// ---------------------------------------------------------------- BG23_002 Shell Collector

/// Battlecry: Get a Tavern Coin (golden "Get 2 Tavern Coins" → me.g() of them).
fn shell_collector(c: &mut Ctx, me: Me, _t: EntityId) {
    for _ in 0..me.g() {
        c.give_card(me.side, crate::cardid!("BG28_810"));
    }
}

// ---------------------------------------------------------------- BG26_505 Zesty Shaker

/// Once per turn (counter 1→0, reset at the start of the turn): a Spellcraft spell cast on this →
/// get me.g() new copies of the spell (the copies are Spellcraft spells → temporary).
fn zesty_reset(c: &mut Ctx, me: Me) {
    if let Some(m) = c.minion_mut(me.eid) {
        m.counter = 1;
    }
}

fn zesty_on_cast(c: &mut Ctx, me: Me, e: &Event) {
    if let Event::SpellCast {
        side, card, target, ..
    } = e
        && *side == me.side
        && *target == me.eid
        && db().get(*card).spellcraft_spell
    {
        let ready = c.minion(me.eid).is_some_and(|m| m.counter > 0);
        if !ready {
            return;
        }
        if let Some(m) = c.minion_mut(me.eid) {
            m.counter -= 1;
        }
        for _ in 0..me.g() {
            c.give_temp_spell(me.side, *card, me.eid);
        }
    }
}

// ---------------------------------------------------------------- BG27_514 Sea Witch Zar'jira

/// Spellcraft "Siren's Song": choose a Tavern minion (not Zar'jira) → get me.g() copies.
/// A copy keeps the current stats/enchantments of the minion in the Tavern (full copy) and takes nothing from the pool.
fn sirens_song(c: &mut Ctx, me: Me, target: EntityId) {
    let Some(p) = c.player_ref(me.side) else {
        return;
    };
    let Some(slot) = p.shop.iter().find(|s| s.sid == target) else {
        return;
    };
    let Item::Minion(m) = &slot.item else {
        return;
    };
    let m = m.clone();
    // Card text "except Sea Witch Zar'jira" (the golden one included).
    let is_zarjira = m.is_card("BG27_514") || m.is_card("BG27_514_G");
    if is_zarjira || target == c.cast_src {
        return;
    }
    for _ in 0..sc_g(me) {
        let copy = c.full_copy(&m);
        c.add_to_hand(me.side, Item::Minion(copy));
    }
}

// ---------------------------------------------------------------- BG31_035 Groundbreaker

/// After you play a Naga, gain +1/+1 (golden +2/+2), improved by every 3 spells cast.
fn groundbreaker(c: &mut Ctx, me: Me, e: &Event) {
    if let Event::CardPlayed { side, card, .. } = e
        && *side == me.side
        && db().get(*card).is_minion()
        && is_naga(db().get(*card))
    {
        let k = me.g() * spell_improve(c, me.side);
        c.buff(me.eid, k, k);
    }
}

// ---------------------------------------------------------------- BG31_920 Darkcrest Strategist

/// "Improves each turn!": starts at Tier 1 (counter=1), +1 at the end of each of your turns, capped at T7.
fn strategist_create(m: &mut Minion) {
    m.counter = 1;
}

fn strategist_eot(c: &mut Ctx, me: Me) {
    if let Some(m) = c.minion_mut(me.eid) {
        m.counter = (m.counter + 1).min(7);
    }
}

/// Spellcraft "Evolving Strategy": a random Naga of Tier = the source minion's current level, me.g() times
/// (golden "Get two random Tier 1 Naga" → sc_g=2). Source gone → Tier 1.
fn evolving_strategy(c: &mut Ctx, me: Me, _t: EntityId) {
    let tier = c.minion(c.cast_src).map_or(1, |m| m.counter.max(1)) as u8;
    for _ in 0..sc_g(me) {
        if let Some(card) = c.random_minion(|d| d.is_minion() && is_naga(d) && d.tier == tier) {
            c.give_card(me.side, card);
        }
    }
}

// ---------------------------------------------------------------- BG31_925 Showy Cyclist

/// Deathrattle: Give all your Naga +2/+1 (golden +4/+2), improved by every 3 spells cast.
fn showy_cyclist(c: &mut Ctx, me: Me) {
    let k = me.g() * spell_improve(c, me.side);
    for m in c.friendly_where(me.side, |m| m.races.contains(Races::NAGA)) {
        c.buff(m, 2 * k, k);
    }
}

// ---------------------------------------------------------------- BG32_835 Tranquil Meditative

/// Spellcraft "Meditation": Your Tavern spells give an extra +1/+1 this game
/// (golden spell +2/+2 → sc_g).
fn meditation(c: &mut Ctx, me: Me, _t: EntityId) {
    let n = sc_g(me);
    if let Some(p) = c.player(me.side) {
        p.stats.spell_atk = p.stats.spell_atk.saturating_add(n);
        p.stats.spell_hp = p.stats.spell_hp.saturating_add(n);
    }
}

// ---------------------------------------------------------------- BG32_837 Fauna Whisperer

/// At the end of your turn, cast Natural Blessing on adjacent minions
/// (golden "twice" → me.g() rounds; Natural Blessing = BG28_845, +2/+1 / shared type).
fn fauna_whisperer(c: &mut Ctx, me: Me) {
    let targets = c.neighbors(me.eid);
    for _ in 0..me.g() {
        for t in &targets {
            if c.on_board(*t) {
                c.you_cast(me.side, crate::cardid!("BG28_845"), 0, *t, 0);
            }
        }
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // ------------------------------------------------ Shell Collector
        (
            "BG23_002",
            Script {
                battlecry: Some(shell_collector),
                ..E
            },
        ),
        (
            "BG23_002_G",
            Script {
                battlecry: Some(shell_collector),
                ..E
            },
        ),
        // ------------------------------------------------ Zesty Shaker
        (
            "BG26_505",
            Script {
                on_create: Some(|m| m.counter = 1),
                start_of_turn: Some(zesty_reset),
                on_event: Some(zesty_on_cast),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        (
            "BG26_505_G",
            Script {
                on_create: Some(|m| m.counter = 1),
                start_of_turn: Some(zesty_reset),
                on_event: Some(zesty_on_cast),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        // ------------------------------------------------ Sea Witch Zar'jira
        ("BG27_514", E),
        ("BG27_514_G", E),
        (
            "BG27_514t",
            Script {
                spell: Some(sirens_song),
                spell_target: TargetSpec::Tavern,
                ..E
            },
        ),
        (
            "BG27_514t_G",
            Script {
                spell: Some(sirens_song),
                spell_target: TargetSpec::Tavern,
                ..E
            },
        ),
        // ------------------------------------------------ Groundbreaker
        (
            "BG31_035",
            Script {
                on_event: Some(groundbreaker),
                listens: ev::CARD_PLAYED,
                ..E
            },
        ),
        (
            "BG31_035_G",
            Script {
                on_event: Some(groundbreaker),
                listens: ev::CARD_PLAYED,
                ..E
            },
        ),
        // ------------------------------------------------ Darkcrest Strategist
        (
            "BG31_920",
            Script {
                on_create: Some(strategist_create),
                end_of_turn: Some(strategist_eot),
                ..E
            },
        ),
        (
            "BG31_920_G",
            Script {
                on_create: Some(strategist_create),
                end_of_turn: Some(strategist_eot),
                ..E
            },
        ),
        (
            "BG31_920t",
            Script {
                spell: Some(evolving_strategy),
                ..E
            },
        ),
        (
            "BG31_920_Gt",
            Script {
                spell: Some(evolving_strategy),
                ..E
            },
        ),
        // ------------------------------------------------ Showy Cyclist
        (
            "BG31_925",
            Script {
                deathrattle: Some(showy_cyclist),
                ..E
            },
        ),
        (
            "BG31_925_G",
            Script {
                deathrattle: Some(showy_cyclist),
                ..E
            },
        ),
        // ------------------------------------------------ Tranquil Meditative
        ("BG32_835", E),
        ("BG32_835_G", E),
        (
            "BG32_835t",
            Script {
                spell: Some(meditation),
                ..E
            },
        ),
        (
            "BG32_835_Gt",
            Script {
                spell: Some(meditation),
                ..E
            },
        ),
        // ------------------------------------------------ Fauna Whisperer
        (
            "BG32_837",
            Script {
                end_of_turn: Some(fauna_whisperer),
                ..E
            },
        ),
        (
            "BG32_837_G",
            Script {
                end_of_turn: Some(fauna_whisperer),
                ..E
            },
        ),
    ]
}
