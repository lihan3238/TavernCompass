//! bgsim: combat odds for the overlay.
//!
//! Reads one JSON request per line on stdin, writes one JSON answer per line on stdout:
//!   {"n": 10000, "seed": 7, "turn": 7, "a": SIDE, "b": SIDE, "ghost": false}
//!   SIDE = {"hero": "BG21_HERO_020", "powers": ["BG21_HERO_020p"], "tier": 6, "health": 30, "armor": 0,
//!           "minions": [{"card": "BG37_180_G", "atk": 11, "hp": 7, "max_hp": 7, "golden": true,
//!                        "kw": {"DIVINE_SHIELD": 1}, "data": [5, 5, 0, 0], "ench": ["BG32_172e"], "tier": 4}],
//!           "player": {"BACON_BLOODGEMBUFFATKVALUE": 1}, "deity": ["BGFYM_009", 13, 10],
//!           "power_data": {"BG22_HERO_305p": [9, 0, 8, 0]}, "secrets": ["TB_Bacon_Secrets_15"]}
//! `turn` is the game turn of the combat (hero powers that unlock on a turn check it). `deity` is
//! the side's Deity and its stats as the combat starts: it joins the fight when it awakens.
//! `data` is the minion's TAG_SCRIPT_DATA_NUM_1..4: the numbers its text shows now. A card that
//! improves keeps its state in the engine's `counter`; it is found by searching for the counter
//! whose shown numbers are these. `ench` are the minion's enchantments: those of a Magnetic
//! minion or a Dark Gift become attachments, whose effects (a Deathrattle...) the engine runs, and
//! so do Battlecruiser Upgrades, by `ench_data` (each enchantment's TAG_SCRIPT_DATA_NUM_1).
//! `ench_data2` are their TAG_SCRIPT_DATA_NUM_2: with the first, a Magnetic minion's stats, of
//! every copy magnetized onto this one (`stacked`).
//! Stats are not derived from either: `atk`/`hp` already contain everything. `power_data` is a
//! hero power's TAG_SCRIPT_DATA_NUM_1..4, read where the engine keeps that state (`POWER_DATA`).
//! Answer: {"n", "win", "tie", "loss", "dmg_win": [count per damage], "dmg_loss": [...],
//!          "truncated", "unknown": [card ids the engine does not have],
//!          "unmatched": [cards whose shown numbers no counter reproduces]}. Damage is uncapped
//! (tier + surviving minion tiers); the caller applies the early-game cap.
//! Side a is "us": win means a won.

use std::collections::BTreeMap;
use std::io::{BufRead, Write};

use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, CardKind, db};
use hsbg_engine::script::{Shown, script};
use hsbg_engine::state::{DeityState, HandCard, HeroPowerState, Item, Minion};
use hsbg_engine::types::Kw;
use hsbg_engine::{Game, RulesConfig};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
struct MinionIn {
    card: String,
    atk: i32,
    hp: i32,
    #[serde(default)]
    max_hp: Option<i32>,
    #[serde(default)]
    golden: bool,
    #[serde(default)]
    kw: BTreeMap<String, i32>,
    #[serde(default)]
    data: Vec<i32>,
    #[serde(default)]
    ench: Vec<String>,
    #[serde(default)]
    ench_data: Vec<i32>,
    #[serde(default)]
    ench_data2: Vec<i32>,
    /// For a minion loaded into a hero power: that power (Tavish's Lock and Load).
    #[serde(default)]
    power: String,
    /// The minion's Tavern Tier as the game has it now (a patch can move a minion before the
    /// engine's card data follows); it counts in the damage a winner deals. 0: the engine's.
    #[serde(default)]
    tier: u8,
}

#[derive(Deserialize)]
struct SideIn {
    #[serde(default)]
    hero: String,
    #[serde(default)]
    powers: Vec<String>,
    #[serde(default)]
    power_data: BTreeMap<String, Vec<i32>>,
    /// The side's Secrets in play (Akazamzarak's).
    #[serde(default)]
    secrets: Vec<String>,
    #[serde(default = "one")]
    tier: u8,
    #[serde(default)]
    health: Option<i32>,
    #[serde(default)]
    armor: i32,
    #[serde(default)]
    minions: Vec<MinionIn>,
    #[serde(default)]
    player: BTreeMap<String, i32>,
    /// Minions loaded into a hero power, summoned and fired at the start of combat.
    #[serde(default)]
    loaded: Vec<MinionIn>,
    /// The side's Deity (card, attack, health), if it has one.
    #[serde(default)]
    deity: Option<(String, i32, i32)>,
    /// Trinkets and Quest Rewards (other cards held are left out). Set as owned, without what
    /// taking them does: their shop effects are already in the logged numbers.
    #[serde(default)]
    extras: Vec<String>,
    /// Minions in hand: some act from there at the start of combat (Flighty Scout), others are
    /// summoned from it (Expert Aviator, Diremuck Forager).
    #[serde(default)]
    hand: Vec<MinionIn>,
}

