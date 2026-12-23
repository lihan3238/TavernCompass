//! Sides of a combat as the overlay logs them (`SideIn`), set up in an engine game: shared by
//! bgsim and tools/complab, which compile it against their own engine versions.

use std::collections::BTreeMap;

use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::engine::{Place, apply_bonuses_at};
use hsbg_engine::script::{Shown, script};
use hsbg_engine::state::{DeityState, HandCard, HeroPowerState, Item, Minion, SummonDr};
use hsbg_engine::types::Kw;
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
    ("RESILIENT", Kw::RESILIENT),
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
    if c.is_none() && !unknown.iter().any(|u| u == id) {
        unknown.push(id.to_string());
    }
    c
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

/// Dancin' Deryl's power and the enchantment of each hat it gave.
const HATS: (&str, &str) = ("TB_BaconShop_HP_042", "TB_BaconShop_HP_042e");

/// Search the counter that makes the card show the logged numbers (`data`). The engine's `shown`
/// follows the card text, the log the card's own slots, which can differ (Sky Admiral Rogers logs
/// only the Gold left, Colossus the bonus and then the damage): in order first, then a counter
/// whose numbers are all logged, then one that shows every nonzero logged number. `set` puts the
/// value tried where the card keeps it (its counter, or a Mission's progress). None: no value
/// does, or the card shows nothing that changes.
fn counter_for(g: &mut Game, p: usize, x: &Minion, data: &[i32], set: fn(&mut Minion, i32)) -> Option<i32> {
    let f = script(x.card).and_then(|s| s.shown)?;
    let logged: Vec<i32> = data.iter().copied().filter(|d| *d != 0).collect();
    // Every number of `a` in `b`, each used once.
    let within = |a: &[i32], b: &[i32]| {
        let mut b = b.to_vec();
        a.iter().all(|v| b.iter().position(|w| w == v).map(|i| b.swap_remove(i)).is_some())
    };
    let mut m = x.clone();
    g.with_recruit(p, |c| {
        let mut find = |ok: &dyn Fn(&[i32]) -> bool| {
            (0..=2000).find(|&k| {
                set(&mut m, k);
                let v = f(c, &Shown { side: 0, card: m.card, golden: m.golden, minion: Some(&m), data: 0 });
                !v.is_empty() && ok(&v)
            })
        };
        find(&|v| v.iter().zip(data).all(|(a, b)| a == b) && v.len().min(data.len()) > 0)
            .or_else(|| find(&|v| within(v, data)))
            .or_else(|| find(&|v| within(&logged, v)))
    })
}

/// Set the counter of player `p`'s power `card` so that it shows the logged numbers (`data`), each in
/// its slot: Ozumat's Tentacle is 2/2 and grows with each minion sold (2026-12-23: every power but
/// Broodmother's fought as if new). As it was when no counter shows them.
fn power_counter(g: &mut Game, p: usize, card: CardId, data: &[i32]) {
    let Some(f) = script(card).and_then(|s| s.shown) else { return };
    let was = g.players[p].power_of_mut(card).map_or(0, |h| h.counter);
    let fits = |k: i32, g: &mut Game| {
        if let Some(h) = g.players[p].power_of_mut(card) {
            h.counter = k;
        }
        let v = g.with_recruit(p, |c| f(c, &Shown { side: 0, card, golden: false, minion: None, data: 0 }));
        data.iter().enumerate().all(|(i, d)| *d == 0 || v.get(i) == Some(d))
    };
    if !std::iter::once(was).chain(0..=2000).any(|k| fits(k, g)) {
        fits(was, g);
    }
}

/// The minion `m` describes, for player `p`'s `place` (Board also for one summoned in combat).
pub fn build_minion(g: &mut Game, p: usize, m: &MinionIn, place: Place, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Minion> {
    let card = find(&m.card, unknown)?;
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
        // "Deathrattle: Summon a (Golden) Timewarped Nightmare", given by one: the game marks it with the
        // enchantment of Recurring Nightmare, which is not in the pool now.
        if let Some(golden) = ["BG26_055e", "BG26_055_Ge"].iter().position(|k| *k == e.as_str()) {
            if let Some(card) = db().find(["BG37_Giant_822", "BG37_Giant_822_G"][golden]) {
                x.summon_dr.push(SummonDr { card, n: 1, ..Default::default() });
            }
        }
    }
    if !m.data.is_empty() {
        let progress = |g: &mut Game, x: &mut Minion| {
            let k = counter_for(g, p, x, &m.data, |m, k| m.mission_progress = k)?;
            x.mission_progress = k;
            x.mission_done = k >= g.with_recruit(p, |c| c.mission_goal_of(x.card));
            Some(k)
        };
        match counter_for(g, p, &x, &m.data, |m, k| m.counter = k) {
            Some(k) => x.counter = k,
            None if db().get(x.card).mission && progress(g, &mut x).is_some() => {}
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
        if let Some(h) = find(&s.hero, unknown) {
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
        if let Some(c) = db().find(x) {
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
    // "Improve your future Ballers" is the player's: each Baller shows what it gives now.
    let baller = |m: &&MinionIn| ["BG31_816", "BG31_818"].contains(&m.card.trim_end_matches("_G"));
    if let Some(m) = s.minions.iter().chain(&s.hand).find(baller) {
        let g = if m.golden || m.card.ends_with("_G") { 2 } else { 1 };
        st.baller_bonus = (m.data.iter().copied().max().unwrap_or(0) / g - 1).max(0);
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
