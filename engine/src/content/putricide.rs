//! Professor Putricide's Build-An-Undead: choose a base Undead from pool 1, then a part from pool
//! 2; the Creation (`BG25_HERO_100pt`, can't triple: no golden form) gets both cards' stats added,
//! their keywords, and their effects (both cards are attached to it). Pools: hearthstone.wiki.gg's
//! (2026-12-25) as the 206 Creations of 578 logged games have them: with Patrolling Gargoyle, which it
//! did not have, and Museum Mummy as a part, without Drustfallen Butcher. Each step offers 3 options: one of Tier T or T-1,
//! one of Tier T-2..T, one of any Tier up to T (the same page; T = Tavern Tier). Also used by
//! Putricide Sticker and Festergut.

use super::*;

pub const CREATION: &str = "BG25_HERO_100pt";
/// Discover sources of the two steps (`after_discover`).
pub const STEP1: &str = "BG25_HERO_100p";
pub const STEP2: &str = "BG25_HERO_100pt";

const POOL1: [&str; 24] = [
    "BG26_RLK_824",  // Arms Dealer
    "BG26_RLK_833",  // Foul Egg
    "BG28_300",      // Harmless Bonehead
    "BG26_GIL_513",  // Lost Spirit
    "BG_RLK_957",    // Wailing Banshee
    "BG26_tt_004",   // Flesheating Ghoul
    "BG34_697",      // Ghostly Ymirjar
    "BG_GIL_681",    // Nightmare Amalgam
    "BG33_115",      // Ride-or-Die
    "BG26_LOOT_534", // Gilded Gargoyle
    "BG25_010",      // Handless Forsaken
    "BG25_005",      // Jelly Belly
    "BG25_003",      // Relentless Sentry
    "BG33_113",      // Campfire Shadow
    "BG26_361",      // Plagued Tidewalker
    "BG28_306",      // Steadfast Spirit
    "BG_LOE_012",    // Tomb Pillager
    "BG33_111",      // Carapace Raiser
    "BG25_009",      // Eternal Summoner
    "BG25_014",      // Hungering Abomination
    "BG28_304",      // Moroes, Steward of Death
    "BG34_694",      // Wintergrasp Ghoul
    "BG26_ICC_065",  // Bone Baron
    "BG26_ICC_027",  // Bone Drake (Dragon lobbies only)
];

const POOL2: [&str; 19] = [
    "BG_EX1_059",   // Crazed Alchemist
    "BG30_850",     // Museum Mummy
    "BG_ICC_094",   // Fallen Sun Cleric
    "BG25_001",     // Risen Rider
    "BG26_OG_248",  // Am'gam Rager
    "BG_ULD_205",   // Candletaker
    "BG37_041",     // Patrolling Gargoyle
    "BG_ULD_275",   // Bone Wraith
    "BG26_ICC_026", // Grim Necromancer
    "BG26_FP1_005", // Shade of Naxxramas
    "BG26_ICC_028", // Sunborne Val'kyr
    "BG26_RLK_119", // Drakkari Embalmer
    "BG25_004",     // Possessive Banshee
    "BG26_CFM_636", // Shadow Rager
    "BG_BT_703t",   // Cursed Shadow
    "BG_FP1_014t",  // Thaddius
    "BG25_050",     // Colossus of the Sun
    "BG_ICC_032",   // Venomancer
    "BG26_ULD_274", // Wasteland Assassin
];

/// Parts not offered after a Reborn base: the Reborn and the Poisonous ones (patch 25.2.2).
const REBORN_EXCLUDED: [&str; 6] = [
    "BG25_001",
    "BG25_050",
    "BG_ULD_275",
    "BG_ICC_032",
    "BG_ULD_205",
    "BG26_ULD_274",
];

const SKELETON: &str = "BG_ICC_026t";
const COIN: &str = "BG28_810";

/// 3 options: Tier T or T-1, Tier T-2..T, any Tier up to T (distinct; falls back to any).
fn options(c: &mut Ctx, side: Side, cands: &[CardId]) -> Vec<CardId> {
    let t = c.tier(side).min(6);
    let tier = |x: &CardId| db().get(*x).tier;
    let bands: [Box<dyn Fn(u8) -> bool>; 3] = [
        Box::new(move |k| k <= t && k + 1 >= t),
        Box::new(move |k| k <= t && k + 2 >= t),
        Box::new(move |k| k <= t),
    ];
    let mut out: Vec<CardId> = vec![];
    for band in &bands {
        let mut ok: Vec<CardId> = cands
            .iter()
            .copied()
            .filter(|x| band(tier(x)) && !out.contains(x))
            .collect();
        if ok.is_empty() {
            ok = cands.iter().copied().filter(|x| !out.contains(x)).collect();
        }
        if let Some(&x) = c.g.rng.pick(&ok) {
            out.push(x);
        }
    }
    out
}

