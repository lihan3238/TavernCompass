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
use hsbg_engine::content::{base_power, once_per_game, putricide, starcraft};
use hsbg_engine::engine::{Phase, Place, picks_together};
use hsbg_engine::event::Event;
use hsbg_engine::flow::expire_temp;
use hsbg_engine::rng::Rng;
use hsbg_engine::script::{Me, Script, Shown, TargetSpec, is_stat_spell, script};
use hsbg_engine::state::{Cast, Continuation, DeityState, Item, Minion, Pending, Rest, Scouted, ShopSlot, Waiting};
use hsbg_engine::types::Races;
use hsbg_engine::{Game, RulesConfig};
use serde::Deserialize;
use serde_json::Value;

use crate::side::{DOOMED, FLIGHT, MinionIn, SWAP, SideIn, build_minion, held, item_of, recheck, set_side, shows_uses};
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
    /// What that one before it was answered with.
    #[serde(default)]
    pub picked: Option<String>,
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
    /// Attack and Health of the minion sold.
    #[serde(default)]
    pub sold: Option<(i32, i32)>,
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
    /// The places in `me.powers` of those that work once per game and have.
    #[serde(default)]
    pub power_off: Vec<usize>,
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
    /// After a tie: whether the combat before was lost (that before it, if it was a tie too, ...).
    #[serde(default)]
    pub beaten: bool,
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
    /// Free Travel Winners on the board at a Timewarp, before the turn starts: whether they lived through the combat
    /// (and earned the reward) is not told.
    pub lived: Vec<u32>,
}

const SILAS: &str = "TB_BaconShop_HP_101";

/// Where the Hero Power chosen now goes: in the place of the one that offers it (Power of the Storm does so as
/// the spell "BG20_HERO_202pt"), Genn's first and Reinvigorating Light's beside the one there is, a spell's in
/// the first.
fn power_slot(g: &Game, source: &str) -> u8 {
    let powers = &g.players[0].powers;
    let at = powers.iter().position(|h| source.starts_with(db().get(h.card).id.as_str()));
    let second = source == "BG36_MagicItem_411" || source == GENN && powers.len() == 1;
    if second { 1 } else { at.unwrap_or(0) as u8 }
}
const GENN: &str = "BG35_HERO_001p";

