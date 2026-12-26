//! Card scripts and hooks that belong to the 37.2.0 systems (`upg372_sys`).
//!
//! Only "system level" content: tokens (Growing Ooze, Echoing Roar and so on) and player-level hooks that serve those
//! systems alone; ordinary card scripts go in the `upg372_new_*` modules.
//! Registered through `content/mod.rs::all_scripts`.


use super::*;

// ── Cards with cross-game or hidden information ─────────────────────────────

/// Draw up to `n` different cards from `cards` at random without replacement (Discover options).
fn pick_distinct(c: &mut Ctx, cards: Vec<CardId>, n: usize) -> Vec<CardId> {
    let mut idx: Vec<usize> = (0..cards.len()).collect();
    for i in (1..idx.len()).rev() {
        let j = c.g.rng.below(i + 1);
        idx.swap(i, j);
    }
    let mut out: Vec<CardId> = Vec::new();
    for k in idx {
        let card = cards[k];
        if !out.contains(&card) {
            out.push(card);
        }
        if out.len() >= n {
            break;
        }
    }
    out
}

/// Timewarped Thief / Master Thief: Discover a minion from your warband last game. It keeps its keywords, and
/// its stats unless the text sets them. The engine knows one game: the warband of now stands in for the last.
fn timewarped_thief(c: &mut Ctx, me: Me, set_stats: Option<(i32, i32)>) {
    let warband = c.boards[me.side].clone();
    let picks = pick_distinct(c, warband.iter().map(|m| m.card).collect(), 3);
    let options = picks
        .into_iter()
        .filter_map(|card| warband.iter().find(|m| m.card == card))
        .map(|like| {
            let mut m = c.new_minion(me.side, like.card);
            let (atk, hp) = set_stats.unwrap_or((like.atk, like.hp));
            m.set_stats(atk, hp);
            m.kw = like.kw;
            Item::Minion(m)
        })
        .collect::<Vec<_>>();
    if !options.is_empty() {
        c.offer_discover(me.side, me.card, options);
    }
}

/// Timewarped Holmes, Activate (0): "Guess which minion is in your next opponent's warband to get a copy of
/// it": two minions, as the Hero Power shows them (7 of 7 logged guesses).
fn holmes_activate(c: &mut Ctx, me: Me, _target: EntityId) {
    super::heroes_gen::offer_guess(c, me);
}

/// The pick, if that warband had it; the golden one gives another.
fn holmes_pick(c: &mut Ctx, side: Side, source: CardId, item: Item) -> Option<Item> {
    if db().normal_of(source) != cid("BG37_Giant_910") {
        return Some(item);
    }
    let theirs = c.g.fought_board(c.g.next_met(c.owner[side]?)?);
    if !theirs.iter().any(|m| db().normal_of(m.card) == db().normal_of(item.card())) {
        return None;
    }
    if db().get(source).normal.is_some() {
        c.give_card(side, item.card());
    }
    Some(item)
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // Growing Ooze (BG36_305, 37.2 system token): "If you discard this, give your minions
        // and Deity +2/+1. Improve future Growing Oozes." The discard runs in `on_discard` (the
        // card has left the hand by then); the text shows the improved amounts.
        (
            "BG36_305",
            Script {
                shown: Some(|c, sh| {
                    let k = 1 + c
                        .player_ref(sh.side)
                        .map_or(0, |p| p.stats.growing_ooze_bonus.max(0));
                    vec![sh.num(0) * k, k]
                }),
                ..E
            },
        ),
        // Vanessa the Ringleader (BG37_HERO_300p Strategic Edge): "Discover a Tier 1 minion.
        // (Improved by each minion you've bought this turn!)" -> Tier 1 + bought-this-turn.
        (
            "BG37_HERO_300p",
            Script {
                hero_power: Some(|c, me, _| {
                    let bought = c
                        .player_ref(me.side)
                        .map_or(0, |p| p.stats.minions_bought_turn.max(0));
                    let tier = (me.num(0) + bought).clamp(1, 6) as u8;
                    c.discover_minion(me.side, me.card, 3, |d| {
                        d.tier == tier && d.pools.minion
                    });
                }),
                ..E
            },
        ),
        // Eternus (BG37_HERO_301p Dawn of the Infinite): skip your first turn to visit the Major
        // Timewarp instead (`heroes::own_visit`); lock the cards you buy until 45 Gold has been spent.
        (
            "BG37_HERO_301p",
            Script {
                on_attach: Some(|c, me| {
                    if let Some(p) = c.player(me.side) {
                        p.buy_lock_until_gold = me.num(0);
                    }
                }),
                start_of_turn: Some(|c, me| {
                    if c.g.turn == 1
                        && let Some(p) = c.player(me.side)
                    {
                        p.gold = 0;
                        p.skipping = true;
                    }
                }),
                shown: Some(|c, sh| {
                    let left = c
                        .player_ref(sh.side)
                        .map_or(0, |p| p.buy_lock_until_gold);
                    vec![sh.num(0), left]
                }),
                flags: flag::PASSIVE,
                hero_power_uses: 0,
                ..E
            },
        ),
        // Timewarped Master Thief / Thief (37.2): Discover from the injected last-game warband.
        (
            "BG34_Treasure_902",
            Script {
                spell: Some(|c, me, _| timewarped_thief(c, me, None)),
                ..E
            },
        ),
        (
            "BG34_Treasure_966",
            Script {
                spell: Some(|c, me, _| {
                    timewarped_thief(c, me, Some((me.own(0), me.own(1))));
                }),
                ..E
            },
        ),
        // Timewarped Holmes (37.2): Activate(0) guess against the next opponent's warband.
        (
            "BG37_Giant_910",
            Script {
                activate: Some((TargetSpec::None, holmes_activate)),
                discover_pick: Some(holmes_pick),
                ..E
            },
        ),
    ]
}
