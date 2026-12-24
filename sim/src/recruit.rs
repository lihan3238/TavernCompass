//! A recruit point as the overlay logs it (`Snapshot`), set up as an engine game in the recruit
//! phase with us in seat 0: what the advisor searches from. Everything comes from the log and what
//! the game shows (taverncompass Tracker.recruit_snapshot); the opponents' boards are the ones we
//! last fought, never more.
//!
//! The game is built directly in its recruit phase (no hero pick: the powers' "at the start of the
//! game" effects are in the logged numbers already). Minions we can see hold their copy of the
//! shared pool (ours, the Tavern's, the opponents' last boards), so a Refresh draws from what is
//! left, as `taverncompass.pool` reckons it.

use std::collections::BTreeMap;
use std::sync::Arc;

use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::engine::{Phase, Place};
use hsbg_engine::rng::Rng;
use hsbg_engine::script::{flag, script};
use hsbg_engine::state::{DeityState, HandCard, Item, Minion, Pending, Scouted, ShopSlot};
use hsbg_engine::types::Races;
use hsbg_engine::{Game, RulesConfig};
use serde::Deserialize;
use serde_json::Value;

use crate::side::{MinionIn, SideIn, build_minion, find_whole, recheck, set_side};

/// The rules of the live game (37.2: the Timewarped Tavern on, no trinkets, no Dark Gifts), as the
/// network is trained under them (ai/tcai/lobbies.py LIVE_RULES).
pub const LIVE_RULES: &str =
    r#"{"timewarp_enabled": true, "lesser_trinket_turn": 0, "greater_trinket_turn": 999, "dark_gift_unlock_turn": 999}"#;

#[derive(Deserialize)]
pub struct OppIn {
    pub seat: u32,
    #[serde(default)]
    pub hero: String,
    /// Health without armor, as for a combat side.
    #[serde(default)]
    pub health: Option<i32>,
    #[serde(default)]
    pub armor: i32,
    #[serde(default = "one")]
    pub tier: u8,
    #[serde(default)]
    pub dead: bool,
    #[serde(default)]
    pub place: u8,
    /// The board we last fought, and the turn of that fight (0: never).
    #[serde(default)]
    pub board: Vec<MinionIn>,
    #[serde(default)]
    pub board_turn: u32,
}

fn one() -> u8 {
    1
}

/// An open choice: "discover" (a Discover, a Triple Reward, a Hero Power's pick) or "timewarp" (the
/// Timewarped Tavern: options with their Chronum costs).
#[derive(Deserialize)]
pub struct ChoiceIn {
    pub kind: String,
    #[serde(default)]
    pub source: String,
    pub options: Vec<Value>,
    #[serde(default)]
    pub costs: Vec<i32>,
}

#[derive(Deserialize)]
pub struct Snapshot {
    pub turn: u32,
    /// The lobby's minion types (the engine's names are the log's).
    #[serde(default)]
    pub tribes: Vec<String>,
    /// The lobby's Deity (with Aberrations in the lobby).
    #[serde(default)]
    pub deity: Option<String>,
    /// Our side as a combat takes it (sim.side_input), without the hand.
    pub me: SideIn,
    /// Hand and Tavern, left to right: a minion as `MinionIn`, a spell {"card", "spell": true,
    /// "data"}; Tavern cards also "frozen" and "cost" (the price shown).
    #[serde(default)]
    pub hand: Vec<Value>,
    #[serde(default)]
    pub shop: Vec<Value>,
    pub gold: i32,
    /// What the buttons cost now (None: no button, at the top tier).
    #[serde(default)]
    pub upgrade: Option<i32>,
    #[serde(default)]
    pub free_refreshes: i32,
    /// Fodders the next Refresh brings.
    #[serde(default)]
    pub fodder: u8,
    #[serde(default)]
    pub gold_next: i32,
    /// The Gold refill cap, when something raised it.
    #[serde(default)]
    pub max_gold: i32,
    /// Per Hero Power: uses this turn, and its cost now.
    #[serde(default)]
    pub power_uses: BTreeMap<String, u32>,
    #[serde(default)]
    pub power_cost: BTreeMap<String, i32>,
    /// Hero Power uses this game (all powers together).
    #[serde(default)]
    pub power_games: u32,
    /// Chronum left in an open Timewarped Tavern (none is saved between visits).
    #[serde(default)]
    pub chronum: i32,
    #[serde(default)]
    pub opponents: Vec<OppIn>,
    /// Seats (PLAYER_ID) of the next and the last opponent.
    #[serde(default)]
    pub next: Option<u32>,
    #[serde(default)]
    pub last: Option<u32>,
    /// The last combat: "W", "L", "T" or "".
    #[serde(default)]
    pub result: String,
    #[serde(default)]
    pub choice: Option<ChoiceIn>,
}