fn offer(c: &mut Ctx, side: Side, source: &str, cands: Vec<CardId>) {
    let picks = options(c, side, &cands);
    let items = picks
        .into_iter()
        .map(|x| Item::Minion(c.new_minion(side, x)))
        .collect();
    c.offer_discover(side, cid(source), items);
}

/// Start a Creation: offer the base (step 1).
pub fn craft(c: &mut Ctx, side: Side) {
    // The two steps are Discovers of the Hero Power's cards. A Creation a trinket asked for
    // (Putricide Sticker) keeps the trinket's hand protection through them: with a full
    // hand it waits for space (official trinket rules 2026-04-06). `STEP1`'s card data = the
    // asking card + 1 (0 = none with protection).
    let giver = c
        .src
        .filter(|s| crate::engine::hand_protected(*s))
        .map_or(0, |s| s.base().0 as i32 + 1);
    c.set_card_data(side, cid(STEP1), giver);
    let dragons = c.g.lobby_races.intersects(Races::DRAGON);
    let cands: Vec<CardId> = POOL1
        .iter()
        .filter(|id| dragons || **id != "BG26_ICC_027")
        .map(|id| cid(id))
        .collect();
    offer(c, side, STEP1, cands);
}

/// A step's pick resolved (`after_discover`; the picked card was already removed from hand).
pub fn picked(c: &mut Ctx, side: Side, step1: bool, card: CardId) {
    let key = cid(CREATION);
    if step1 {
        c.set_card_data(side, key, card.0 as i32);
        let reborn = c.new_minion(side, card).kw.has(Kw::REBORN);
        let cands: Vec<CardId> = POOL2
            .iter()
            .filter(|id| !reborn || !REBORN_EXCLUDED.contains(id))
            .map(|id| cid(id))
            .collect();
        offer(c, side, STEP2, cands);
        return;
    }
    let base = CardId(c.card_data(side, key) as u32);
    c.set_card_data(side, key, 0);
    if base.0 == 0 {
        return;
    }
    let m = creation(c, side, base, card);
    let giver = c.card_data(side, cid(STEP1));
    c.set_card_data(side, cid(STEP1), 0);
    let prev = c.src;
    if giver > 0 {
        c.src = Some(CardId((giver - 1) as u32));
    }
    c.add_to_hand(side, Item::Minion(m));
    c.src = prev;
}

/// The Creation made of these two cards.
pub fn creation(c: &mut Ctx, side: Side, base: CardId, part: CardId) -> Minion {
    let (a, b) = (c.new_minion(side, base), c.new_minion(side, part));
    let mut m = c.new_minion(side, cid(CREATION));
    // What this game gives its types, once: both cards came with it.
    let (x, y) = (db().get(base), db().get(part));
    let more = (a.atk - x.atk).max(b.atk - y.atk);
    let more_hp = (a.max_hp - x.hp).max(b.max_hp - y.hp);
    m.set_stats(
        (x.atk + y.atk).saturating_add(more),
        (x.hp + y.hp).saturating_add(more_hp),
    );
    m.give(a.kw);
    m.give(b.kw);
    m.races = m.races.union(a.races).union(b.races); // Nightmare Amalgam, Plagued Tidewalker
    m.tier = x.tier.max(y.tier); // 7088 of 7088 in real games
    m.attached.push(base);
    m.attached.push(part);
    m
}

/// A fresh copy of a Creation (Reborn): its two cards assembled again, without what the dead
/// one had gained since (buffs, Magnetic parts, Dark Gifts). None for any other minion.
/// The Creation is those two cards: a plain `BG25_HERO_100pt` would be a 1/1 with no text.
pub fn fresh_copy(c: &mut Ctx, side: Side, dead: &Minion) -> Option<Minion> {
    if !dead.is_card_id(cid(CREATION)) {
        return None;
    }
    let (base, part) = (*dead.attached.first()?, *dead.attached.get(1)?);
    Some(creation(c, side, base, part))
}

