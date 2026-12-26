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
use hsbg_engine::content::{base_power, once_per_game};
use hsbg_engine::engine::{Phase, Place};
use hsbg_engine::event::Event;
use hsbg_engine::rng::Rng;
use hsbg_engine::script::{Me, Shown, flag, is_stat_spell, script};
use hsbg_engine::state::{Cast, Continuation, DeityState, HandCard, Item, Minion, Pending, Rest, Scouted, ShopSlot, Waiting};
use hsbg_engine::types::Races;
use hsbg_engine::{Game, RulesConfig};
use serde::Deserialize;
use serde_json::Value;

use crate::side::{FLIGHT, MinionIn, SideIn, build_minion, find_whole, recheck, set_side, shows_uses};
use crate::tactics::guess;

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
    /// Triples made, and the health the last combat cost it.
    #[serde(default)]
    pub triples: i32,
    #[serde(default)]
    pub lost: i32,
    /// The board we last fought, and the turn of that fight (0: never).
    #[serde(default)]
    pub board: Vec<MinionIn>,
    #[serde(default)]
    pub board_turn: u32,
}

fn one() -> u8 {
    1
}

/// An open choice: "discover" (a Discover, a Triple Reward, a Hero Power's pick), "timewarp" (the
/// Timewarped Tavern: options with their Chronum costs), "trinket" (with what each costs) or "quest" (with
/// the Reward of each).
#[derive(Deserialize)]
pub struct ChoiceIn {
    pub kind: String,
    #[serde(default)]
    pub source: String,
    pub options: Vec<Value>,
    #[serde(default)]
    pub costs: Vec<i32>,
    #[serde(default)]
    pub rewards: Vec<String>,
    /// The player's action that opened it (game.py `_opened_by`): the rest of it waits for the pick.
    #[serde(default)]
    pub by: Option<By>,
    /// How many the same card had asked before it ("Discover two Tier 7 minions": 1 at the second).
    #[serde(default)]
    pub nth: usize,
}

#[derive(Deserialize)]
pub struct By {
    /// "play", "buy", "sell", "activate", "power", "refresh" or "upgrade".
    pub k: String,
    pub card: String,
    /// Where the minion is on the board.
    #[serde(default)]
    pub i: Option<usize>,
    #[serde(default)]
    pub target: Option<At>,
}

