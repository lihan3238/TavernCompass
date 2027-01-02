//! Card database: static definitions from `data/cards.json` (brought up to each patch by `tools/patch.py`, embedded at
//! compile time).

use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::sync::OnceLock;

use serde::{Deserialize, Serialize};

use crate::types::{Kw, Mech, Races};

/// Small non-cryptographic string hasher (FxHash) for the id -> CardId map: the ids are
/// looked up by content scripts on hot paths, and SipHash was measurable in profiles.
#[derive(Default, Clone, Copy)]
pub struct FxHasher(u64);

impl Hasher for FxHasher {
    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        const K: u64 = 0x517c_c1b7_2722_0a95;
        let mut h = self.0;
        let mut b = bytes;
        while b.len() >= 8 {
            let w = u64::from_le_bytes(b[..8].try_into().unwrap());
            h = (h.rotate_left(5) ^ w).wrapping_mul(K);
            b = &b[8..];
        }
        if b.len() >= 4 {
            let w = u32::from_le_bytes(b[..4].try_into().unwrap()) as u64;
            h = (h.rotate_left(5) ^ w).wrapping_mul(K);
            b = &b[4..];
        }
        for &x in b {
            h = (h.rotate_left(5) ^ x as u64).wrapping_mul(K);
        }
        self.0 = h;
    }
    #[inline]
    fn write_u8(&mut self, i: u8) {
        self.0 = (self.0.rotate_left(5) ^ i as u64).wrapping_mul(0x517c_c1b7_2722_0a95);
    }
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }
}

type FxMap<K, V> = HashMap<K, V, BuildHasherDefault<FxHasher>>;

/// A card id resolved once and cached in a static: `cardid!("BG25_001")`. Use it instead of
/// `cid` / `db().id` wherever the lookup would otherwise run on a hot path.
#[macro_export]
macro_rules! cardid {
    ($id:expr) => {{
        static C: ::std::sync::OnceLock<$crate::cards::CardId> = ::std::sync::OnceLock::new();
        *C.get_or_init(|| $crate::cards::db().id($id))
    }};
}

/// Dense index into the card database.
///
/// Base indices can exceed 4095 (the table has about 4293 cards), so the index is a `u32`; the high 4 bits are kept for
/// the instance/copy mark (below). A small card still serializes as a plain number.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize, Default)]
pub struct CardId(pub u32);

impl CardId {
    /// Marks a second instance of a card that keeps its own state: Souvenir Stand's copy of
    /// a trinket the player already owns. It has the same card data and script (`db().get`
    /// and `script` ignore the mark) but is a different key for per-card counters.
    pub const COPY: u32 = 0x8000_0000;
    /// Four high bits distinguish up to sixteen owned instances (Eclipse, Souvenir Stand,
    /// Cubes), without changing the historic first-copy bit or any unmarked card index.
    pub const INSTANCE_MASK: u32 = 0xF000_0000;
    pub const BASE_MASK: u32 = !Self::INSTANCE_MASK;
    pub const INSTANCES: u16 = 16;
    pub fn instance(self, ordinal: u16) -> CardId {
        assert!(ordinal < Self::INSTANCES);
        let mark = u32::from((ordinal >> 1) | ((ordinal & 1) << 3));
        CardId(self.base().0 | (mark << 28))
    }
    pub fn instance_ordinal(self) -> u16 {
        let mark = self.0 >> 28;
        (((mark & 7) << 1) | (mark >> 3)) as u16
    }
    pub fn copy(self) -> CardId {
        CardId(self.0 | Self::COPY)
    }
    /// The card itself, without the copy mark.
    pub fn base(self) -> CardId {
        CardId(self.0 & Self::BASE_MASK)
    }
    /// Index into per-card tables.
    #[inline]
    pub fn idx(self) -> usize {
        (self.0 & Self::BASE_MASK) as usize
    }
}