fn one() -> u8 {
    1
}

#[derive(Deserialize)]
struct Request {
    #[serde(default = "default_n")]
    n: u32,
    #[serde(default)]
    seed: u64,
    a: SideIn,
    b: SideIn,
    #[serde(default)]
    ghost: bool,
    #[serde(default)]
    turn: u32,
}

fn default_n() -> u32 {
    1000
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
fn blank_game(seed: u64) -> Game {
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

fn find(id: &str, unknown: &mut Vec<String>) -> Option<CardId> {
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

/// Enchantments whose engine card does more than the game does now, and how many of them one
/// engine card stands for. Unholy Ritual summons one Skeleton (a hotfix: one excess summon per
/// Ritual in the log), the engine's two: half as many, rounded up. Drop an entry when the engine
/// has the game's number.
const PER_ENGINE_CARD: [(&str, usize); 1] = [("BG37_900e", 2)];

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

/// Search the counter that makes the card show the logged numbers (`data`). None: no counter
/// does, or the card shows nothing that changes.
fn counter_for(g: &mut Game, p: usize, x: &Minion, data: &[i32]) -> Option<i32> {
    let f = script(x.card).and_then(|s| s.shown)?;
    let mut m = x.clone();
    g.with_recruit(p, |c| {
        (0..=2000).find(|&k| {
            m.counter = k;
            let v = f(c, &Shown { side: 0, card: m.card, golden: m.golden, minion: Some(&m), data: 0 });
            !v.is_empty() && v.iter().zip(data).all(|(a, b)| a == b) && v.len().min(data.len()) > 0
        })
    })
}

fn build_minion(g: &mut Game, p: usize, m: &MinionIn, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) -> Option<Minion> {
    let card = find(&m.card, unknown)?;
    let mut x = g.with_recruit(p, |c| c.new_minion(0, card));
    let mut seen: BTreeMap<&str, usize> = BTreeMap::new();
    for (i, e) in m.ench.iter().enumerate() {
        let k = seen.entry(e.as_str()).or_default();
        *k += 1;
        let per = PER_ENGINE_CARD.iter().find(|(id, _)| id == e).map_or(1, |(_, n)| *n);
        if let Some(a) = attachment(e).filter(|_| (*k - 1) % per == 0) {
            let n = (m.ench_data.get(i).copied().unwrap_or(0), m.ench_data2.get(i).copied().unwrap_or(0));
            for _ in 0..stacked(a, n.0, n.1) {
                x.attach(a, 0);
            }
        }
        for a in upgrades(e, m.ench_data.get(i).copied().unwrap_or(0)) {
            x.attach(a, 0);
        }
    }
    if m.data.iter().any(|d| *d != 0) {
        match counter_for(g, p, &x, &m.data) {
            Some(k) => x.counter = k,
            None if script(x.card).is_some_and(|s| s.shown.is_some()) && !unmatched.contains(&m.card) => {
                unmatched.push(m.card.clone())
            }
            None => {}
        }
    }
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

fn set_side(g: &mut Game, p: usize, s: &SideIn, unknown: &mut Vec<String>, unmatched: &mut Vec<String>) {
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
    let built: Vec<(&MinionIn, Minion)> = s
        .minions
        .iter()
        .filter_map(|m| build_minion(g, p, m, unknown, unmatched).map(|x| (m, x)))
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
    g.players[p].board = built.into_iter().map(|(_, x)| x).collect();
    for m in s.hand.iter().take(10) {
        if let Some(x) = build_minion(g, p, m, unknown, unmatched) {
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
        if let (Some(power), Some(x)) = (find(&m.power, unknown), build_minion(g, p, m, unknown, unmatched)) {
            g.players[p].owed.push((power, x, true));
        }
    }
}

struct Tally {
    win: u32,
    tie: u32,
    loss: u32,
    truncated: u32,
    dmg_win: Vec<u32>,
    dmg_loss: Vec<u32>,
}

impl Tally {
    fn new() -> Self {
        Tally { win: 0, tie: 0, loss: 0, truncated: 0, dmg_win: vec![0; 64], dmg_loss: vec![0; 64] }
    }
    fn add(&mut self, o: &Tally) {
        (self.win, self.tie, self.loss, self.truncated) =
            (self.win + o.win, self.tie + o.tie, self.loss + o.loss, self.truncated + o.truncated);
        for d in 0..64 {
            self.dmg_win[d] += o.dmg_win[d];
            self.dmg_loss[d] += o.dmg_loss[d];
        }
    }
}

/// Runs `range` of the combat set up in `g` (`raised`: see answer).
fn run_range(g: &Game, seed: u64, ghost: bool, raised: Option<(usize, i32)>, range: std::ops::Range<u32>) -> Tally {
    let mut t = Tally::new();
    for i in range {
        let mut c = g.clone();
        c.rng = hsbg_engine::rng::Rng::new(seed ^ (0x9E37_79B9u64.wrapping_mul(i as u64 + 1)));
        let out = if ghost {
            c.ghost_player = Some(1);
            let board = c.players[1].board.clone();
            let tier = c.players[1].tier;
            c.simulate_combat(0, None, Some((board, tier)))
        } else {
            c.simulate_combat(0, Some(1), None)
        };
        if out.truncated {
            t.truncated += 1;
        }
        let lowered = match raised {
            Some((lo, diff)) if out.winner == lo as u8 => diff,
            _ => 0,
        };
        let d = ((out.damage - lowered).max(0) as usize).min(63);
        match out.winner {
            0 => {
                t.win += 1;
                t.dmg_win[d] += 1;
            }
            1 => {
                t.loss += 1;
                t.dmg_loss[d] += 1;
            }
            _ => t.tie += 1,
        }
    }
    t
}

fn answer(req: Request) -> Value {
    let (mut unknown, mut unmatched) = (vec![], vec![]);
    let mut g = blank_game(req.seed);
    if req.turn > 0 {
        g.turn = req.turn;
    }
    set_side(&mut g, 0, &req.a, &mut unknown, &mut unmatched);
    set_side(&mut g, 1, &req.b, &mut unknown, &mut unmatched);
    // With as many minions on each side, the game flips a coin for who attacks first; the engine
    // lets the higher Tavern Tier go first (combat.rs first_attacker), which the logged combats
    // contradict (equal counts, tiers apart: the lower tier attacked first 7 times of 10). So
    // the lower side fights at the higher tier, and when it wins its damage loses the difference
    // (the winner's tier counts in it). Its effects that pick by Tavern Tier pick a tier higher.
    let raised = if g.players[0].board.len() == g.players[1].board.len() && g.players[0].tier != g.players[1].tier {
        let lo = usize::from(g.players[1].tier < g.players[0].tier);
        let diff = g.players[1 - lo].tier - g.players[lo].tier;
        g.players[lo].tier += diff;
        Some((lo, diff as i32))
    } else {
        None
    };
    let n = req.n.clamp(1, 20000);
    // The runs are split between threads (half the cores, at most 4: the game needs the rest);
    // each run's seed depends only on its index, so the answer is the same however many.
    let threads = std::thread::available_parallelism().map_or(1, |c| (c.get() / 2).clamp(1, 4)).min(n as usize);
    let (g, ghost) = (&g, req.ghost);
    let seed = req.seed;
    let parts: Vec<Tally> = std::thread::scope(|sc| {
        let handles: Vec<_> = (0..threads)
            .map(|t| {
                let (lo, hi) = (n * t as u32 / threads as u32, n * (t as u32 + 1) / threads as u32);
                sc.spawn(move || run_range(g, seed, ghost, raised, lo..hi))
            })
            .collect();
        handles.into_iter().map(|h| h.join().expect("a simulation thread panicked")).collect()
    });
    let mut all = Tally::new();
    for p in parts {
        all.add(&p);
    }
    let Tally { win, tie, loss, truncated, dmg_win, dmg_loss } = all;
    let trim = |v: Vec<u32>| {
        let end = v.iter().rposition(|x| *x > 0).map_or(0, |i| i + 1);
        v[..end].to_vec()
    };
    json!({"n": n, "win": win, "tie": tie, "loss": loss, "dmg_win": trim(dmg_win), "dmg_loss": trim(dmg_loss),
           "truncated": truncated, "unknown": unknown, "unmatched": unmatched})
}

fn main() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Request>(&line) {
            Ok(req) => match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| answer(req))) {
                Ok(v) => v,
                Err(_) => json!({"error": "engine panic"}),
            },
            Err(e) => json!({"error": format!("bad request: {e}")}),
        };
        if writeln!(out, "{reply}").and_then(|_| out.flush()).is_err() {
            break;
        }
    }
}
