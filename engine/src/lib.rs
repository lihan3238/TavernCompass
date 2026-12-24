#![recursion_limit = "256"]
//! The rules engine of Hearthstone Battlegrounds (solo): tavern, combat, card pool, eight-player lobbies and what
//! a network sees of them. Where it came from and how it is maintained: README.md.
//!
//! - `cards`   static card database (`data/cards.json`)
//! - `config`  rules configuration and simulator options
//! - `state`   minions, hand/shop items, players, pool, pending choices
//! - `engine`  `Game` container and the effect context `Ctx` (summon/buff/damage/death...)
//! - `recruit` tavern and player actions; `combat` automatic combat; `flow` turn lifecycle
//! - `script`  card behaviour hooks; `content` the implemented cards
//! - `actions` flat action space and legality masks; `obs` observation encoding
//! - `bot`     a scripted player
//! - `debug`   JSON views of a game, the card catalog and debug commands
//! - `invariants` state checks for fuzzing (`examples/fuzz.rs`)
//! - `guard`   notes entry points and stops a runaway recursion before the stack does

pub mod actions;
pub mod bot;
pub mod cards;
pub mod combat;
pub mod config;
pub mod content;
pub mod debug;
pub mod engine;
pub mod event;
pub mod experimental;
pub mod flow;
pub mod guard;
pub mod invariants;
pub mod obs;
pub mod recruit;
pub mod rng;
pub mod script;
pub mod shared;
pub mod state;
pub mod types;

pub use actions::{Action, N_ACTIONS};
pub use config::RulesConfig;
pub use engine::Game;

/// Simulator library version.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
/// Hearthstone client build the simulator replicates, as a **fallback**: the authoritative
/// value is `meta.client_version` of the embedded card data (`data/cards.json`), see
/// [`game_version`]. The constant keeps upstream 37.0.2's value so a data file without
/// `meta` still reports a sane version.
pub const GAME_VERSION: &str = "37.2.0.258741";
/// Server-side rule overlay, as a **fallback**: the authoritative value is
/// `meta.server_patch` of the embedded card data, see [`server_rules_version`].
pub const SERVER_RULES_VERSION: &str = "37.2.0";

/// Hearthstone client build the embedded card data replicates (`meta.client_version` of
/// `data/cards.json`), or [`GAME_VERSION`] when the data file carries none.
///
/// Data-driven on purpose: HSBRSIM 替换卡牌数据（36.6.3 -> 37.0.0.255790）不必改引擎代码，
/// 上报的版本自动跟随数据文件。
pub fn game_version() -> &'static str {
    let v = crate::cards::db().client_version.as_str();
    if v.is_empty() { GAME_VERSION } else { v }
}

/// Server-side rule overlay of the embedded card data (`meta.server_patch` of
/// `data/cards.json`), or [`SERVER_RULES_VERSION`] when the data file carries none.
pub fn server_rules_version() -> &'static str {
    let v = crate::cards::db().server_patch.as_str();
    if v.is_empty() {
        SERVER_RULES_VERSION
    } else {
        v
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions() {
        // 版本由数据 meta 驱动，常量只是数据缺 meta 时的 fallback。
        let d = crate::cards::db();
        assert_eq!(game_version(), d.client_version.as_str());
        assert_eq!(server_rules_version(), d.server_patch.as_str());
        assert!(!game_version().is_empty());
        assert!(!server_rules_version().is_empty());
        assert!(game_version().split('.').count() >= 3, "{}", game_version());
        assert!(!VERSION.is_empty());
    }
}