/// A place: "board" or "shop", from the left.
#[derive(Deserialize)]
pub struct At {
    pub z: String,
    pub i: usize,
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
    /// "data"}; Tavern cards also "frozen" and "cost" (the price shown), hand cards "locked" (1: not
    /// playable this turn) and "linked" (the same number: playing one, or the "plays" it says, discards the
    /// rest); Tavern cards "kept" (by a Freeze, from the turn before).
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
    /// The uses this game of each of `me.powers`.
    #[serde(default)]
    pub power_games: Vec<u32>,
    /// The places in `me.powers` of those that work once per game and have; None: the trace has no such list.
    #[serde(default)]
    pub power_off: Option<Vec<usize>>,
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
    /// The damage it did: to the opponent's hero, or (below 0) to ours.
    #[serde(default)]
    pub damage: i32,
    /// The last Tavern spell cast.
    #[serde(default)]
    pub last_spell: Option<String>,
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
const SILAS: &str = "TB_BaconShop_HP_101";

/// A hand or Tavern card. None: the engine does not have it.
fn item_of(g: &mut Game, p: usize, v: &Value, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Item> {
    let card = v["card"].as_str().unwrap_or("");
    if let Some(c) = no_card(card) {
        return Some(Item::spell(c));
    }
    if v["spell"].as_bool().unwrap_or(false) {
        let c = find_whole(card, unknown)?;
        return matches!(db().get(c).kind, CardKind::Spell | CardKind::TavernSpell)
            .then(|| {
                // The number a Blood Gem shows is its Attack; the engine's says which keyword one carries.
                let shows = v["data"].as_i64().unwrap_or(0) as i32;
                Item::Spell { card: c, data: if db().get(c).id == "BG20_GEM" { 0 } else { shows } }
            });
    }
    let m: MinionIn = serde_json::from_value(v.clone()).ok()?;
    build_minion(g, p, &m, place, unknown, unmatched).map(Item::Minion)
}

/// What can be chosen but never held: a hero (Friendly Wager, in any skin), a Hero Power, a flightpath, an Element.
fn no_card(id: &str) -> Option<CardId> {
    let c = db().find(id.split("_SKIN_").next()?)?;
    match db().get(c).kind {
        CardKind::HeroPower if id.starts_with("BG22_HERO_001p_t") => db().find(&format!("{id}_s")),
        CardKind::Hero | CardKind::HeroPower => Some(c),
        _ => None,
    }
}

/// Where the Hero Power chosen now goes: in the place of the one that offers it (Power of the Storm does so as
/// the spell "BG20_HERO_202pt"), Genn's first and Reinvigorating Light's beside the one there is, a spell's in
/// the first.
fn power_slot(powers: &[String], source: &str) -> u8 {
    let at = powers.iter().position(|p| source.starts_with(p.as_str()));
    let second = source == "BG36_MagicItem_411" || source == GENN && powers.len() == 1;
    if second { 1 } else { at.unwrap_or(0) as u8 }
}
const GENN: &str = "BG35_HERO_001p";

fn hand_card(hid: u32, item: Item) -> HandCard {
    HandCard { hid, item, locked: 0, link: 0, group: 0, group_left: 0, temporary: false, src: 0, combined: false, held: false, held_gold: 0, evolves: false }
}

/// The minions we can see hold their pool copy.
fn take_copies(g: &mut Game, ms: &mut [Minion]) {
    g.with_recruit(0, |ctx| ms.iter_mut().filter(|m| !m.golden).for_each(|m| ctx.take_pool_copy(m)));
}

/// Powers that work on what the log does not tell: the next opponent's warband when we have not met it
/// (I Spy, Detective for Hire, Timewarped Holmes), who else fights whom (Friendly Wager), what died in our last combat
/// (Reclaimed Souls). Without it the engine takes the power for unusable and no advice names it (33 uses
/// in 76 real games): give it a likely one. What it then offers is read from the game.
fn stand_ins(g: &mut Game, seed: u64) {
    let has = |g: &Game, id: &str| g.players[0].powers.iter().any(|h| db().get(h.card).id == id);
    let mut rng = Rng::new(seed);
    let holmes = g.players[0].board.iter().any(|m| db().get(db().normal_of(m.card)).id == "BG37_Giant_910");
    if g.turn > 1 && (holmes || has(g, "BG21_HERO_010p") || has(g, "BG23_HERO_303p2")) {
        if let Some(k) = g.players[0].next_opponent.filter(|&k| g.players[k].seen_board.is_empty()) {
            let (tier, n) = (g.players[k].tier, g.turn.min(7));
            let board: Vec<Minion> = g.with_recruit(0, |c| {
                (0..n).filter_map(|_| c.random_minion(|d| d.tier <= tier)).collect::<Vec<_>>().into_iter().map(|x| c.new_minion(0, x)).collect()
            });
            g.players[k].seen_board = board;
        }
    }
    if has(g, "TB_BaconShop_HP_081") {
        pair_now(g, &mut rng);
    }
    if let Some(i) = g.players[0].powers.iter().position(|h| db().get(h.card).id == "BG23_HERO_306p") {
        // Both sides' minions count (Reclaimed Souls offered the opponent's in 3 logged games).
        let last = g.players[0].scouted.iter().filter(|x| x.turn + 1 == g.turn).flat_map(|x| x.board.iter());
        let mut fought: Vec<CardId> = g.players[0].board.iter().chain(last).map(|m| db().normal_of(m.card)).collect();
        fought.sort_unstable_by_key(|c| c.0);
        fought.dedup();
        g.players[0].powers[i].memory = fought;
    }
}

/// A spell in hand that prints more than the engine knows of gives that much extra (Squirky's Activate).
fn printed_extra(g: &mut Game) {
    for i in 0..g.players[0].hand.len() {
        let h = &g.players[0].hand[i];
        let (hid, Item::Spell { card, data }) = (h.hid, &h.item) else { continue };
        let (card, data) = (*card, *data);
        let Some(f) = script(card).and_then(|s| s.shown).filter(|_| data > 0 && is_stat_spell(card)) else { continue };
        g.with_recruit(0, |c| {
            let known = f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 }).first().copied().unwrap_or(0);
            if known > 0 && data > known {
                c.boost_hand_spell(0, hid, data - known, data - known);
            }
        });
    }
}

