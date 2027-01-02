//! Rules configuration.
//!
//! Every value that is not a located server value (an unpublished rule or a "common baseline")
//! lives here, with its evidence status in the doc comment, so that it can be changed per game.
//! Defaults follow the base rules of the card data.

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct RulesConfig {
    pub num_players: usize,

    // --- Economy (the client's recruit tips; base rules) -------------------------------------
    pub start_gold: i32,
    pub gold_increment: i32,
    /// Natural refill cap; max-Gold effects may exceed it.
    pub gold_refill_cap: i32,
    pub buy_cost: i32,
    pub sell_value: i32,
    pub refresh_cost: i32,
    /// Base upgrade cost to reach tier index+2 (tier 2..=7).
    pub upgrade_costs: [i32; 6],
    pub upgrade_discount_per_turn: i32,
    pub max_regular_tier: u8,

    // --- Shop (the 3-slot start is a baseline, not a located server value) --------------
    /// Minion slots by tavern tier 1..=7.
    pub shop_minion_slots: [usize; 7],
    /// Tavern-spell slots in every refresh.
    pub shop_spell_slots: usize,
    /// Most cards a Tavern can hold: 7, like the warband (neither may ever exceed 7). Cards over
    /// the limit are dropped; nothing is added to a full Tavern. Must not exceed the action space's
    /// Tavern slots (`N_SHOP`).
    pub shop_max_cards: usize,

    // --- Zones (baseline) -------------------------------------------------------------
    pub board_size: usize,
    pub hand_size: usize,

    // --- Shared pool (15/15/13/11/9/7/5, wiki.gg data as of 36.6.0) ---------
    pub pool_copies_by_tier: [u32; 7],
    /// Tavern spell copies per tier 1-6. A spell's copies left = these minus the copies currently
    /// in any Tavern or hand (`Game::spell_copies_left`).
    pub spell_copies_by_tier: [u32; 6],
    /// Copies of each of the five Bounties: 39 were seen in 1937 real Refreshes where a Tier 3
    /// spell's 9 copies give 111 (2026-12-25; the other 66 spells come as their tier's copies say).
    pub bounty_copies: u32,
    /// Hero Powers never offered by "Discover a Hero Power" effects: Edwin VanCleef and Cariel
    /// Roame (official 27.0 notes), Fungalmancer Flurgl (28.6.2).
    pub hero_power_discover_excluded: Vec<String>,
    /// Silas Darkmoon: chance (%) that a new Tavern card carries a Darkmoon Ticket besides the one
    /// that always does (`content::heroes_gen`).
    pub silas_ticket_pct: u64,

    // --- Lobby ----------------------------------------------------------------------------
    /// Types per lobby.
    pub lobby_races: usize,
    /// Types that are always in the lobby (names as `Races::NAMES`, e.g. "MURLOC"); the
    /// other slots are drawn at random. Empty = all random.
    pub lobby_types: Vec<String>,
    pub hero_choices: usize,

    // --- Combat / damage (inherited schedule) --------------------------------------
    /// (first_turn, cap) steps; cap applies while more than `damage_cap_until_alive` remain.
    pub damage_caps: Vec<(u32, i32)>,
    pub damage_cap_until_alive: usize,
    /// Safety cutoff for combat length. Hitting it is reported as a simulator truncation (tie),
    /// never as an official result.
    pub max_combat_attacks: u32,
    /// Hard limit on nested effect resolution depth.
    pub max_effect_depth: u32,

    // --- Trinkets (client tips GLUE_TIP_BACON_28/29) ------------------------------------------------
    pub lesser_trinket_turn: u32,
    pub greater_trinket_turn: u32,
    pub trinket_choices: usize,
    /// Type trinkets need this many minions of the type on board + in hand: [Lesser, Greater] (2025
    /// Developer Insight).
    pub trinket_type_min: [usize; 2],
    /// Price cut of the one "pivot" trinket (a type you are not in) an offer may hold.
    pub trinket_pivot_discount: i32,
    /// Weight multiplier (percent) of the "more likely" trinkets (client flag 4692,
    /// `trinket_offers::LIKELY`); 100 = none. The boost is unpublished; 200 is what four days of
    /// client offers show.
    pub trinket_likely_pct: u64,

    // --- Dark Gifts (weights unknown -> uniform) ---------------------------------------------
    pub dark_gift_unlock_turn: u32,
    /// Offer weight (percent of a normal gift's) of the 4 rare gifts: Gilding, Persisting Horror,
    /// Titanic Strength, Invulnerability (50 is a guess).
    pub dark_gift_rare_pct: u64,
    /// Harpy's Talons weight multiplier on Rally minions.
    pub harpy_rally_mult: u64,
    pub dark_gift_cost: i32,
    pub dark_gift_uses: u32,
    pub dark_gift_choices: usize,
    /// Dark Gift button, turn 9: the chance (percent) that the first option is Tier 5 rather than 4
    /// (`dark_gift_slots`). The client gave 4/5/6 and 5/5/6 twice each: an assumption, not a
    /// measured probability.
    pub dark_gift_t9_first_t5_pct: u64,
    /// Dark Gift button, turns 10 on: the chance (percent) that each of the second and third
    /// options is Tier 6 rather than 5. The client gave 5/5/5, 5/5/6, 5/6/5 and 5/6/6, and
    /// there is no Tier 6 guarantee; the same kind of assumption.
    pub dark_gift_late_t6_pct: u64,

    // --- Timewarped Tavern (34.2 system; off in 36.6.3) -------------------------------------
    /// Every player visits the Timewarped Tavern on `timewarp_turns` (Minor, Major). Off:
    /// the system is not active in the current patch; Morchie and Murozond still visit on
    /// their own turns, and effects can still Discover Timewarp cards.
    pub timewarp_enabled: bool,
    pub timewarp_turns: [u32; 2],
    /// Chronum received at each visit (official 34.2 notes: 2).
    pub timewarp_chronum: i32,
    /// Minions of a type needed to be "in" it for the Minor / Major Timewarp (official: 2/3).
    pub timewarp_type_min: [usize; 2],

    // --- Triples ----------------------------------------------------------------------------
    pub triple_copies: usize,

    // --- Deity ------------------------------------------------------------------------
    pub deity_threshold: u32,

    /// Turn cap (simulator safety, not a game rule; 0 = none): after this turn's combat the
    /// survivors are ranked by Health + Armor. Real games end long before; without it a
    /// lobby whose survivors can't field a minion never ends (found by fuzzing).
    pub max_turns: u32,
    /// When > 0, if only one player remains before this turn, keep playing with the most
    /// recently eliminated player's final warband as the ghost until this turn (B15).
    pub continue_until_turn: u32,
    /// The Freeze button answers this many times a turn - freezing and unfreezing the Tavern
    /// each count - and is not available after that (0 = no limit). 10 in the game
    /// (client 36.6.3).
    pub freeze_presses_per_turn: u32,

    /// Record a structured event log (debugging; costs speed).
    pub record_log: bool,
}

