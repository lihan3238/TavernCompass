//! Sides of a combat as the overlay logs them (`SideIn`), set up in an engine game: shared by
//! bgsim, ai/arena and tools/complab.

use std::collections::BTreeMap;

use hsbg_engine::actions::{Action, N_POWERS};
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::content::{carapace, creation, gain_data};
use hsbg_engine::engine::{Place, apply_bonuses_at, rider_of};
use hsbg_engine::script::{Shown, flag, implemented, script};
use hsbg_engine::state::{DeityState, HandCard, HeroPowerState, Item, Minion, PlayerEffect, PlayerStats, QuestState, Scheduled, SummonDr};
use hsbg_engine::types::{Kw, Races};
use hsbg_engine::{Game, RulesConfig};
use serde::Deserialize;

#[derive(Deserialize)]
pub struct MinionIn {
    pub card: String,
    pub atk: i32,
    pub hp: i32,
    #[serde(default)]
    pub max_hp: Option<i32>,
    #[serde(default)]
    pub golden: bool,
    #[serde(default)]
    pub kw: BTreeMap<String, i32>,
    #[serde(default)]
    pub data: Vec<i32>,
    /// A Creation of Putricide: the client's numbers of its two cards, the base (which is also `card`) second.
    #[serde(default)]
    pub parts: Vec<i32>,
    #[serde(default)]
    pub ench: Vec<String>,
    #[serde(default)]
    pub ench_data: Vec<i32>,
    #[serde(default)]
    pub ench_data2: Vec<i32>,
    /// How many Magnetic minions each enchantment stands for, as they were seen to come (0: not seen).
    #[serde(default)]
    pub ench_n: Vec<usize>,
    /// What a Polarizing Beatboxer took over, one enchantment for all: which Magnetic minions they were.
    #[serde(default)]
    pub echo: Vec<String>,
    /// For a minion loaded into a hero power: that power (Tavish's Lock and Load).
    #[serde(default)]
    pub power: String,
    /// The minion's Tavern Tier as the game has it now (a patch can move a minion before the
    /// engine's card data follows); it counts in the damage a winner deals. 0: the engine's.
    #[serde(default)]
    pub tier: u8,
    /// 1: its Activate was used this turn.
    #[serde(default)]
    pub used: u8,
}

#[derive(Deserialize)]
pub struct SideIn {
    #[serde(default)]
    pub hero: String,
    #[serde(default)]
    pub powers: Vec<String>,
    #[serde(default)]
    pub power_data: BTreeMap<String, Vec<i32>>,
    /// The cards a power remembers: Kurtrus's minions bought this turn, Cookie's pot.
    #[serde(default)]
    pub power_memory: BTreeMap<String, Vec<String>>,
    /// The side's Secrets in play (Akazamzarak's).
    #[serde(default)]
    pub secrets: Vec<String>,
    #[serde(default)]
    pub quests: Vec<QuestIn>,
    #[serde(default = "one")]
    pub tier: u8,
    #[serde(default)]
    pub health: Option<i32>,
    #[serde(default)]
    pub armor: i32,
    #[serde(default)]
    pub minions: Vec<MinionIn>,
    /// When each of them came (the lowest first), where somebody knows: the log says it, the state does not.
    #[serde(default)]
    pub came: Vec<u32>,
    #[serde(default)]
    pub player: BTreeMap<String, i32>,
    /// Minions loaded into a hero power, summoned and fired at the start of combat.
    #[serde(default)]
    pub loaded: Vec<MinionIn>,
    /// The side's Deity (card, attack, health), if it has one.
    #[serde(default)]
    pub deity: Option<(String, i32, i32)>,
    /// Trinkets and Quest Rewards (other cards held are left out). Set as owned, without what
    /// taking them does: their shop effects are already in the logged numbers.
    #[serde(default)]
    pub extras: Vec<String>,
    /// The numbers its Rewards and trinkets show, by card id.
    #[serde(default)]
    pub extra_data: BTreeMap<String, Vec<i32>>,
    /// The cards in hand as a recruit state has them (`recruit::Snapshot::hand`): some minions act from there at
    /// the start of combat (Flighty Scout), others are summoned from it (Expert Aviator), and any card can be
    /// discarded in a fight (Timewarped Replicator).
    #[serde(default)]
    pub hand: Vec<serde_json::Value>,
}

fn one() -> u8 {
    1
}

/// Keywords the log shows as tags: the log's value replaces the card's printed one (a popped
/// Divine Shield, a Reborn already used). Other engine keywords (Magnetic, Immune...) stay.
const LOGGED: [(&str, Kw); 9] = [
    ("TAUNT", Kw::TAUNT),
    ("DIVINE_SHIELD", Kw::DIVINE_SHIELD),
    ("WINDFURY", Kw::WINDFURY),
    ("MEGA_WINDFURY", Kw::MEGA_WINDFURY),
    ("REBORN", Kw::REBORN),
    ("VENOMOUS", Kw::VENOMOUS),
    ("POISONOUS", Kw::POISONOUS),
    ("STEALTH", Kw::STEALTH),
    ("KEYWORD_RESILIENT", Kw::RESILIENT),
];

/// A Quest under way.
#[derive(Deserialize, Clone, Default)]
pub struct QuestIn {
    pub card: String,
    pub reward: String,
    pub progress: i32,
    pub goal: i32,
    /// The two types an Unlikely Duo asks for.
    #[serde(default)]
    pub types: Vec<String>,
}

/// A game past hero selection, in a lobby of these types (none given: any), whose seats 0 and 1 are blank.
pub fn blank_game(tribes: &[String], seed: u64) -> Game {
    let lobby_types = tribes.iter().filter(|t| Races::NAMES.contains(&t.as_str())).cloned().collect();
    let mut g = Game::new(seed, RulesConfig { lobby_types, ..RulesConfig::live() });
    for p in 0..g.players.len() {
        let _ = g.apply(p, Action::Choose(0));
    }
    for p in 0..2 {
        let pl = &mut g.players[p];
        pl.pending.clear();
        pl.hand.clear();
        pl.shop.clear();
        (pl.hero, pl.deity, pl.next_opponent) = (None, None, None);
        pl.stats = Default::default();
        pl.effects.clear();
        pl.quests.clear();
        pl.counters.clear();
        pl.board.clear();
        pl.powers.clear();
        pl.trinkets.clear();
        pl.rewards.clear();
    }
    g.cfg.triple_copies = 99; // two copies of a card on a board must not merge
    g
}

pub fn find(id: &str, unknown: &mut Vec<String>) -> Option<CardId> {
    // The Coin of Hearthstone's other games, in whatever look its owner has (Rafaam's): the Tavern's does the same.
    let coin = id == "GAME_005" || id.split_once("_COIN").is_some_and(|x| x.1.bytes().all(|b| b.is_ascii_digit()));
    let c = db().find(if coin { "BG28_810" } else { id });
    if c.is_none() {
        note(id, unknown);
    }
    c
}

/// `find`, and a card without its effect in the engine yet (a new patch's) is noted too: it plays as
/// a plain body, so nothing that involves it is worth showing.
pub fn find_whole(id: &str, unknown: &mut Vec<String>) -> Option<CardId> {
    let c = find(id, unknown)?;
    if !implemented(c) {
        note(id, unknown);
    }
    Some(c)
}

fn note(id: &str, unknown: &mut Vec<String>) {
    if !unknown.iter().any(|u| u == id) {
        unknown.push(id.to_string());
    }
}

/// The card an enchantment comes from, if its effect should come along: "BG32_172e" is the
/// Magnetic Automaton on a host, "BG34_Giant_677_Ge" a golden one, "..._000t7e2" a Dark Gift,
/// "BG37_900e" the Deathrattle an Unholy Ritual gave (one each: they stack, though the engine's
/// spell attaches one only). Battlecruiser Upgrades go by their numbers (`upgrades`).
fn attachment(ench: &str) -> Option<CardId> {
    let base = ench.trim_end_matches(|c: char| c.is_ascii_digit()).strip_suffix('e')?;
    let c = db().find(base)?;
    let d = db().get(c);
    let deathrattle = d.kind == CardKind::TavernSpell && !base.starts_with("BG31_HERO_801pt")
        && script(c).is_some_and(|s| s.deathrattle.is_some());
    // What was a Timewarped Zerus chooses another form every turn.
    (base == "BG34_Giant_671" || d.kind == CardKind::DarkGift || (d.kind == CardKind::Minion && d.kw.has(Kw::MAGNETIC)) || deathrattle).then_some(c)
}

/// No number of a trace makes more things than this: games come from anyone, and one number must not fill the memory of
/// whoever trains on them. In 728 real games the most was 42 (hats).
const MOST: usize = 4096;
/// How an answer's `unmatched` says that a number made more: the overlay writes it to its error.log, and
/// tools/randomcheck.py fails, so that it is known when real games come to it.
pub const OVER: &str = "more than";

/// `n` things of `what`, or MOST, which `unmatched` then says.
fn most(n: i64, what: &str, unmatched: &mut Vec<String>) -> usize {
    if n > MOST as i64 {
        unmatched.push(format!("{OVER} {MOST}: {what} {n}"));
    }
    n.clamp(0, MOST as i64) as usize
}

/// How many copies of Magnetic minion `card` one enchantment stands for: the game merges a second
/// copy magnetized onto the same minion into the first's enchantment, whose numbers are then the
/// stats of both (Auto Assembler 2/2: +2/+2, then +4/+4, and its Deathrattle twice). `seen`: as many as the
/// log saw come; of an opponent's, 0, it is one unless both numbers are the same multiple of the card's
/// stats (a copy that was buffed first does not show). Two cards' enchantments say what the text gives
/// instead: an Accord-o-Tron's first number is its Gold (three on one Mech: [3, 9]; read as one, a turn started
/// 2 Gold short, 2026-12-25), an Enchanted Sentinel's the extra stats of spells.
fn stacked(card: CardId, n1: i32, n2: i32, seen: usize) -> usize {
    let d = db().get(card);
    if ["BG26_147", "BG35_341"].contains(&d.id.as_str()) {
        return (n1 / db().num(card, 0).max(1)).max(1) as usize;
    }
    if seen > 0 {
        return seen;
    }
    if d.kind != CardKind::Minion || d.atk <= 0 || d.hp <= 0 || n1 <= 0 || n1 % d.atk != 0 || n2 % d.hp != 0
        || n1 / d.atk != n2 / d.hp
    {
        return 1;
    }
    (n1 / d.atk) as usize
}

