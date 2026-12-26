//! A comp to follow (a guide's core and support cards), as a bias on the network's logits toward
//! the actions that build it. The guide the player picked steers the advice with it (advise.rs), and
//! ai/arena plays a guide with it to measure the guide.
//!
//! Buying a comp card, or taking one from a Discover or the Timewarped Tavern, adds `weight` to
//! copies count as the normal card. Early cards (the guide's early list) get half the weight until the
//! turn the comp is together by, and selling them costs nothing; taking a trinket the guide names
//! adds the full weight. A player following a guide also
//! levels on its schedule and refreshes for the missing cards: levelling while below the tier for
//! this turn adds one and a half times the weight (its tier by its turn, one tier less for every two turns before;
//! without a turn, the usual curve up to its highest core card's tier), refreshing while a missing
//! core card is at or below the tavern's tier half of it. Without them the network buys: where real
//! players could level they did 37% of the time and the advice never, where they could refresh or buy
//! they refreshed 23% and it 3% (270 decisions, 2026-12-23). It costs places, as the network does not
//! know how to use the higher tiers: one seat among seven real players' boards with late stats
//! doubled (384 games, se 0.07), none / level 4 refresh 2 / 6, 2 / 8, 2 placed 2.35 / 2.61 / 2.66 /
//! 2.85 (net b1) and 2.21 / 2.24 / 2.36 / 2.59 (f1); refresh 4 cost 0.6. With 6, 2 the advice levels
//! 12% of the times it can and refreshes 11-15%: more has to be learnt, not added. Nothing else changes: the value
//! still judges the placement, so a search leaves the comp where following it costs more than the bias
//!
//! That is a nudge. A guide the player picked is to be followed (taverncompass.sim.FOLLOW): a heavier weight, and `kin`,
//! for minions of its tribes, with a light `stray` from turn 5 on against those of others. Without them the network bought
//! mechs whatever was added to the comp's own cards; with a heavy `stray` or `refresh` it bought nothing at all while the
//! Tavern had nothing of the comp.

use std::sync::LazyLock;

use hsbg_engine::Game;
use hsbg_engine::actions::{A_CANCEL, A_FREEZE, A_MOVE, Action, N_BOARD, N_CHOICE, N_HAND, N_SHOP};
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::state::{Item, Minion, Pending};
use hsbg_engine::types::Races;
use serde_json::Value;

use crate::grown;

/// The bias of a core card, in logits (the policy's two best actions lie about 5 apart). Played by
/// the policy in lobbies with the comp's tribes, four seats following against four free (64
/// games a point, l11 at 253000), three players' comps and one of the network's favourite cards:
/// at 4 the followers placed as the free seats (4.51 on average, se 0.1) with 1.4-3 times as much
/// of the core on their final boards as unbiased; at 8 one comp cost 0.3 places, at 16 all of them
/// 0.6-1.2. The players' comps came together rarely even at 16 (half their core on 1-8% of the
/// final boards): the network does not play them, and pushing it there costs places.
pub const WEIGHT: f32 = 4.0;

#[derive(Clone, Debug, Default)]
pub struct Comp {
    pub core: Vec<CardId>,
    pub support: Vec<CardId>,
    pub early: Vec<CardId>,
    pub trinkets: Vec<CardId>,
    pub weight: f32,
    /// Added to levelling while below the schedule, and to refreshing while a missing core card (any,
    /// for a comp that names none) is at or below the tavern's tier.
    pub level: f32,
    pub refresh: f32,
    /// Added to buying and choosing a minion of the comp's tribes (`tribes`) that it does not name, and taken off
    /// selling one.
    pub kin: f32,
    /// Taken off buying and choosing a minion of other tribes from turn `STRAYS_FROM` on.
    pub stray: f32,
    pub tribes: Races,
    /// The tavern tier it is together at (the guide's, else its highest core card's).
    pub tier: u8,
    /// The turn it is together by (0: the guide does not say).
    pub turn: u32,
}

/// From this turn on a comp turns down minions of other tribes (`Comp::stray`).
const STRAYS_FROM: u32 = 5;