impl std::fmt::Debug for CardId {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match db().try_get(*self) {
            Some(c) => write!(f, "{}", c.id),
            None => write!(f, "CardId({})", self.0),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum CardKind {
    Minion,
    TavernSpell,
    Spell,
    Hero,
    HeroPower,
    TrinketLesser,
    TrinketGreater,
    DarkGift,
    Quest,
    QuestReward,
}

impl CardKind {
    fn parse(s: &str) -> CardKind {
        match s {
            "minion" => CardKind::Minion,
            "tavern_spell" => CardKind::TavernSpell,
            "spell" => CardKind::Spell,
            "hero" => CardKind::Hero,
            "hero_power" => CardKind::HeroPower,
            "trinket_lesser" => CardKind::TrinketLesser,
            "trinket_greater" => CardKind::TrinketGreater,
            "dark_gift" => CardKind::DarkGift,
            "quest" => CardKind::Quest,
            "quest_reward" => CardKind::QuestReward,
            other => panic!("unknown card kind {other}"),
        }
    }
    pub fn is_spell(self) -> bool {
        matches!(self, CardKind::TavernSpell | CardKind::Spell)
    }
    pub fn is_trinket(self) -> bool {
        matches!(self, CardKind::TrinketLesser | CardKind::TrinketGreater)
    }
}

/// Pool membership flags from rules/current_ruleset.json.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Pools {
    pub minion: bool,
    pub tier7: bool,
    pub hero: bool,
    pub spell: bool,
    pub trinket: bool,
    /// Timewarp minions reachable by effects (Minor = Tier 3, Major = Tier 5).
    pub timewarp: bool,
}

#[derive(Clone, Debug)]
pub struct CardDef {
    pub cid: CardId,
    pub id: String,
    pub dbf: u32,
    pub kind: CardKind,
    pub name: String,
    pub name_zh: String,
    pub tier: u8,
    pub atk: i32,
    pub hp: i32,
    pub armor: i32,
    pub cost: i32,
    pub races: Races,
    /// Associated minion types (trinket offers; bundle `lobby_or_offer_association`).
    pub assoc: Races,
    /// Only in lobbies with one of these types (hsdata tag 4757: the Aberration subset of
    /// spells, trinkets and heroes). NONE = no requirement.
    pub lobby_req: Races,
    /// A hero out of every lobby with this type (client tag 2703).
    pub banned_with: Races,
    /// A minion no Dark Gift goes on (client tags 4785 and 4955).
    pub no_gift: bool,
    /// A Tavern spell that is never given, cast or taught to a minion at random (client tag 3391; `Ctx::random_spell`).
    pub no_random: bool,
    pub kw: Kw,
    pub mech: Mech,
    pub golden: Option<CardId>,
    pub normal: Option<CardId>,
    pub pools: Pools,
    pub text: String,
    pub text_zh: String,
    /// Raw client IS_BACON_POOL_MINION value (0 = absent).
    pub pool_tag: u8,
    /// Explicitly reachable from current pool roots (tokens, generated cards...).
    pub reachable: bool,
    /// Hero Power: the client shows no cost, for it cannot be pressed. A few passive ones do not say so.
    pub no_cost: bool,
    pub hero_power: Option<CardId>,
    /// Spellcraft minion: the temporary spell it gives (BACON_SPELLCRAFT_ID).
    pub spellcraft: Option<CardId>,
    /// A Spellcraft spell (spell school SPELLCRAFT): temporary, discarded at end of turn.
    pub spellcraft_spell: bool,
    /// Quest progress goal (QUEST_PROGRESS_TOTAL); also counters of some rewards/minions.
    pub quest_goal: i32,
    /// Quest Reward: the card it refers to ("Get a copy of X"; BACON_CARD_DBID_REWARD).
    pub reward_card: Option<CardId>,
    /// Hero: its Buddy minion.
    pub buddy: Option<CardId>,
    /// Darkmoon Prize tier (1-4; 0 = not a prize).
    pub prize_tier: u8,
    /// Timewarp offers, by the client's tags (`timewarp` in tools/patch.py): in the offers at all;
    /// the types this card is tied to (not always the minion's own); for any player, whatever the
    /// types; also for players who are not in its type; its weight in percent; the warband it needs.
    pub tw_offered: bool,
    pub tw_types: Races,
    pub tw_free: bool,
    pub tw_any: bool,
    /// Asks for a warband of three different types.
    pub tw_mixed: bool,
    pub tw_weight: u32,
    pub tw_min_minions: u8,
    /// Dark Gift offer window (first turn, last turn inclusive; None = open ended).
    pub window: Option<(u8, Option<u8>)>,
    /// BACON_MISSION: a Mission minion (37.2). Progress/display come from the card script.
    pub mission: bool,
    /// Its text says how much is left: "(5 left!)".
    pub counts_down: bool,
    /// `Deity (x)` threshold (0 = not a Deity; C'Thun/Y'Shaarj=4, N'Zoth=3 in 37.2).
    pub deity: u8,
    /// BACON_OVERRIDE_BG_COST: Tavern price override for this minion ("This costs (N)").
    pub bg_cost: Option<i32>,
    /// Its script was written for another text (tools/patch.py): not to be relied on.
    pub stale: bool,
    /// The numbers in the English text, in order: what the scripts read (`CardDb::num`).
    pub nums: Vec<i32>,
    /// Which of them are the N of "Avenge (N)" and of "Activate (N)".
    pub avenge_at: Option<u8>,
    pub activate_at: Option<u8>,
}

impl CardDef {
    pub fn is_golden(&self) -> bool {
        self.normal.is_some()
    }
    pub fn is_minion(&self) -> bool {
        self.kind == CardKind::Minion
    }
}

#[derive(Deserialize)]
struct RawDb<C> {
    meta: RawMeta,
    cards: Vec<C>,
}

/// About the table (tools/patch.py writes it).
#[derive(Deserialize)]
struct RawMeta {
    /// The version of the rules: the client build whose cards these are.
    rules: String,
    /// The version the tests were written for (they hold its numbers).
    tested: String,
    /// What the live game of this version is played under (`RulesConfig::from_json`).
    live: serde_json::Value,
}

/// An earlier version of the rules: what its cards had otherwise than those of the version after it (null: nothing).
#[derive(Deserialize)]
struct Older {
    rules: String,
    live: serde_json::Value,
    cards: std::collections::HashMap<String, Row>,
}
type Row = serde_json::Map<String, serde_json::Value>;

#[derive(Deserialize)]
struct RawCard {
    id: String,
    dbf: u32,
    kind: String,
    name: String,
    name_zh: String,
    tier: u8,
    atk: i32,
    hp: i32,
    armor: i32,
    cost: i32,
    races: Vec<String>,
    #[serde(default)]
    assoc: Vec<String>,
    #[serde(default)]
    lobby_req: Vec<String>,
    #[serde(default)]
    banned_with: Vec<String>,
    #[serde(default)]
    no_gift: bool,
    #[serde(default)]
    no_random: bool,
    keywords: Vec<String>,
    golden: String,
    normal: String,
    pools: Vec<String>,
    text: String,
    #[serde(default)]
    text_zh: String,
    #[serde(default)]
    pool_tag: u8,
    #[serde(default)]
    reachable: bool,
    #[serde(default)]
    no_cost: bool,
    #[serde(default)]
    hero_power: String,
    #[serde(default)]
    spellcraft: String,
    #[serde(default)]
    spellcraft_spell: bool,
    #[serde(default)]
    quest_goal: i32,
    #[serde(default)]
    reward_card: String,
    #[serde(default)]
    buddy: String,
    #[serde(default)]
    prize_tier: u8,
    #[serde(default)]
    tw_offered: bool,
    #[serde(default)]
    tw_types: Vec<String>,
    #[serde(default)]
    tw_free: bool,
    #[serde(default)]
    tw_any: bool,
    #[serde(default)]
    tw_mixed: bool,
    #[serde(default)]
    tw_weight: Option<u32>,
    #[serde(default)]
    tw_min_minions: u8,
    #[serde(default)]
    window: Option<(Option<u8>, Option<u8>)>,
    #[serde(default)]
    mission: bool,
    #[serde(default)]
    deity: u8,
    #[serde(default)]
    bg_cost: Option<i32>,
    #[serde(default)]
    stale: Option<String>,
}

pub struct CardDb {
    /// The version of the rules these cards are of.
    pub rules: String,
    /// The live game's configuration in that version (`RulesConfig::from_json`).
    pub live: String,
    cards: Vec<CardDef>,
    by_id: FxMap<String, CardId>,
}

const CARDS_JSON: &str = include_str!("../data/cards.json");
const HISTORY_JSON: &str = include_str!("../data/history.json");

static DB: OnceLock<CardDb> = OnceLock::new();

/// Global card database (parsed once on first use): the newest version of the rules, or the one the
/// environment variable HSBG_RULES names ("tested": the one the tests were written for), so that a game
/// recorded before a patch is replayed under the rules it was played by.
pub fn db() -> &'static CardDb {
    DB.get_or_init(|| CardDb::of(&std::env::var("HSBG_RULES").unwrap_or_default()))
}