pub fn build(s: &Snapshot, seed: u64) -> Result<Built, String> {
    let (mut unknown, mut unmatched) = (vec![], vec![]);
    let mut cfg = RulesConfig::live();
    cfg.lobby_types = s.tribes.iter().filter(|t| Races::NAMES.contains(&t.as_str())).cloned().collect();
    let mut g = Game::new(seed, cfg);
    g.phase = Phase::Recruit;
    g.ending_turn = true; // until the whole state is there: nothing triples, and the Tavern makes up for nothing
    g.turn = s.turn.max(1);
    if let Some(d) = s.deity.as_deref().and_then(|d| db().find(d)) {
        g.deity = Some(d);
    }
    for pl in g.players.iter_mut() {
        pl.pending.clear();
    }

    // Us.
    set_side(&mut g, 0, &s.me, &mut unknown, &mut unmatched);
    g.players[0].pending.clear(); // a power put there offers what the state itself says
    // The hero's own power in the first slot (the snapshot lists them by id).
    // Its uses this game: from its text, else spent or not for one that works once per game, else all uses there were.
    let own = g.players[0].hero.and_then(|h| db().get(h).hero_power);
    let first = g.players[0].powers.iter().position(|h| Some(base_power(h.card)) == own).unwrap_or(0);
    for i in 0..g.players[0].powers.len() {
        let card = g.players[0].powers[i].card;
        let read = s.me.power_data.contains_key(&db().get(card).id) && shows_uses(&mut g, 0, card);
        let uses = match &s.power_off {
            _ if read => continue,
            Some(off) if once_per_game(card) => off.contains(&i) as u32,
            _ => s.power_games.get(i).copied().unwrap_or(0),
        };
        g.players[0].powers[i].uses_game = uses;
    }
    if first > 0 {
        g.players[0].powers.swap(0, first);
    }
    let board_ix: Vec<usize> = (0..s.me.minions.len()).filter(|&i| db().find(&s.me.minions[i].card).is_some()).take(7).collect();
    let (mut hand_ix, mut shop_ix) = (vec![], vec![]);
    let mut board = std::mem::take(&mut g.players[0].board);
    take_copies(&mut g, &mut board);
    g.players[0].board = board;
    for (i, v) in s.hand.iter().enumerate() {
        if let Some(mut item) = item_of(&mut g, 0, v, Place::Hand, &mut unknown, &mut unmatched) {
            // A card bought at the Timewarp comes to a full hand as the eleventh; the engine has it wait.
            if g.players[0].hand.len() >= g.cfg.hand_size {
                g.players[0].hand_queue.push(item);
                continue;
            }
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
            h.group = v["linked"].as_u64().unwrap_or(0) as u32;
            h.group_left = if h.group == 0 { 0 } else { v["plays"].as_u64().unwrap_or(1) as u8 };
            // Spellcraft spells are gone by the next turn.
            h.temporary = db().get(h.item.card()).spellcraft_spell;
            // Tomb Turning's Undead dies if played this turn.
            if v["ench"].as_array().is_some_and(|e| e.iter().any(|x| x == DOOMED)) && let Item::Minion(m) = &mut h.item {
                m.doomed_turn = g.turn;
            }
            g.players[0].hand.push(h);
        }
    }
    printed_extra(&mut g);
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
            slot.kept = v["kept"].as_bool().unwrap_or(false);
            if let Some(h) = g.players[0].power_of_mut(db().id(SILAS)).filter(|_| v["ticket"].is_number()) {
                h.values.push(sid as i32);
            }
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
        pl.gold_next_turn = s.gold_next.max(0);
        pl.max_gold_bonus = (s.max_gold - refill_cap).max(0);
        (pl.stats.won_last, pl.stats.lost_last, pl.stats.tied_last) = (s.result == "W", s.result == "L", s.result == "T");
        pl.stats.last_damage = s.damage;
        pl.stats.last_spell_cast = s.last_spell.as_deref().and_then(|c| db().find(c));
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
        let h = &mut g.players[0].powers[slot];
        h.uses_turn = h.uses_turn.max(s.power_uses.get(&id).copied().unwrap_or(0));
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
        (pl.stats.triples, pl.stats.last_damage) = (o.triples, -o.lost);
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

    let named = |id: &str| db().find(id).ok_or_else(|| format!("choice option {id} unknown"));
    let offered = |c: &ChoiceIn| c.options.iter().map(|v| named(v["card"].as_str().unwrap_or(""))).collect::<Result<Vec<_>, _>>();
    if let Some(c) = s.choice.as_ref().filter(|c| c.kind == "trinket") {
        let options = offered(c)?;
        // The game shows the price; the engine lowers it for the ones that suit the warband.
        let lower = options.iter().zip(&c.costs).filter(|(t, cost)| **cost < db().get(**t).cost).map(|(t, _)| *t);
        g.players[0].trinket_pivots = lower.collect();
        g.players[0].pending.push(Pending::Trinket { options, free: false, replace: None });
        if c.by.is_none() {
            turn_start(&mut g, None);
        }
    } else if let Some(c) = s.choice.as_ref().filter(|c| c.kind == "quest") {
        let rewards = c.rewards.iter().map(|r| named(r)).collect::<Result<Vec<_>, _>>()?;
        let options: Vec<_> = offered(c)?.into_iter().zip(rewards).collect();
        g.players[0].pending.push(Pending::Quest { types: vec![(0, 0); options.len()], options });
    } else if let Some(c) = &s.choice {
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
            _ if c.source != FLIGHT.0 && items.iter().all(|i| db().get(i.card()).kind == CardKind::HeroPower) => {
                Pending::HeroPowerChoice { options: items.iter().map(|i| i.card()).collect(), slot: power_slot(&s.me.powers, &c.source) }
            }
            _ => Pending::Discover {
                source: db().find(&c.source).or_else(|| items.first().map(|i| i.card())).ok_or("empty choice")?,
                options: items,
            },
        };
        // The Timewarp's visit comes before the turn's Gold, Tavern and "at the start of your turn".
        g.players[0].turn_due = matches!(pending, Pending::Timewarp { .. });
        let source = if let Pending::Discover { source, .. } = &pending { Some(*source) } else { db().find(&c.source) };
        if let Some(source) = source.filter(|_| !matches!(pending, Pending::Timewarp { .. })) {
            let tier = items_tier(&pending);
            if db().get(source).id == "TB_BaconShop_HP_081" {
                // A combat to bet on, against the ghost when only one of the two is a player.
                let theirs = |q: &usize| matches!(&pending, Pending::Discover { options, .. } if options.iter().any(|x| g.players[*q].hero == Some(x.card())));
                let fights = (0..g.players.len()).find(theirs).map(|q| q as i32);
                if let Some(h) = g.players[0].power_of_mut(source) {
                    h.values = fights.into_iter().collect();
                }
            }
            if let (Some(seen), Pending::Discover { options, .. }) = (guess(&g, 0, &pending), &pending) {
                // The one that fought us is right. When we saw neither, or both, neither is better than the other:
                // the engine draws for the Hero Power, and the minion's are both taken for right.
                let one = seen.iter().filter(|x| **x).count() == 1;
                let right = options.iter().zip(&seen).filter(|x| one && *x.1).map(|x| x.0.card()).collect();
                let both: Vec<Minion> = options.iter().filter_map(|x| x.as_minion().cloned()).collect();
                if let Some(h) = g.players[0].power_of_mut(source) {
                    h.memory = right;
                } else if let Some(o) = g.next_met(0).filter(|_| !one) {
                    g.players[o].seen_board.extend(both.iter().cloned());
                    g.players[o].last_board.extend(both);
                }
            }
            let (rest, casts) = later(&g, source, c.by.as_ref(), c.nth, tier);
            if c.source == GENN {
                g.players[0].turn_data.push((db().id(GENN), 1 + rest.len() as i32)); // each acts on this turn's start
            }
            let asks = 1 + rest.len();
            g.next_eid += 64; // the copy gave ids to what it offers
            g.players[0].pending.extend(rest);
            if let Some(by) = &c.by {
                let doomed = by.i.and_then(|i| s.me.minions.get(i)).is_some_and(|m| m.ench.iter().any(|e| e == DOOMED));
                opened(&mut g, source, by, doomed, asks, casts);
            } else {
                // Nothing the player did: a minion asks at the start of the turn (a Zerg, what to morph into).
                let pl = &mut *g.players[0];
                let eid = pl.board.iter().find(|m| m.card == source).map(|m| m.eid);
                pl.discover_targets.extend(eid.into_iter().flat_map(|e| std::iter::repeat_n((source, e), asks)));
                turn_start(&mut g, eid);
            }
        }
        // [left, due, N, 0]: "After you spend N Gold" came due, and the choice holds it up.
        let pl = &mut g.players[0];
        pl.spend_due = (pl.board.iter().zip(&board_ix).filter_map(|(x, &i)| {
            let due = s.me.minions[i].data.get(1).copied().unwrap_or(0);
            (due > 0 && db().get(db().normal_of(x.card)).text.contains("fter you spend")).then_some((x.eid, x.card, due))
        }))
        .collect();
        g.players[0].pending.push(pending);
    }
    g.ending_turn = false;
    Ok(Built { game: g, unknown, unmatched, seats, board_ix, hand_ix, shop_ix, board_len: s.me.minions.len() })
}