/// A random Creation (Festergut): one option of each step, as `craft` would offer them.
pub fn random_creation(c: &mut Ctx, side: Side) -> Option<Minion> {
    let dragons = c.g.lobby_races.intersects(Races::DRAGON);
    let p1: Vec<CardId> = POOL1
        .iter()
        .filter(|id| dragons || **id != "BG26_ICC_027")
        .map(|id| cid(id))
        .collect();
    let base = *options(c, side, &p1).first()?;
    let reborn = c.new_minion(side, base).kw.has(Kw::REBORN);
    let p2: Vec<CardId> = POOL2
        .iter()
        .filter(|id| !reborn || !REBORN_EXCLUDED.contains(id))
        .map(|id| cid(id))
        .collect();
    let part = *options(c, side, &p2).first()?;
    Some(creation(c, side, base, part))
}

fn dr_coin(c: &mut Ctx, me: Me) {
    for _ in 0..me.g() {
        c.give_card(me.side, cid(COIN));
    }
}

fn bc_random_friendly(c: &mut Ctx, me: Me, t: EntityId, undead: bool) -> Option<EntityId> {
    if t != 0 {
        return Some(t);
    }
    c.random_friendly(me.side, |m| {
        m.eid != me.eid && (!undead || m.is(Races::UNDEAD))
    })
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // The Creation itself: everything it does comes from its two attached cards (an entry
        // here marks the card as implemented).
        (CREATION, E),
        // --- pool 1 (bases) ---
        // Jelly Belly: after a friendly minion is Reborn, gain +2/+3 permanently.
        (
            "BG25_005",
            Script {
                on_event: Some(|c, me, e| {
                    if matches!(e, Event::Reborn { side, .. } if *side == me.side) {
                        c.buff_perm(me.side, me.eid, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                listens: ev::REBORN,
                ..E
            },
        ),
        // Hungering Abomination: Avenge (1): gain +1/+2 permanently.
        (
            "BG25_014",
            Script {
                avenge: Some(|c, me| {
                    c.buff_perm(me.side, me.eid, me.num(1) * me.g(), me.num(2) * me.g())
                }),
                ..E
            },
        ),
        // Their types and keywords only; Ride-or-Die's "Your other Undead have +1 Attack": `engine::rider_of`.
        ("BG_GIL_681", E),
        ("BG33_115", E),
        ("BG26_361", E),
        // Museum Mummy: Battlecry: summon a 1/1 Skeleton.
        (
            "BG30_850",
            Script {
                battlecry: Some(|c, me, _| {
                    let pos = c.pos_right_of(me.eid);
                    c.summon_card(me.side, pos, cid(SKELETON), me.g() as usize);
                }),
                ..E
            },
        ),
        // Relentless Sentry: Avenge (4): gain Taunt and Reborn.
        (
            "BG25_003",
            Script {
                avenge: Some(|c, me| {
                    c.give_kw(me.eid, Kw::TAUNT);
                    c.give_kw(me.eid, Kw::REBORN);
                }),
                ..E
            },
        ),
        // Foul Egg: Deathrattle: summon a 3/3 Undead Chicken (the token isn't in the card
        // data: a 3/3 Skeleton stands in).
        (
            "BG26_RLK_833",
            Script {
                deathrattle: Some(|c, me| {
                    for i in 0..me.g() as usize {
                        let mut m = c.new_minion(me.side, cid(SKELETON));
                        m.set_base_stats(me.num(0), me.num(1));
                        c.summon(me.side, me.pos + i, m);
                    }
                }),
                ..E
            },
        ),
        // Wailing Banshee: Deathrattle: give a random friendly Undead +2/+1.
        (
            "BG_RLK_957",
            Script {
                deathrattle: Some(|c, me| {
                    if let Some(t) = c.random_friendly(me.side, |m| m.is(Races::UNDEAD)) {
                        c.buff(t, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                ..E
            },
        ),
        // Arms Dealer: after you summon an Undead, give it +1 Attack.
        (
            "BG26_RLK_824",
            Script {
                on_event: Some(|c, me, e| {
                    if let Event::Summoned { side, eid } = e
                        && *side == me.side
                        && *eid != me.eid
                        && c.minion(*eid).is_some_and(|m| m.is(Races::UNDEAD))
                    {
                        c.buff(*eid, me.num(0) * me.g(), 0);
                    }
                }),
                listens: ev::SUMMONED,
                ..E
            },
        ),
        // Lost Spirit: Deathrattle: your minions +1 Attack.
        (
            "BG26_GIL_513",
            Script {
                deathrattle: Some(|c, me| {
                    for t in c.friendly(me.side) {
                        c.buff(t, me.num(0) * me.g(), 0);
                    }
                }),
                ..E
            },
        ),
        // Tomb Pillager / Gilded Gargoyle: Deathrattle: add a Coin to your hand.
        (
            "BG_LOE_012",
            Script {
                deathrattle: Some(dr_coin),
                ..E
            },
        ),
        (
            "BG26_LOOT_534",
            Script {
                deathrattle: Some(dr_coin),
                ..E
            },
        ),
        // Flesheating Ghoul: whenever a minion dies, gain +1 Attack.
        (
            "BG26_tt_004",
            Script {
                on_event: Some(|c, me, e| {
                    if matches!(e, Event::Died { eid, .. } if *eid != me.eid) {
                        c.buff(me.eid, me.num(0) * me.g(), 0);
                    }
                }),
                listens: ev::DIED,
                ..E
            },
        ),
        // Bone Baron: Deathrattle: add two 1/1 Skeletons to your hand.
        (
            "BG26_ICC_065",
            Script {
                deathrattle: Some(|c, me| {
                    for _ in 0..2 * me.g() {
                        c.give_card(me.side, cid(SKELETON));
                    }
                }),
                ..E
            },
        ),
        // Bone Drake: Deathrattle: add a random Dragon to your hand.
        (
            "BG26_ICC_027",
            Script {
                deathrattle: Some(|c, me| {
                    for _ in 0..me.g() {
                        let tier = c.tier(me.side);
                        if let Some(d) =
                            c.random_minion(|d| d.races.intersects(Races::DRAGON) && d.tier <= tier)
                        {
                            c.give_card(me.side, d);
                        }
                    }
                }),
                ..E
            },
        ),
        // --- pool 2 (parts) ---
        // Crazed Alchemist: Battlecry: swap the Attack and Health of a minion.
        (
            "BG_EX1_059",
            Script {
                battlecry: Some(|c, me, t| {
                    if let Some(t) = bc_random_friendly(c, me, t, false)
                        && let Some(m) = c.find_any(t)
                    {
                        let (a, h) = (m.atk, m.hp);
                        c.set_stats(t, h, a.max(1));
                    }
                }),
                battlecry_target: TargetSpec::FriendlyOther,
                ..E
            },
        ),
        // Possessive Banshee: Battlecry: give an Undead +2/+7.
        (
            "BG25_004",
            Script {
                battlecry: Some(|c, me, t| {
                    if let Some(t) = bc_random_friendly(c, me, t, true) {
                        c.buff(t, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                battlecry_target: TargetSpec::FriendlyRaceOther(Races::UNDEAD),
                ..E
            },
        ),
        // Drakkari Embalmer: Battlecry: give a friendly Undead Reborn.
        (
            "BG26_RLK_119",
            Script {
                battlecry: Some(|c, me, t| {
                    if let Some(t) = bc_random_friendly(c, me, t, true) {
                        c.give_kw(t, Kw::REBORN);
                    }
                }),
                ..E
            },
        ),
        // Shade of Naxxramas: at the start of your turn, gain +1/+1.
        (
            "BG26_FP1_005",
            Script {
                start_of_turn: Some(|c, me| c.buff(me.eid, me.num(0) * me.g(), me.num(1) * me.g())),
                ..E
            },
        ),
        // Sunborne Val'kyr: Battlecry: give adjacent minions +2 Health.
        (
            "BG26_ICC_028",
            Script {
                battlecry: Some(|c, me, _| {
                    let Some((s, i)) = c.locate(me.eid) else {
                        return;
                    };
                    let n: Vec<EntityId> = [i.checked_sub(1), Some(i + 1)]
                        .into_iter()
                        .flatten()
                        .filter_map(|j| c.boards[s].get(j).map(|m| m.eid))
                        .collect();
                    for t in n {
                        c.buff(t, 0, me.num(0) * me.g());
                    }
                }),
                ..E
            },
        ),
        // Grim Necromancer: Battlecry: summon two 1/1 Skeletons.
        (
            "BG26_ICC_026",
            Script {
                battlecry: Some(|c, me, _| {
                    let pos = c.pos_right_of(me.eid);
                    c.summon_card(me.side, pos, cid(SKELETON), 2 * me.g() as usize);
                }),
                ..E
            },
        ),
        // Fallen Sun Cleric: Battlecry: give a friendly minion +1/+1.
        (
            "BG_ICC_094",
            Script {
                battlecry: Some(|c, me, t| {
                    if let Some(t) = bc_random_friendly(c, me, t, false) {
                        c.buff(t, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                ..E
            },
        ),
        // Keyword / vanilla parts: stats and keywords only.
        ("BG25_050", E),
        ("BG26_OG_248", E),
        ("BG26_CFM_636", E),
        ("BG_ULD_275", E),
        ("BG_ICC_032", E),
        ("BG_ULD_205", E),
        ("BG_FP1_014t", E),
        ("BG_BT_703t", E),
        ("BG26_ULD_274", E),
    ]
}