impl CardDb {
    fn of(rules: &str) -> CardDb {
        if rules.is_empty() {
            return CardDb::parse(serde_json::from_str(CARDS_JSON).expect("cards.json parses"));
        }
        let raw: RawDb<Row> = serde_json::from_str(CARDS_JSON).expect("cards.json parses");
        let rules = if rules == "tested" { raw.meta.tested.clone() } else { rules.to_string() };
        CardDb::back_to(raw, serde_json::from_str(HISTORY_JSON).expect("history.json parses"), &rules)
    }

    fn back_to(mut raw: RawDb<Row>, older: Vec<Older>, rules: &str) -> CardDb {
        let mut back = older.into_iter();
        while raw.meta.rules != rules {
            let mut was = back.next().unwrap_or_else(|| panic!("no version {rules} of the rules (HSBG_RULES)"));
            for row in &mut raw.cards {
                if let Some(had) = row.get("id").and_then(|x| x.as_str()).and_then(|id| was.cards.remove(id)) {
                    row.extend(had);
                    row.retain(|_, v| !v.is_null());
                }
            }
            raw.meta.rules = was.rules;
            raw.meta.live = was.live;
        }
        let row = |r| serde_json::from_value(serde_json::Value::Object(r)).expect("a card of history.json parses");
        CardDb::parse(RawDb { meta: raw.meta, cards: raw.cards.into_iter().map(row).collect() })
    }