impl Default for RulesConfig {
    fn default() -> Self {
        RulesConfig {
            num_players: 8,
            start_gold: 3,
            gold_increment: 1,
            gold_refill_cap: 10,
            buy_cost: 3,
            sell_value: 1,
            refresh_cost: 1,
            upgrade_costs: [5, 7, 8, 11, 11, 10],
            upgrade_discount_per_turn: 1,
            max_regular_tier: 6,
            shop_minion_slots: [3, 4, 4, 5, 5, 6, 6],
            shop_spell_slots: 1,
            shop_max_cards: 7,
            board_size: 7,
            hand_size: 10,
            pool_copies_by_tier: [15, 15, 13, 11, 9, 7, 5],
            spell_copies_by_tier: [5, 7, 9, 11, 9, 7],
            bounty_copies: 3,
            hero_power_discover_excluded: hero_power_discover_excluded(),
            silas_ticket_pct: 8,
            lobby_races: 5,
            lobby_types: vec![],
            hero_choices: 2,
            damage_caps: vec![(1, 5), (4, 10), (8, 15)],
            damage_cap_until_alive: 4,
            max_combat_attacks: 400,
            max_effect_depth: 64,
            lesser_trinket_turn: 6,
            greater_trinket_turn: 9,
            trinket_choices: 4,
            trinket_type_min: [2, 3],
            trinket_pivot_discount: 2,
            trinket_likely_pct: 200,
            dark_gift_unlock_turn: 3,
            dark_gift_rare_pct: 50,
            harpy_rally_mult: 2,
            dark_gift_cost: 3,
            dark_gift_uses: 3,
            dark_gift_choices: 3,
            dark_gift_t9_first_t5_pct: 50,
            dark_gift_late_t6_pct: 50,
            timewarp_enabled: false,
            timewarp_turns: [6, 9],
            timewarp_chronum: 2,
            timewarp_type_min: [2, 3],
            triple_copies: 3,
            deity_threshold: 4,
            freeze_presses_per_turn: 10,
            max_turns: 100,
            continue_until_turn: 0,
            record_log: false,
        }
    }
}