/// What the network sees after the engine's observation (`observe`): each card's worth to the comp
/// it plays by (board, hand, shop, choice options), how many normal copies of each are owned (the
/// same cards; a third makes a triple), then `GOAL_G` numbers, the comp's (6) and the tavern's
/// (`tavern`); and the comp's core cards not owned yet, then what is attached to each of the same
/// cards (its Dark Gifts, magnetized cards; the engine's observation only counts them), and the rest of
/// what is attached to those on the board. Then what has grown (grown.rs).
pub const GOAL_G: usize = 6 + TAVERN_G;
const TAVERN_G: usize = 13;
const N_OWN: usize = N_BOARD + N_HAND + N_SHOP + N_CHOICE;
pub const GOAL_F: usize = 2 * N_OWN + GOAL_G;
pub const GOAL_C: usize = 8;
/// Attachments seen of each card.
pub const N_GIFT: usize = 2;
/// More of them on the board, Deathrattles and Rallies got from others too: real boards had more than two on a
/// minion in 13% of the positions, more than eight in 4% (2026-12-26).
pub const N_MORE: usize = 10;
/// The network's observation: the engine's, the goal's and what has grown.
pub const NET_FLOATS: usize = hsbg_engine::obs::OBS_FLOATS + GOAL_F + grown::ALL_F;
pub const NET_CARDS: usize = hsbg_engine::obs::OBS_CARDS + GOAL_C + N_OWN * N_GIFT + N_BOARD * N_MORE;

/// What the network sees when seat `p` plays by `comp` (none: no worth, no comp).
pub fn observe(g: &Game, p: usize, comp: Option<&Comp>) -> hsbg_engine::obs::Observation {
    let mut o = hsbg_engine::obs::observe(g, p);
    let (nf, nc) = (o.floats.len(), o.cards.len());
    o.floats.resize(NET_FLOATS, 0.0);
    grown::observe(g, p, &mut o.floats[nf + GOAL_F..]);
    o.cards.resize(NET_CARDS, 0);
    // As the engine's observation names cards (obs.rs): 0 is no card.
    let on = &mut o.cards[nc + GOAL_C..];
    each_minion(g, p, |i, m| {
        m.attached.iter().take(N_GIFT).enumerate().for_each(|(k, x)| on[i * N_GIFT + k] = x.idx() as i32 + 1);
        if i < N_BOARD {
            let more = m.attached.iter().skip(N_GIFT).chain(&m.gained_dr).chain(&m.temp_dr).chain(&m.gained_rally);
            more.take(N_MORE).enumerate().for_each(|(k, x)| on[N_OWN * N_GIFT + i * N_MORE + k] = x.idx() as i32 + 1);
        }
    });
    let (pl, turn, f) = (&g.players[p], g.turn, &mut o.floats[nf..nf + GOAL_F]);
    let (worth, f) = f.split_at_mut(N_OWN);
    let (copies, f) = f.split_at_mut(N_OWN);
    let missing: Vec<CardId> = comp.map_or(vec![], |c| c.missing(g, p).collect());
    each_card(g, p, |i, c| copies[i] = normal_copies(g, p, c) as f32);
    tavern(g, p, &missing, &mut f[6..]);
    let Some(c) = comp else { return o };
    each_card(g, p, |i, x| worth[i] = c.worth(x, turn));
    (0..N_CHOICE).for_each(|i| worth[N_OWN - N_CHOICE + i] = c.choice_worth(g, p, i).unwrap_or(0.0));
    f[0] = if c.core.is_empty() { 0.0 } else { 1.0 };
    f[1] = c.tier_for(turn) as f32 - pl.tier as f32;
    f[2] = c.tier as f32 - pl.tier as f32;
    f[3] = if c.turn > 0 { c.turn as f32 - turn as f32 } else { 0.0 };
    f[4] = missing.len() as f32;
    f[5] = if c.wants(g, p) { 1.0 } else { 0.0 };
    missing.iter().take(GOAL_C).enumerate().for_each(|(i, x)| o.cards[nc + i] = x.idx() as i32 + 1);
    o
}

