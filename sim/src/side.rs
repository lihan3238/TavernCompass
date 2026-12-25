//! Sides of a combat as the overlay logs them (`SideIn`), set up in an engine game: shared by
//! bgsim and tools/complab, which compile it against their own engine versions.

use std::collections::BTreeMap;

use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::content::gain_data;
use hsbg_engine::engine::{Place, apply_bonuses_at};
use hsbg_engine::script::{Shown, flag, implemented, script};
use hsbg_engine::state::{DeityState, HandCard, HeroPowerState, Item, Minion, PlayerEffect, PlayerStats, Scheduled, SummonDr};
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
    #[serde(default)]
    pub ench: Vec<String>,
    #[serde(default)]
    pub ench_data: Vec<i32>,
    #[serde(default)]
    pub ench_data2: Vec<i32>,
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
    /// The side's Secrets in play (Akazamzarak's).
    #[serde(default)]
    pub secrets: Vec<String>,
    #[serde(default = "one")]
    pub tier: u8,
    #[serde(default)]
    pub health: Option<i32>,
    #[serde(default)]
    pub armor: i32,
    #[serde(default)]
    pub minions: Vec<MinionIn>,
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
    /// Minions in hand: some act from there at the start of combat (Flighty Scout), others are
    /// summoned from it (Expert Aviator, Diremuck Forager).
    #[serde(default)]
    pub hand: Vec<MinionIn>,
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

/// A game past hero selection whose seats 0 and 1 are blank (no hero effects, no board).
pub fn blank_game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    for p in 0..g.players.len() {
        let _ = g.apply(p, Action::Choose(0));
    }
    for p in 0..2 {
        let pl = &mut g.players[p];
        pl.pending.clear();
        pl.hand.clear();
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
    let c = db().find(id);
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
    (d.kind == CardKind::DarkGift || (d.kind == CardKind::Minion && d.kw.has(Kw::MAGNETIC)) || deathrattle).then_some(c)
}