impl RulesConfig {
    /// The live game's rules, in the version of the card table.
    pub fn live() -> RulesConfig {
        Self::from_json(&crate::cards::db().live).expect("the table's live rules")
    }

    /// A JSON object of the fields that are not the default.
    pub fn from_json(s: &str) -> Result<RulesConfig, String> {
        let cfg: RulesConfig = serde_json::from_str(s).map_err(|e| format!("bad config: {e}"))?;
        cfg.validate()?;
        Ok(cfg)
    }

    /// Rejects values the fixed-size action space and observation cannot represent.
    pub fn validate(&self) -> Result<(), String> {
        let (b, h, s) = (self.board_size, self.hand_size, 7 + self.shop_spell_slots);
        if !(1..=7).contains(&b) {
            return Err(format!("board_size {b} must be 1..=7"));
        }
        if !(1..=10).contains(&h) {
            return Err(format!("hand_size {h} must be 1..=10"));
        }
        if s > 8 {
            return Err(format!(
                "shop_spell_slots {} exceeds the 8 shop slots",
                self.shop_spell_slots
            ));
        }
        if !(2..=8).contains(&self.num_players) {
            return Err(format!("num_players {} must be 2..=8", self.num_players));
        }
        // A blocking menu must fit the flat action space and the observation's choice slots.
        let choices = crate::actions::N_CHOICE;
        for (name, n) in [
            ("hero_choices", self.hero_choices),
            ("trinket_choices", self.trinket_choices),
            ("dark_gift_choices", self.dark_gift_choices),
        ] {
            if n > choices {
                return Err(format!("{name} {n} exceeds the {choices} choice slots"));
            }
        }
        // Taverns, pools and upgrade costs are defined up to Tier 7, and Tier 7 is the one
        // above `max_regular_tier` that `Player::tier7` unlocks.
        if !(1..=6).contains(&self.max_regular_tier) {
            return Err(format!(
                "max_regular_tier {} must be 1..=6",
                self.max_regular_tier
            ));
        }
        for t in &self.lobby_types {
            if !crate::types::Races::NAMES.contains(&t.as_str()) {
                return Err(format!("lobby_types: unknown type {t}"));
            }
        }
        // Values that look legal and break the engine.
        if !(1..=crate::actions::N_SHOP).contains(&self.shop_max_cards) {
            return Err(format!(
                "shop_max_cards {} must be 1..={}",
                self.shop_max_cards,
                crate::actions::N_SHOP
            ));
        }
        if self.max_combat_attacks == 0 || self.max_effect_depth == 0 {
            return Err(
                "max_combat_attacks and max_effect_depth must be at least 1 \
                        (0 would cut every combat short, it does not mean no limit)"
                    .into(),
            );
        }
        if self.triple_copies < 2 {
            return Err(format!(
                "triple_copies {} must be at least 2",
                self.triple_copies
            ));
        }
        if self.damage_caps.windows(2).any(|w| w[0].0 >= w[1].0) {
            return Err("damage_caps must be in ascending order of their first turn".into());
        }
        let copies = self
            .pool_copies_by_tier
            .iter()
            .chain(&self.spell_copies_by_tier)
            .chain(std::iter::once(&self.bounty_copies));
        if let Some(n) = copies.into_iter().find(|n| **n > u16::MAX as u32) {
            return Err(format!("{n} copies of a card exceed {}", u16::MAX));
        }
        if self.gold_refill_cap < 0 {
            return Err(format!(
                "gold_refill_cap {} must not be negative",
                self.gold_refill_cap
            ));
        }
        let d = crate::cards::db();
        if let Some(id) = self.hero_power_discover_excluded.iter().find(|id| d.find(id).is_none()) {
            return Err(format!("hero_power_discover_excluded: {id} is not a card"));
        }
        if self.lobby_types.len() > self.lobby_races {
            return Err(format!("{} lobby_types but a lobby has {}", self.lobby_types.len(), self.lobby_races));
        }
        Ok(())
    }