    fn parse(raw: RawDb<RawCard>) -> CardDb {
        assert!(
            raw.cards.len() <= CardId::BASE_MASK as usize + 1,
            "card table exceeds the reviewed CardId instance layout"
        );
        let mut by_id = FxMap::with_capacity_and_hasher(raw.cards.len(), Default::default());
        for (i, c) in raw.cards.iter().enumerate() {
            by_id.insert(c.id.clone(), CardId(i as u32));
        }
        let lookup = |s: &str| {
            if s.is_empty() {
                None
            } else {
                by_id.get(s).copied()
            }
        };
        let cards = raw
            .cards
            .iter()
            .enumerate()
            .map(|(i, c)| {
                let mut kw = Kw::NONE;
                let mut mech = Mech(0);
                for k in &c.keywords {
                    kw.set(Kw::from_name(k));
                    mech.0 |= Mech::from_name(k).0;
                }
                if c.text.contains("Activate (") {
                    mech.0 |= Mech::ACTIVATE.0;
                }
                let mut races = Races::NONE;
                for r in &c.races {
                    races = races.union(Races::from_name(r));
                }
                let mut assoc = Races::NONE;
                for r in &c.assoc {
                    assoc = assoc.union(Races::from_name(r));
                }
                CardDef {
                    cid: CardId(i as u32),
                    id: c.id.clone(),
                    dbf: c.dbf,
                    kind: CardKind::parse(&c.kind),
                    name: c.name.clone(),
                    name_zh: c.name_zh.clone(),
                    tier: c.tier,
                    atk: c.atk,
                    hp: c.hp,
                    armor: c.armor,
                    cost: c.cost,
                    races,
                    assoc,
                    lobby_req: c
                        .lobby_req
                        .iter()
                        .fold(Races::NONE, |a, r| a.union(Races::from_name(r))),
                    no_gift: c.no_gift,
                    no_random: c.no_random,
                    banned_with: c.banned_with.iter().fold(Races::NONE, |a, r| a.union(Races::from_name(r))),
                    kw,
                    mech,
                    golden: lookup(&c.golden),
                    normal: lookup(&c.normal),
                    pools: Pools {
                        minion: c.pools.iter().any(|p| p == "minion"),
                        tier7: c.pools.iter().any(|p| p == "tier7"),
                        hero: c.pools.iter().any(|p| p == "hero"),
                        spell: c.pools.iter().any(|p| p == "spell"),
                        trinket: c.pools.iter().any(|p| p == "trinket"),
                        timewarp: c.pools.iter().any(|p| p == "timewarp"),
                    },
                    text: c.text.clone(),
                    text_zh: c.text_zh.clone(),
                    pool_tag: c.pool_tag,
                    reachable: c.reachable,
                    no_cost: c.no_cost,
                    hero_power: lookup(&c.hero_power),
                    spellcraft: lookup(&c.spellcraft),
                    spellcraft_spell: c.spellcraft_spell,
                    quest_goal: c.quest_goal,
                    reward_card: lookup(&c.reward_card),
                    buddy: lookup(&c.buddy),
                    prize_tier: c.prize_tier,
                    tw_offered: c.tw_offered,
                    tw_free: c.tw_free,
                    tw_any: c.tw_any,
                    tw_mixed: c.tw_mixed,
                    tw_types: c
                        .tw_types
                        .iter()
                        .fold(Races::NONE, |a, r| a.union(Races::from_name(r))),
                    tw_weight: c.tw_weight.unwrap_or(100),
                    tw_min_minions: c.tw_min_minions,
                    window: c.window.map(|(a, b)| (a.unwrap_or(0), b)),
                    mission: c.mission,
                    counts_down: c.text.contains(" left!)"),
                    deity: c.deity,
                    bg_cost: c.bg_cost,
                    stale: c.stale.is_some(),
                    nums: numbers(&c.text),
                    avenge_at: number_after(&c.text, "Avenge ("),
                    activate_at: number_after(&c.text, "Activate ("),
                }
            })
            .collect();
        CardDb {
            rules: raw.meta.rules,
            live: raw.meta.live.to_string(),
            cards,
            by_id,
        }
    }