/// A choice at the start of the turn holds up the rest of it: the minions right of `asks`, all of them when a
/// Hero Power or a trinket asks.
fn turn_start(g: &mut Game, asks: Option<u32>) {
    let pl = &mut *g.players[0];
    let from = asks.and_then(|e| pl.board.iter().position(|m| m.eid == e)).map_or(0, |i| i + 1);
    let eids = pl.board[from..].iter().map(|m| m.eid).collect();
    pl.waiting.push(Waiting { open: 0, then: Rest::TurnStart { eids } });
}

/// Tomb Turning's mark: the Undead dies when all of its play is done.
const DOOMED: &str = "BG34_888e";

/// The rest of the action that opened a Discover: the target the pick goes to (Clunker Junker), and what comes
/// after the pick ("after you cast", "after you play").
/// `asks`: how many picks are open now; `casts`: how often the spell is cast again after them.
fn opened(g: &mut Game, source: CardId, by: &By, doomed: bool, asks: usize, casts: u32) {
    let pl = &g.players[0];
    let actor = by.i.and_then(|i| pl.board.get(i)).map(|m| m.eid);
    let target = by.target.as_ref().and_then(|t| match t.z.as_str() {
        "board" => pl.board.get(t.i).map(|m| m.eid),
        _ => pl.shop.get(t.i).map(|s| s.sid),
    });
    let spell = |c: CardId| db().get(c).kind.is_spell();
    let cast = |card, hand| {
        let cast = Cast { card, data: 0, target: target.unwrap_or(0), opt: 0, hand, aimed: hand.is_some() };
        Rest::AfterCast { cast, on_friendly: by.target.as_ref().is_some_and(|t| t.z == "board") }
    };
    let card = db().find(&by.card);
    let mut rest = vec![];
    if spell(source) && card != Some(source) {
        rest.push(cast(source, None)); // another card had it cast
    }
    match (by.k.as_str(), card) {
        ("play", Some(c)) if spell(c) => {
            rest.push(cast(c, Some((0, 0))));
            if casts > 0 {
                let again = Cast { card: c, data: 0, target: target.unwrap_or(0), opt: 0, hand: Some((0, 0)), aimed: true };
                rest.push(Rest::Recast { cast: again, left: casts });
            }
            rest.push(Rest::AfterCard { card: c, hid: 0 });
        }
        ("buy", Some(c)) if spell(c) => rest.push(cast(c, None)),
        ("play", _) => {
            if let Some(eid) = actor {
                if doomed {
                    g.with_recruit(0, |c| {
                        let turn = c.g.turn;
                        c.minion_mut(eid).into_iter().for_each(|m| m.doomed_turn = turn);
                    });
                }
                let played = g.with_recruit(0, |c| c.minion(eid).cloned().map(|m| c.play_info(0, &m)));
                rest.extend(played.map(|played| Rest::AfterPlay { eid, played }));
            }
        }
        _ => {}
    }
    let pl = &mut g.players[0];
    pl.waiting.extend(rest.into_iter().map(|then| Waiting { open: 0, then }));
    pl.discover_targets.extend(target.or(actor).into_iter().flat_map(|t| std::iter::repeat_n((source, t), asks)));
}