/// Jim Raynor's Battlecruiser carries one enchantment per Upgrade family, its number what the
/// family does now ("BG31_HERO_801ptce" 3: Yamato Cannon deals 3 at Start of Combat). The engine
/// attaches each Upgrade card bought, with that card's number: split the number into the family's
/// cards, largest first. Attack and Health are in the logged stats already. Those bought once have no number: Advanced
/// Construction, Fortified Bunker, Missile Pod and Ultra-Capacitor.
fn upgrades(ench: &str, total: i32) -> Vec<CardId> {
    const BC: &str = "BG31_HERO_801pt";
    let card = |f: &str, k: usize| db().find(&if k == 1 { format!("{BC}{f}") } else { format!("{BC}{f}{k}") });
    let Some(f) = ench.strip_prefix(BC).and_then(|r| r.strip_suffix('e')) else {
        return vec![];
    };
    // The cards' numbers, from their text (31.6)
    let values: &[i32] = match f {
        "f" | "h" | "i" | "j" => return card(f, 1).into_iter().collect(),
        "c" => &[3, 6, 9, 18, 24, 30, 40],
        "d" => &[2, 3, 4, 5, 6, 8, 10],
        "e" => &[1, 2, 4, 7, 10, 15, 25],
        _ => return vec![],
    };
    let (mut left, mut out) = (total, vec![]);
    for (k, v) in values.iter().enumerate().rev() {
        while left >= *v && out.len() <= MOST { // one more than are taken: it is said then
            out.extend(card(f, k + 1));
            left -= v;
        }
    }
    out
}

/// A power the log shows as the choice made with it, which the engine keeps as the counter of
/// the plain power: Bru'kan's "BG22_HERO_001p_t4" is the Lightning Invocation chosen for the
/// next combat (Elements 1-4: Earth, Fire, Water, Lightning).
fn chosen_power(id: &str) -> (&str, i32) {
    match id.strip_prefix("BG22_HERO_001p_t").and_then(|k| k.parse::<i32>().ok()) {
        Some(k) if (1..=4).contains(&k) => ("BG22_HERO_001p", k),
        _ if id.starts_with(FLIGHT.1) => (FLIGHT.0, 0),
        _ if id == "BG28_HERO_400p2" => ("BG28_HERO_400p", 0), // Snake Eyes, not ready yet
        _ if id == SWAP.1 => (SWAP.0, 0),
        _ => (id, 0),
    }
}

/// Galewing's power, which the log shows as the flightpath under way with its turns left (the engine: its
/// `memory` and its counter).
pub const FLIGHT: (&str, &str) = ("BG20_HERO_283p", "BG20_HERO_283p_t");

/// The player's tag with the friendly minions that died this game.
const DEATHS: &str = "NUM_FRIENDLY_MINIONS_THAT_DIED_THIS_GAME";

/// Soul Swap, its other form in the log between its two clicks, and the mark on the minion clicked first.
pub const SWAP: (&str, &str, &str) = ("BG20_HERO_201p", "BG20_HERO_201p2", "BG20_HERO_201p3e");

/// Hero Powers whose logged numbers (the first is what the power counts, game.POWER_COUNT) say something
/// else than the count their text shows.
type Read = fn(&mut hsbg_engine::engine::Ctx, CardId, &[i32]);
const POWER_DATA: [(&str, Read); 14] = [
    // Broodmother: how big her Whelps are.
    ("BG22_HERO_305p", |c, card, d| with_power(c, card, |h| h.level = (d[0] - 1).max(0))),
    // Saurfang, Rakanishu: [left of 3, what it gives now].
    ("BG20_HERO_102p", improving),
    ("TB_BaconShop_HP_085t", improving),
    // C'Thun: [repeats, what each gives].
    ("TB_BaconShop_HP_104", |c, card, d| with_power(c, card, |h| h.counter = d[0].max(0))),
    // Edwin: [left of 4, what it gives now], +2 for every four.
    ("TB_BaconShop_HP_001", |c, card, d| {
        let gives = d.get(1).copied().unwrap_or(0).max(2);
        with_power(c, card, |h| h.counter = (gives / 2 - 1) * 4 + (4 - d[0]).clamp(0, 3))
    }),
    // Y'Shaarj: whether it was used, for the fight to come.
    ("TB_BaconShop_HP_103", |c, card, d| with_power(c, card, |h| h.counter = d[0])),
    // Brann: Battlecry minions left of 4, no number before the first (2026-12-25).
    ("TB_BaconShop_HP_048", |c, card, d| with_power(c, card, |h| h.counter = if d[0] > 0 { 4 - d[0] } else { 0 })),
    // Kael'thas's minions bought and Silas's tickets, of 3.
    ("TB_BaconShop_HP_066", |c, card, d| with_power(c, card, |h| h.counter = d[0].rem_euclid(3))),
    ("TB_BaconShop_HP_101", |c, card, d| with_power(c, card, |h| h.counter = d[0].rem_euclid(3))),
    // Kurtrus: [left of 3, times left this turn]; the minions bought come with `power_memory`.
    ("BG20_HERO_280p5", |c, card, d| with_power(c, card, |h| h.uses_turn = (d.get(1) == Some(&0)) as u32)),
    // Snake Eyes: the turns before it can be used again, on the power's other form.
    ("BG28_HERO_400p", |c, card, d| with_power(c, card, |h| h.cooldown = d[0].clamp(0, 6) as u8)),
    ("BG21_HERO_020p", |_, _, _| {}), // Cookie: its pot is `power_memory`
    // Queen Wagtoggle: [Gold until the next improvement, _, what it gives now].
    ("TB_BaconShop_HP_037a", |c, card, d| {
        let gives = d.get(2).copied().unwrap_or(0).max(1);
        with_power(c, card, |h| (h.counter, h.uses_game) = ((10 - d[0]).clamp(0, 9), gives as u32 - 1));
    }),
    // Cariel: [Attack, Health, minions] it gives now; the engine keeps what was added to 1 of each, minions first.
    ("BG21_HERO_000p", |c, card, d| {
        let more = |i: usize| d.get(i).map_or(0, |x| (x - 1).max(0));
        with_power(c, card, |h| h.values = vec![more(2), more(0), more(1)])
    }),
];

/// Rewards and trinkets whose logged numbers are not one count their text shows.
const HELD_DATA: [(&str, Read); 10] = [
    // Nether Pendant: [how often until the next improvement, what minions in the Tavern have now].
    ("BG30_MagicItem_541", |c, card, d| {
        let level = d.get(1).map_or(0, |n| (n / 2 - 1).max(0));
        c.g.players[c.owner[0].unwrap()].levels.push((card, level));
        c.set_card_data(0, card, 3 - d[0].clamp(1, 3));
    }),
    // Weighted Gauntlets: what they give at the end of this turn.
    ("BG36_MagicItem_414", |c, card, d| c.set_card_data(0, card, d[0])),
    // The minion type it was given.
    ("BG24_Reward_134", of_type),
    ("BG30_MagicItem_426", of_type),
    ("BG30_MagicItem_426t", of_type),
    ("BG30_MagicItem_973", of_type),
    ("BG32_MagicItem_901", of_type),
    // Portable Factory: the minion it makes, by the client's card number.
    ("BG32_MagicItem_361", made),
    ("BG32_MagicItem_361t", made),
    // Worn Treasure Map: the turns until its Gold.
    ("BG32_MagicItem_428", |c, card, d| {
        let a = db().num(card, 0);
        c.g.players[c.owner[0].unwrap()].scheduled.push(Scheduled { turns_left: d[0].max(1) as u32, script: card, target: 0, a, b: 0, if_won: false });
    }),
];

/// The log's numbers of the minion types.
const TYPES: [(i32, &str); 11] = [
    (11, "UNDEAD"), (14, "MURLOC"), (15, "DEMON"), (17, "MECHANICAL"), (18, "ELEMENTAL"), (20, "BEAST"),
    (23, "PIRATE"), (24, "DRAGON"), (43, "QUILBOAR"), (92, "NAGA"), (126, "ABERRATION"),
];

fn of_type(c: &mut hsbg_engine::engine::Ctx, card: CardId, d: &[i32]) {
    if let Some((_, t)) = TYPES.iter().find(|(n, _)| *n == d[0]) {
        c.set_card_data(0, card, Races::from_name(t).0 as i32);
    }
}

fn made(c: &mut hsbg_engine::engine::Ctx, card: CardId, d: &[i32]) {
    if let Some(m) = db().iter().find(|x| x.dbf as i32 == d[0]) {
        c.set_card_data(0, card, db().id(&m.id).0 as i32);
    }
}

fn with_power(c: &mut hsbg_engine::engine::Ctx, card: CardId, f: impl FnOnce(&mut HeroPowerState)) {
    if let Some(h) = c.power_mut(0, card) {
        f(h);
    }
}

fn improving(c: &mut hsbg_engine::engine::Ctx, card: CardId, d: &[i32]) {
    let gives = d.get(1).copied().unwrap_or(0).max(1);
    with_power(c, card, |h| (h.counter, h.level) = ((3 - d[0]).clamp(0, 2), gives - 1));
    c.set_card_data(0, card, gives);
}

/// Hero powers aimed at a friendly minion in the shop whose Start of Combat acts on it, with the
/// enchantment that marks that minion in the log. The engine keeps the target's entity id in the
/// power's counter (Teron Gorefiend: destroy it, then resummon a copy).
const AIMED: [(&str, &str); 1] = [("BG25_HERO_103p", "BG25_HERO_103pe")];

/// What lasts this game or waits for the next turn without a number of its own (game.PLAYER_EFFECTS).
pub const LASTING: [&str; 6] =
    ["BG34_689", "BG34_Treasure_608", "BG34_Treasure_609", "BG34_Treasure_620", "BG34_Treasure_900", "BG34_Treasure_917"];
/// The Darkmoon Prizes that last.
pub const PRIZES: [&str; 4] = ["BGS_Treasures_022", "BGS_Treasures_023", "BGS_Treasures_029", "BGS_Treasures_033"];
/// Ethereal Evidence, which the Reward it changed into hides, and Timewarped Big Winner!, which asks again.
const EVIDENCE: &str = "BG24_Reward_363";
pub const WINNER: &str = "BG34_Treasure_606";
/// The Tavern spells of the next fight ("Start of Combat: ..."), as often as they were cast.
const NEXT_FIGHT: [&str; 3] = ["BG28_573", "BG31_889", "BG34_889"];
/// What is due at the start of the next turn: Overconfidence, as often as it was cast; Time Management, one for all.
pub const NEXT_TURN: [&str; 2] = ["BG28_884", "BG31_881"];
/// Big Brann Play: Battlecries trigger that often more this turn.
pub const BRANN: &str = "BGS_Treasures_030";
/// A Timewarped Wisdomball was played this turn.
pub const WISDOMBALL: &str = "BG37_Giant_887";
/// The Refreshes its copy still makes helpful.
pub const KNOCKOFF: &str = "BG30_802";
/// Stone Age Slab: its Activate is on until the next minion is bought.
pub const SLAB: &str = "BG34_950";
/// The mark of a Winner's Bread on its minion, with what a won fight adds.
const BREAD: (&str, &str) = ("BG36_883", "BG36_883e");
/// The enchantments whose keyword leaves the minion at the start of the next turn: Temple Keeper's six, the
/// Faceless Necromancer's, the Invocations', Reborn Rites'.
const UNTIL_NEXT_TURN: [(&str, Kw); 12] = [
    ("BG37_312e", Kw::WINDFURY),
    ("BG37_312e2", Kw::REBORN),
    ("BG37_312e3", Kw::TAUNT),
    ("BG37_312e4", Kw::RESILIENT),
    ("BG37_312e5", Kw::VENOMOUS),
    ("BG37_312e6", Kw::DIVINE_SHIELD),
    ("BG37_512e2", Kw::REBORN),
    ("BG37_890e", Kw::DIVINE_SHIELD),
    ("BG37_891e", Kw::TAUNT),
    ("BG37_892e", Kw::REBORN),
    ("BG37_893e", Kw::WINDFURY),
    ("TB_BaconShop_HP_024e2", Kw::REBORN),
];
/// "The first time you buy a card each turn, get an extra copy": its number, when there is one, says that it was.
const DOUBLE: &str = "BG28_Reward_506";
/// The marks of stats a minion has until the next turn: a Soul Swap's (Attack alone), a Haunted Carapace's.
const LENT: [(&str, bool); 2] = [("BG20_HERO_201p2e2", false), ("BG33_112e", true)];

