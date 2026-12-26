//! The Timewarped Tavern (34.2 system; official 34.2 notes and the Developer Insight of
//! 2025-12-01, forum topic 154893).
//!
//! A visit is a `Pending::Timewarp`: five cards bought with Chronum instead of Gold. It is
//! opened at the start of a turn, before the normal recruit phase: by the global system on
//! turns 6 (Minor) and 9 (Major) when `RulesConfig::timewarp_enabled`, and by Morchie
//! (turn 5, Minor) and Murozond (turn 8, Major) through their hero powers.
//!
//! What is offered: three minions, a card that is none and costs 1, and another that may cost more: in the Minor
//! Timewarp a second Hero Power while the player has only one. Three of the five cost 1, none more than the player has.
//! Which cards, and to whom, is in the client's tags (`CardDef::tw_*`). A card tied to a type (`tw_types`) is offered
//! to players who are in that type: with 2 of it on the board for the Minor, 3 for the Major, or with a hero tied to
//! it; those with `tw_any` to everybody whose lobby has the type. A player without a minion (Eternus on turn 1) is in
//! every type of the lobby. One of the minions is of the most common type, the others only as often as chance has it,
//! at most one of each other type. A few cards ask for more (`tw_min_minions`, `tw_mixed`, and `card_ok`: the Developer
//! Insight).
//! Checked against 221 visits of real games (tools/offercheck.py): chi-squared 215 for 192 cards; a minion of the most
//! common type in 148 of 149 visits of players in one; the hand does not count.
//!
//! Unspent Chronum is lost; only Timewarped Investment (offered in the Minor Timewarp of the global
//! system) carries one Chronum over to the Major Timewarp.

use super::*;
use crate::cards::{CardDef, CardKind};
use crate::state::Pending;

/// Timewarped Investment ("gain 1 extra Chronum at your next Timewarp").
const INVESTMENT: &str = "BG34_Treasure_300";

/// Is this minion one of type `most`?
fn goes_with(d: &CardDef, most: Races) -> bool {
    d.kind == CardKind::Minion && d.tw_types.intersects(most)
}

/// Timewarp "Power of X" spells (a second Hero Power; Minor Timewarp only).
fn is_power(d: &CardDef) -> bool {
    d.id.starts_with("BG34_HeroPowerSpell_") || d.id.starts_with("BG37_HeroPowerSpell_")
}

/// Card-specific offer conditions (Developer Insight).
/// Not implemented on purpose: "Jungle King / Tamuzo only if you summoned a minion in the previous
/// combat" -- they follow the Beast type rule alone.
fn card_ok(c: &Ctx, side: Side, d: &CardDef) -> bool {
    let Some(pl) = c.player_ref(side) else {
        return false;
    };
    let board = &c.boards[side];
    let hero = pl.hero.map(|h| db().get(h).id.as_str()).unwrap_or("");
    match d.id.as_str() {
        // Timewarped Skipper: not for heroes whose minions sell or cost differently.
        "BG34_Giant_072" => ![
            "TB_BaconShop_HERO_10",
            "TB_BaconShop_HERO_49",
            "TB_BaconShop_HERO_27",
            "TB_BaconShop_HERO_55",
            "BG26_HERO_101",
            "TB_BaconShop_HERO_60",
        ]
        .contains(&hero),
        // Timewarped Lei: the hero needs a Buddy.
        "BG34_Giant_602" => c.owner[side]
            .and_then(|p| super::buddies_c::power_buddy(c, p))
            .is_some(),
        // Timewarped Saurolisk: not for N'Zoth.
        "BG34_Giant_202" => hero != "TB_BaconShop_HERO_93",
        // Timewarped Murk-Eye: needs a Battlecry minion.
        "BG34_Giant_318" => board.iter().any(|m| crate::script::minion_has(m, crate::script::Hook::Battlecry)),
        _ => true,
    }
}

/// A card of the Timewarp of this Tier (3 Minor, 5 Major) in a lobby of these types. (Neither free nor of a type are
/// the two cards about Dark Gifts, the Telescope and the Rite: none in 221 visits of a season without Dark Gifts.)
pub fn in_pool(d: &CardDef, tier: u8, lobby: Races) -> bool {
    d.tw_offered && d.tier == tier && (d.tw_free || d.tw_mixed || d.tw_types.intersects(lobby))
}