/// The Tier all options of a Discover share, 0 if they do not.
fn items_tier(p: &Pending) -> u8 {
    let Pending::Discover { options, .. } = p else { return 0 };
    let tier = |i: &Item| db().get(i.card()).tier;
    options.first().map(tier).filter(|t| options.iter().all(|i| tier(i) == *t)).unwrap_or(0)
}

/// What comes after the open choice: the choices under it, the first asked last, and how often the spell is cast
/// again. What opened it runs again in a copy of the game, and of the choices it opens there `nth` were answered
/// and one is the open one (a golden card asks twice, Brann's Battlecries again, "Discover 3 Magnetic Mechs"
/// three times: until 2026-12-25 each looked like the last, 34 of our logged picks).
fn later(g: &Game, source: CardId, by: Option<&By>, nth: usize, tier: u8) -> (Vec<Pending>, u32) {
    let mut copy = g.clone();
    let pl = &copy.players[0];
    let actor = by.and_then(|b| b.i).and_then(|i| pl.board.get(i)).map(|m| m.eid);
    let target = by.and_then(|b| b.target.as_ref()).and_then(|t| match t.z.as_str() {
        "board" => pl.board.get(t.i).map(|m| m.eid),
        _ => pl.shop.get(t.i).map(|s| s.sid),
    });
    let target = target.unwrap_or(0);
    let asking = pl.board.iter().find(|m| m.card == source).map(|m| (m.eid, m.golden));
    let slot = pl.powers.iter().position(|h| h.card == source);
    let card = by.and_then(|b| db().find(&b.card));
    let turn = g.turn;
    let mut times = 1u32;
    copy.with_recruit(0, |c| {
        let me = |(eid, golden), data| Me { side: 0, eid, card: source, golden, opt: 0, pos: 0, data };
        match (by.map(|b| b.k.as_str()), card, actor) {
            (Some("activate"), _, Some(eid)) => c.run_continuation(0, Continuation::Activate { eid }, target),
            (Some("power"), ..) => c.run_continuation(0, Continuation::HeroPower { opt: 0, slot: slot.unwrap_or(0) as u8 }, target),
            (Some("play"), Some(card), _) if db().get(card).kind.is_spell() => {
                times = c.spell_cast_times(0, card, 0, target, true);
                c.cast_spell(0, card, 0, target, 0);
            }
            (Some("play"), _, Some(eid)) => c.trigger_battlecry(0, eid, target, 0),
            (Some("sell"), Some(card), _) => {
                if let Some(f) = script(card).and_then(|s| s.on_sell) {
                    // What a Patient Scout has grown to is the Tier it offers.
                    f(c, me((0, db().get(card).is_golden()), i32::from(tier) - 1));
                }
            }
            (Some("buy"), Some(bought), _) => {
                // The last step of a Mission.
                if let (Some(asking), Some(f)) = (asking, script(source).and_then(|s| s.on_event)) {
                    let goal = c.mission_goal_of(source);
                    if let Some(m) = c.minion_mut(asking.0) {
                        (m.mission_done, m.mission_progress) = (false, goal - 1);
                    }
                    f(c, me(asking, 0), &Event::Bought { side: 0, card: bought, eid: 0, sid: 0, price: 0 });
                }
            }
            (None, ..) => {
                let s = script(source);
                let f = s.and_then(|s| s.on_attach.filter(|_| turn == 1).or(s.start_of_turn));
                if let (Some(f), true) = (f, asking.is_some() || slot.is_some()) {
                    f(c, me(asking.unwrap_or((0, false)), 0));
                }
            }
            _ => {}
        }
    });
    let mut asked = std::mem::take(&mut copy.players[0].pending);
    asked.retain(|p| matches!(p, Pending::Discover { .. } | Pending::HeroPowerChoice { .. }));
    let each = asked.len().max(1);
    asked.truncate(each - 1 - nth % each);
    (asked, times.saturating_sub(1 + (nth / each) as u32))
}