/// Every card seat `p` can act on, by its place among the network's (board, hand, shop, choice).
fn each_card(g: &Game, p: usize, mut f: impl FnMut(usize, CardId)) {
    let pl = &g.players[p];
    pl.board.iter().take(N_BOARD).enumerate().for_each(|(i, m)| f(i, m.card));
    pl.hand.iter().take(N_HAND).enumerate().for_each(|(i, h)| f(N_BOARD + i, h.item.card()));
    pl.shop.iter().take(N_SHOP).enumerate().for_each(|(i, s)| f(N_BOARD + N_HAND + i, s.item.card()));
    let at = N_OWN - N_CHOICE;
    match pl.pending.last() {
        Some(Pending::Discover { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| f(at + i, x.card())),
        Some(Pending::Timewarp { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| f(at + i, x.0.card())),
        _ => {}
    }
}

/// Every minion seat `p` can act on, by the same places.
fn each_minion(g: &Game, p: usize, mut f: impl FnMut(usize, &Minion)) {
    let pl = &g.players[p];
    let mut item = |i: usize, x: &Item| {
        if let Some(m) = x.as_minion() {
            f(i, m);
        }
    };
    pl.hand.iter().take(N_HAND).enumerate().for_each(|(i, h)| item(N_BOARD + i, &h.item));
    pl.shop.iter().take(N_SHOP).enumerate().for_each(|(i, s)| item(N_BOARD + N_HAND + i, &s.item));
    let at = N_OWN - N_CHOICE;
    match pl.pending.last() {
        Some(Pending::Discover { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| item(at + i, x)),
        Some(Pending::Timewarp { options, .. }) => options.iter().take(N_CHOICE).enumerate().for_each(|(i, x)| item(at + i, &x.0)),
        _ => {}
    }
    pl.board.iter().take(N_BOARD).enumerate().for_each(|(i, m)| f(i, m));
}

/// The copies of a card seat `p` has that are not golden yet.
fn normal_copies(g: &Game, p: usize, c: CardId) -> usize {
    let (pl, c) = (&g.players[p], normal(c));
    pl.board.iter().filter(|m| m.card == c).count() + pl.hand.iter().filter(|h| h.item.card() == c).count()
}

/// What a player works out from the tavern's rules: a tavern offers cards up to its tier only, each
/// as likely as it has copies left in the pool. Copies left as far as the seat can see (all but its
/// own and the boards it last fought, as taverncompass/pool.py), so the odds are upper bounds.
/// The chance that a refresh shows a missing core card, now and one tier up; missing core cards
/// above this tier, and the tiers up to the nearest; the chance that it shows the third copy of a
/// pair, now and one tier up; the chance of a card of the highest tier, now and one tier up;
/// refreshes the gold pays for; gold left after levelling, and the cards it buys then. Then the places
/// free in the hand once the turn ends, and the cards that may come before the next (`coming`): with no
/// place left they are lost.
fn tavern(g: &Game, p: usize, missing: &[CardId], f: &mut [f32]) {
    let pl = &g.players[p];
    let mut out: Vec<(CardId, u16)> = vec![];
    let mut take = |m: &hsbg_engine::state::Minion| out.push((normal(m.card), if m.golden { 3 } else { 1 }));
    pl.board.iter().for_each(&mut take);
    pl.hand.iter().filter_map(|h| h.item.as_minion()).for_each(&mut take);
    for q in (0..g.players.len()).filter(|&q| q != p && g.players[q].alive) {
        g.known_board(p, q).0.iter().for_each(&mut take);
    }
    let top = pl.tier;
    // One tier up, or this one at the last.
    let next = top.max((top + 1).min(g.cfg.max_regular_tier + u8::from(pl.tier7)));
    // By tier (this one and the next): copies left in all, of the missing, of pairs, of the top tier.
    let mut n = [[0u32; 4]; 2];
    for &c in &g.universe {
        let tier = db().get(c).tier;
        if tier == 0 || tier > next {
            continue;
        }
        let gone: u16 = out.iter().filter(|x| x.0 == c).map(|x| x.1).sum();
        let left = (g.cfg.pool_copies_by_tier[(tier as usize - 1).min(6)] as u32).saturating_sub(gone as u32);
        let pair = gone >= 2 && normal_copies(g, p, c) == 2;
        for (up, n) in n.iter_mut().enumerate() {
            let at = if up == 0 { top } else { next };
            if tier <= at {
                n[0] += left;
                n[1] += if missing.contains(&c) { left } else { 0 };
                n[2] += if pair { left } else { 0 };
                n[3] += if tier == at { left } else { 0 };
            }
        }
    }
    let odds = |up: usize, k: usize| {
        let at = if up == 0 { top } else { next };
        let slots = g.cfg.shop_minion_slots[(at as usize - 1).min(6)] as u32;
        let (all, want) = (n[up][0], n[up][k]);
        1.0 - (0..slots.min(all)).map(|i| (all - want).saturating_sub(i) as f32 / (all - i) as f32).product::<f32>()
    };
    let above = missing.iter().map(|&c| db().get(c).tier).filter(|&t| t > top);
    let after = pl.gold - g.upgrade_price(p);
    f.copy_from_slice(&[
        odds(0, 1),
        odds(1, 1),
        above.clone().count() as f32,
        above.min().map_or(0, |t| t - top) as f32,
        odds(0, 2),
        odds(1, 2),
        odds(0, 3),
        odds(1, 3),
        (pl.free_refreshes as i32 + pl.gold / g.refresh_price(p).max(1)) as f32,
        after as f32,
        (after.max(0) / g.minion_price(p).max(1)) as f32,
        g.cfg.hand_size as f32 - (pl.hand.iter().filter(|h| !h.temporary).count() + pl.hand_queue.len()) as f32,
        coming(pl) as f32,
    ]);
}

/// Cards that what the player has may bring to its hand between the end of this turn and the first action of the
/// next: each source once, and a Spellcraft spell of each minion that has one.
fn coming(pl: &hsbg_engine::state::Player) -> i32 {
    let gives = |c: &CardId| BRINGS[c.idx()];
    let of = |m: &Minion| {
        let own = if m.mission_done { 0 } else { gives(&m.card) };
        own + m.attached.iter().chain(&m.gained_dr).map(gives).sum::<i32>() + db().get(m.card).spellcraft.is_some() as i32
    };
    pl.board.iter().map(of).sum::<i32>() + pl.trinkets.iter().chain(&pl.rewards).chain(pl.powers.iter().map(|h| &h.card)).map(gives).sum::<i32>()
}

/// By card: how many cards its text gives at the end of the turn, in combat or as a turn starts.
static BRINGS: LazyLock<Vec<i32>> = LazyLock::new(|| db().iter().map(|d| brings(&d.text)).collect());

/// What such a sentence names. In the network's own games these were behind 95% of the cards that came in combat.
const WHEN: [&str; 13] = [
    "deathrattle", "avenge", "rally", "combat", "attack", "divine shield", "dies", " die", "deals ", "of your turn", "of each turn", "of every",
    "next turn",
];

fn brings(text: &str) -> i32 {
    let text = text.to_lowercase().replace('\n', " ");
    let of = |s: &str| {
        let mut words = s.split(' ').skip_while(|w| *w != "get").skip(1);
        match (words.next().unwrap_or(""), words.next().unwrap_or("")) {
            ("", _) => 0,
            (n, what) if n.starts_with('+') || what.starts_with("gold") && what != "golden" => 0,
            ("2" | "two", _) => 2,
            ("3" | "three", _) => 3,
            ("4" | "four", _) => 4,
            _ => 1,
        }
    };
    text.split(['.', '!']).filter(|s| WHEN.iter().any(|w| s.contains(w))).map(of).sum()
}

/// Whether seat `p` has the card (normal form), golden or not: on the board, in hand, or
/// Magnetized onto a minion of the board (as BgGame.owned).
fn owned(g: &Game, p: usize, c: CardId) -> bool {
    let pl = &g.players[p];
    pl.board.iter().any(|m| normal(m.card) == c || m.attached.iter().any(|&a| normal(a) == c)) || pl.hand.iter().any(|h| normal(h.item.card()) == c)
}

/// The tier a game usually reaches by each turn (turn 1 first).
const USUAL: [u8; 10] = [1, 2, 2, 3, 3, 4, 4, 5, 5, 6];

fn normal(c: CardId) -> CardId {
    db().normal_of(c.base())
}

impl Comp {
    /// A real player's levelling with no cards named: what the overlay plays by before it has a comp
    /// (taverncompass.sim.PACE).
    #[allow(dead_code)] // the replay's
    pub fn pace() -> Comp {
        Comp { tier: 6, turn: 10, ..Comp::from_ids(&[], &[], WEIGHT).0 }
    }

    /// From card ids (golden or not), and the ids the engine does not have.
    pub fn from_ids(core: &[String], support: &[String], weight: f32) -> (Comp, Vec<String>) {
        let mut unknown = vec![];
        let mut ids = |list: &[String]| -> Vec<CardId> {
            list.iter()
                .filter_map(|s| {
                    let c = db().find(s).map(normal);
                    if c.is_none() {
                        unknown.push(s.clone());
                    }
                    c
                })
                .collect()
        };
        let (core, support) = (ids(core), ids(support));
        let tier = core.iter().map(|&c| db().get(c).tier).max().unwrap_or(0);
        (Comp { core, support, early: vec![], trinkets: vec![], weight, level: weight * 1.5, refresh: weight * 0.5, kin: 0.0, stray: 0.0, tribes: Races::NONE, tier, turn: 0 }, unknown)
    }

    /// From `{"core": [ids], "support": [ids], "early": [ids], "trinkets": [ids], "tier": 6,
    /// "turn": 10, "weight": 2.0, "level": 3.0, "refresh": 1.0, "kin": 1.0, "stray": 1.0, "tribes": ["DRAGON"]}`
    /// (all but core optional; taverncompass.sim.comp_request), and the ids the engine does not have.
    pub fn from_json(v: &Value) -> (Comp, Vec<String>) {
        let ids = |k: &str| -> Vec<String> {
            v[k].as_array().map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect()).unwrap_or_default()
        };
        let w = v["weight"].as_f64().map(|w| w as f32).unwrap_or(WEIGHT);
        let (mut c, mut unknown) = Comp::from_ids(&ids("core"), &ids("support"), w);
        let (e, u) = Comp::from_ids(&ids("early"), &[], w);
        c.early = e.core;
        unknown.extend(u);
        // A trinket's name has several ids in the card data (taverncompass.cards): the ones the
        // engine lacks are not worth reporting.
        c.trinkets = ids("trinkets").iter().filter_map(|s| db().find(s)).collect();
        if let Some(t) = v["tier"].as_u64().filter(|&t| (1..=7).contains(&t)) {
            c.tier = t as u8;
        }
        for (k, x) in [("level", &mut c.level), ("refresh", &mut c.refresh), ("kin", &mut c.kin), ("stray", &mut c.stray)] {
            if let Some(w) = v[k].as_f64() {
                *x = w as f32;
            }
        }
        c.turn = v["turn"].as_u64().unwrap_or(0) as u32;
        c.tribes = v["tribes"].as_array().into_iter().flatten().filter_map(|t| t.as_str()).fold(Races::NONE, |r, t| Races(r.0 | Races::from_name(t).0));
        (c, unknown)
    }

    /// Whether the comp should be together by turn `turn`.
    fn together(&self, turn: u32) -> bool {
        self.turn > 0 && turn >= self.turn
    }

    /// The tier to be at on `turn`.
    fn tier_for(&self, turn: u32) -> u8 {
        if self.turn > 0 {
            let behind = self.turn.saturating_sub(turn).div_ceil(2);
            self.tier.saturating_sub(behind.min(255) as u8).max(1)
        } else {
            USUAL[(turn.max(1) as usize - 1).min(USUAL.len() - 1)].min(self.tier)
        }
    }

    /// A card's worth to the comp on `turn`: 1 for a core card, 0.5 for a support card or an early
    /// one before the comp is together, else 0.
    pub fn worth(&self, c: CardId, turn: u32) -> f32 {
        let c = normal(c);
        if self.core.contains(&c) {
            1.0
        } else if self.support.contains(&c) || (self.early.contains(&c) && !self.together(turn)) {
            0.5
        } else {
            0.0
        }
    }

    /// Its core cards seat `p` has not got yet and can get: a card of a tribe that is not in this lobby
    /// never comes, so there is nothing to refresh or level for.
    fn missing<'a>(&'a self, g: &'a Game, p: usize) -> impl Iterator<Item = CardId> + 'a {
        self.core.iter().copied().filter(move |&c| g.universe.contains(&c) && !owned(g, p, c))
    }

    /// Whether this lobby has half its core at least (else it cannot be played: guides.GuideBook.matches).
    #[allow(dead_code)] // the arena's
    pub fn possible(&self, g: &Game, p: usize) -> bool {
        2 * self.core.iter().filter(|&&c| !g.universe.contains(&c) && !owned(g, p, c)).count() <= self.core.len()
    }

    /// Whether a Refresh can show something the comp wants and the player can still buy: a missing core card at or below
    /// the tavern's tier (any, for a comp that names none).
    fn wants(&self, g: &Game, p: usize) -> bool {
        let left = g.players[p].gold - if g.players[p].free_refreshes > 0 { 0 } else { g.refresh_price(p) };
        self.core.is_empty() || left >= g.minion_price(p) && self.missing(g, p).any(|c| db().get(c).tier <= g.players[p].tier)
    }

    /// How much seat `p`'s board is like the comp's, 0 to 1: each of its seven places by its minion's worth, one of the comp's tribes that
    /// it does not name half.
    #[allow(dead_code)] // the arena's
    pub fn like(&self, g: &Game, p: usize) -> f32 {
        let of = |m: &Minion| {
            let r = db().get(normal(m.card)).races;
            self.worth(m.card, 0).max(if r != Races::NONE && r.intersects(self.tribes) { 0.5 } else { 0.0 })
        };
        g.players[p].board.iter().map(of).sum::<f32>() / N_BOARD as f32
    }

    /// How far seat `p` has got with the comp, 0 to 1: the share of its core that is on the board. The tribe alone counts nothing: a
    /// network that was paid for it filled the board with it, and got no further (2026-12-26).
    #[allow(dead_code)] // the arena's
    pub fn kept(&self, g: &Game, p: usize) -> f32 {
        let has = |c: &&CardId| g.players[p].board.iter().any(|m| normal(m.card) == **c);
        self.core.iter().filter(has).count() as f32 / self.core.len().max(1) as f32
    }

    /// The worth of option `i` of seat `p`'s open choice.
    fn choice_worth(&self, g: &Game, p: usize, i: usize) -> Option<f32> {
        match g.players[p].pending.last() {
            Some(Pending::Discover { options, .. }) => options.get(i).map(|x| self.worth(x.card(), g.turn)),
            Some(Pending::Timewarp { options, .. }) => options.get(i).map(|x| self.worth(x.0.card(), g.turn)),
            Some(Pending::Trinket { options, .. }) => options.get(i).map(|t| if self.trinkets.contains(t) { 1.0 } else { 0.0 }),
            _ => None,
        }
    }

    /// The bias of having card `c`, on `turn`: a minion of tribes the comp has nothing to do with is one less place for
    /// its own, but is what the first turns are survived with.
    fn pull(&self, c: CardId, turn: u32) -> f32 {
        let (w, r) = (self.weight * self.worth(c, turn), db().get(normal(c)).races);
        if w != 0.0 || self.tribes == Races::NONE || r == Races::NONE || r == Races::ALL {
            w
        } else if r.intersects(self.tribes) {
            self.kin
        } else if turn >= STRAYS_FROM {
            -self.stray
        } else {
            0.0
        }
    }

    /// The bias of action `a` for seat `p` of `g`.
    pub fn bonus(&self, g: &Game, p: usize, a: usize) -> f32 {
        let (pl, turn) = (&g.players[p], g.turn);
        match Action::decode(a) {
            Some(Action::Buy(i)) => pl.shop.get(i).map_or(0.0, |s| self.pull(s.item.card(), turn)),
            // Selling an early card is what it is for.
            Some(Action::Sell(i)) => pl.board.get(i).map_or(0.0, |m| if self.early.contains(&normal(m.card)) { 0.0 } else { -self.pull(m.card, turn).max(0.0) }),
            Some(Action::Choose(i)) => match pl.pending.last() {
                Some(Pending::Discover { options, .. }) => options.get(i).map_or(0.0, |x| self.pull(x.card(), turn)),
                _ => self.weight * self.choice_worth(g, p, i).unwrap_or(0.0),
            },
            Some(Action::Upgrade) if pl.tier < self.tier_for(turn) => self.level,
            Some(Action::Refresh) if self.wants(g, p) => self.refresh,
            _ => 0.0,
        }
    }

    /// Adds the bias to the legal actions' logits.
    pub fn bias(&self, g: &Game, p: usize, logits: &mut [f32], legal: &[bool]) {
        for (a, l) in logits.iter_mut().enumerate() {
            if legal.get(a).copied().unwrap_or(false) {
                *l += self.bonus(g, p, a);
            }
        }
    }
}

/// What the network chooses from for seat `p`, here and in ai/arena: the legal actions without
/// Move (board order is settled apart), without Cancel (a Hero Power then Cancel is a free way to
/// wait), and without Freeze once the whole Tavern is frozen: pressing it again only undoes it, and
/// freeze, unfreeze, freeze went on for as long as the turn did (2026-12-23).
pub fn choices(g: &Game, p: usize) -> Vec<bool> {
    let mut m = g.legal_mask(p);
    let full = m.clone();
    m[A_MOVE..A_MOVE + N_BOARD * N_BOARD].iter_mut().for_each(|x| *x = false);
    m[A_CANCEL] = false;
    let shop = &g.players[p].shop;
    if !shop.is_empty() && shop.iter().all(|s| s.frozen) {
        m[A_FREEZE] = false;
    }
    if m.iter().any(|&x| x) { m } else { full }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The tavern's facts for seat 0 with these core cards missing.
    fn facts(g: &Game, missing: &[CardId]) -> Vec<f32> {
        let mut f = vec![0.0; TAVERN_G];
        tavern(g, 0, missing, &mut f);
        f
    }

    #[test]
    fn what_a_card_may_bring_is_told_by_its_text() {
        let of = |id: &str| brings(&db().get(db().id(id)).text);
        // Flying Monkey, golden: "Deathrattle: Get 4 ..."; Bot Launcher: a Mission of the combat gives two;
        // Patient Scout only when it is sold.
        assert_eq!((of("BG37_326"), of("BG37_326_G"), of("BG37_180"), of("BG24_715")), (2, 4, 2, 0));
        assert_eq!(brings("After you sell a minion, get a Tavern Coin. Your minions attack twice."), 0);
        assert_eq!(brings("At the start of your turn, get 2 Gold."), 0);
    }

    #[test]
    fn a_card_above_the_tavern_cannot_show_and_can_one_tier_up() {
        let mut g = Game::new(7, Default::default());
        let of = |g: &Game, t: u8| *g.universe.iter().find(|&&c| db().get(c).tier == t).unwrap();
        g.players[0].tier = 3;
        let (own, next, far) = (of(&g, 3), of(&g, 4), of(&g, 6));
        let f = facts(&g, &[own]);
        assert!(f[0] > 0.0 && f[1] > 0.0 && f[2] == 0.0);
        let f = facts(&g, &[next]);
        assert!(f[0] == 0.0 && f[1] > 0.0 && f[2] == 1.0 && f[3] == 1.0);
        let f = facts(&g, &[far]);
        assert!(f[0] == 0.0 && f[1] == 0.0 && f[2] == 1.0 && f[3] == 3.0);
        // Four draws without replacement from the copies at or below tier 3 (nobody holds any yet).
        let copies = |t: u8| g.cfg.pool_copies_by_tier[t as usize - 1] as f32;
        let all: f32 = g.universe.iter().map(|&c| db().get(c).tier).filter(|&t| (1..=3).contains(&t)).map(copies).sum();
        let none: f32 = (0..4).map(|i| (all - copies(3) - i as f32) / (all - i as f32)).product();
        assert!((facts(&g, &[own])[0] - (1.0 - none)).abs() < 1e-5);
        // A core card of a tribe that is not in this lobby is not one to wait for.
        let absent = (0..db().len()).map(|i| CardId(i as u32)).find(|&c| {
            let d = db().get(c);
            d.pools.minion && d.tier == 2 && !d.races.is_none() && !d.races.intersects(g.lobby_races) && !g.universe.contains(&c)
        });
        let c = Comp { core: vec![absent.unwrap()], ..Default::default() };
        assert!(!c.wants(&g, 0) && !c.possible(&g, 0) && c.missing(&g, 0).next().is_none());
        let c = Comp { core: vec![own], ..Default::default() };
        g.players[0].gold = g.refresh_price(0) + g.minion_price(0);
        assert!(c.wants(&g, 0) && c.possible(&g, 0));
        g.players[0].gold -= 1; // shown, it could not be bought
        assert!(!c.wants(&g, 0));
        // A core card Magnetized onto a minion is still owned.
        let (magnet, host) = (db().find("BG32_172").unwrap(), db().find("BG26_146").unwrap());
        let c = Comp { core: vec![magnet], ..Default::default() };
        let mut h = g.clone();
        assert!(!owned(&h, 0, magnet));
        let mut m = hsbg_engine::state::Minion::new(h.alloc_eid(), host);
        m.attached.push(magnet);
        h.players[0].board.push(m);
        assert!(owned(&h, 0, magnet) && c.missing(&h, 0).next().is_none());
        // The last tier has no next one.
        g.players[0].tier = g.cfg.max_regular_tier;
        let f = facts(&g, &[far]);
        assert_eq!(f[0], f[1]);
    }
}