    pub fn len(&self) -> usize {
        self.cards.len()
    }
    pub fn is_empty(&self) -> bool {
        self.cards.is_empty()
    }
    pub fn get(&self, c: CardId) -> &CardDef {
        &self.cards[c.idx()]
    }
    pub fn try_get(&self, c: CardId) -> Option<&CardDef> {
        self.cards.get(c.idx())
    }
    pub fn find(&self, id: &str) -> Option<CardId> {
        self.by_id.get(id).copied()
    }
    /// Lookup by string id; panics with the id on a typo (scripts use this).
    pub fn id(&self, id: &str) -> CardId {
        self.find(id)
            .unwrap_or_else(|| panic!("card id not in database: {id}"))
    }
    pub fn iter(&self) -> impl Iterator<Item = &CardDef> {
        self.cards.iter()
    }
    /// The `k`-th number (from 0) in the card's own English text; 0 when it has fewer.
    #[inline]
    pub fn num(&self, c: CardId, k: usize) -> i32 {
        #[cfg(feature = "watch")]
        if WATCHED.get().0 == Some(self.normal_of(c)) {
            WATCHED.set((WATCHED.get().0, WATCHED.get().1 | 1 << k));
        }
        self.get(c).nums.get(k).copied().unwrap_or(0)
    }
    /// The Attack and Health a minion of this card comes with.
    #[inline]
    pub fn stats(&self, c: CardId) -> (i32, i32) {
        let d = self.get(c);
        (d.atk, d.hp)
    }
    /// After how many friendly deaths the card's Avenge goes off.
    pub fn avenge(&self, c: CardId) -> i32 {
        self.get(c).avenge_at.map_or(0, |k| self.num(c, k.into()))
    }
    /// The Gold its Activate costs.
    pub fn activate_cost(&self, c: CardId) -> i32 {
        self.get(c).activate_at.map_or(0, |k| self.num(c, k.into()))
    }
    /// Golden form of a card if it has one (identity otherwise).
    pub fn golden_of(&self, c: CardId) -> CardId {
        self.get(c).golden.unwrap_or(c)
    }
    /// Normal form of a card (identity for non-golden cards).
    pub fn normal_of(&self, c: CardId) -> CardId {
        self.get(c).normal.unwrap_or(c)
    }
}

