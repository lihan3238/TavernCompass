//! A comp to follow (a guide's core and support cards), as a bias on the network's logits toward
//! the actions that build it. The player's pinned guide steers the advice and the plan with it
//! (advise.rs, plan.rs), and ai/arena plays a guide with it to measure the guide.
//!
//! Buying a comp card, or taking one from a Discover or the Timewarped Tavern, adds `weight` to
//! the action's logit (core) or half of it (support); selling one takes as much away. Golden
//! copies count as the normal card. Early cards (the guide's 过渡) get half the weight until the
//! turn the comp is together by, and selling them costs nothing; taking a trinket the guide names
//! adds the full weight. A player following a guide also
//! levels on its schedule and refreshes for the missing cards: levelling while below the tier for
//! this turn adds half the weight (its tier by its turn, one tier less for every two turns before;
//! without a turn, the usual curve up to its highest core card's tier), refreshing while a missing
//! core card is at or below the tavern's tier a quarter. Nothing else changes: the value still
//! judges the placement, so a search leaves the comp where following it costs more than the bias
//! is worth.

use hsbg_engine::Game;
use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::state::Pending;
use serde_json::Value;

/// The bias of a core card, in logits (the policy's two best actions lie about 5 apart). Played by
/// the policy in lobbies with the comp's tribes, four seats following against four free (tcai.comps,
/// 64 games a point, l11 at 253000), three players' comps and one of the network's favourite cards:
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
    /// The tavern tier it is together at (the guide's, else its highest core card's).
    pub tier: u8,
    /// The turn it is together by (0: the guide does not say).
    pub turn: u32,
}

/// The tier a game usually reaches by each turn (turn 1 first).
const USUAL: [u8; 10] = [1, 2, 2, 3, 3, 4, 4, 5, 5, 6];

fn normal(c: CardId) -> CardId {
    db().normal_of(c.base())
}

impl Comp {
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
        (Comp { core, support, early: vec![], trinkets: vec![], weight, tier, turn: 0 }, unknown)
    }

    /// From `{"core": [ids], "support": [ids], "early": [ids], "trinkets": [ids], "tier": 6,
    /// "turn": 10, "weight": 2.0}`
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
        c.turn = v["turn"].as_u64().unwrap_or(0) as u32;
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

    /// The bias of action `a` for seat `p` of `g`.
    pub fn bonus(&self, g: &Game, p: usize, a: usize) -> f32 {
        let (pl, turn) = (&g.players[p], g.turn);
        let w = match Action::decode(a) {
            Some(Action::Buy(i)) => pl.shop.get(i).map(|s| self.worth(s.item.card(), turn)),
            // Selling an early card is what it is for.
            Some(Action::Sell(i)) => pl.board.get(i).map(|m| if self.early.contains(&normal(m.card)) { 0.0 } else { -self.worth(m.card, turn) }),
            Some(Action::Choose(i)) => match pl.pending.last() {
                Some(Pending::Discover { options, .. }) => options.get(i).map(|x| self.worth(x.card(), turn)),
                Some(Pending::Timewarp { options, .. }) => options.get(i).map(|x| self.worth(x.0.card(), turn)),
                Some(Pending::Trinket { options, .. }) => options.get(i).map(|t| if self.trinkets.contains(t) { 1.0 } else { 0.0 }),
                _ => None,
            },
            Some(Action::Upgrade) => (pl.tier < self.tier_for(turn)).then_some(0.5),
            Some(Action::Refresh) => {
                let owned = |c: CardId| {
                    pl.board.iter().any(|m| normal(m.card) == c) || pl.hand.iter().any(|h| normal(h.item.card()) == c)
                };
                self.core.iter().any(|&c| db().get(c).tier <= pl.tier && !owned(c)).then_some(0.25)
            }
            _ => None,
        };
        self.weight * w.unwrap_or(0.0)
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
