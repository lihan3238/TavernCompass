//! 37.0.0 main hero powers.
//!
//! 1) `BG22_HERO_007p`, Queen Azshara's main power ("Azshara's Ambition → Naga Conquest"); the card text
//!    (`data/cards.json`):
//!    - `BG22_HERO_007p`  "When your warband reaches 30 total Attack, begin your Naga
//!      Conquest." (cost 0, passive)
//!    - `BG22_HERO_007p2` "Discover a Naga." (cost 1, active, once per turn)
//!    Meaning: when your warband (sum of the Attack of its living minions) first reaches 30, the main power is replaced
//!    by Naga Conquest; then 1 Gold Discovers a Naga (one of three, from the pool).
//! 2) This file only registers scripts; the system primitives it needs (`Ctx::set_hero_power` / `discover_minion` /
//!    `power_cards` event dispatch) are the engine's own.

use super::*;

/// "Naga Conquest" (37.0.0 `BG22_HERO_007p2`, cost 1).
const NAGA_CONQUEST: &str = "BG22_HERO_007p2";

/// Checkpoints of the main power: the engine events that can change "your warband's total Attack", plus the start and
/// end of the turn as a backstop.
///
/// Coverage: total Attack changes when a minion joins the board (after `PLAYED`/`SUMMONED`/`BOUGHT`/`DISCOVERED`),
/// leaves it (`SOLD`/`DIED`/`CONSUMED`) or changes stats (`SPELL_CAST`, `BATTLECRY`, `GEM_PLAYED`, `MAGNETIZED`, hero
/// powers and so on). The start/end of turn backstop covers end-of-turn gains and stats made permanent in combat
/// (caught at the next checkpoint; the power is used in recruit, so the timing does not affect its availability).
/// Firing again does nothing (the old power's listener goes with the power when it is replaced).
const AZSHARA_CHECKPOINTS: u32 = ev::PLAYED
    | ev::SUMMONED
    | ev::BOUGHT
    | ev::SOLD
    | ev::DIED
    | ev::MAGNETIZED
    | ev::DISCOVERED
    | ev::CARD_PLAYED
    | ev::SPELL_CAST
    | ev::GEM_PLAYED
    | ev::CONSUMED
    | ev::BATTLECRY;

/// Total Attack of your warband (living minions).
///
/// It must read `Ctx::boards[side]`, not `Player::board`: in recruit `Game::with_recruit` moves the acting player's
/// warband into side 0 of the Ctx (`Player::board` is empty meanwhile), and in combat both sides are cloned boards;
/// `content::check_total_attack` (the Pressure the Authorities quest) reads it the same way.
fn warband_attack(c: &Ctx, side: Side) -> i32 {
    c.boards[side]
        .iter()
        .filter(|m| m.alive())
        .fold(0i32, |total, m| total.saturating_add(m.atk))
}

/// 30 total Attack reached → replace this hero power slot with Naga Conquest (once; the old power's listener goes with
/// it).
fn azshara_check(c: &mut Ctx, me: Me) {
    if warband_attack(c, me.side) < me.num(0) {
        return;
    }
    let Some(slot) = c
        .player_ref(me.side)
        .and_then(|p| p.powers.iter().position(|h| h.card == me.card))
    else {
        return;
    };
    c.set_hero_power(me.side, slot, cid(NAGA_CONQUEST));
}

fn azshara_on_event(c: &mut Ctx, me: Me, _e: &Event) {
    azshara_check(c, me);
}

fn azshara_turn_hook(c: &mut Ctx, me: Me) {
    azshara_check(c, me);
}

fn azshara_ambition() -> Script {
    Script {
        on_event: Some(azshara_on_event),
        listens: AZSHARA_CHECKPOINTS,
        start_of_turn: Some(azshara_turn_hook),
        end_of_turn: Some(azshara_turn_hook),
        // A passive power cannot be clicked (no hero_power hook → `hero_power_price` returns None).
        flags: flag::PASSIVE,
        hero_power_uses: 0,
        ..E
    }
}

fn naga_conquest() -> Script {
    Script {
        hero_power: Some(|c, me, _| {
            // "Discover a Naga": one of three from the pool. Minions of ALL types match `intersects(NAGA)` by
            // themselves; the card text sets no tier limit (the usual cap is Tier 6; Tier 7 Naga are included only if
            // this player has unlocked Tier 7).
            let tier7 = c.player_ref(me.side).is_some_and(|p| p.tier7);
            let max_tier = if tier7 { 7 } else { c.g.cfg.max_regular_tier };
            c.discover_minion(me.side, me.card, 3, |d| {
                d.races.intersects(Races::NAGA) && d.tier <= max_tier
            });
        }),
        ..E
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        ("BG22_HERO_007p", azshara_ambition()),
        (NAGA_CONQUEST, naga_conquest()),
    ]
}