/// The enchantment of a card locked in hand; its number is the turns left.
pub const LOCK: &str = "TB_BaconShop_HP_068e3";
/// The one of what a Timewarped Scroll has become: it turns into another card each turn.
pub const EVOLVING: &str = "BG34_Treasure_610e";

/// The enchantment of the hats Dancin' Deryl's power gave.
const HAT: &str = "TB_BaconShop_HP_042e";

/// Search the counter that makes the card show the logged numbers (`data`). The engine's `shown`
/// follows the card text, the log the card's own slots, which can differ (Sky Admiral Rogers logs
/// only the Gold left, Colossus the bonus and then the damage): first a counter that shows every
/// nonzero logged number and no other, in order or not (5 left of 5 is logged [5, 0, 5]: in order alone,
/// that was the counter showing 0 left); then in order; then one whose numbers are all logged; then one
/// that shows every nonzero logged number; then one that shows the logged number in each slot that the
/// counter changes (Timewarped Painter shows its Tier 3 where the log has how often it improved); then in the first of those alone (Timewarped Kil'jaeden logs what
/// it gives and what it gave the turn before). "(3 times per turn.)" logs [left, 3]: there the first number alone
/// says it. Before all of that: what a text counts down ("(5 left!)", "3 times
/// per turn") is the first number of its log ([40, 40]: 40 of 40 left, [0, 40]: none). `set` puts the value tried where the card keeps it (its counter,
/// or a Mission's progress). None: no value does, or the card shows nothing that changes.
fn counter_for(g: &mut Game, p: usize, x: &Minion, data: &[i32], set: fn(&mut Minion, i32)) -> Option<i32> {
    let s = script(x.card)?;
    let f = s.shown?;
    let logged: Vec<i32> = data.iter().copied().filter(|d| *d != 0).collect();
    // Every number of `a` in `b`, each used once.
    let within = |a: &[i32], b: &[i32]| {
        let mut used = 0u64;
        a.iter().all(|v| (0..b.len()).find(|&i| b[i] == *v && used >> i & 1 == 0).map(|i| used |= 1 << i).is_some())
    };
    let mut m = x.clone();
    g.with_recruit(p, |c| {
        let mut show = |k: i32| {
            set(&mut m, k);
            f(c, &Shown { side: 0, card: m.card, golden: m.golden, minion: Some(&m), data: 0 })
        };
        let (none, one) = (show(0), show(1));
        let moves: Vec<usize> = (0..none.len().min(data.len())).filter(|&i| one.get(i) != Some(&none[i])).collect();
        let in_order = |v: &[i32]| v.iter().zip(data).all(|(a, b)| a == b) && v.len().min(data.len()) > 0;
        let turn_uses = s.has_flag(flag::TURN_USES);
        let left = moves.first().copied().filter(|_| moves.len() == 1 && (turn_uses || db().get(x.card).counts_down));
        // A card whose numbers no counter changes needs one look.
        let fixed = [1, 2, 3, 4, 5, 7, 11, 60, 500, 1999, 2000].iter().all(|&k| show(k) == none);
        // The first counter each way of reading them allows; the ways in order of preference.
        let mut first = [None; 6];
        for k in 0..=if fixed { 0 } else { 2000 } {
            let v = show(k);
            if v.is_empty() {
                continue;
            }
            let (order, all) = (in_order(&v), within(&logged, &v));
            if left.is_some_and(|i| v.get(i) == data.first()) || order && all {
                return Some(k);
            }
            // The full count comes first in the log: 7 Gold left of 7 is logged [7, 0, 4, 4], not none left.
            let only = within(&v, data) && !moves.iter().any(|&i| v[i] == 0 && none[i] != 0 && data[0] == none[i]);
            let ways = [all && only, order, only, all, !moves.is_empty() && moves.iter().all(|&i| v.get(i) == data.get(i)), moves.first().is_some_and(|&i| v.get(i) == data.get(i))];
            for (f, _) in first.iter_mut().zip(ways).filter(|(f, ok)| f.is_none() && *ok) {
                *f = Some(k);
            }
        }
        if turn_uses { None } else { first.into_iter().flatten().next() }
    })
}

/// Cards whose numbers are their printed ones times (1 + a count the player keeps): each copy in sight
/// tells the count. The log has no tag for the Ballers' and this turn's Tavern spells (Ambitious Recruit
/// gave +84/+84 and was read as +6/+6, 2026-12-24), and an opponent's board comes without its tags.
type Count = fn(&mut PlayerStats) -> &mut i32;
const COUNTED: [(&str, Count); 12] = [
    ("BG36_202", |s| &mut s.lobster_bonus),
    ("BG31_816", |s| &mut s.baller_bonus),
    ("BG31_818", |s| &mut s.baller_bonus),
    ("BG36_181", |s| &mut s.baller_bonus),
    ("BG37_864", |s| &mut s.tavern_spells_cast_turn),
    ("BG34_Giant_205", |s| &mut s.tavern_spells_cast_turn),
    ("BG37_330", |s| &mut s.tavern_spells_cast),
    ("BG37_014", |s| &mut s.elementals_played),
    ("BG36_344", |s| &mut s.golden_played),
    ("BG37_Giant_528", |s| &mut s.cards_discarded),
    ("BG37_049", |s| &mut s.cards_discarded),
    ("BG34_Giant_206", |s| &mut s.battlecries_triggered),
];

fn counted(g: &mut Game, p: usize, card: CardId, golden: bool, data: &[i32]) {
    let normal = db().normal_of(card);
    let Some((_, count)) = COUNTED.iter().find(|(k, _)| db().find(k) == Some(normal)) else { return };
    // A golden card prints its own (Land Upheaver's are the normal ones).
    let printed = db().get(card).nums.iter().copied().max().unwrap_or(0) * if golden && card == normal { 2 } else { 1 };
    let shows = data.iter().copied().max().unwrap_or(0);
    if printed > 0 && shows % printed == 0 {
        let n = count(&mut g.players[p].stats);
        *n = (*n).max(shows / printed - 1);
    }
}

/// Of the `unmatched` cards, drop those on player `p`'s board that show the logged numbers now that the
/// whole board is there (Dauntless Adventurer counts its keywords).
pub fn recheck(g: &mut Game, p: usize, ms: &[MinionIn], unmatched: &mut Vec<String>) {
    unmatched.retain(|name| {
        let m = ms.iter().find(|m| m.card == *name);
        let x = g.players[p].board.iter().find(|x| db().get(x.card).id == *name).cloned();
        let (Some(m), Some(x)) = (m, x) else { return true };
        let Some(f) = script(x.card).and_then(|s| s.shown) else { return true };
        let v = g.with_recruit(p, |c| f(c, &Shown { side: 0, card: x.card, golden: x.golden, minion: Some(&x), data: 0 }));
        v.is_empty() || m.data.iter().any(|d| *d != 0 && !v.contains(d))
    });
}

/// How far a Reward or a trinket got: its level, its count or its uses this turn, whichever makes the first number
/// it shows that changes with it the logged one. Nothing logged is none left of this turn's uses.
fn held_counter(g: &mut Game, p: usize, card: CardId, logged: Option<i32>) {
    let Some(f) = script(card).and_then(|s| s.shown) else { return };
    let set: [fn(&mut hsbg_engine::engine::Ctx, CardId, i32); 3] = [
        |c, card, k| {
            let uses = &mut c.g.players[c.owner[0].unwrap()].turn_data;
            uses.retain(|x| x.0 != card);
            uses.push((card, k));
        },
        |c, card, k| {
            let levels = &mut c.g.players[c.owner[0].unwrap()].levels;
            levels.retain(|x| x.0 != card);
            levels.push((card, k));
        },
        |c, card, k| c.set_card_data(0, card, k),
    ];
    g.with_recruit(p, |c| {
        for set in set.into_iter().take(if logged.is_some() { 3 } else { 1 }) {
            let mut show = |k: i32| {
                set(c, card, k);
                f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 })
            };
            let (none, one) = (show(0), show(1));
            if let Some(i) = (0..none.len().min(one.len())).find(|&i| none[i] != one[i])
                && (0..=60).any(|k| show(k).get(i) == Some(&logged.unwrap_or(0)))
            {
                return;
            }
            set(c, card, 0);
        }
    });
}

/// Where a power keeps what its text counts: its counter, its uses this game, or the player's data of the card.
const POWER_KEEPS: [fn(&mut hsbg_engine::engine::Ctx, CardId, i32); 3] = [
    |c, card, k| with_power(c, card, |h| h.counter = k),
    |c, card, k| with_power(c, card, |h| h.uses_game = k as u32),
    |c, card, k| c.set_card_data(0, card, k),
];

/// Set what player `p`'s power `card` counts so that it shows the logged numbers (`data`): each in its slot
/// (Ozumat's Tentacle is 2/2 and grows with each minion sold), or the first one alone where the log has only what is left and the text its other numbers too
/// ("After you buy 20 Tiers' worth of cards ... (17 left!)" logs [17]). Left at 0 when nothing shows them.
fn power_counter(g: &mut Game, p: usize, card: CardId, data: &[i32]) {
    let Some(f) = script(card).and_then(|s| s.shown) else { return };
    g.with_recruit(p, |c| {
        for set in POWER_KEEPS {
            let mut show = |k: i32| {
                set(c, card, k);
                f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 })
            };
            let (none, one) = (show(0), show(1));
            if let Some(first) = (0..none.len().min(one.len())).find(|&i| none[i] != one[i]) {
                let whole = |v: &[i32]| data.iter().enumerate().all(|(i, d)| *d == 0 || v.get(i) == Some(d));
                if (0..=2000).any(|k| whole(&show(k))) || (0..=2000).any(|k| show(k).get(first) == data.first()) {
                    return;
                }
            }
            set(c, card, 0);
        }
    });
}

