//! 37.2: more Timewarped minions.


use super::*;
use crate::script::{Hook, minion_has};

const SATELLITE: &str = "BG34_Giant_610t"; // 4/4 Magnetic Satellite
const GOLDRINNS_BLESSING: &str = "BG37_320"; // Tavern spell: your Beasts +2/+2 this game

/// "Get `n` random Tavern spells that give stats" (Tier <= your Tavern Tier).
fn get_stat_spells(c: &mut Ctx, side: Side, n: usize) {
    let tier = c.tier(side);
    for _ in 0..n {
        if let Some(s) =
            c.random_spell(|d| d.tier <= tier && crate::script::is_stat_spell(d.cid))
        {
            c.give_card(side, s);
        }
    }
}

/// Timewarped Magnetron: after you cast 2 Tavern spells, Magnetize a 4/4 Satellite to all your
/// Mechs (golden: twice on each Mech).
fn magnetron(c: &mut Ctx, me: Me) {
    let Some(m) = c.minion_mut(me.eid) else { return };
    m.counter += 1;
    if m.counter < me.num(0) {
        return;
    }
    if let Some(m) = c.minion_mut(me.eid) {
        m.counter = 0;
    }
    let mechs: Vec<EntityId> = c.friendly_where(me.side, |m| m.is(Races::MECH));
    for host in mechs {
        for _ in 0..me.g() {
            let sat = c.new_minion(me.side, cid(SATELLITE));
            crate::recruit::magnetize_onto(c, me.side, host, sat);
        }
    }
}

/// Timewarped Doppelganger: Deathrattle: summon and get a minion from a random opponent's
/// warband (golden: twice). The warband is the opposing board in this combat; the copies are plain
/// cards (the text doesn't say they keep stats).
fn doppelganger(c: &mut Ctx, me: Me) {
    let foes: Vec<EntityId> = c.boards[1 - me.side]
        .iter()
        .filter(|m| m.alive())
        .map(|m| m.eid)
        .collect();
    for _ in 0..me.g() {
        let Some(&enemy) = c.g.rng.pick(&foes) else {
            break;
        };
        let Some(card) = c.minion(enemy).map(|m| m.card) else {
            break;
        };
        c.summon_card(me.side, me.pos, card, 1);
        c.give_card(me.side, card);
    }
}

/// Timewarped Hologram: after a friendly minion loses Divine Shield, give your minions
/// +3/+3 (+6/+6) permanently.
fn hologram(c: &mut Ctx, me: Me) {
    let (a, h) = (me.num(0) * me.g(), me.num(1) * me.g());
    for t in c.friendly(me.side) {
        c.buff_perm(me.side, t, a, h);
    }
}

/// Timewarped Raptor: whenever you play a Deathrattle or Rally minion, trigger its
/// Deathrattles and Rallies (golden: twice).
fn raptor(c: &mut Ctx, me: Me, e: &Event) {
    let Event::CardPlayed { side, eid, .. } = e else {
        return;
    };
    if *side != me.side || *eid == me.eid {
        return;
    }
    let Some(m) = c.minion(*eid) else { return };
    if !(minion_has(m, Hook::Deathrattle) || minion_has(m, Hook::Rally)) {
        return;
    }
    for _ in 0..me.g() {
        c.trigger_deathrattles(me.side, *eid);
        c.trigger_rally(me.side, *eid, 0);
    }
}

/// Timewarped Mycologist: Discover a Tavern spell and get a 1/1 Murloc to teach that spell (golden: twice):
/// the spell comes to the hand, and after it the Murloc that knows it (`teach`; 24 of 24 logged picks).
fn mycologist(c: &mut Ctx, me: Me) {
    for _ in 0..me.g() {
        let tier = c.tier(me.side);
        c.discover_spell(me.side, me.card, 3, |d| d.tier <= tier && !d.no_random);
    }
}