pub struct Built {
    pub game: Game,
    pub unknown: Vec<String>,
    pub unmatched: Vec<String>,
    /// The log's seat (PLAYER_ID) of each engine seat 1..; seat 0 is us.
    pub seats: Vec<u32>,
    /// The snapshot's index of each engine board, hand and Tavern position (cards the engine lacks
    /// are left out), and the snapshot's board size.
    pub board_ix: Vec<usize>,
    pub hand_ix: Vec<usize>,
    pub shop_ix: Vec<usize>,
    pub board_len: usize,
}

/// The enchantment of a card locked in hand; its data is the turns left.
const LOCK: &str = "TB_BaconShop_HP_068e3";

/// A hand or Tavern card. None: the engine does not have it.
fn item_of(g: &mut Game, p: usize, v: &Value, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Item> {
    let card = v["card"].as_str().unwrap_or("");
    if v["spell"].as_bool().unwrap_or(false) {
        let c = find_whole(card, unknown)?;
        return matches!(db().get(c).kind, CardKind::Spell | CardKind::TavernSpell)
            .then(|| Item::Spell { card: c, data: v["data"].as_i64().unwrap_or(0) as i32 });
    }
    let m: MinionIn = serde_json::from_value(v.clone()).ok()?;
    build_minion(g, p, &m, place, unknown, unmatched).map(Item::Minion)
}

fn hand_card(hid: u32, item: Item) -> HandCard {
    HandCard { hid, item, locked: 0, link: 0, group: 0, group_left: 0, temporary: false, src: 0, combined: false, held: false, held_gold: 0 }
}

/// The minions we can see hold their pool copy.
fn take_copies(g: &mut Game, ms: &mut [Minion]) {
    g.with_recruit(0, |ctx| ms.iter_mut().filter(|m| !m.golden).for_each(|m| ctx.take_pool_copy(m)));
}

/// Powers that work on what the log does not tell: the next opponent's warband when we have not met it
/// (I Spy, Detective for Hire), who else fights whom (Friendly Wager), what died in our last combat
/// (Reclaimed Souls). Without it the engine takes the power for unusable and no advice names it (33 uses
/// in 76 real games): give it a likely one. What it then offers is read from the game.
fn stand_ins(g: &mut Game, seed: u64) {
    let has = |g: &Game, id: &str| g.players[0].powers.iter().any(|h| db().get(h.card).id == id);
    let mut rng = Rng::new(seed);
    if g.turn > 1 && (has(g, "BG21_HERO_010p") || has(g, "BG23_HERO_303p2")) {
        if let Some(k) = g.players[0].next_opponent.filter(|&k| g.players[k].seen_board.is_empty()) {
            let (tier, n) = (g.players[k].tier, g.turn.min(7));
            let board: Vec<Minion> = g.with_recruit(0, |c| {
                (0..n).filter_map(|_| c.random_minion(|d| d.tier <= tier)).collect::<Vec<_>>().into_iter().map(|x| c.new_minion(0, x)).collect()
            });
            g.players[k].seen_board = board;
        }
    }
    if has(g, "TB_BaconShop_HP_081") {
        crate::plan::pair_now(g, &mut rng);
    }
    if let Some(i) = g.players[0].powers.iter().position(|h| db().get(h.card).id == "BG23_HERO_306p") {
        let mut fought: Vec<CardId> = g.players[0].board.iter().map(|m| db().normal_of(m.card)).collect();
        fought.sort_unstable_by_key(|c| c.0);
        fought.dedup();
        g.players[0].powers[i].memory = fought;
    }
}

pub fn build(s: &Snapshot, seed: u64) -> Result<Built, String> {
    let (mut unknown, mut unmatched) = (vec![], vec![]);
    let mut cfg = RulesConfig::from_json(LIVE_RULES)?;
    cfg.lobby_types = s.tribes.iter().filter(|t| Races::NAMES.contains(&t.as_str())).cloned().collect();
    let mut g = Game::new(seed, cfg);
    g.phase = Phase::Recruit;
    g.turn = s.turn.max(1);
    if let Some(d) = s.deity.as_deref().and_then(|d| db().find(d)) {
        g.deity = Some(d);
    }
    for pl in g.players.iter_mut() {
        pl.pending.clear();
    }

    // Us.
    set_side(&mut g, 0, &s.me, &mut unknown, &mut unmatched);
    // The hero's own power in the first slot (the snapshot lists them by id).
    let own = g.players[0].hero.and_then(|h| db().get(h).hero_power);
    if let Some(i) = g.players[0].powers.iter().position(|h| Some(h.card) == own) {
        g.players[0].powers.swap(0, i);
    }
    if let Some(h) = g.players[0].powers.first_mut() {
        h.uses_game = s.power_games;
    }
    let board_ix: Vec<usize> = (0..s.me.minions.len()).filter(|&i| db().find(&s.me.minions[i].card).is_some()).take(7).collect();
    let (mut hand_ix, mut shop_ix) = (vec![], vec![]);
    let mut board = std::mem::take(&mut g.players[0].board);
    take_copies(&mut g, &mut board);
    g.players[0].board = board;
    for (i, v) in s.hand.iter().enumerate() {
        if let Some(mut item) = item_of(&mut g, 0, v, Place::Hand, &mut unknown, &mut unmatched) {
            hand_ix.push(i);
            let hid = match &mut item {
                Item::Minion(m) => {
                    take_copies(&mut g, std::slice::from_mut(m));
                    m.eid
                }
                Item::Spell { .. } => g.alloc_eid(),
            };
            let mut h = hand_card(hid, item);
            // Chained: for the turns its lock says (Seek Time, Imprison), else until next turn. Not a
            // card that is never played (Locked Chest): the engine knows those.
            let never = script(h.item.card()).is_some_and(|s| s.has_flag(flag::UNPLAYABLE));
            let lock = v["ench"].as_array().and_then(|e| e.iter().position(|x| x == LOCK)).map(|i| v["ench_data"][i].as_u64().unwrap_or(1).clamp(1, 9) as u8);
            h.locked = lock.unwrap_or(u8::from(!never && v["locked"].as_u64().unwrap_or(0) > 0));
            g.players[0].hand.push(h);
        }
    }
    // What only others hold hides no advice; a Tavern card without its effect is left out of it.
    let mut others = vec![];
    for (i, v) in s.shop.iter().enumerate().take(g.cfg.shop_max_cards) {
        let mut lacks = vec![];
        let item = item_of(&mut g, 0, v, Place::Tavern, &mut lacks, &mut unmatched);
        if let Some(mut item) = item.filter(|_| lacks.is_empty()) {
            shop_ix.push(i);
            let sid = match &mut item {
                Item::Minion(m) => {
                    take_copies(&mut g, std::slice::from_mut(m));
                    m.eid
                }
                Item::Spell { .. } => g.alloc_eid(),
            };
            let mut slot = ShopSlot::new(sid, item);
            slot.frozen = v["frozen"].as_bool().unwrap_or(false);
            g.players[0].shop.push(slot);
            // The price the game shows, where the engine's differs (discounts it does not know of).
            // Its own discounts apply on top of an override: offset them.
            if let Some(cost) = v["cost"].as_i64().map(|c| c as i32) {
                let k = g.players[0].shop.len() - 1;
                for _ in 0..2 {
                    match g.slot_price(0, k) {
                        Some((now, _, _)) if now != cost => {
                            let base = g.players[0].shop[k].price.unwrap_or(now);
                            g.players[0].shop[k].price = Some((base + cost - now).max(0));
                        }
                        _ => break,
                    }
                }
            }
        }
    }
    let refill_cap = g.cfg.gold_refill_cap;
    {
        let pl = &mut g.players[0];
        pl.gold = s.gold.max(0);
        pl.free_refreshes = s.free_refreshes.max(0);
        pl.fodder_queue = if s.fodder > 0 { vec![s.fodder] } else { Vec::new() };
        pl.gold_next_turn = s.gold_next.max(0);
        pl.max_gold_bonus = (s.max_gold - refill_cap).max(0);
        (pl.stats.won_last, pl.stats.lost_last, pl.stats.tied_last) = (s.result == "W", s.result == "L", s.result == "T");
    }
    // The Tavern Elementals' bonus is in their logged stats too.
    g.adopt_bonuses(0);
    // The prices the game shows: the engine's adjusted to them.
    if let Some(u) = s.upgrade {
        let d = u - g.upgrade_price(0);
        g.players[0].upgrade_cost += d;
    }
    for slot in 0..g.players[0].powers.len() {
        let id = db().get(g.players[0].powers[slot].card).id.clone();
        g.players[0].powers[slot].uses_turn = s.power_uses.get(&id).copied().unwrap_or(0);
        if let (Some(&cost), Some(now)) = (s.power_cost.get(&id), g.hero_power_price(0, slot)) {
            g.players[0].powers[slot].cost_mod += cost - now;
        }
    }

    // The others, by seat: what the leaderboard shows, and the board we last fought.
    let mut seats = vec![];
    let n = g.players.len();
    g.players[0].scouted.resize_with(n, Scouted::default);
    let mut dead = vec![];
    for (i, o) in s.opponents.iter().take(n - 1).enumerate() {
        let k = i + 1;
        seats.push(o.seat);
        let mut board: Vec<Minion> =
            o.board.iter().take(7).filter_map(|m| build_minion(&mut g, k, m, Place::Board, &mut others, &mut unmatched)).collect();
        take_copies(&mut g, &mut board);
        let pl = &mut g.players[k];
        pl.hero = db().find(&o.hero);
        if let Some(h) = o.health {
            pl.health = h;
        }
        pl.armor = o.armor.max(0);
        pl.tier = o.tier.clamp(1, 7);
        pl.alive = !o.dead;
        if o.dead {
            pl.placement = o.place;
            pl.health = pl.health.min(0);
            dead.push((o.place, k));
        }
        pl.seen_board = board.clone();
        pl.last_board = board.clone();
        pl.board = board.clone();
        recheck(&mut g, k, &o.board, &mut unmatched);
        if o.board_turn > 0 {
            g.players[0].scouted[k] = Scouted { board: Arc::new(board), turn: o.board_turn };
        }
    }
    dead.sort_by_key(|x| std::cmp::Reverse(x.0)); // eliminated first: the worst place
    g.eliminated = dead.into_iter().map(|x| x.1).collect();
    let engine_seat = |seat: Option<u32>| seat.and_then(|x| seats.iter().position(|&y| y == x)).map(|i| i + 1);
    let next = engine_seat(s.next);
    let ghost = next.is_some_and(|k| !g.players[k].alive);
    g.players[0].next_opponent = next.filter(|_| !ghost);
    g.players[0].next_is_ghost = ghost;
    g.players[0].last_opponent = engine_seat(s.last);
    g.turn_alive = g.alive_count();
    // Everybody has the lobby's Deity; we do not see the others' grow.
    if let Some(d) = g.deity.filter(|_| s.deity.is_some()) {
        for (k, pl) in g.players.iter_mut().enumerate() {
            if let Some(x) = pl.deity.as_mut().filter(|_| k > 0 || s.me.deity.is_none()) {
                *x = DeityState { card: d, atk: db().get(d).atk, hp: db().get(d).hp, golden: false, reborn: false };
            }
        }
    }

    stand_ins(&mut g, seed);

    if let Some(c) = &s.choice {
        let mut items = vec![];
        for v in &c.options {
            items.push(item_of(&mut g, 0, v, Place::Hand, &mut unknown, &mut unmatched).ok_or_else(|| format!("choice option {} unknown", v["card"]))?);
        }
        let pending = match c.kind.as_str() {
            "timewarp" => Pending::Timewarp {
                options: items.into_iter().zip(c.costs.iter().copied().chain(std::iter::repeat(0))).collect(),
                chronum: s.chronum.max(0),
                major: s.turn >= g.cfg.timewarp_turns[1],
            },
            _ => Pending::Discover {
                source: db().find(&c.source).or_else(|| items.first().map(|i| i.card())).ok_or("empty choice")?,
                options: items,
            },
        };
        g.players[0].pending.push(pending);
    }
    Ok(Built { game: g, unknown, unmatched, seats, board_ix, hand_ix, shop_ix, board_len: s.me.minions.len() })
}