/// The numbers of a text, in order.
pub fn numbers(text: &str) -> Vec<i32> {
    let digits = text.split(|c: char| !c.is_ascii_digit());
    digits.filter_map(|n| n.parse().ok()).collect()
}

/// Which of the text's numbers follows `word`.
fn number_after(text: &str, word: &str) -> Option<u8> {
    text.find(word).map(|i| numbers(&text[..i]).len() as u8)
}

#[cfg(feature = "watch")]
thread_local! {
    static WATCHED: std::cell::Cell<(Option<CardId>, u32)> = const { std::cell::Cell::new((None, 0)) };
}

/// From now on, note which numbers of this card's text (normal form or golden) this thread reads.
#[cfg(feature = "watch")]
pub fn watch(card: CardId) {
    WATCHED.set((Some(card), 0));
}

/// Whether the `k`-th was read since.
#[cfg(feature = "watch")]
pub fn was_read(k: usize) -> bool {
    WATCHED.get().1 >> k & 1 == 1
}

/// Convenience: `cid("BG25_001")`.
pub fn cid(id: &str) -> CardId {
    db().id(id)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loads_and_links_golden() {
        let d = db();
        assert!(d.len() > 3000);
        let rider = d.id("BG25_001");
        let def = d.get(rider);
        assert_eq!((def.tier, def.atk, def.hp), (1, 2, 1));
        assert!(def.kw.has(Kw::TAUNT) && def.kw.has(Kw::REBORN));
        assert!(def.races.contains(Races::UNDEAD));
        assert!(def.pools.minion);
        let g = d.golden_of(rider);
        assert_ne!(g, rider);
        assert_eq!(d.normal_of(g), rider);
        assert_eq!(d.get(g).atk, 4);
    }

    #[test]
    fn pool_counts_match_current_ruleset() {
        let d = db();
        // 37.2.0.258741: minion 252 (with the NAGA pool tag; those never seen in real games do not count, see
        // `meta.not_offered` in cards.json), hero 120, spell 78, trinket 234.
        assert_eq!(d.iter().filter(|c| c.pools.minion).count(), 252);
        assert_eq!(d.iter().filter(|c| c.pools.hero).count(), 120);
        assert_eq!(d.iter().filter(|c| c.pools.spell).count(), 78);
        assert_eq!(d.iter().filter(|c| c.pools.trinket).count(), 234);
    }

    #[test]
    fn every_version_of_the_rules_loads() {
        let older: Vec<Older> = serde_json::from_str(HISTORY_JSON).unwrap();
        for rules in older.iter().map(|o| o.rules.as_str()).chain([""]) {
            let d = CardDb::of(rules);
            assert!(rules.is_empty() || d.rules == rules);
            assert!(d.iter().filter(|c| c.pools.minion).count() > 200, "{rules}");
            crate::config::RulesConfig::from_json(&d.live).expect("its live rules");
        }
    }

    /// A patch may give a card any field it did not have: the version before is without it, and under its own live rules.
    #[test]
    fn a_version_before_is_without_what_the_patch_gave() {
        let must = ["id", "dbf", "kind", "name", "name_zh", "tier", "atk", "hp", "armor", "cost", "races", "keywords", "golden", "normal", "pools", "text"];
        let all: RawDb<Row> = serde_json::from_str(CARDS_JSON).unwrap();
        let mut card = all.cards[0].clone();
        for (k, v) in all.cards.iter().flatten() {
            card.entry(k.clone()).or_insert_with(|| v.clone());
        }
        let nulls: Row = card.keys().filter(|k| !must.contains(&k.as_str())).map(|k| (k.clone(), serde_json::Value::Null)).collect();
        assert!(nulls.len() > 15);
        let id = card["id"].as_str().unwrap().to_string();
        let older = vec![Older { rules: "1".into(), live: serde_json::json!({"timewarp_enabled": false}), cards: [(id.clone(), nulls)].into_iter().collect() }];
        let d = CardDb::back_to(RawDb { meta: RawMeta { rules: "2".into(), ..all.meta }, cards: vec![card] }, older, "1");
        let c = d.get(d.id(&id));
        assert!(!c.tw_offered && !c.no_random && c.bg_cost.is_none());
        assert_eq!(d.live, r#"{"timewarp_enabled":false}"#);
    }

    #[test]
    fn all_races_sentinel() {
        let paradox = db().get(db().id("BG36_360t3"));
        assert_eq!(paradox.races, Races::ALL);
    }

    /// The instance bits of a CardId are bits 28..31: with a 12-bit `BASE_MASK=0x0fff`, 4096/4292 would fold back to
    /// 0/196 and a table of about 4293 cards would silently point at the wrong card. Synthetic ids pin the layout down,
    /// whatever the table holds.
    #[test]
    fn card_id_layout_supports_base_ids_above_4095() {
        assert_eq!(CardId::INSTANCES, 16);
        assert_eq!(CardId::COPY, 0x8000_0000);
        assert_eq!(CardId::INSTANCE_MASK, 0xF000_0000);
        assert_eq!(CardId::BASE_MASK, 0x0FFF_FFFF);
        // The card table must never outgrow the base index space (4293 is far below 2^28).
        assert!(db().len() <= CardId::BASE_MASK as usize + 1);

        for base in [0u32, 1, 4095, 4096, 4292, CardId::BASE_MASK] {
            let id = CardId(base);
            assert_eq!(id.idx(), base as usize, "base {base}");
            assert_eq!(id.base(), id);
            let copy = id.copy();
            assert_eq!(copy.base(), id);
            assert_eq!(copy.idx(), base as usize);
            assert_eq!(copy.instance_ordinal(), 1, "copy mark is 8, i.e. ordinal 1");
            for ordinal in 0..CardId::INSTANCES {
                let inst = id.instance(ordinal);
                assert_eq!(inst.base(), id, "base {base}, ordinal {ordinal}");
                assert_eq!(inst.idx(), base as usize);
                assert_eq!(inst.instance_ordinal(), ordinal, "ordinal {ordinal}");
            }
        }
        // These three values would come out wrong under a 12-bit index (a note on the regression, not a replacement for
        // the assertions above).
        assert_eq!(CardId(4096).idx(), 4096);
        assert_eq!(CardId(4292).idx(), 4292);
        assert_eq!(CardId(4095).instance(1).base(), CardId(4095));
    }
}