/// This turn's pairs with the opponent the snapshot names (the built game has none yet, and the
/// engine would draw them): us against the next opponent (or the ghost), the rest at random.
fn pair_now(g: &mut Game, rng: &mut Rng) {
    let me = &g.players[0];
    let first = match (me.next_opponent, me.next_is_ghost) {
        (Some(k), _) if g.players[k].alive => (0, Some(k)),
        (_, true) => (0, None),
        _ => return,
    };
    let mut rest: Vec<usize> = (1..g.players.len()).filter(|&p| g.players[p].alive && Some(p) != first.1).collect();
    rng.shuffle(&mut rest);
    let mut pairs = vec![first];
    for two in rest.chunks(2) {
        pairs.push((two[0], two.get(1).copied()));
    }
    for &(a, b) in &pairs {
        g.players[a].next_opponent = b;
        g.players[a].next_is_ghost = b.is_none();
        if let Some(b) = b {
            g.players[b].next_opponent = Some(a);
        }
    }
    g.pairs = pairs;
}

#[cfg(test)]
mod tests {
    use super::*;
    use hsbg_engine::actions::Action;

    fn load(hand: Value) -> Game {
        let me = serde_json::json!({"hero": "TB_BaconShop_HERO_34", "tier": 3, "minions": [{"card": "BG25_011", "atk": 1, "hp": 4}]});
        let s: Snapshot = serde_json::from_value(serde_json::json!({"turn": 6, "me": me, "hand": hand, "gold": 10})).unwrap();
        build(&s, 1).unwrap().game
    }