/// How many copies of Magnetic minion `card` one enchantment stands for: the game merges a second
/// copy magnetized onto the same minion into the first's enchantment, whose numbers are then the
/// stats of both (Auto Assembler 2/2: +2/+2, then +4/+4, and its Deathrattle twice). One unless
/// both numbers are the same multiple of the card's stats.
fn stacked(card: CardId, n1: i32, n2: i32) -> usize {
    let d = db().get(card);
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
/// cards, largest first. Attack and Health are in the logged stats already; Missile Pod (the
/// Cannon fires twice) and Ultra-Capacitor (Reborn with everything) change how the rest works.
fn upgrades(ench: &str, total: i32) -> Vec<CardId> {
    const BC: &str = "BG31_HERO_801pt";
    let card = |f: &str, k: usize| db().find(&if k == 1 { format!("{BC}{f}") } else { format!("{BC}{f}{k}") });
    let Some(f) = ench.strip_prefix(BC).and_then(|r| r.strip_suffix('e')) else {
        return vec![];
    };
    // The cards' numbers, from their text (31.6)
    let values: &[i32] = match f {
        "i" | "j" => return card(f, 1).into_iter().collect(),
        "c" => &[3, 6, 9, 18, 24, 30, 40],
        "d" => &[2, 3, 4, 5, 6, 8, 10],
        "e" => &[1, 2, 4, 7, 10, 15, 25],
        _ => return vec![],
    };
    let (mut left, mut out) = (total, vec![]);
    for (k, v) in values.iter().enumerate().rev() {
        while left >= *v {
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
        _ => (id, 0),
    }
}

/// Hero powers whose shown numbers are state the engine keeps elsewhere: how to set it from the
/// logged TAG_SCRIPT_DATA_NUM_1..4. Broodmother's first number is the size of its next Whelp,
/// the engine's `level` one less.
const POWER_DATA: [(&str, fn(&mut HeroPowerState, &[i32])); 1] = [("BG22_HERO_305p", |h, d| {
    if let Some(&k) = d.first().filter(|k| **k >= 1) {
        h.level = k - 1;
    }
})];

/// Hero powers aimed at a friendly minion in the shop whose Start of Combat acts on it, with the
/// enchantment that marks that minion in the log. The engine keeps the target's entity id in the
/// power's counter (Teron Gorefiend: destroy it, then resummon a copy).
const AIMED: [(&str, &str); 1] = [("BG25_HERO_103p", "BG25_HERO_103pe")];

/// What lasts this game or waits for the next turn without a number of its own (game.PLAYER_EFFECTS).
pub const LASTING: [&str; 3] = ["BG34_Treasure_609", "BG34_Treasure_900", "BG34_Treasure_917"];
pub const OVERCONFIDENCE: &str = "BG28_884";
/// "After the Tavern is Refreshed this game, give a random minion in it +n/+n": the cards that add to it.
pub const REFRESH_GAINS: [(&str, i32); 2] = [("BG34_865", 10), ("BG34_856", 6)];

/// Dancin' Deryl's power and the enchantment of each hat it gave.
const HATS: (&str, &str) = ("TB_BaconShop_HP_042", "TB_BaconShop_HP_042e");

/// Search the counter that makes the card show the logged numbers (`data`). The engine's `shown`
/// follows the card text, the log the card's own slots, which can differ (Sky Admiral Rogers logs
/// only the Gold left, Colossus the bonus and then the damage): first a counter that shows every
/// nonzero logged number and no other, in order or not (5 left of 5 is logged [5, 0, 5]: in order alone,
/// that was the counter showing 0 left); then in order; then one whose numbers are all logged; then one
/// that shows every nonzero logged number; then one that shows the logged number in each slot that the
/// counter changes (Timewarped Painter shows its Tier 3 where the log has how often it improved: +16/+16
/// a turn was read as +1/+1, 2026-12-24). "(3 times per turn.)" logs [left, 3]: there the first number alone
/// says it (none left was read as 3 left, 2026-12-25). `set` puts the value tried where the card keeps it (its counter,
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
            if order && (turn_uses || all) {
                return Some(k);
            }
            let ways = [false, all && within(&v, data), order, within(&v, data), all, !moves.is_empty() && moves.iter().all(|&i| v.get(i) == data.get(i))];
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
const COUNTED: [(&str, Count); 8] = [
    ("BG31_816", |s| &mut s.baller_bonus),
    ("BG31_818", |s| &mut s.baller_bonus),
    ("BG36_181", |s| &mut s.baller_bonus),
    ("BG37_864", |s| &mut s.tavern_spells_cast_turn),
    ("BG37_330", |s| &mut s.tavern_spells_cast),
    ("BG37_014", |s| &mut s.elementals_played),
    ("BG36_344", |s| &mut s.golden_played),
    ("BG37_Giant_528", |s| &mut s.cards_discarded),
];

fn counted(g: &mut Game, p: usize, card: CardId, golden: bool, data: &[i32]) {
    let normal = db().normal_of(card);
    let Some((_, count)) = COUNTED.iter().find(|(k, _)| db().find(k) == Some(normal)) else { return };
    // A golden card prints its own (Land Upheaver's are the normal ones).
    let printed = db().get(card).script_data.iter().copied().max().unwrap_or(0) * if golden && card == normal { 2 } else { 1 };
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

/// Set the counter of player `p`'s power `card` so that it shows the logged numbers (`data`), each in
/// its slot: Ozumat's Tentacle is 2/2 and grows with each minion sold (2026-12-23: every power but
/// Broodmother's fought as if new). As it was when no counter shows them.
fn power_counter(g: &mut Game, p: usize, card: CardId, data: &[i32]) {
    let Some(f) = script(card).and_then(|s| s.shown) else { return };
    let was = g.players[p].power_of_mut(card).map_or(0, |h| h.counter);
    g.with_recruit(p, |c| {
        let mut fits = |k: i32| {
            if let Some(h) = c.g.players[p].power_of_mut(card) {
                h.counter = k;
            }
            let v = f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 });
            data.iter().enumerate().all(|(i, d)| *d == 0 || v.get(i) == Some(d))
        };
        if !std::iter::once(was).chain(0..=2000).any(&mut fits) {
            fits(was);
        }
    });
}

/// Enchantments that are "At the end of your turn, gain +a/+h" with their sum so far as numbers, and
/// the spell that gives them (2026-12-23: left out, Dragons lost all their end of turn growth).
pub const GAINS: [(&str, &str); 2] = [("BG37_311e", "BG37_311"), ("BG28_814e", "BG28_814")];

/// The minion `m` describes, for player `p`'s `place` (Board also for one summoned in combat).
pub fn build_minion(g: &mut Game, p: usize, m: &MinionIn, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Minion> {
    let card = find_whole(&m.card, unknown)?;
    let mut x = g.with_recruit(p, |c| c.new_minion(0, card));
    x.activations = m.used;
    for (i, e) in m.ench.iter().enumerate() {
        if let Some(a) = attachment(e) {
            let n = (m.ench_data.get(i).copied().unwrap_or(0), m.ench_data2.get(i).copied().unwrap_or(0));
            for _ in 0..stacked(a, n.0, n.1) {
                x.attach(a, 0);
            }
        }
        for a in upgrades(e, m.ench_data.get(i).copied().unwrap_or(0)) {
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
    // A Lovesick Balladist shows what it gives now: +2 Health and as much for each Gold spent this turn.
    if m.card.starts_with("BG26_814") && let Some(&h) = m.data.get(1) {
        g.players[p].stats.gold_spent_turn = (h / 2 - 1).max(0);
    }
    if m.card == "BG33_890t" {
        // Magicfin Apprentice: its first number is the spell it was taught, by the client's card number.
        let taught = m.data.first().and_then(|&n| db().iter().find(|d| d.dbf as i32 == n));
        x.counter = taught.map_or(0, |d| db().id(&d.id).0 as i32 + 1);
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
            x.mission_done = m.data[0] <= 0;
        };
        counted(g, p, card, m.golden || x.golden, &m.data);
        match counter_for(g, p, &x, &m.data, |m, k| m.counter = k) {
            Some(k) => x.counter = k,
            None if db().get(x.card).mission && progress(g, &mut x).is_some() => {}
            None if db().get(x.card).mission => left(g, &mut x),
            None if script(x.card).is_some_and(|s| s.shown.is_some()) && !unmatched.contains(&m.card) => {
                unmatched.push(m.card.clone())
            }
            None => {}
        }
    }
    // The logged stats include the player's "this game" bonuses (its Dark Gifts' too): applied.
    apply_bonuses_at(&g.cfg, &g.players[p], place, &mut x);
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
    x.shield_hits = if kw.0 & Kw::DIVINE_SHIELD.0 != 0 { x.shield_hits.max(1) } else { 0 };
    Some(x)
}

pub fn set_side(g: &mut Game, p: usize, s: &SideIn, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) {
    if !s.hero.is_empty() {
        // One the engine lacks (a skin's odd id) changes nothing: the powers come with the side.
        if let Some(h) = db().find(&s.hero) {
            g.players[p].hero = Some(h);
        }
    }
    for (slot, hp) in s.powers.iter().enumerate() {
        let (id, choice) = chosen_power(hp);
        if let Some(c) = find(id, unknown) {
            g.players[p].set_hero_power(slot, c);
            if let Some(h) = g.players[p].power_of_mut(c).filter(|_| choice != 0) {
                h.counter = choice;
            }
            let set = POWER_DATA.iter().find(|(k, _)| *k == id).map(|(_, f)| f);
            if let (Some(f), Some(d), Some(h)) = (set, s.power_data.get(hp), g.players[p].power_of_mut(c)) {
                f(h, d);
            } else if let Some(d) = s.power_data.get(hp).filter(|_| choice == 0 && AIMED.iter().all(|(k, _)| *k != id)) {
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
        }
    }
    for x in &s.secrets {
        if let Some(c) = find(x, unknown) {
            g.players[p].secrets.push(c);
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
    st.tavern_race = Races::NAMES
        .iter()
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
    if tag("TURN_TAVERN") > 0 {
        pl.turn_data.push((db().id("BG32_873"), tag("TURN_TAVERN")));
        pl.tavern_turn_health = tag("TURN_TAVERN");
    }
    let mut lasts = |id: &str, stacks: i32| {
        if let Some(card) = db().find(id).filter(|_| stacks > 0) {
            pl.effects.push(PlayerEffect { card, stacks });
        }
    };
    LASTING.iter().for_each(|id| lasts(id, tag(id)));
    // The log has the sum: as many of the larger as leave a multiple of the smaller.
    let sum = tag("REFRESH_ATK");
    let (big, small) = (REFRESH_GAINS[0], REFRESH_GAINS[1]);
    if let Some(n) = (0..=sum / big.1).rev().find(|n| (sum - n * big.1) % small.1 == 0) {
        lasts(big.0, n);
        lasts(small.0, (sum - n * big.1) / small.1);
    }
    for _ in 0..tag(OVERCONFIDENCE) {
        pl.scheduled.push(Scheduled { turns_left: 1, script: db().id(OVERCONFIDENCE), target: 0, a: 0, b: 0, if_won: false });
    }
    let built: Vec<(&MinionIn, Minion)> = s
        .minions
        .iter()
        .filter_map(|m| build_minion(g, p, m, Place::Board, unknown, unmatched).map(|x| (m, x)))
        .take(7)
        .collect();
    for (power, mark) in AIMED {
        let target = built.iter().find(|(m, _)| m.ench.iter().any(|e| e == mark)).map(|(_, x)| x.eid);
        if let (Some(c), Some(eid)) = (db().find(power), target) {
            if let Some(h) = g.players[p].power_of_mut(c) {
                h.counter = eid as i32;
            }
        }
    }
    // Dancin' Deryl's hats: the power keeps one entry per hat, the minion wearing it (the log marks
    // each hat with an enchantment).
    if let Some(h) = db().find(HATS.0).and_then(|c| g.players[p].power_of_mut(c)) {
        for (m, x) in &built {
            h.values.extend(m.ench.iter().filter(|e| *e == HATS.1).map(|_| x.eid as i32));
        }
    }
    g.players[p].board = built.into_iter().map(|(_, x)| x).collect();
    recheck(g, p, &s.minions, unmatched);
    for m in s.hand.iter().take(10) {
        if let Some(x) = build_minion(g, p, m, Place::Hand, unknown, unmatched) {
            g.players[p].hand.push(HandCard {
                hid: x.eid,
                item: Item::Minion(x),
                locked: 0,
                link: 0,
                group: 0,
                group_left: 0,
                temporary: false,
                src: 0,
                combined: false,
                held: false,
                held_gold: 0,
            });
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
        let mut g = blank_game(1);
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
        for (card, data) in [("BG31_818", [0, 4, 0, 0]), ("BG31_816_G", [8, 0, 0, 0]), ("BG36_181", [8, 8, 0, 0])] {
            let (g, un) = with(card, &data);
            assert_eq!((g.players[0].stats.baller_bonus, un.len()), (3, 0), "{card}");
        }
        // "(3 times per turn.)" logs [left, 3]: none left of the Centurion's copies, not all three.
        let (g, un) = with("BG34_PreMadeChamp_200", &[0, 3, 0, 0]);
        assert_eq!((g.players[0].board[0].counter, un.len()), (3, 0));
        let (g, _) = with("BG34_PreMadeChamp_200", &[3, 3, 0, 0]);
        assert_eq!(g.players[0].board[0].counter, 0);
        // A golden Land Upheaver prints what the normal one does.
        let (g, un) = with("BG37_014_G", &[60, 40, 0, 0]);
        assert_eq!((g.players[0].stats.elementals_played, un.len()), (19, 0));
    }

    #[test]
    fn what_lasts_this_game_is_read_from_the_player() {
        let mut g = blank_game(1);
        let s: SideIn = serde_json::from_value(json!({"tier": 5, "minions": [], "power_data": {"BG37_HERO_300p": [4, 0, 0, 0], "BG20_HERO_102p": [1, 2, 0, 0]}, "player": {
            "REFRESH_ATK": 26, "REFRESH_HP": 26, "OOZES": 3, "ELEMENTAL_ATK": 2, "ELEMENTAL_HP": 1, "SPELL_OFF": 2, "BATTLECRY_OFF": 4, "TURN_TAVERN": 6, "1853": 9, "DRAGON_TAVERN_ATK": 7, "DRAGON_TAVERN_HP": 11,
            "BG34_Treasure_917": 1, "BG28_884": 2}})).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let pl = &g.players[0];
        let mut e: Vec<_> = pl.effects.iter().map(|e| (db().get(e.card).id.as_str(), e.stacks)).collect();
        e.sort();
        assert_eq!(e, [("BG34_856", 1), ("BG34_865", 2), ("BG34_Treasure_917", 1)]);
        assert_eq!((pl.stats.growing_ooze_bonus, pl.stats.spell_discount_next, pl.next_battlecry_discount, pl.scheduled.len()), (3, 2, 4, 2));
        assert_eq!((pl.stats.tavern_elemental_atk, pl.stats.tavern_elemental_hp, pl.stats.minions_bought_turn), (2, 1, 3));
        assert_eq!((pl.stats.tavern_atk, pl.stats.tavern_hp), (2, 2));
        assert_eq!((pl.stats.damage_taken_total, pl.stats.tavern_race.as_slice()), (9, [(Races::DRAGON.0, 7, 11)].as_slice()));
        assert_eq!((pl.turn_data.as_slice(), pl.tavern_turn_health), ([(db().id("BG32_873"), 6)].as_slice(), 6));
    }

    #[test]
    fn a_mission_that_gave_its_reward_gives_no_second_one() {
        let (g, un) = with("BG30_103", &[1, 0, 0, 0]);
        assert!(!g.players[0].board[0].mission_done && un.is_empty());
        let (g, un) = with("BG30_103", &[0, 0, 0, 0]);
        assert!(g.players[0].board[0].mission_done && un.is_empty());
    }
}