/// Timewarped Recyclebot: when you sell this, get 2 Magnetic Satellites with this minion's Bonus
/// Keywords and stats (golden: 2 golden Satellites). `Ctx::last_sold()` is the snapshot sell_minion takes before
/// removing the minion from the board.
fn recyclebot(c: &mut Ctx, me: Me) {
    let bonus = Kw::BONUS.iter().fold(Kw::NONE, |a, k| a.union(*k));
    let Some((atk, hp, kw)) = c
        .last_sold()
        .map(|m| (m.atk, m.max_hp, Kw(m.kw.0 & bonus.0)))
    else {
        return;
    };
    let card = if me.golden { db().golden_of(cid(SATELLITE)) } else { cid(SATELLITE) };
    let mut first = None;
    for _ in 0..me.num(0) {
        let mut sat = c.new_minion(me.side, card);
        sat.set_stats(atk, hp);
        for k in Kw::BONUS {
            if kw.has(k) {
                sat.give(k);
            }
        }
        let hid = c.add_to_hand(me.side, Item::Minion(sat));
        first = first.or(hid);
    }
    // The first gains them, the others are its copies (two Desert Duelists gave once each for two with Reborn).
    if let Some(hid) = first {
        for k in Kw::BONUS.into_iter().filter(|k| kw.has(*k)) {
            c.announce_kw_gain(hid, k, false);
        }
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // Timewarped Goldrinn's Chosen: Deathrattle: cast Goldrinn's Blessing twice
        // (golden: four times).
        (
            "BG34_Giant_362",
            Script {
                deathrattle: Some(|c, me| {
                    for _ in 0..2 * me.g() {
                        c.you_cast(me.side, cid(GOLDRINNS_BLESSING), 0, 0, 0);
                    }
                }),
                ..E
            },
        ),
        // Timewarped Stash of the Scribe: at the end of your turn, get 2 (4) random Tavern
        // spells that give stats.
        (
            "BG34_Giant_603",
            Script {
                end_of_turn: Some(|c, me| {
                    get_stat_spells(c, me.side, (me.num(0) * me.g()) as usize);
                }),
                ..E
            },
        ),
        // Timewarped Magnetron: after you cast 2 Tavern spells, Magnetize a 4/4 Satellite to all
        // your Mechs. (2 left!)  Golden: twice to each.
        (
            "BG34_Giant_610",
            Script {
                on_event: Some(|c, me, e| {
                    if matches!(
                        e,
                        Event::SpellCast {
                            side,
                            tavern: true,
                            ..
                        } if *side == me.side
                    ) {
                        magnetron(c, me);
                    }
                }),
                listens: ev::SPELL_CAST,
                // "After you cast 2 Tavern spells, Magnetize a 4/4 Satellite to all your Mechs.
                // (2 left!)"
                shown: Some(|_, sh| vec![sh.num(0), sh.num(1), sh.num(2), (sh.num(3) - sh.counter()).max(0)]),
                ..E
            },
        ),
        // Timewarped Doppelganger: Deathrattle: summon and get a minion from a random
        // opponent's warband (golden: twice).
        (
            "BG34_Giant_619",
            Script {
                deathrattle: Some(doppelganger),
                ..E
            },
        ),
        // Timewarped Hologram: Divine Shield. After a friendly minion loses Divine Shield, give
        // your minions +3/+3 (+6/+6) permanently.
        (
            "BG34_Giant_656",
            Script {
                on_event: Some(|c, me, e| {
                    if matches!(e, Event::ShieldLost { side, .. } if *side == me.side) {
                        hologram(c, me);
                    }
                }),
                listens: ev::SHIELD_LOST,
                ..E
            },
        ),
        // Timewarped Raptor: whenever you play a Deathrattle or Rally minion, trigger its
        // Deathrattles and Rallies (golden: twice each).
        (
            "BG37_Giant_500",
            Script {
                on_event: Some(raptor),
                listens: ev::CARD_PLAYED,
                ..E
            },
        ),
        // Timewarped Mycologist: Activate (2): Discover a Tavern spell and get a 1/1 Murloc to teach that
        // spell (golden: twice).
        (
            "BG37_Giant_805",
            Script {
                activate: Some((TargetSpec::None, |c, me, _| mycologist(c, me))),
                ..E
            },
        ),
        // Timewarped Recyclebot: when you sell this, get a Magnetic Satellite with this
        // minion's Bonus Keywords and stats (golden: 2).
        (
            "BG37_Giant_170",
            Script {
                on_sell: Some(recyclebot),
                ..E
            },
        ),
    ]
}