    #[test]
    fn what_the_log_says_of_a_hand_card_holds() {
        let ooze = |n: u32| serde_json::json!({"card": "BG36_305", "atk": 2, "hp": 1, "linked": n});
        let mut g = load(serde_json::json!([ooze(1), {"card": "BG36_305", "atk": 2, "hp": 1}, ooze(1)]));
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        assert_eq!(g.players[0].hand.len(), 1, "playing one of the linked two discards the other");
        let doomed = serde_json::json!([{"card": "BG25_011", "atk": 1, "hp": 4, "ench": ["BG34_888e"], "ench_data": [0]}]);
        let mut g = load(doomed);
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        assert_eq!(g.players[0].board.len(), 1, "Tomb Turning's Undead dies when played this turn");
        let mut g = load(serde_json::json!([{"card": "BG28_897", "spell": true, "data": 5}]));
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        let _ = g.apply(0, Action::Choose(0));
        assert_eq!(g.players[0].board[0].atk, 6, "a Banana that prints +5/+5 gives it");
    }

    /// Cards given together: how many can be played before the rest are discarded, and that a card is marked
    /// only while another it goes with is there.
    #[test]
    fn linked_cards_go_when_as_many_were_played() {
        let ooze = |linked: u32, plays: u32| serde_json::json!({"card": "BG36_305", "atk": 2, "hp": 1, "linked": linked, "plays": plays});
        let load = |hand: Vec<Value>| {
            let s = serde_json::json!({"turn": 6, "gold": 0, "hand": hand, "me": {"hero": "", "tier": 3, "minions": []}});
            build(&serde_json::from_value::<Snapshot>(s).unwrap(), 1).unwrap().game
        };
        // A Golden's four, and a pair of another gift.
        let mut g = load(vec![ooze(1, 2), ooze(1, 2), ooze(1, 2), ooze(1, 2), ooze(5, 1), ooze(5, 1)]);
        g.players[0].hand.iter_mut().for_each(|h| h.item.as_minion_mut().unwrap().card = db().id("BGS_004")); // no triples: they are told apart by place
        let held = |g: &Game| g.players[0].hand.iter().map(|h| h.group).collect::<Vec<_>>();
        g.ending_turn = true;
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        assert_eq!(held(&g), [1, 1, 1, 5, 5], "one of two played");
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        assert_eq!(held(&g), [5, 5], "the rest of the four go, the other gift stays");
    }

