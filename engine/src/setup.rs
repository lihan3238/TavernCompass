//! Cards put into a game from outside the rules, for a situation that is made up: the arena's hands to start
//! from, complab's warbands, tests.

use crate::cards::{CardId, CardKind, db};
use crate::engine::Game;
use crate::script::{Me, script};
use crate::state::{Item, ShopSlot};
use crate::types::PlayerId;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Zone {
    Board,
    Hand,
    Shop,
}

impl Game {
    /// A minion (`stats`: other than the card's), last in the zone. Not where there is no room for it.
    pub fn put_minion(&mut self, p: PlayerId, zone: Zone, card: CardId, stats: Option<(i32, i32)>) {
        let mut m = self.with_recruit(p, |c| c.new_minion(0, card));
        if let Some((atk, hp)) = stats {
            m.set_stats(atk, hp);
        }
        self.put(p, zone, Item::Minion(m));
    }

    /// A spell, last in the hand or the Tavern.
    pub fn put_spell(&mut self, p: PlayerId, zone: Zone, card: CardId) {
        self.put(p, zone, Item::Spell { card, data: 0 });
    }

    fn put(&mut self, p: PlayerId, zone: Zone, item: Item) {
        match (zone, item) {
            (Zone::Board, Item::Minion(m)) if self.players[p].board.len() < self.cfg.board_size => self.players[p].board.push(m),
            (Zone::Board, _) => {}
            (Zone::Hand, item) => {
                self.with_recruit(p, |c| c.add_to_hand(0, item));
            }
            (Zone::Shop, item) => {
                let sid = item.as_minion().map_or_else(|| self.alloc_eid(), |m| m.eid);
                self.players[p].shop.push(ShopSlot::new(sid, item));
            }
        }
    }

    /// Empties a zone; its minions go back to the pool.
    pub fn clear(&mut self, p: PlayerId, zone: Zone) {
        let pl = &mut self.players[p];
        let gone: Vec<Item> = match zone {
            Zone::Board => std::mem::take(&mut pl.board).into_iter().map(Item::Minion).collect(),
            Zone::Hand => std::mem::take(&mut pl.hand).into_iter().map(|h| h.item).collect(),
            Zone::Shop => std::mem::take(&mut pl.shop).into_iter().map(|s| s.item).collect(),
        };
        gone.iter().filter_map(|x| x.as_minion()).for_each(|m| self.pool.return_minion(m));
    }

    /// A trinket or a Quest Reward, with what it does as it is taken.
    pub fn own(&mut self, p: PlayerId, card: CardId) {
        let pl = &mut self.players[p];
        if db().get(card).kind == CardKind::QuestReward { pl.rewards.push(card) } else { pl.trinkets.push(card) }
        if let Some(taken) = script(card).and_then(|s| s.on_attach) {
            self.with_recruit(p, |c| {
                let src = c.src.replace(card);
                taken(c, Me { side: 0, eid: 0, card, golden: false, opt: 0, pos: 0, data: 0 });
                c.src = src;
                c.resolve_deaths();
            });
        }
    }
}