    pub fn damage_cap(&self, turn: u32, alive: usize) -> Option<i32> {
        if alive <= self.damage_cap_until_alive {
            return None;
        }
        self.damage_caps
            .iter()
            .rev()
            .find(|(t, _)| turn >= *t)
            .map(|(_, c)| *c)
    }

    /// The Dark Gift button's options by place, as the client offers them on turns 3-8: the Tiers
    /// option k may have (one is chosen when there are two: `dark_gift_t9_first_t5_pct`,
    /// `dark_gift_late_t6_pct`) and whether it is of your most common type on the board. The
    /// options keep these places. Turns 9 and later follow the same frame with fewer
    /// observations.
    pub fn dark_gift_slots(&self, turn: u32) -> [(&'static [u8], bool); 3] {
        match turn {
            0..=2 => [(&[], false), (&[], false), (&[], false)],
            3 => [(&[2], false), (&[2], false), (&[2], false)],
            4 => [(&[2], false), (&[2], false), (&[3], false)],
            5 => [(&[3], false), (&[3], false), (&[3], false)],
            6 => [(&[3], true), (&[4], false), (&[4], false)],
            7 => [(&[4], true), (&[4], true), (&[4], false)],
            8 => [(&[4], true), (&[5], true), (&[5], false)],
            9 => [(&[4, 5], true), (&[5], true), (&[6], false)],
            _ => [(&[5], true), (&[5, 6], true), (&[5, 6], false)],
        }
    }

    /// Dark Gift minion tiers offered on a given turn: the Tiers of `dark_gift_slots` (Tiers 5
    /// and 6 from turn 10 on).
    pub fn dark_gift_tiers(&self, turn: u32) -> &'static [u8] {
        match turn {
            0..=2 => &[],
            3 => &[2],
            4 => &[2, 3],
            5 => &[3],
            6 => &[3, 4],
            7 => &[4],
            8 => &[4, 5],
            9 => &[4, 5, 6],
            _ => &[5, 6],
        }
    }
}

/// What grows all game, or counts up to one prize. None of these in 569 options of 222 logged Discovers, where
/// each of the others came 7 times on average; Sir Finley, at the start of the game, is offered them.
fn hero_power_discover_excluded() -> Vec<String> {
    [
        "TB_BaconShop_HP_001",   // Edwin VanCleef
        "BG21_HERO_000p",        // Cariel Roame
        "BG20_HERO_102p",        // Overlord Saurfang
        "BG22_HERO_305p",        // Onyxia
        "BG23_HERO_201p",        // Ozumat
        "BG33_HERO_001p_ALT",    // Loh
        "TB_BaconShop_HP_037a",  // Queen Wagtoggle
        "TB_BaconShop_HP_048",   // Dinotamer Brann
        "TB_BaconShop_HP_065",   // Aranna Starseeker
        "TB_BaconShop_HP_074",   // Captain Eudora
        "TB_BaconShop_HP_076",   // Skycap'n Kragg
        "TB_BaconShop_HP_087",   // Ragnaros
        "TB_BaconShop_HP_104",   // C'Thun
    ]
    .map(String::from)
    .to_vec()
}

impl RulesConfig {
    /// How many copies the pool has of a Tavern spell. Tier 7 spells (Tier 7 Taverns only) have as
    /// many as Tier 6 ones (no count is published).
    pub fn spell_copies(&self, spell: &crate::cards::CardDef) -> u64 {
        if crate::content::is_bounty(spell.cid) {
            return self.bounty_copies.into();
        }
        match spell.tier {
            t @ 1..=7 => self.spell_copies_by_tier[usize::from(t.min(6)) - 1].into(),
            _ => 0,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn damage_cap_schedule() {
        let c = RulesConfig::default();
        assert_eq!(c.damage_cap(1, 8), Some(5));
        assert_eq!(c.damage_cap(3, 8), Some(5));
        assert_eq!(c.damage_cap(4, 8), Some(10));
        assert_eq!(c.damage_cap(9, 5), Some(15));
        assert_eq!(c.damage_cap(9, 4), None);
    }
}