/// The cards a visit could offer this player, and the player's most common minion type
/// (on the board; ties random; `Races::NONE` when the player is in no type).
fn eligible(c: &mut Ctx, side: Side, major: bool) -> (Vec<&'static CardDef>, Races) {
    let Some(p) = c.owner[side] else {
        return (vec![], Races::NONE);
    };
    let tier = if major { 5 } else { 3 };
    let need = c.g.cfg.timewarp_type_min[usize::from(major)];
    let lobby = c.g.lobby_races;
    let all = c.g.cfg.content == crate::config::ContentMode::AllVanilla;
    // Minions of each type on board (all-type minions count for every type).
    let races: Vec<Races> = c.boards[side].iter().map(|m| m.races).collect();
    let counts: Vec<(Races, usize)> = Races::ALL
        .iter()
        .map(|t| (t, races.iter().filter(|r| r.intersects(t)).count()))
        .collect();
    let mut in_types = counts
        .iter()
        .filter(|x| x.1 >= need)
        .fold(Races::NONE, |a, x| a.union(x.0));
    if races.is_empty() {
        in_types = lobby;
    }
    // Heroes tied to a type can always be offered its cards.
    if let Some(h) = c.g.players[p].hero {
        in_types = in_types.union(db().get(h).assoc);
    }
    // The most common type on the board (ties random), if the player is in it.
    // (Only types of this lobby: an all-type minion counts for every type.)
    let in_lobby = |x: &&(Races, usize)| x.0.intersects(lobby);
    let top = counts
        .iter()
        .filter(in_lobby)
        .map(|x| x.1)
        .filter(|n| *n >= need)
        .max();
    let tied: Vec<Races> = counts
        .iter()
        .filter(in_lobby)
        .filter(|x| Some(x.1) == top)
        .map(|x| x.0)
        .collect();
    let most = c.g.rng.pick(&tied).copied().unwrap_or(Races::NONE);
    let warband = c.boards[side].len();
    let powers = c.g.players[p].powers.len();
    let owned: Vec<CardId> = c.g.players[p].power_cards().collect();

    let in_lobby = std::cell::LazyCell::new(|| hero_power_pool(c.g));

    let cands: Vec<&CardDef> = db()
        .iter()
        .filter(|d| in_pool(d, tier, lobby))
        .filter(|d| all || script(d.cid).is_some())
        // One and the same type must be in the lobby and one the player is in.
        .filter(|d| d.tw_free || d.tw_mixed || d.tw_any || d.tw_types.intersects(Races(lobby.0 & in_types.0)))
        .filter(|d| !d.tw_mixed || races.is_empty() || distinct_types_of(&races) >= 3)
        .filter(|d| warband >= d.tw_min_minions as usize)
        .filter(|d| {
            if !is_power(d) {
                return true;
            }
            // A second Hero Power: only while the player has one, and not their own.
            powers < 2 && named_power(d.cid).is_some_and(|hp| !owned.contains(&hp) && in_lobby.contains(&hp))
        })
        // Timewarped Investment saves a Chronum for the Major Timewarp: only with the global
        // system, in the Minor one.
        .filter(|d| d.id != INVESTMENT || (c.g.cfg.timewarp_enabled && !major))
        .filter(|d| card_ok(c, side, d))
        .collect();
    (cands, most)
}

/// "Discover a 2-Cost minion from the Minor Timewarp", "Discover a 1-Cost card from the Major Timewarp": three cards
/// costing `cost` Chronum, by weight, of any type in the lobby (12 real Discovers: no more of the player's own type than
/// of the others, and two of another type in one). Second Hero Powers are never Discovered.
pub fn discover(c: &mut Ctx, me: Me, major: bool, cost: i32, minions_only: bool) {
    let cands = pool_cards(c, major, |d| d.cost == cost && (d.kind == CardKind::Minion || !minions_only));
    let options = c.weighted_distinct(cands, 3).into_iter().map(|x| c.new_item(me.side, x)).collect::<Vec<_>>();
    c.offer_discover(me.side, me.card, options);
}

/// Every card of a Timewarp that fits `f` with its weight, for effects that do not look at the player.
pub fn pool_cards(c: &Ctx, major: bool, f: impl Fn(&CardDef) -> bool) -> Vec<(CardId, u64)> {
    let all = c.g.cfg.content == crate::config::ContentMode::AllVanilla;
    db().iter()
        .filter(|d| in_pool(d, if major { 5 } else { 3 }, c.g.lobby_races) && !is_power(d) && f(d))
        .filter(|d| all || script(d.cid).is_some())
        .map(|d| (d.cid, u64::from(d.tw_weight)))
        .collect()
}

