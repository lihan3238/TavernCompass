#![recursion_limit = "256"]
//! The rules engine of Hearthstone Battlegrounds (solo): tavern, combat, card pool, eight-player lobbies and what
//! a network sees of them. Where it came from and how it is maintained: README.md.
//!
//! - `cards`   static card database (`data/cards.json`), of any version of the rules (`data/history.json`)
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