/// Whether the text of player `p`'s power says how often it was used this game (Zephrys, Putricide).
pub fn shows_uses(g: &mut Game, p: usize, card: CardId) -> bool {
    let Some(f) = script(card).and_then(|s| s.shown) else { return false };
    let was = g.players[p].power_of_mut(card).map_or(0, |h| h.uses_game);
    g.with_recruit(p, |c| {
        let mut show = |k: i32| {
            POWER_KEEPS[1](c, card, k);
            f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 })
        };
        let differ = show(0) != show(1);
        show(was as i32);
        differ
    })
}

/// Enchantments that are "At the end of your turn, gain +a/+h" with their sum so far as numbers, and
/// the spell that gives them.
pub const GAINS: [(&str, &str); 2] = [("BG37_311e", "BG37_311"), ("BG28_814e", "BG28_814")];

/// The cards whose gift of Attack the enchantment `e` is: its own, and the Chromadrakes that share one. None for the mark
/// of a gain at the end of turns: what that gave has an enchantment of its own.
fn givers(e: &str) -> Vec<CardId> {
    let own = e.trim_end_matches(|c: char| c.is_ascii_digit()).strip_suffix('e').map(|c| c.trim_end_matches('_'));
    let of = if e == "BG34_637e" { vec!["BG34_636t", "BG34_637t"] } else if GAINS.iter().any(|g| g.0 == e) { vec![] } else { own.into_iter().collect() };
    of.into_iter().filter_map(|c| db().find(c)).collect()
}