/// Build the offer: (card, Chronum cost), arranged by cost.
pub fn offer(c: &mut Ctx, side: Side, major: bool) -> Vec<(Item, i32)> {
    let Some(p) = c.owner[side] else {
        return vec![];
    };
    let (mut cands, most) = eligible(c, side, major);
    let chronum = c.g.cfg.timewarp_chronum + c.g.players[p].chronum_saved;
    cands.retain(|d| d.cost <= chronum);
    let draw = |c: &mut Ctx, pool: Vec<&'static CardDef>| -> Option<&'static CardDef> {
        let ws: Vec<(CardId, u64)> = pool.iter().map(|d| (d.cid, u64::from(d.tw_weight))).collect();
        c.weighted_distinct(ws, 1).first().map(|x| db().get(*x))
    };
    let pool = |f: &dyn Fn(&CardDef) -> bool| cands.iter().copied().filter(|d| f(d)).collect::<Vec<_>>();
    // Two cards that are no minions: one costs 1, the other 1 or more, as often (in the Minor Timewarp it is a second
    // Hero Power, of either cost, for who has only one). The three minions make it three cards of 1 and two dearer.
    let cheap = |d: &CardDef| d.cost <= 1;
    let mut best: Vec<&CardDef> = vec![];
    if !major {
        best.extend(draw(c, pool(&is_power)));
    }
    let mut dear = best.first().map_or_else(|| c.g.rng.below(2) == 0, |d| !cheap(d));
    for cost_one in if best.is_empty() { vec![!dear, true] } else { vec![true] } {
        let x = draw(c, pool(&|d| d.kind != CardKind::Minion && !is_power(d) && cheap(d) == cost_one && !best.iter().any(|x| x.cid == d.cid)));
        best.extend(x);
    }
    dear &= best.iter().any(|d| !cheap(d));
    let mut room = if dear { [2, 1] } else { [1, 2] }; // minions that cost 1, that cost more
    let mut used = Races::NONE;
    let mut lead = !most.is_none();
    while room != [0, 0] {
        let fits = |d: &CardDef| {
            d.kind == CardKind::Minion
                && room[usize::from(!cheap(d))] > 0
                && !best.iter().any(|x| x.cid == d.cid)
                // At most one card of a type that isn't the most common one.
                && (d.tw_types.intersects(most) || !d.tw_types.intersects(used))
        };
        // The first is of the most common type.
        let from = pool(&|d| fits(d) && (!lead || goes_with(d, most)));
        match draw(c, from) {
            Some(d) => {
                room[usize::from(!cheap(d))] -= 1;
                if !d.tw_types.intersects(most) {
                    used = used.union(d.tw_types);
                }
                best.push(d);
            }
            None if !lead => break,
            None => {}
        }
        lead = false;
    }
    best.sort_by_key(|d| (d.cost, d.cid));
    best.into_iter()
        .map(|d| {
            let item = if d.kind == CardKind::Minion {
                Item::Minion(c.new_minion(side, d.cid))
            } else {
                Item::spell(d.cid)
            };
            (item, d.cost)
        })
        .collect()
}

/// Visit the Timewarped Tavern: the choice opens on top of the player's pending stack.
pub fn open(c: &mut Ctx, side: Side, major: bool) {
    let Some(p) = c.owner[side] else { return };
    let options = offer(c, side, major);
    if options.is_empty() {
        return;
    }
    let saved = std::mem::take(&mut c.g.players[p].chronum_saved);
    let chronum = c.g.cfg.timewarp_chronum + saved;
    let kind = if major { "Major" } else { "Minor" };
    c.g.log(|| format!("p{p} visits the {kind} Timewarp with {chronum} Chronum"));
    c.g.players[p].pending.push(Pending::Timewarp {
        options,
        chronum,
        major,
    });
}

/// A card bought in the Timewarped Tavern. "Casts When Bought" spells are cast; anything
/// else goes to the hand, waiting for space if it is full (the real hand limit grows
/// temporarily). The hand, board and Hero Power "do not function" there: no buy triggers.
pub fn bought(c: &mut Ctx, side: Side, item: Item) {
    // The purchase itself stays inside the visit even if the final choice popped its menu.
    let old = std::mem::replace(&mut c.timewarp_purchase[side], true);
    bought_inner(c, side, item);
    // Also consume direct stat writes before the final purchase resumes reactions.
    c.mishmash_sync(side);
    c.timewarp_purchase[side] = old;
}

fn bought_inner(c: &mut Ctx, side: Side, item: Item) {
    let Some(p) = c.owner[side] else { return };
    let card = item.card();
    let name = &db().get(card).name;
    c.g.log(|| format!("p{p} takes {name} from the Timewarp"));
    if !matches!(item, Item::Minion(_))
        && script(card).is_some_and(|s| s.has_flag(flag::CAST_ON_BUY))
    {
        c.cast_spell(side, card, 0, 0, 0);
        return;
    }
    if c.g.players[p].hand.len() >= c.g.cfg.hand_size {
        c.g.players[p].hand_queue.push(item);
    } else {
        c.add_to_hand(side, item);
    }
}