/// The minions we can see hold their pool copies, a Golden one two: one made of three holds three, one that was given none or
/// one, and the log of a warband does not say which it was. How often the normal card of a Golden minion of ours came in 17,360
/// real Refreshes, log-likelihood over none held (2027-01-02): one copy +10, two +14, three +6.
fn take_copies(g: &mut Game, ms: &mut [Minion]) {
    for m in ms.iter_mut().filter(|m| m.pool_copies == 0) {
        let n = db().normal_of(m.card);
        m.pool_copies = (0..if m.golden { 2 } else { 1 }).filter(|_| g.pool.take(n)).count() as _;
    }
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

/// A spell in hand that shows more than the engine knows of gives that much extra (Squirky's Activate). `shows`: the number
/// each card of the hand shows. It is not the spell's own (`own_number`): left in there, the network saw on every Tavern
/// spell of a real game a number that was 0 in all it learnt from (first choices changed in 3.6 % of the decisions with one).
fn printed_extra(g: &mut Game, shows: &[i32]) {
    for (i, &data) in shows.iter().enumerate() {
        let h = &g.players[0].hand[i];
        let (hid, &Item::Spell { card, .. }) = (h.hid, &h.item) else { continue };
        let Some(f) = script(card).and_then(|s| s.shown).filter(|_| data > 0 && is_stat_spell(card)) else { continue };
        g.with_recruit(0, |c| {
            // The first number is the Attack; of a spell that gives none of its own ("+3 Health", then "+2/+5"), all extra.
            let (known, at_least) = match db().get(card).id.as_str() {
                "BG28_503" | "BG33_811" => (c.spell_extra(0).0, 0),
                _ => (f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 }).first().copied().unwrap_or(0), 1),
            };
            if known >= at_least && data > known {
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
        if !read {
            let once = once_per_game(card);
            g.players[0].powers[i].uses_game = if once { s.power_off.contains(&i) as u32 } else { s.power_games.get(i).copied().unwrap_or(0) };
        }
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
        if let Some(mut h) = held(&mut g, 0, v, &s.me.power_data, &mut unknown, &mut unmatched) {
            // A card bought at the Timewarp comes to a full hand as the eleventh; the engine has it wait.
            if g.players[0].hand.len() >= g.cfg.hand_size {
                g.players[0].hand_queue.push(h.item);
                continue;
            }
            hand_ix.push(i);
            if let Item::Minion(m) = &mut h.item {
                take_copies(&mut g, std::slice::from_mut(m));
                // A Golden minion Discovered with Sinister Invitation gives no Triple Reward (1 of 1 logged).
                if m.attached.iter().any(|a| db().get(*a).kind == CardKind::DarkGift) && s.me.extras.iter().any(|x| x == INVITATION) {
                    m.triple_reward = false;
                }
            }
            g.players[0].hand.push(h);
        }
    }
    let shows: Vec<i32> = hand_ix.iter().map(|&i| s.hand[i]["data"].as_i64().unwrap_or(0) as i32).collect();
    printed_extra(&mut g, &shows);
    // What only others hold hides no advice; a Tavern card without its effect is left out of it.
    let mut others = vec![];
    for (i, v) in s.shop.iter().enumerate().take(g.cfg.shop_max_cards) {
        let mut lacks = vec![];
        let item = item_of(&mut g, 0, v, Place::Tavern, &mut lacks, &mut unmatched);
        if let Some(mut item) = item.filter(|_| lacks.is_empty()) {
            shop_ix.push(i);
            let sid = match &mut item {
                Item::Minion(m) => {
                    g.with_recruit(0, |c| c.take_pool_copy(m)); // one: a Golden one in the Tavern was given
                    // Its stats were read with what a trinket gives the Tavern.
                    let held = g.players[0].stats.tavern_trinket_bonus;
                    (m.tavern_held_atk, m.tavern_held_hp) = (held, held);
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
        pl.stats.beaten = s.result == "L" || s.beaten;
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
            turn_start(&mut g, None, db().find(&c.source));
        }
    } else if let Some(c) = s.choice.as_ref().filter(|c| c.kind == "quest") {
        let rewards = c.rewards.iter().map(|r| named(r)).collect::<Result<Vec<_>, _>>()?;
        let options: Vec<_> = offered(c)?.into_iter().zip(rewards).collect();
        g.players[0].pending.push(Pending::Quest { types: vec![(0, 0); options.len()], options });
    } else if let Some(c) = s.choice.as_ref().filter(|c| c.source.starts_with(ARISTOCRAT)) {
        // A Quest for a pouch of Coins.
        let pouch = db().id(if c.source.ends_with("_G") { "BG24_HERO_100_Buddy_Gt" } else { "BG24_HERO_100_Buddyt" });
        let options: Vec<_> = offered(c)?.into_iter().map(|q| (q, pouch)).collect();
        g.players[0].pending.push(Pending::Quest { types: vec![(0, 0); options.len()], options });
    } else if let Some(c) = &s.choice {
        if c.source == RELIC {
            // The Reward of the turn before goes.
            let old = g.players[0].rewards.iter().copied().find(|r| db().get(*r).id != "BG24_Reward_363");
            g.with_recruit(0, |c| c.set_card_data(0, db().id("BG24_Reward_363"), old.map_or(0, |r| r.0 as i32 + 1)));
        }
        let mut items = vec![];
        if c.source == RELIC {
            items = offered(c)?.into_iter().map(Item::spell).collect();
        }
        for v in c.options.iter().filter(|_| c.source != RELIC) {
            items.push(item_of(&mut g, 0, v, Place::Hand, &mut unknown, &mut unmatched).ok_or_else(|| format!("choice option {} unknown", v["card"]))?);
        }
        // A Creation's second step: its base was picked before.
        let part = c.source == putricide::STEP1 && c.nth % 2 == 1;
        if part {
            let base = c.picked.as_deref().and_then(|id| db().find(id)).unwrap_or(db().id("BG25_010"));
            g.with_recruit(0, |c| c.set_card_data(0, db().id(putricide::CREATION), base.0 as i32));
        }
        let mut pending = match c.kind.as_str() {
            "timewarp" => Pending::Timewarp {
                options: items.into_iter().zip(c.costs.iter().copied().chain(std::iter::repeat(0))).collect(),
                chronum: s.chronum.max(0),
                major: s.turn >= g.cfg.timewarp_turns[1],
            },
            _ if c.source != FLIGHT.0 && items.iter().all(|i| db().get(i.card()).kind == CardKind::HeroPower) => {
                Pending::HeroPowerChoice { options: items.iter().map(|i| i.card()).collect(), slot: power_slot(&g, &c.source), discover: !c.source.starts_with("BG20_HERO_202p") }
            }
            _ => Pending::Discover {
                source: db().find(match c.source.as_str() { "BG34_Giant_671t" => ZERUS, "BG34_Treasure_606pe" => WINNER, RELIC => "BG24_Reward_363", _ if part => putricide::STEP2, s => s }).or_else(|| items.first().map(|i| i.card())).ok_or("empty choice")?,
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
            let (rest, casts, per) = if part { Default::default() } else { later(&g, source, c.by.as_ref(), c.nth, tier) };
            if c.source == GENN {
                g.players[0].turn_data.push((db().id(GENN), 1 + rest.len() as i32)); // each acts on this turn's start
            }
            let asks = 1 + rest.len();
            g.next_eid += 64; // the copy gave ids to what it offers
            g.players[0].pending.extend(rest);
            if let Some(by) = &c.by {
                let doomed = by.i.and_then(|i| s.me.minions.get(i)).is_some_and(|m| m.ench.iter().any(|e| e == DOOMED));
                opened(&mut g, source, by, doomed, asks, casts, per);
            } else if script(source).is_some_and(|s| s.asks_last.is_some()) || c.source == STORM {
                turn_start(&mut g, None, db().find(&c.source));
                g.players[0].waiting.clear();
            } else {
                // Nothing the player did: a minion asks at the start of the turn (a Zerg, what to morph into).
                let pl = &mut *g.players[0];
                let eid = asker(&pl.board, source).map(|m| m.eid);
                let mut targets: Vec<_> = eid.into_iter().flat_map(|e| std::iter::repeat_n((source, e), asks)).collect();
                if starcraft::is_zerg(source) {
                    targets = pl.board.iter().skip_while(|m| Some(m.eid) != eid).filter(|m| starcraft::is_zerg(m.card)).map(|m| (m.card, m.eid)).collect();
                    targets.reverse();
                }
                pl.discover_targets.extend(targets);
                if db().get(source).id == WINNER {
                    // One of what comes due itself: the rest of that is still to come.
                    pl.scheduled.iter_mut().for_each(|s| s.turns_left -= 1);
                    pl.waiting.push(Waiting { open: 0, then: Rest::TurnDue });
                } else {
                    turn_start(&mut g, eid, Some(source));
                    if starcraft::is_zerg(source) {
                        g.players[0].waiting.clear();
                    }
                }
            }
            // The ship the Pirate chosen goes aboard.
            if let (true, Pending::Discover { options, .. }) = (db().get(db().normal_of(source)).id == "BG34_Giant_074t", &mut pending)
                && let Some(ship) = asker(&g.players[0].board, source).map(|m| m.eid)
            {
                let mark = hsbg_engine::content::tw_beasts::crew_mark(ship);
                options.iter_mut().filter_map(|o| if let Item::Minion(m) = o { Some(m) } else { None }).for_each(|m| m.gift_data = mark);
            }
            // The minion that waits for what it becomes.
            if [ZERUS, "BG34_Giant_683"].contains(&db().get(db().normal_of(source)).id.as_str()) {
                let pl = &mut *g.players[0];
                let played = c.by.as_ref().and_then(|b| b.i).and_then(|i| pl.board.get(i));
                if let Some(eid) = played.or_else(|| asker(&pl.board, source)).map(|m| m.eid) {
                    pl.board.iter_mut().filter(|m| m.eid == eid).for_each(|m| m.counter = hsbg_engine::content::FORM_WAIT);
                }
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
    // One of the two minions of a Soul Swap is clicked: the other is asked for.
    if s.me.powers.iter().any(|p| p == SWAP.1) {
        let ours = g.players[0].board.iter().zip(&board_ix).find(|(_, i)| s.me.minions[**i].ench.iter().any(|e| e == SWAP.2)).map(|(m, _)| m.eid);
        let marked = |v: &Value| v["ench"].as_array().is_some_and(|e| e.iter().any(|x| x == SWAP.2));
        let theirs = || g.players[0].shop.iter().zip(&shop_ix).find(|(_, i)| marked(&s.shop[**i])).map(|(x, _)| x.sid);
        if let Some(first) = ours.or_else(theirs) {
            let power = db().id(SWAP.0);
            g.players[0].power_of_mut(power).into_iter().for_each(|h| h.uses_turn = 1);
            g.with_recruit(0, |c| c.ask_followup(0, power, first, 0, TargetSpec::FriendlyOrTavern));
        }
    }
    g.ending_turn = false;
    let winner = db().id("BG30_103");
    let lived = g.players[0].board.iter().filter(|m| g.players[0].turn_due && db().normal_of(m.card) == winner).map(|m| m.eid).collect();
    Ok(Built { game: g, unknown, unmatched, seats, board_ix, hand_ix, shop_ix, board_len: s.me.minions.len(), lived })
}

/// Chooses another form when played and every turn after, whatever it has become.
const ZERUS: &str = "BG34_Giant_671";

/// The minion of ours that asks, by its card or by an effect it carries.
fn asker(board: &[Minion], source: CardId) -> Option<&Minion> {
    board.iter().find(|m| m.card == source || m.attached.contains(&source))
}

/// A choice at the start of the turn holds up the rest of it: the minions right of `asks`; when `card`, a trinket or a
/// Hero Power, asks, those after it and all the minions.
fn turn_start(g: &mut Game, asks: Option<u32>, card: Option<CardId>) {
    let turn = g.turn as u32;
    let pl = &mut *g.players[0];
    // What is still lent for the turn before ends now (a Haunted Carapace's stats, seen at a Conviction's choice).
    pl.board.iter_mut().for_each(|m| expire_temp(m, turn));
    let carapace = db().id("BG33_112");
    pl.turn_data.retain(|x| x.0 != carapace);
    pl.effects.retain(|x| x.card != carapace);
    // Who was still there as the last fight ended is not told: a third of the Winners, when it was won.
    if pl.stats.won_last {
        pl.board.iter_mut().for_each(|m| m.lived = g.rng.below(3) == 0);
    }
    let cards = g.with_recruit(0, |c| c.player_cards(0));
    // A trinket that asks as it is got: after it come those right of the Hero Power that had it chosen on this turn
    // (Marin, Buttons).
    let giver = ["BG30_HERO_304p", "BG32_HERO_002p"].map(|id| db().id(id)).into_iter().find(|h| cards.contains(h) && turn as i32 == db().num(*h, 0));
    let card = if card.is_some_and(|c| db().get(c).kind.is_trinket()) { giver.or(card) } else { card };
    let pl = &mut *g.players[0];
    if let (None, Some(i)) = (asks, cards.iter().position(|c| Some(*c) == card)) {
        // The Hero Powers stand in no order of theirs here: another one comes after the one that asks (3 of 3 logged).
        // But a Flightpath has counted this turn (1 of 1), and what Genn picks acts when both are.
        let done = |c: &CardId| Some(*c) == card || db().get(*c).id.starts_with(FLIGHT.0) || card == Some(db().id(GENN));
        let powers = || pl.power_cards().filter(|c| !done(c));
        let cards = if pl.has_power(&db().get(cards[i]).id) { powers().collect() } else { cards[i + 1..].to_vec() };
        pl.waiting.push(Waiting { open: 0, then: Rest::TurnCards { cards } });
        return;
    }
    let from = asks.and_then(|e| pl.board.iter().position(|m| m.eid == e)).map_or(0, |i| i + 1);
    let eids = pl.board[from..].iter().map(|m| m.eid).collect();
    pl.waiting.push(Waiting { open: 0, then: Rest::TurnStart { eids } });
}

/// Power of the Storm asks for a new Hero Power, when all else of the turn's start is done.
const STORM: &str = "BG20_HERO_202pt";
/// Reef Explorer.
const EXPLORER: &str = "BG23_016";
/// Sold, it has a Quest Discovered.
const ARISTOCRAT: &str = "BG24_HERO_100_Buddy";
/// Sinister Invitation: a Golden minion with a Dark Gift, without the Triple Reward.
const INVITATION: &str = "BG36_MagicItem_610";
/// What asks for another Reward every turn.
const RELIC: &str = "BG24_Reward_363e";

/// Timewarped Big Winner!: a Darkmoon Prize at the start of every third turn.
const WINNER: &str = "BG34_Treasure_606";


/// The rest of the action that opened a Discover: the target the pick goes to (Clunker Junker), and what comes
/// after the pick ("after you cast", "after you play").
/// `asks`: how many picks are open now; `casts`: how often the spell is cast again after them; `per`: how many
/// each trigger of the played minion's Battlecry asks for, 0 if it is not what asks.
fn opened(g: &mut Game, source: CardId, by: &By, doomed: bool, asks: usize, casts: u32, per: usize) {
    let pl = &g.players[0];
    let actor = by.i.and_then(|i| pl.board.get(i)).map(|m| m.eid);
    let target = by.target.as_ref().and_then(|t| match t.z.as_str() {
        "board" => pl.board.get(t.i).map(|m| m.eid),
        _ => pl.shop.get(t.i).map(|s| s.sid),
    });
    let spell = |c: CardId| db().get(c).kind.is_spell();
    let cast = |card, hand| {
        let cast = Cast { card, data: 0, target: target.unwrap_or(0), opt: 0, hand, aimed: hand.is_some() };
        let gains = g.clone().with_recruit(0, |c| c.owed(0, &cast));
        Rest::AfterCast { cast, on_friendly: by.target.as_ref().is_some_and(|t| t.z == "board"), gains }
    };
    let card = db().find(&by.card);
    let mut rest = vec![];
    if let (Some(eid), true) = (actor, per > 0) {
        // A spell it casts is not yours (Magicfin Apprentice's Headhunt beside a Forsaken Weaver, 4 of 4 logged picks).
        if picks_together(source) {
            let times = g.clone().with_recruit(0, |c| c.battlecry_play_multiplier(0, eid));
            rest.extend((0..times).map(|_| (0, Rest::AfterBattlecry { eid })));
        } else {
            rest.extend((0..asks.div_ceil(per)).rev().map(|left| (left * per, Rest::AfterBattlecry { eid })));
        }
    } else if spell(source) && card != Some(source) {
        rest.push((0, cast(source, None))); // another card had it cast
    }
    let asked = rest;
    let mut rest = vec![];
    match (by.k.as_str(), card) {
        ("play", Some(c)) if spell(c) => {
            rest.push(cast(c, Some((0, 0))));
            if casts > 0 {
                let again = Cast { card: c, data: 0, target: target.unwrap_or(0), opt: 0, hand: Some((0, 0)), aimed: true };
                rest.push(Rest::Recast { cast: again, left: casts });
            }
            rest.push(Rest::AfterCard { card: c, hid: 0 });
        }
        ("buy", Some(c)) if spell(c) && c == source => rest.push(cast(c, None)), // bought and cast at once
        ("buy", Some(c)) if spell(c) => {}
        ("sell", Some(_)) | ("power", Some(_)) if by.sold.is_some() => {
            let (atk, hp) = by.sold.unwrap_or_default();
            let sold = if by.k == "sell" { card.unwrap_or(source) } else { source };
            rest.push(Rest::AfterSale { card: sold, eid: 0, atk, hp, kw: db().get(sold).kw });
            if by.k == "power" {
                rest.push(Rest::Spit { atk, hp, n: 1, gold: g.cfg.sell_value });
            }
        }
        // A Zerus asks when all of its play is done.
        ("play", _) if db().get(source).id != ZERUS => {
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
    pl.waiting.extend(asked.into_iter().chain(rest.into_iter().map(|then| (0, then))).map(|(open, then)| Waiting { open, then }));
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
/// three times). The third: how many each
/// trigger of the played minion's Battlecry asks for, 0 if another effect asks.
fn later(g: &Game, source: CardId, by: Option<&By>, nth: usize, tier: u8) -> (Vec<Pending>, u32, usize) {
    let mut copy = g.clone();
    let pl = &copy.players[0];
    let actor = by.and_then(|b| b.i).and_then(|i| pl.board.get(i)).map(|m| m.eid);
    let target = by.and_then(|b| b.target.as_ref()).and_then(|t| match t.z.as_str() {
        "board" => pl.board.get(t.i).map(|m| m.eid),
        _ => pl.shop.get(t.i).map(|s| s.sid),
    });
    let target = target.unwrap_or(0);
    let asking = asker(&pl.board, source).map(|m| (m.eid, m.golden));
    let slot = pl.powers.iter().position(|h| h.card == source);
    let held = pl.trinkets.contains(&source) || pl.rewards.contains(&source);
    let nth = match asking {
        Some((eid, _)) if starcraft::is_zerg(source) => pl.board.iter().filter(|m| starcraft::is_zerg(m.card)).position(|m| m.eid == eid).unwrap_or(0),
        _ => nth,
    };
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
                let f = |s: &Script| s.on_attach.filter(|_| turn == 1).or(s.start_of_turn).or(s.asks_last).or(s.on_attach);
                // A Zerg asks for the Hero Power that has them all change.
                let pools = c.player_ref(0).unwrap().power_cards().find(|_| starcraft::is_zerg(source));
                if let Some(f) = script(pools.unwrap_or(source)).and_then(f).filter(|_| asking.is_some() || slot.is_some() || held) {
                    f(c, Me { card: pools.unwrap_or(source), ..me(asking.unwrap_or((0, false)), 0) });
                }
            }
            _ => {}
        }
    });
    let mut asked = std::mem::take(&mut copy.players[0].pending);
    asked.retain(|p| matches!(p, Pending::Discover { .. } | Pending::HeroPowerChoice { .. }));
    let minion = by.is_some_and(|b| b.k == "play") && card.is_some_and(|c| !db().get(c).kind.is_spell());
    let triggers = actor.filter(|_| minion).map_or(1, |eid| copy.with_recruit(0, |c| c.battlecry_play_multiplier(0, eid))) as usize;
    let per = if minion { asked.len().div_ceil(triggers.max(1)) } else { 0 };
    let each = asked.len().max(1);
    asked.truncate(each - 1 - nth % each);
    if db().id(EXPLORER) == db().normal_of(source) {
        // It does not ask with a full hand; each answer before takes a place.
        asked.truncate((g.cfg.hand_size - 1).saturating_sub(g.players[0].hand.len()));
    }
    (asked, times.saturating_sub(1 + (nth / each) as u32), per)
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

    /// What is on a board, in a hand or in the Tavern is not in the pool.
    #[test]
    fn what_is_seen_is_not_in_the_pool() {
        let plain = serde_json::json!({"card": "BG25_011", "atk": 1, "hp": 4});
        let golden = serde_json::json!({"card": "BG25_011_G", "golden": true, "atk": 2, "hp": 8});
        let s: Snapshot = serde_json::from_value(serde_json::json!({"turn": 6, "gold": 10, "hand": [golden.clone()], "shop": [plain.clone()],
            "me": {"hero": "TB_BaconShop_HERO_34", "tier": 3, "minions": [plain, golden]}})).unwrap();
        let g = build(&s, 1).unwrap().game;
        let card = db().id("BG25_011");
        let all = g.cfg.pool_copies_by_tier[db().get(card).tier as usize - 1];
        assert_eq!(g.players[0].board.iter().map(|m| m.pool_copies).collect::<Vec<_>>(), [1, 2]);
        assert_eq!(u32::from(g.pool.get(card)), all - 1 - 2 - 2 - 1);
    }

    /// What was a Zerus asks at the start of the turn, a Zerus when it is played: the pick is what it becomes.
    #[test]
    fn the_open_choice_of_a_zerus_becomes_the_minion() {
        let was = serde_json::json!({"card": "BG34_Giant_001", "atk": 9, "hp": 9, "ench": ["BG34_Giant_671e2"], "ench_data": [0]});
        let played = serde_json::json!({"card": "BG34_Giant_671", "atk": 9, "hp": 9});
        for (minion, by) in [(was, Value::Null), (played, serde_json::json!({"card": "BG34_Giant_671", "i": 1, "k": "play"}))] {
            let other = serde_json::json!({"card": "BG25_011", "atk": 1, "hp": 4});
            let mut choice = serde_json::json!({"kind": "discover", "source": "BG34_Giant_671t",
                "options": [{"card": "BG34_Giant_041", "atk": 5, "hp": 9}, {"card": "BG34_Giant_002", "atk": 2, "hp": 2}]});
            if !by.is_null() {
                choice["by"] = by;
            }
            let s: Snapshot = serde_json::from_value(serde_json::json!({"turn": 7, "gold": 10, "choice": choice,
                "me": {"hero": "TB_BaconShop_HERO_34", "tier": 3, "minions": [other, minion]}})).unwrap();
            let mut g = build(&s, 1).unwrap().game;
            g.apply(0, Action::Choose(0)).unwrap();
            let pl = &g.players[0];
            assert!(pl.pending.is_empty() && pl.hand.is_empty());
            assert_eq!((db().get(pl.board[1].card).id.as_str(), pl.board[1].atk, pl.board[1].hp), ("BG34_Giant_041", 9, 9));
        }
    }

    /// Conviction asks for its improvement once, as the last thing of the turn's start.
    #[test]
    fn conviction_asks_once() {
        let s: Snapshot = serde_json::from_value(serde_json::json!({"turn": 3, "gold": 5,
            "choice": {"kind": "discover", "source": "BG21_HERO_000p", "options": [{"card": "BG21_HERO_000_Buddyt", "spell": true}]},
            "me": {"hero": "BG21_HERO_000", "powers": ["BG21_HERO_000p"], "tier": 2, "minions": [{"card": "BG25_011", "atk": 1, "hp": 4}]}})).unwrap();
        let b = build(&s, 1).unwrap();
        assert!(b.unknown.is_empty(), "{:?}: no advice would be shown", b.unknown);
        let mut g = b.game;
        g.apply(0, Action::Choose(0)).unwrap();
        assert!(g.players[0].pending.is_empty());
    }

    /// Rafaam's Coin is one of Hearthstone's other games, in the look its owner chose.
    #[test]
    fn a_coin_in_any_look_is_a_coin() {
        for coin in ["GAME_005", "TOY_COIN1"] {
            let s = serde_json::json!({"turn": 4, "gold": 5, "hand": [{"card": coin, "spell": true}], "me": {"hero": "", "tier": 2, "minions": []}});
            let b = build(&serde_json::from_value(s).unwrap(), 1).unwrap();
            assert!(b.unknown.is_empty(), "{:?}", b.unknown);
            let mut g = b.game;
            g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
            assert_eq!(g.players[0].gold, 6);
        }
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
        // 11ffdbd5 turn 11: with +13/+9 a Fortify shows 13, its Attack, and gives +13/+12.
        let s = serde_json::json!({"turn": 11, "gold": 6, "hand": [{"card": "BG28_503", "spell": true, "data": 13}],
            "me": {"hero": "", "tier": 3, "minions": [{"card": "BG25_011", "atk": 1, "hp": 4}],
                   "player": {"TAVERN_SPELL_ATTACK_INCREASE": 13, "TAVERN_SPELL_HEALTH_INCREASE": 9}}});
        let mut g = build(&serde_json::from_value::<Snapshot>(s).unwrap(), 1).unwrap().game;
        g.apply(0, Action::Play { hand: 0, pos: 0 }).unwrap();
        let _ = g.apply(0, Action::Choose(0));
        assert_eq!((g.players[0].board[0].atk, g.players[0].board[0].hp), (14, 16));
    }

    /// What a spell's text shows is no number of its own: the network would see in real games what the arena never has.
    #[test]
    fn only_a_spell_that_keeps_a_number_has_what_it_shows() {
        let of = |card: &str, shows: i32| match load(serde_json::json!([{"card": card, "spell": true, "data": shows}])).players[0].hand[0].item {
            Item::Spell { data, .. } => data,
            _ => panic!("a spell"),
        };
        for (card, shows, own) in [("BG28_897", 5, 0), ("TB_BaconShop_Triples_01", 4, 4), ("BG36_520t", 3, 3), ("BG37_Giant_880", 2, 0), ("BG37_Giant_880", 4, 4)] {
            assert_eq!(of(card, shows), own, "{card} showing {shows}");
        }
    }

    /// What a Timewarped Scroll has become, a minion or a spell, turns into another card each turn; what only came to
    /// the hand stays. A lock lasts the turns it says.
    #[test]
    fn a_changed_scroll_goes_on_changing_and_a_lock_lasts() {
        let mut g = load(serde_json::json!([
            {"card": "BG34_Giant_590", "atk": 3, "hp": 3, "ench": ["TB_BaconShopBadsongE", "BG34_Treasure_610e"]},
            {"card": "BG28_897", "spell": true, "data": 5, "ench": ["BG34_Treasure_610e"]},
            {"card": "BG34_Giant_590", "atk": 3, "hp": 3, "ench": ["TB_BaconShopBadsongE"]},
            {"card": "BG25_011", "atk": 1, "hp": 4, "ench": ["TB_BaconShopBadsongE", "TB_BaconShop_HP_068e3"], "ench_data": [0, 2]}]));
        let hand = |g: &Game| g.players[0].hand.iter().map(|h| (h.evolves, h.locked)).collect::<Vec<_>>();
        assert_eq!(hand(&g), [(true, 0), (true, 0), (false, 0), (false, 2)]);
        let mut seen = [std::collections::HashSet::new(), std::collections::HashSet::new(), std::collections::HashSet::new()];
        for _ in 0..6 {
            g.with_recruit(0, |c| hsbg_engine::content::upg372_tw4::scrolls(c, 0));
            seen.iter_mut().zip(&g.players[0].hand).for_each(|(s, h)| _ = s.insert(h.item.card().0));
        }
        assert!(seen[0].len() > 1 && seen[1].len() > 1 && seen[2].len() == 1, "{seen:?}");
        assert_eq!(hand(&g)[..2], [(true, 0), (true, 0)], "and goes on so");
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
            ("TB_BaconShop_HP_001", vec![4, 2], 0), // Edwin: +2/+2, 4 left
            ("TB_BaconShop_HP_001", vec![3, 6], 9), // +6/+6 after 8 cards, and one more bought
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

        // Soul Swap after its first click: the other minion is asked for, and the two trade Attack.
        let mut s = serde_json::json!({"turn": 6, "gold": 10, "power_games": [1], "power_uses": {"BG20_HERO_201p2": 1}, "hand": [],
            "me": {"hero": "", "tier": 3, "powers": ["BG20_HERO_201p2"], "power_data": {"BG20_HERO_201p2": [9516, 1]}, "minions": [
                {"card": "BG25_011", "atk": 7, "hp": 4, "ench": ["BG20_HERO_201p3e"], "ench_data": [12706]}, {"card": "BG25_011", "atk": 2, "hp": 4}]}});
        let mut g = build(&serde_json::from_value::<Snapshot>(s.clone()).unwrap(), 1).unwrap().game;
        g.apply(0, Action::Choose(0)).unwrap();
        assert_eq!(g.players[0].board.iter().map(|m| m.atk).collect::<Vec<_>>(), [9, 9]);
        assert!(!g.can_hero_power(0, 0), "used for this turn");
        s["me"]["powers"] = serde_json::json!(["BG20_HERO_201p"]);
        assert!(build(&serde_json::from_value::<Snapshot>(s).unwrap(), 1).unwrap().game.players[0].pending.is_empty());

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