/// The minion `m` describes, for player `p`'s `place` (Board also for one summoned in combat).
pub fn build_minion(g: &mut Game, p: usize, m: &MinionIn, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Minion> {
    let card = find_whole(&m.card, unknown)?;
    let part = |i: usize| m.parts.get(i).and_then(|&n| db().iter().find(|d| d.dbf as i32 == n)).map(|d| db().id(&d.id));
    let mut x = g.with_recruit(p, |c| match (part(0), part(1)) {
        (Some(second), Some(base)) => creation(c, 0, base, second),
        _ => c.new_minion(0, card),
    });
    x.activations = m.used;
    for c in m.echo.iter().filter_map(|c| db().find(c)) {
        x.attach(c, 0);
    }
    for (i, e) in m.ench.iter().enumerate() {
        for c in givers(e) {
            x.gives(c);
        }
        if let Some(a) = attachment(e) {
            let n = (m.ench_data.get(i).copied().unwrap_or(0), m.ench_data2.get(i).copied().unwrap_or(0));
            let copies = if db().get(a).kind == CardKind::DarkGift {
                // A gift can mark its minion with several enchantments ("...t64te" and "...t64te2"): it is there
                // as often as one of them is.
                let (seen, has) = (m.ench[..=i].iter().filter(|o| *o == e).count(), x.attached.iter().filter(|o| **o == a).count());
                seen.saturating_sub(has)
            } else {
                stacked(a, n.0, n.1, m.ench_n.get(i).copied().unwrap_or(0))
            };
            for _ in 0..most(copies as i64, e, unmatched) {
                x.attach(a, 0);
            }
            // Replication, Affinity: every 2 turns, and the log says how many are left.
            if matches!(db().get(a).id.as_str(), "BG36_MidGameEffect_000t18" | "BG36_MidGameEffect_000t82") {
                x.cycle = u32::from(n.0 == 1);
            }
            if db().get(a).id == "BG36_MidGameEffect_000t22" {
                x.races = Races::ALL; // Amalgamation: the log's minion has its card's types only
            }
            if db().get(a).id == "BG36_MidGameEffect_000t14" {
                x.triple_reward = false; // Gilding
            }
        }
        // Incubation: the turns until it doubles the minion's stats.
        if let ("BG36_MidGameEffect_000t4e2", Some(&left @ 1..)) = (e.as_str(), m.ench_data.get(i)) {
            let script = db().id("BG36_MidGameEffect_000t4");
            g.players[p].scheduled.push(Scheduled { turns_left: left as u32, script, target: x.eid, a: 0, b: 0, if_won: false });
        }
        let bought = upgrades(e, m.ench_data.get(i).copied().unwrap_or(0));
        for &a in &bought[..most(bought.len() as i64, e, unmatched)] {
            x.attach(a, 0);
        }
        if let Some(a) = GAINS.iter().find(|(k, _)| *k == e.as_str()).and_then(|(_, c)| db().find(c)) {
            let n = |v: &[i32]| v.get(i).copied().unwrap_or(0);
            x.attach(a, gain_data(n(&m.ench_data), n(&m.ench_data2)));
        }
        // "Deathrattle: Summon a (Golden) Timewarped Nightmare", given by one: the game marks it with the
        // enchantment of Recurring Nightmare, which is not in the pool now.
        if let Some(golden) = ["BG26_055e", "BG26_055_Ge"].iter().position(|k| *k == e.as_str()) {
            if let Some(card) = db().find(["BG37_Giant_822", "BG37_Giant_822_G"][golden]) {
                x.summon_dr.push(SummonDr { card, n: 1, ..Default::default() });
            }
        }
    }
    // A Growing Ooze shows what discarding it gives now; the player counts the ones discarded before it.
    if m.card == "BG36_305" && let Some(&a) = m.data.first() {
        let st = &mut g.players[p].stats;
        st.growing_ooze_bonus = st.growing_ooze_bonus.max(a / 2 - 1);
    }
    // "At the end of every 2 turns ... (1 turn left!)".
    if m.card == "BG26_HERO_104_Buddy" {
        x.cycle = u32::from(m.data.first() == Some(&1));
    }
    // The deaths of Timewarped Boars are counted by the player: how many more it takes.
    if let ("BG34_Giant_201", Some(&left @ 1..=3)) = (m.card.trim_end_matches("_G"), m.data.first()) {
        g.with_recruit(p, |c| c.set_card_data(0, db().id("BG34_Giant_201"), 3 - left));
    }
    // A Lovesick Balladist shows what it gives now: +2 Health and as much for each Gold spent this turn.
    if m.card.starts_with("BG26_814") && let Some(&h) = m.data.get(1) {
        g.players[p].stats.gold_spent_turn = (h / 2 - 1).max(0);
    }
    if m.card == "BG33_890t" {
        // Magicfin Apprentice: its first number is the spell it was taught, by the client's card number.
        let taught = m.data.first().and_then(|&n| db().iter().find(|d| d.dbf as i32 == n));
        x.counter = taught.map_or(0, |d| db().id(&d.id).0 as i32 + 1);
    } else if let ("BG35_602" | "BG35_602_G", Some(had)) = (m.card.as_str(), m.data.first()) {
        // Deep-Diving Behemoth: [what was added so far, what it gives now].
        x.counter = had / db().num(db().id("BG35_602"), 0).max(1);
    } else if !m.data.is_empty() {
        let progress = |g: &mut Game, x: &mut Minion| {
            let k = counter_for(g, p, x, &m.data, |m, k| m.mission_progress = k)?;
            x.mission_progress = k;
            x.mission_done = k >= g.with_recruit(p, |c| c.mission_goal_of(x.card));
            Some(k)
        };
        // A Mission that shows nothing: the log has what is left of it, 0 once its reward was given.
        let left = |g: &mut Game, x: &mut Minion| {
            let goal = g.with_recruit(p, |c| c.mission_goal_of(x.card));
            x.mission_progress = (goal - m.data[0]).clamp(0, goal);
            // A Patron Gatherer says whether the warband is full now; the buff it wears, that it is done (it
            // was logged [1, 2, 1, 0] again after the seventh minion was sold). A Golden one starts anew, still
            // in the buffs of its parts. The Missions for 6 Attack have a mark of their own.
            x.mission_done = match m.card.as_str() {
                "BG37_400" => m.ench.iter().any(|e| e.starts_with("BG37_400e")),
                "BG35_814" | "BG35_814_G" => m.data.get(1) == Some(&1),
                "BG37_314" | "BG37_314_G" => m.data.get(2) == Some(&1),
                _ => m.data[0] <= 0,
            };
        };
        counted(g, p, card, m.golden || x.golden, &m.data);
        // A Mission's numbers move with its progress: nothing left is a done one, not one that has all before it.
        let mission = db().get(x.card).mission && {
            let mut show = |k: i32| {
                let mut y = x.clone();
                y.mission_progress = k;
                let f = script(y.card).and_then(|s| s.shown);
                f.map(|f| g.with_recruit(p, |c| f(c, &Shown { side: 0, card: y.card, golden: y.golden, minion: Some(&y), data: 0 })))
            };
            show(0) != show(1)
        };
        let counter = if db().get(x.card).mission { None } else { counter_for(g, p, &x, &m.data, |m, k| m.counter = k) };
        match counter {
            Some(k) => x.counter = k,
            None if mission && progress(g, &mut x).is_some() => {}
            None if db().get(x.card).mission => left(g, &mut x),
            None if script(x.card).is_some_and(|s| s.shown.is_some()) && !unmatched.contains(&m.card) => {
                unmatched.push(m.card.clone())
            }
            None => {}
        }
    }
    // The logged stats include the player's "this game" bonuses (its Dark Gifts' too): applied.
    apply_bonuses_at(&g.players[p], place, &mut x);
    x.atk = m.atk;
    x.hp = m.hp;
    x.max_hp = m.max_hp.unwrap_or(m.hp).max(m.hp);
    x.golden = m.golden || x.golden;
    if (1..=7).contains(&m.tier) {
        x.tier = m.tier;
    }
    let mut kw = x.kw;
    for (name, flag) in LOGGED {
        kw = Kw(kw.0 & !flag.0);
        if m.kw.get(name).copied().unwrap_or(0) > 0 {
            kw = Kw(kw.0 | flag.0);
        }
    }
    if m.kw.get("WINDFURY").copied().unwrap_or(0) >= 3 {
        kw = Kw((kw.0 & !Kw::WINDFURY.0) | Kw::MEGA_WINDFURY.0);
    }
    x.kw = kw;
    let leaves = UNTIL_NEXT_TURN.iter().filter(|(e, _)| m.ench.iter().any(|x| x == e)).fold(0, |k, (_, f)| k | f.0);
    let lent = |v: &[i32], hp: bool| {
        m.ench.iter().zip(v).filter(|(e, _)| LENT.iter().any(|(k, both)| k == e && (*both || !hp))).map(|(_, n)| *n).sum()
    };
    (x.temp_atk, x.temp_hp) = (lent(&m.ench_data, false), lent(&m.ench_data2, true));
    x.temp_kw = Kw(leaves & kw.0 & !db().get(x.card).kw.0);
    // The tag counts the hits a Divine Shield still takes (Toreth's Blessing: 3).
    let hits = m.kw.get("DIVINE_SHIELD").map_or(0, |&n| n.clamp(0, 255) as u8);
    x.shield_hits = if kw.0 & Kw::DIVINE_SHIELD.0 != 0 { x.shield_hits.max(hits).max(1) } else { 0 };
    x.shield_max = x.shield_max.max(x.shield_hits);
    Some(x)
}

/// Tomb Turning's mark: the Undead dies when all of its play is done.
pub const DOOMED: &str = "BG34_888e";

/// A hand or Tavern card. None: the engine does not have it.
pub fn item_of(g: &mut Game, p: usize, v: &serde_json::Value, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Item> {
    let card = v["card"].as_str().unwrap_or("");
    if let Some(c) = no_card(card) {
        return Some(Item::spell(c));
    }
    if v["spell"].as_bool().unwrap_or(false) {
        let c = find_whole(card, unknown)?;
        return matches!(db().get(c).kind, CardKind::Spell | CardKind::TavernSpell)
            .then(|| Item::Spell { card: c, data: hsbg_engine::content::own_number(c, v["data"].as_i64().unwrap_or(0) as i32) });
    }
    let m: MinionIn = serde_json::from_value(v.clone()).ok()?;
    build_minion(g, p, &m, place, unknown, unmatched).map(Item::Minion)
}

/// What holds a card in hand: until its Tier is reached (Ambassador Faelin); until that much Gold is spent, its number
/// (Thorim's minion, what the Eternal Dawn bought at the Timewarp); for its number of turns (Void Energy).
const HELD_TIER: &str = "BG22_HERO_201pe";
const HELD_GOLD: &str = "BG27_HERO_801p2e";
const HELD_TURNS: &str = "BG36_HERO_101pe";
pub const DAWN: &str = "BG37_HERO_301p";

/// A card in hand, with what holds it there; `power_data`: of its player's powers.
pub fn held(g: &mut Game, p: usize, v: &serde_json::Value, power_data: &BTreeMap<String, Vec<i32>>, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<HandCard> {
    let item = item_of(g, p, v, Place::Hand, unknown, unmatched)?;
    let hid = match &item {
        Item::Minion(m) => m.eid,
        Item::Spell { .. } => g.alloc_eid(),
    };
    let mut h = HandCard {
        hid, item, locked: 0, link: 0, group: 0, group_left: 0, temporary: false, src: 0, combined: false, held: false, held_gold: 0, evolves: false,
    };
    // Chained: for the turns its lock says (Seek Time, Imprison), else until next turn. Not a
    // card that is never played (Locked Chest): the engine knows those.
    let never = script(h.item.card()).is_some_and(|s| s.has_flag(flag::UNPLAYABLE));
    let marked = |id: &str| v["ench"].as_array().and_then(|e| e.iter().position(|x| x == id));
    let lock = marked(LOCK).map(|i| v["ench_data"][i].as_u64().unwrap_or(1).clamp(1, 9) as u8);
    h.evolves = marked(EVOLVING).is_some();
    h.locked = lock.unwrap_or(u8::from(!never && v["locked"].as_u64().unwrap_or(0) > 0));
    if h.locked > 0 && lock.is_none() {
        let n = |i: usize| v["ench_data"][i].as_i64().unwrap_or(0) as i32;
        if let Some(i) = marked(HELD_TURNS) {
            h.locked = n(i).clamp(1, 9) as u8;
        } else if marked(HELD_TIER).is_some() {
            h.held = true;
        } else if let Some(left) = marked(HELD_GOLD).map(n).or_else(|| power_data.get(DAWN).map(|d| d[0])) {
            (h.held, h.held_gold) = (true, left.max(1)); // a spell's enchantment is not in the snapshot
        }
    }
    h.group = v["linked"].as_u64().unwrap_or(0) as u32;
    h.group_left = if h.group == 0 { 0 } else { v["plays"].as_u64().unwrap_or(1) as u8 };
    // Spellcraft spells are gone by the next turn.
    h.temporary = db().get(h.item.card()).spellcraft_spell;
    // Tomb Turning's Undead dies if played this turn.
    if marked(DOOMED).is_some() && let Item::Minion(m) = &mut h.item {
        m.doomed_turn = g.turn;
    }
    Some(h)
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

pub fn set_side(g: &mut Game, p: usize, s: &SideIn, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) {
    if !s.hero.is_empty() {
        // One the engine lacks (a skin's odd id) changes nothing: the powers come with the side.
        if let Some(h) = db().find(&s.hero) {
            g.players[p].hero = Some(h);
        }
    }
    // (Of three the last has acted: `game.ONCE`.)
    for (slot, hp) in s.powers.iter().take(N_POWERS).enumerate() {
        let (id, choice) = chosen_power(hp);
        if let Some(c) = find(id, unknown) {
            g.players[p].set_hero_power(slot, c);
            if let Some(h) = g.players[p].power_of_mut(c).filter(|_| choice != 0) {
                h.counter = choice;
            }
            if let Some(path) = db().find(hp).filter(|_| hp.starts_with(FLIGHT.1))
                && let Some(h) = g.players[p].power_of_mut(c)
            {
                h.memory = vec![path];
                h.counter = s.power_data.get(hp).and_then(|d| d.first()).copied().unwrap_or(1);
            }
            if let Some(h) = g.players[p].power_of_mut(c).filter(|_| s.power_memory.contains_key(hp)) {
                h.memory = s.power_memory[hp].iter().filter_map(|k| db().find(k)).map(|k| db().normal_of(k)).collect();
            }
            let set = POWER_DATA.iter().find(|(k, _)| *k == id).map(|(_, f)| f);
            if let (Some(f), Some(d)) = (set, s.power_data.get(hp).filter(|d| !d.is_empty())) {
                g.with_recruit(p, |x| f(x, c, d));
            } else if let Some(d) = s.power_data.get(hp).filter(|_| hp == id && AIMED.iter().all(|(k, _)| *k != id)) {
                power_counter(g, p, c, d);
            }
        }
    }
    g.players[p].tier = s.tier.clamp(1, 7);
    for x in &s.extras {
        if let Some(c) = find(x, unknown) {
            match db().get(c).kind {
                CardKind::TrinketLesser | CardKind::TrinketGreater => g.players[p].trinkets.push(c),
                CardKind::QuestReward => g.players[p].rewards.push(c),
                _ => {}
            }
            if x == DOUBLE && s.extra_data.contains_key(x) {
                g.with_recruit(p, |r| r.set_card_data(0, c, 1));
            } else {
                let d = s.extra_data.get(x).filter(|d| !d.is_empty());
                match (HELD_DATA.iter().find(|(k, _)| k == x), d) {
                    (Some((_, f)), Some(d)) => g.with_recruit(p, |r| f(r, c, d)),
                    (Some(_), None) => {}
                    (None, _) => held_counter(g, p, c, d.map(|d| d[0])),
                }
            }
        }
    }
    for x in &s.secrets {
        if let Some(c) = find(x, unknown) {
            g.players[p].secrets.push(c);
        }
    }
    for q in &s.quests {
        if let (Some(card), Some(reward)) = (find(&q.card, unknown), find(&q.reward, unknown)) {
            let types = q.types.iter().fold(0, |a, t| a | Races::from_name(t).0);
            g.players[p].quests.push(QuestState { card, reward, progress: q.progress, goal: q.goal.max(1), data: types.into(), reward_data: 0 });
        }
    }
    if let Some((card, atk, hp)) = &s.deity {
        if let Some(c) = find(card, unknown) {
            g.players[p].deity = Some(DeityState { card: c, atk: *atk, hp: *hp, golden: false, reborn: false });
        }
    }
    if let Some(h) = s.health {
        g.players[p].health = h.max(1);
    }
    g.players[p].armor = s.armor.max(0);
    // "This game" counters (taverncompass Tracker._player_counters): log tag -> engine field.
    let tag = |k: &str| s.player.get(k).copied().unwrap_or(0).max(0);
    let st = &mut g.players[p].stats;
    // The extra a Blood Gem gives over its +1/+1 (it starts at 0 in the log and goes up by one).
    st.gem_atk = tag("BACON_BLOODGEMBUFFATKVALUE");
    st.gem_hp = tag("BACON_BLOODGEMBUFFHEALTHVALUE");
    st.spells_cast = tag("NUM_SPELLS_PLAYED_THIS_GAME");
    st.tavern_spells_cast = tag("3088");
    st.battlecries_triggered = tag("3873");
    st.deathrattles_triggered = tag("4639");
    st.elementals_played = tag("2878");
    // How far a power that counts to a number is, when neither its card nor the log says: the whole game's count is
    // the player's (Chenvaala's upgrade got cheaper at every third Elemental of a logged game, 2026-12-30).
    let elementals = st.elementals_played;
    for (power, sofar, every) in [("TB_BaconShop_HP_088", elementals, 3), ("BG22_HERO_200p", tag(DEATHS), 9)] {
        if let Some(h) = db().find(power).and_then(|c| g.players[p].power_of_mut(c)) {
            h.counter = sofar % every;
        }
    }
    let st = &mut g.players[p].stats;
    st.golden_played = tag("4799");
    st.cards_discarded = tag("4768");
    st.magnetized = tag("3670");
    st.volumizer_atk = tag("4468");
    st.volumizer_hp = tag("4469");
    st.spell_atk = tag("TAVERN_SPELL_ATTACK_INCREASE");
    st.spell_hp = tag("TAVERN_SPELL_HEALTH_INCREASE");
    st.automatons_summoned = tag("AUTOMATONS");
    st.undead_atk = tag("UNDEAD_ATK");
    st.undead_hp = tag("UNDEAD_HP");
    let beasts = (tag("BEAST_ATK"), tag("BEAST_HP"));
    if beasts != (0, 0) {
        st.race_bonus.push((Races::BEAST.0, beasts.0, beasts.1));
    }
    (st.tavern_atk, st.tavern_hp) = (tag("TAVERN_ATK"), tag("TAVERN_HP"));
    (st.tavern_tier_max, st.tavern_tier_atk, st.tavern_tier_hp) = (3, tag("TAVERN3_ATK"), tag("TAVERN3_HP"));
    (st.tavern_elemental_atk, st.tavern_elemental_hp) = (tag("ELEMENTAL_ATK"), tag("ELEMENTAL_HP"));
    (st.baller_bonus, st.growing_ooze_bonus) = (tag("BALLERS"), tag("OOZES"));
    st.spell_discount_next = tag("SPELL_OFF");
    st.damage_taken_total = tag("1853");
    st.minions_played_turn = tag("NUM_MINIONS_PLAYED_THIS_TURN");
    st.spells_cast_turn = tag("430");
    st.battlecries_turn = tag("3236");
    st.tavern_spells_cast_turn = tag("5088");
    st.elementals_played_turn = tag("ELEMENTALS_TURN");
    st.combat_cards = tag("COMBAT_CARDS");
    (st.beetle_atk, st.beetle_hp) = (tag("BEETLE_ATK"), tag("BEETLE_HP"));
    (st.eternal_knight_deaths, st.knight_bonus) = (tag("KNIGHTS"), tag("KNIGHT_BONUS"));
    st.tavern_race = Races::NAMES
        .iter()
        .chain(&["ALL"])
        .map(|r| (Races::from_name(r).0, tag(&format!("{r}_TAVERN_ATK")), tag(&format!("{r}_TAVERN_HP"))))
        .filter(|x| (x.1, x.2) != (0, 0))
        .collect();
    // Strategic Edge shows the Tier it Discovers: 1 and one more for each minion bought this turn.
    if let Some(d) = s.power_data.get("BG37_HERO_300p").and_then(|d| d.first()) {
        st.minions_bought_turn = (d - 1).max(0);
    }
    let pl = &mut g.players[p];
    // For the Horde! logs [minions left to buy, what the Tavern's have].
    if let Some(&n) = s.power_data.get("BG20_HERO_102p").and_then(|d| d.get(1)) {
        (pl.stats.tavern_atk, pl.stats.tavern_hp) = (pl.stats.tavern_atk + n, pl.stats.tavern_hp + n);
        pl.counters.push((db().id("BG20_HERO_102p"), n));
    }
    pl.next_battlecry_discount = tag("BATTLECRY_OFF");
    pl.chronum_saved = tag("BACON_BLACK_MARKET_EXTRA_CHRONUM");
    pl.fodder_queue = ["FODDER", "FODDER2", "FODDER3"].iter().map(|k| tag(k) as u8).collect();
    while pl.fodder_queue.last() == Some(&0) {
        pl.fodder_queue.pop();
    }
    if tag(BRANN) > 0 {
        pl.turn_data.push((db().id(BRANN), tag(BRANN)));
    }
    pl.counters.extend((tag(KNOCKOFF) > 0).then(|| (db().id(KNOCKOFF), tag(KNOCKOFF))));
    if tag(WISDOMBALL) > 0 {
        pl.counters.push((db().id(WISDOMBALL), g.turn as i32));
    }
    if tag("TURN_TAVERN") > 0 {
        pl.turn_data.push((db().id("BG32_873"), tag("TURN_TAVERN")));
        pl.tavern_turn_health = tag("TURN_TAVERN");
    }
    if tag("CARAPACE_ATK") > 0 { // the minions there have it in their stats, those to come have not
        pl.turn_data.push((db().id("BG33_112"), carapace(tag("CARAPACE_ATK"), tag("CARAPACE_HP"))));
    }
    (pl.stats.refresh_atk, pl.stats.refresh_hp) = (tag("REFRESH_ATK"), tag("REFRESH_HP"));
    let mut lasts = |id: &str, stacks: i32| {
        if let Some(card) = db().find(id).filter(|_| stacks > 0) {
            pl.effects.push(PlayerEffect { card, stacks });
        }
    };
    LASTING.iter().chain(&PRIZES).chain(&NEXT_FIGHT).for_each(|id| lasts(id, tag(id)));
    lasts("BG33_112", tag("CARAPACE_ATK").min(1));
    lasts("BG34_444", i32::from(tag("REFRESH_ATK") > 0)); // Easterly Winds, whose script gives the sum
    let due = |id: &str, a, b| Scheduled { turns_left: 1, script: db().id(id), target: 0, a, b, if_won: false };
    pl.scheduled.extend((0..most(tag(NEXT_TURN[0]).into(), NEXT_TURN[0], unmatched)).map(|_| due(NEXT_TURN[0], 0, 0)));
    // None while it asks, when this turn is not counted yet (`recruit::build`).
    let again = if tag("WINNER_TURNS") > 0 { tag("WINNER_TURNS") as u32 } else { 4 };
    pl.scheduled.extend((0..most(tag(WINNER).into(), WINNER, unmatched)).map(|_| Scheduled { turns_left: again, ..due(WINNER, 0, 0) }));
    let evidence = db().id(EVIDENCE);
    if tag(EVIDENCE) > 0 && !pl.rewards.contains(&evidence) {
        let now = pl.rewards.first().map(|r| (evidence, r.0 as i32 + 1));
        pl.counters.extend(now);
        pl.rewards.push(evidence);
    }
    if tag("TIME_ATK") > 0 || tag("TIME_HP") > 0 {
        pl.scheduled.push(due(NEXT_TURN[1], tag("TIME_ATK"), tag("TIME_HP"))); // what it gives each of the two times
    }
    let mut built: Vec<(&MinionIn, Minion)> = s
        .minions
        .iter()
        .filter_map(|m| build_minion(g, p, m, Place::Board, unknown, unmatched).map(|x| (m, x)))
        .take(7)
        .collect();
    // What the Ride-or-Dies there give is in the logged Attack.
    g.players[p].stats.riders = built.iter().map(|(_, x)| rider_of(x)).sum();
    for (m, x) in built.iter_mut() {
        apply_bonuses_at(&g.players[p], Place::Board, x);
        x.atk = m.atk;
    }
    for (power, mark) in AIMED {
        let target = built.iter().find(|(m, _)| m.ench.iter().any(|e| e == mark)).map(|(_, x)| x.eid);
        if let (Some(c), Some(eid)) = (db().find(power), target) {
            if let Some(h) = g.players[p].power_of_mut(c) {
                h.counter = eid as i32;
            }
        }
    }
    // The hats: one entry each, the minion wearing it (the log has one enchantment with their number, a Golden
    // minion that of each part).
    for (m, x) in &built {
        let hats: i64 = m.ench.iter().zip(&m.ench_data).filter(|(e, _)| *e == HAT).map(|(_, n)| i64::from(*n)).sum();
        g.players[p].hats.extend((0..most(hats, HAT, unmatched)).map(|_| x.eid));
    }
    for (m, x) in &built {
        for (i, _) in m.ench.iter().enumerate().filter(|(_, e)| *e == BREAD.1) {
            let n = |v: &[i32]| v.get(i).copied().unwrap_or(0);
            let (a, b) = (n(&m.ench_data), n(&m.ench_data2));
            g.players[p].scheduled.push(Scheduled { turns_left: 1, script: db().id(BREAD.0), target: x.eid, a, b, if_won: true });
        }
    }
    let board: Vec<Minion> = built.into_iter().map(|(_, x)| x).collect();
    if s.came.len() == board.len() {
        let mut order: Vec<usize> = (0..board.len()).collect();
        order.sort_by_key(|&i| s.came[i]);
        g.players[p].came = order.into_iter().map(|i| board[i].eid).collect();
    }
    g.players[p].board = board;
    // "Your Elementals give an extra +3/+3 this game": the log has no mark of it known to us, but each Swirler
    // on the board was played.
    let swirler = db().id("BG34_Giant_686");
    let gives: Vec<(i32, i32)> = g.players[p].board.iter().filter(|m| db().normal_of(m.card) == swirler)
        .map(|m| (db().num(m.card, 0), db().num(m.card, 1))).collect();
    for (a, h) in gives {
        g.players[p].stats.elem_give_atk += a;
        g.players[p].stats.elem_give_hp += h;
    }
    let slab = db().id(SLAB);
    let on = g.players[p].board.iter_mut().filter(|m| db().normal_of(m.card) == slab).take(tag(SLAB) as usize);
    on.for_each(|m| m.counter = 1);
    // The log's extra stats of Tavern spells are the sum; the engine adds what the board and the trinkets give
    // itself (9 of 10 logged games with an Enchanted Sentinel or a Lubber, 2026-12-25; in the tenth the tag
    // stayed one behind a Sentinel that was attached by a Discover).
    let st = &mut g.players[p].stats;
    let sum = (std::mem::take(&mut st.spell_atk), std::mem::take(&mut st.spell_hp));
    let auras = g.with_recruit(p, |c| {
        hsbg_engine::content::sync_held_trinket_auras(c, 0); // what trinkets give the Tavern
        c.spell_extra(0)
    });
    let st = &mut g.players[p].stats;
    (st.spell_atk, st.spell_hp) = (sum.0 - auras.0, sum.1 - auras.1); // below 0: a Golden Mech shows its parts' Sentinels too
    recheck(g, p, &s.minions, unmatched);
    for v in s.hand.iter().take(10) {
        // (A Spellcraft spell was gone as the turn ended.)
        if let Some(h) = held(g, p, v, &s.power_data, unknown, unmatched).filter(|h| !h.temporary) {
            g.players[p].hand.push(h);
        }
    }
    // The engine keeps a loaded minion as "owed" to the power's Start of Combat.
    for m in &s.loaded {
        if let (Some(power), Some(x)) = (find(&m.power, unknown), build_minion(g, p, m, Place::Board, unknown, unmatched)) {
            g.players[p].owed.push((power, x, true));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// The player's side with this one minion on the board, built from what the log gives.
    fn with(card: &str, data: &[i32]) -> (Game, Vec<String>) {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [{"card": card, "atk": 4, "hp": 9, "tier": 5, "data": data}]})).unwrap();
        let mut unmatched = vec![];
        set_side(&mut g, 0, &s, &mut vec![], &mut unmatched);
        (g, unmatched)
    }

    #[test]
    fn what_a_card_has_improved_by_is_read_from_its_numbers() {
        // Timewarped Painter: +9/+9 a turn, improved 8 times (its text's Tier 3 is not in the log).
        let (g, un) = with("BG34_Giant_319", &[9, 9, 8, 0]);
        assert_eq!((g.players[0].board[0].counter, un.len()), (8, 0));
        // Timewarped Sr. Scout: Tier 4 is one turn after it came.
        let (g, un) = with("BG37_Giant_895", &[4, 0, 0, 0]);
        assert_eq!((g.players[0].board[0].counter, un.len()), (1, 0));
    }

    #[test]
    fn a_count_the_log_has_no_tag_for_is_read_from_a_card_that_shows_it() {
        let (g, un) = with("BG37_864", &[84, 84, 0, 0]);
        assert_eq!((g.players[0].stats.tavern_spells_cast_turn, un.len()), (13, 0));
        let (g, un) = with("BG34_Giant_205", &[18, 18, 0, 0]);
        assert_eq!((g.players[0].stats.tavern_spells_cast_turn, un.len()), (5, 0));
        for (card, data) in [("BG31_818", [0, 4, 0, 0]), ("BG31_816_G", [8, 0, 0, 0]), ("BG36_181", [8, 8, 0, 0])] {
            let (g, un) = with(card, &data);
            assert_eq!((g.players[0].stats.baller_bonus, un.len()), (3, 0), "{card}");
        }
        // "(3 times per turn.)" logs [left, 3]: none left of the Centurion's copies, not all three.
        let (g, un) = with("BG34_PreMadeChamp_200", &[0, 3, 0, 0]);
        assert_eq!((g.players[0].board[0].counter, un.len()), (3, 0));
        let (g, _) = with("BG34_PreMadeChamp_200", &[3, 3, 0, 0]);
        assert_eq!(g.players[0].board[0].counter, 0);
        // "(7 Gold left!)" logs [left, 0, what it gives]: all 7, not none.
        for (left, spent) in [(7, 0), (4, 3), (1, 6)] {
            assert_eq!(with("BG34_PreMadeChamp_013", &[left, 0, 4, 4]).0.players[0].board[0].counter, spent);
        }
        let (g, un) = with("BG34_Giant_313", &[44, 33, 0, 0]);
        assert_eq!((g.players[0].board[0].counter, un.len()), (3, 0));
        // A golden Land Upheaver prints what the normal one does.
        let (g, un) = with("BG37_014_G", &[60, 40, 0, 0]);
        assert_eq!((g.players[0].stats.elementals_played, un.len()), (19, 0));
    }

    #[test]
    fn what_is_left_is_the_first_number_of_a_log() {
        // (card, what it shows, its counter or a Mission's progress, whether the Mission is done)
        for (card, data, n, done) in [
            ("BG37_001", [5, 5, 0, 0], 0, false),
            ("BG37_001", [4, 5, 0, 0], 1, false),
            ("BG37_001", [0, 5, 0, 0], 5, true),
            ("BG37_324", [40, 40, 0, 0], 0, false),
            ("BG37_324", [0, 40, 0, 0], 40, true),
            ("BG36_763", [30, 30, 0, 0], 0, false),
            ("BG36_763", [20, 30, 0, 0], 10, false),
            ("BG36_763_G", [0, 30, 0, 0], 30, true),
            ("BG37_042", [5, 10, 15, 0], 10, false),
            ("BG33_823", [1, 0, 10, 0], 9, false),
            ("BG33_823", [10, 1, 10, 0], 0, false),
            ("BG37_110", [3, 3, 0, 0], 0, false),
            ("BG37_110", [1, 3, 0, 0], 2, false),
            ("BG28_HERO_801_Buddy", [8, 0, 0, 0], 1, false),
            ("BG33_891", [1, 0, 0, 0], 1, false),
            ("BG33_891", [0, 0, 0, 0], 0, false),
        ] {
            let (g, un) = with(card, &data);
            let m = &g.players[0].board[0];
            assert_eq!((m.counter.max(m.mission_progress), m.mission_done, un.len()), (n, done, 0), "{card} {data:?}");
        }
        // Missions that count nothing have a mark for done.
        for (card, data, done) in [
            ("BG30_103", [1, 0, 0, 0], false),
            ("BG30_103_G", [1, 0, 0, 0], false),
            ("BG30_103_G", [0, 0, 0, 0], true),
            ("BG37_314", [6, 1, 0, 0], false),
            ("BG37_314_G", [6, 2, 1, 0], true),
            ("BG35_814", [6, 0, 0, 0], false),
            ("BG35_814", [6, 1, 0, 0], true),
        ] {
            assert_eq!(with(card, &data).0.players[0].board[0].mission_done, done, "{card} {data:?}");
        }
        // What it gives has grown, or the player has: its Attack gained, the cards discarded, a Boar's deaths, the turn of two.
        assert_eq!(with("BG37_Giant_820", &[45, 0, 42, 0]).0.players[0].board[0].counter, 14);
        assert_eq!(with("BG20_HERO_101_Buddy", &[7, 7, 6, 0]).0.players[0].board[0].counter, 6);
        assert_eq!(with("BG37_049", &[93, 0, 0, 0]).0.players[0].stats.cards_discarded, 30);
        assert_eq!(with("BG37_049_G", &[96, 0, 0, 0]).0.players[0].stats.cards_discarded, 15);
        assert_eq!(with("BG34_Giant_206", &[26, 26, 0, 0]).0.players[0].stats.battlecries_triggered, 12);
        assert_eq!(with("BG26_HERO_104_Buddy", &[1, 0, 0, 0]).0.players[0].board[0].cycle, 1);
    }

    #[test]
    fn what_lasts_this_game_is_read_from_the_player() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [], "power_data": {"BG37_HERO_300p": [4, 0, 0, 0], "BG20_HERO_102p": [1, 2, 0, 0]}, "player": {
            "REFRESH_ATK": 26, "REFRESH_HP": 26, "OOZES": 3, "ELEMENTAL_ATK": 2, "ELEMENTAL_HP": 1, "SPELL_OFF": 2, "BATTLECRY_OFF": 4, "TURN_TAVERN": 6, "1853": 9, "DRAGON_TAVERN_ATK": 7, "DRAGON_TAVERN_HP": 11,
            "BG34_Treasure_917": 1, "BG28_884": 2, "BG34_889": 2}})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let pl = &g.players[0];
        let mut e: Vec<_> = pl.effects.iter().map(|e| (db().get(e.card).id.as_str(), e.stacks)).collect();
        e.sort();
        assert_eq!(e, [("BG34_444", 1), ("BG34_889", 2), ("BG34_Treasure_917", 1)]);
        assert_eq!((pl.stats.growing_ooze_bonus, pl.stats.spell_discount_next, pl.next_battlecry_discount, pl.scheduled.len()), (3, 2, 4, 2));
        assert_eq!((pl.stats.tavern_elemental_atk, pl.stats.tavern_elemental_hp, pl.stats.minions_bought_turn), (2, 1, 3));
        assert_eq!((pl.stats.tavern_atk, pl.stats.tavern_hp), (2, 2));
        assert_eq!((pl.stats.damage_taken_total, pl.stats.tavern_race.as_slice()), (9, [(Races::DRAGON.0, 7, 11)].as_slice()));
        assert_eq!((pl.turn_data.as_slice(), pl.tavern_turn_health), ([(db().id("BG32_873"), 6)].as_slice(), 6));
    }

    #[test]
    fn what_only_the_card_itself_tells() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [{"card": "BG34_Giant_686_G", "atk": 9, "hp": 9},
            {"card": "BG34_Giant_686", "atk": 5, "hp": 5}, {"card": "BG36_202", "atk": 2, "hp": 1, "data": [6, 3]}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let st = &g.players[0].stats;
        assert_eq!((st.elem_give_atk, st.elem_give_hp, st.lobster_bonus), (9, 9, 2));
    }

    #[test]
    fn a_power_that_says_nothing_counts_from_the_games_total() {
        for (power, total, n, left) in [("TB_BaconShop_HP_088", "2878", 17, 2), ("BG22_HERO_200p", DEATHS, 32, 5)] {
            let mut g = blank_game(&[], 1);
            let s: SideIn = serde_json::from_value(json!({"tier": 4, "powers": [power], "player": {total: n}})).unwrap();
            set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
            assert_eq!(g.players[0].power_of_mut(db().id(power)).unwrap().counter, left, "{power}");
        }
    }

    #[test]
    fn what_waits_for_the_fight_and_the_quest_under_way_are_read() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [], "player": {"CARAPACE_ATK": 6, "CARAPACE_HP": 2},
            "quests": [{"card": "BG27_Quest_801", "reward": "BG28_Reward_509", "progress": 7, "goal": 20},
                       {"card": "BG24_Quest_151", "reward": "BG27_Reward_811", "progress": 1, "goal": 6, "types": ["ELEMENTAL", "ABERRATION"]}]})).unwrap();
        let mut unknown = vec![];
        set_side(&mut g, 0, &s, &mut unknown, &mut vec![]);
        assert!(unknown.is_empty());
        let duo = &g.players[0].quests[1];
        assert_eq!((duo.progress, duo.goal, db().get(duo.reward).id.as_str()), (1, 6, "BG27_Reward_811"));
        assert_eq!(duo.data, i32::from(Races::ELEMENTAL.0 | Races::ABERRATION.0));
        let card = db().id("BG25_001");
        let stats = g.with_recruit(0, |c| {
            let eid = c.summon_card(0, usize::MAX, card, 1)[0];
            c.minion(eid).map(|m| (m.atk, m.hp))
        });
        assert_eq!(stats, Some((db().get(card).atk + 6, db().get(card).hp + 2)), "a minion that comes later has it too");
    }

    #[test]
    fn what_a_trinket_gives_now_is_read_from_it() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "extras": ["BG30_MagicItem_541"], "extra_data": {"BG30_MagicItem_541": [1, 4, 0]}, "minions": []})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        assert_eq!(g.players[0].stats.tavern_trinket_bonus, 4);
        g.with_recruit(0, |c| c.hero_damage(0, 1));
        assert_eq!(g.players[0].stats.tavern_trinket_bonus, 6, "one more time improves it");
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "extras": ["BG36_MagicItem_414"], "extra_data": {"BG36_MagicItem_414": [112, 112, 0]}, "minions": []})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        assert_eq!(g.with_recruit(0, |c| c.card_data(0, db().id("BG36_MagicItem_414"))), 112);
    }

    /// What a trinket was given or has left is the log's, and a power counts to its next improvement.
    #[test]
    fn what_trinkets_and_powers_hold() {
        let egg = json!({"card": "BG25_011", "atk": 9, "hp": 9, "ench": ["BG36_MidGameEffect_000t4e2", "BG36_883e"], "ench_data": [2, 4], "ench_data2": [0, 6]});
        let s: SideIn = serde_json::from_value(json!({"tier": 6, "minions": [egg], "powers": ["TB_BaconShop_HP_037a"],
            "power_data": {"TB_BaconShop_HP_037a": [3, 0, 8, 0]},
            "extras": ["BG30_MagicItem_426t", "BG32_MagicItem_361t", "BG32_MagicItem_428", "BG32_MagicItem_366", "BG36_MagicItem_202"],
            "extra_data": {"BG30_MagicItem_426t": [126, 0, 0], "BG32_MagicItem_361t": [db().get(db().id("BG37_018")).dbf, 0, 0],
                           "BG32_MagicItem_428": [1, 0, 0], "BG32_MagicItem_366": [1, 0, 0]}})).unwrap();
        let mut g = blank_game(&[], 1);
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let h = &g.players[0].powers[0];
        assert_eq!((h.uses_game, h.counter), (7, 7)); // gives +8/+8, 3 Gold before the next
        let due: Vec<_> = g.players[0].scheduled.iter().map(|s| (s.turns_left, s.target, s.a, s.b)).collect();
        let egg = g.players[0].board[0].eid;
        assert_eq!(due, [(1, 0, 10, 0), (2, egg, 0, 0), (1, egg, 4, 6)]);
        g.with_recruit(0, |c| {
            let id = |k: &str| db().id(k);
            assert_eq!(Races(c.card_data(0, id("BG30_MagicItem_426t")) as u16), Races::from_name("ABERRATION"));
            assert_eq!(c.card_data(0, id("BG32_MagicItem_361t")), id("BG37_018").0 as i32);
            assert_eq!(c.turn_data(0, id("BG32_MagicItem_366")), 1);
            assert_eq!(c.turn_data(0, id("BG36_MagicItem_202")), 2); // nothing logged: both used
        });
    }

    /// Two Lullabots on one minion, the second of 5/5: their enchantment says 7/7, which only the count seen explains.
    #[test]
    fn as_many_magnetic_minions_as_were_seen_to_come() {
        let lone = |n: serde_json::Value| {
            let mut g = blank_game(&[], 1);
            let mut m = json!({"card": "BG33_809", "atk": 20, "hp": 20, "ench": ["BG26_146e2"], "ench_data": [7], "ench_data2": [7]});
            m["ench_n"] = n;
            let m: MinionIn = serde_json::from_value(m).unwrap();
            build_minion(&mut g, 0, &m, Place::Board, &mut vec![], &mut vec![]).unwrap().attached.len()
        };
        assert_eq!((lone(json!([2])), lone(json!([0]))), (2, 1));
        // A Polarizing Beatboxer's one enchantment for all it took over: the trace says which they were
        let mut g = blank_game(&[], 1);
        let m = json!({"card": "BG26_149", "atk": 9, "hp": 14, "ench": ["BG26_149e"], "ench_data": [4], "echo": ["BG26_146", "BG26_146"]});
        let m = build_minion(&mut g, 0, &serde_json::from_value(m).unwrap(), Place::Board, &mut vec![], &mut vec![]).unwrap();
        assert_eq!(m.attached.iter().filter(|a| db().get(**a).id == "BG26_146").count(), 2);
    }

    /// Whose gift of Attack an enchantment is: the same one again gives a Whelp Smuggler no answer of its own.
    #[test]
    fn what_gave_a_minion_attack_is_read_from_its_enchantments() {
        let ids = |e: &str| givers(e).into_iter().map(|c| db().get(c).id.as_str()).collect::<Vec<_>>();
        assert_eq!((ids("BG27_005e"), ids("BG34_637e"), ids("BG28_814e"), ids("BG28_814e2")),
                   (vec!["BG27_005"], vec!["BG34_636t", "BG34_637t"], vec![], vec!["BG28_814"]));
    }

    #[test]
    fn a_hand_card_keeps_its_lock_and_goes_on_changing() {
        let mut g = blank_game(&[], 1);
        let card = |ench: &[&str], n: &[i32]| json!({"card": "BG25_011", "atk": 1, "hp": 4, "ench": ench, "ench_data": n});
        let mut hand = [card(&["TB_BaconShopBadsongE", LOCK], &[0, 2]), card(&["TB_BaconShopBadsongE", EVOLVING], &[]), card(&["TB_BaconShopBadsongE"], &[])];
        (hand[1]["linked"], hand[2]["linked"], hand[2]["plays"]) = (json!(1), json!(2), json!(2));
        let s: SideIn = serde_json::from_value(json!({"hero": "", "tier": 3, "minions": [], "hand": hand})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        assert_eq!(g.players[0].hand.iter().map(|h| (h.locked, h.evolves, h.group, h.group_left)).collect::<Vec<_>>(), [(2, false, 0, 0), (0, true, 1, 1), (0, false, 2, 2)]);
        // Its spells too, in their places: a fight can discard them. (A Spellcraft spell is gone by then.)
        let s: SideIn = serde_json::from_value(json!({"tier": 3, "minions": [], "hand": [
            {"card": "BG28_503", "spell": true, "data": 3}, card(&[], &[]), {"card": "BG23_004t", "spell": true}]})).unwrap();
        let mut g = blank_game(&[], 1);
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        assert_eq!(g.players[0].hand.iter().map(|h| db().get(h.item.card()).id.as_str()).collect::<Vec<_>>(), ["BG28_503", "BG25_011"]);
    }

    /// Two hats of one part and one of the other pass on, with another Hero Power by now.
    #[test]
    fn hats_are_read_from_their_wearers() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "powers": ["BG21_HERO_000p"], "minions": [
            {"card": "BG37_400_G", "golden": true, "atk": 9, "hp": 9, "ench": ["TB_BaconShop_HP_042e", "TB_BaconShop_HP_042e"], "ench_data": [2, 1], "ench_data2": [2, 1]},
            {"card": "BGS_004", "atk": 1, "hp": 3}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        g.apply(0, hsbg_engine::actions::Action::Sell(0)).unwrap();
        assert_eq!((g.players[0].board[0].atk, g.players[0].board[0].hp), (4, 6));
    }

    /// A trace comes from anyone: a number in it makes no more than MOST things, whatever it says.
    #[test]
    fn a_made_up_number_fills_no_memory() {
        const ALL: i32 = i32::MAX;
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "player": {NEXT_TURN[0]: ALL, WINNER: ALL}, "minions": [
            {"card": "BG37_400", "atk": 9, "hp": 9, "ench": [HAT, HAT], "ench_data": [ALL, ALL], "ench_data2": [ALL, ALL]},
            {"card": "BG31_HERO_801pt", "atk": 9, "hp": 9, "ench": ["BG31_HERO_801ptce"], "ench_data": [ALL]},
            {"card": "BG26_147", "atk": 9, "hp": 9, "ench": ["BG26_147e"], "ench_data": [ALL], "ench_data2": [ALL]}]})).unwrap();
        let mut over = vec![];
        set_side(&mut g, 0, &s, &mut vec![], &mut over);
        let pl = &g.players[0];
        assert_eq!((pl.hats.len(), pl.scheduled.len()), (MOST, 2 * MOST));
        assert_eq!(pl.board[1..].iter().map(|m| m.attached.len()).collect::<Vec<_>>(), [MOST, MOST]);
        assert_eq!(over.iter().filter(|x| x.starts_with(OVER)).count(), 5, "each of them is said: {over:?}");
    }

    #[test]
    fn what_conviction_gives_now_is_read_from_the_power() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"hero": "BG21_HERO_000", "tier": 3, "powers": ["BG21_HERO_000p"],
            "power_data": {"BG21_HERO_000p": [2, 1, 3, 0]}, "minions": [{"card": "BGS_004", "atk": 1, "hp": 3}, {"card": "BGS_004", "atk": 1, "hp": 3}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        g.players[0].powers[0].uses_turn = 0;
        g.apply(0, hsbg_engine::actions::Action::HeroPower(0)).unwrap();
        assert!(g.players[0].board.iter().all(|m| (m.atk, m.hp) == (3, 4)), "+2/+1 to three minions: both of them");
    }

    /// What is still to come this turn and at the next Refreshes.
    #[test]
    fn what_is_due_is_read_from_the_player() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "player": {"FODDER": 2, "FODDER2": 1, "BACON_BLACK_MARKET_EXTRA_CHRONUM": 1,
            "ELEMENTALS_TURN": 3, "BEETLE_ATK": 2, "BEETLE_HP": 2, "KNIGHTS": 1, "BG34_950": 1, "BG34_Treasure_620": 1},
            "minions": [{"card": "BG34_950", "atk": 30, "hp": 30, "tier": 7}, {"card": "BG34_950", "atk": 30, "hp": 30, "tier": 7}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let pl = &g.players[0];
        assert_eq!((pl.fodder_queue.as_slice(), pl.chronum_saved, pl.stats.elementals_played_turn), ([2, 1].as_slice(), 1, 3));
        assert_eq!((pl.stats.beetle_atk, pl.stats.beetle_hp, pl.stats.eternal_knight_deaths, pl.effects.len()), (2, 2, 1, 1));
        assert_eq!(pl.board.iter().map(|m| m.counter).collect::<Vec<_>>(), [1, 0], "one Slab waits for the next minion bought");
    }

    #[test]
    fn what_a_minion_was_given_is_there_once_and_whole() {
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "player": {"TAVERN_SPELL_ATTACK_INCREASE": 3, "TAVERN_SPELL_HEALTH_INCREASE": 2},
            "minions": [
            {"card": "BG25_354", "atk": 4, "hp": 9, "tier": 5, "ench": ["BG36_MidGameEffect_000t22e", "BG35_341e"], "ench_data": [0, 1], "ench_data2": [0, 1]},
            {"card": "BG37_173", "atk": 4, "hp": 9, "tier": 6, "kw": {"DIVINE_SHIELD": 3},
             "ench": ["BG36_MidGameEffect_000t15e", "BG36_MidGameEffect_000t64te", "BG36_MidGameEffect_000t64te2"]}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let (a, b) = (&g.players[0].board[0], &g.players[0].board[1]);
        assert!(a.races == Races::ALL, "Amalgamation");
        assert_eq!((b.shield_hits, b.shield_max, b.attached.len()), (3, 3, 2), "Toreth's Blessing and one Dexterity");
        // The Sentinel's +1/+1 is in the logged sum.
        assert_eq!((g.players[0].stats.spell_atk, g.players[0].stats.spell_hp), (2, 1));
        assert_eq!(g.with_recruit(0, |c| c.spell_extra(0)), (3, 2));
    }

    #[test]
    fn a_creation_is_both_its_cards() {
        // Handless Forsaken with Sunborne Val'kyr, as a log has it: the base's card, both cards' numbers.
        let mut g = blank_game(&[], 1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [{"card": "BG25_010", "parts": [99161, 95265], "atk": 7, "hp": 5, "tier": 3}]})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let m = &g.players[0].board[0];
        let names: Vec<&str> = m.attached.iter().map(|&c| db().get(c).id.as_str()).collect();
        assert_eq!((db().get(m.card).id.as_str(), names, m.atk, m.hp), ("BG25_HERO_100pt", vec!["BG25_010", "BG26_ICC_028"], 7, 5));
    }

    #[test]
    fn a_mission_that_gave_its_reward_gives_no_second_one() {
        let (g, un) = with("BG30_103", &[1, 0, 0, 0]);
        assert!(!g.players[0].board[0].mission_done && un.is_empty());
        let (g, un) = with("BG30_103", &[0, 0, 0, 0]);
        assert!(g.players[0].board[0].mission_done && un.is_empty());
        // Made Golden after its Mission was done: a new one.
        for (left, done) in [(1, false), (0, true)] {
            let mut g = blank_game(&[], 1);
            let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [{"card": "BG37_400_G", "atk": 10, "hp": 10, "golden": true,
                "data": [left, 4, 2, 0], "ench": ["BG37_400e", "BG37_400e"]}, {"card": "BGS_004", "atk": 6, "hp": 6, "ench": ["BG34_Giant_671e2"]}]})).unwrap();
            set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
            assert_eq!(g.players[0].board[0].mission_done, done);
            assert!(g.players[0].board[1].has_attached("BG34_Giant_671"), "a Zerus once");
        }
    }
}