    /// What a logged power has counted: the numbers are those of real games (2026-12-25).
    #[test]
    fn what_the_log_says_of_a_power_holds() {
        let with = |power: &str, data: &[i32], more: Value| {
            let mut s = serde_json::json!({"turn": 6, "gold": 10, "power_games": [2], "power_off": [], "hand": [],
                "me": {"hero": "", "tier": 3, "minions": [], "powers": [power], "power_data": {power: data}}});
            for (k, v) in more.as_object().unwrap() {
                match k.as_str() {
                    "power_memory" => s["me"][k] = v.clone(),
                    _ => s[k] = v.clone(),
                }
            }
            build(&serde_json::from_value::<Snapshot>(s).unwrap(), 1).unwrap().game
        };
        let none = serde_json::json!({});
        for (power, data, counter) in [
            ("BG20_HERO_242p", vec![17], 3),        // 17 left of 20
            ("BG27_HERO_801p2", vec![45, 1], 15),   // 45 Gold left of 60
            ("BG33_HERO_001p_ALT", vec![8, 15], 7), // 8 attacks left of 15
            ("TB_BaconShop_HP_065", vec![6], 8),
            ("TB_BaconShop_HP_036", vec![94], 56),
            ("TB_BaconShop_HP_048", vec![1], 3),
            ("TB_BaconShop_HP_066", vec![2], 2),
            ("BG28_HERO_800p", vec![1], 1),
        ] {
            assert_eq!(with(power, &data, none.clone()).players[0].powers[0].counter, counter, "{power}");
        }
        let g = with("TB_BaconShop_HP_085t", &[1, 4], none.clone());
        assert_eq!((g.players[0].powers[0].counter, g.players[0].powers[0].level), (2, 3));
        assert_eq!(with("TB_BaconShop_HP_102", &[1], none.clone()).players[0].powers[0].uses_game, 2, "2 of 3 Wishes used");
        assert_eq!(with("BG28_HERO_400p2", &[3], none.clone()).players[0].powers[0].cooldown, 3);

        let pot = serde_json::json!({"power_memory": {"BG21_HERO_020p": ["BG36_345", "BG25_011"]}});
        assert_eq!(with("BG21_HERO_020p", &[1], pot).players[0].powers[0].memory.len(), 2);

        // Once per game: used before (`power_games`), but Shark Bait readied it.
        assert!(with("TB_BaconShop_HP_076", &[8], none.clone()).can_hero_power(0, 0));
        assert!(!with("TB_BaconShop_HP_076", &[8], serde_json::json!({"power_off": [0]})).can_hero_power(0, 0));

        // The Rat King's form of the turn, and Silas's second ticket.
        assert!(with("TB_BaconShop_HP_041k", &[], none).can_hero_power(0, 0));
        let shop = serde_json::json!({"shop": [{"card": "BG25_011", "atk": 1, "hp": 4, "ticket": 1}, {"card": "BG25_011", "atk": 1, "hp": 4}]});
        let mut g = with("TB_BaconShop_HP_101", &[2], shop);
        g.apply(0, Action::Buy(1)).unwrap();
        assert_eq!(g.players[0].hand.len(), 1);
        g.apply(0, Action::Buy(0)).unwrap();
        assert_eq!(g.players[0].hand.len(), 3, "the third ticket gives the prize");
    }
}
