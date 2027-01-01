//! 37.2: minions and spells of earlier seasons that came back, or that new cards cast.


use super::*;

use crate::script::{Hook, minion_has};

// ---------------------------------------------------------------------------- helpers

/// The union of the types of the minions on the board (for "a type you don't control"). One of all types counts
/// for none (3 logged Discovers beside an Amalgam, each of types nothing else on the board had).
fn controlled_types(c: &Ctx, side: Side) -> Races {
    c.boards[side]
        .iter()
        .filter(|m| m.alive() && m.races != Races::ALL)
        .fold(Races::NONE, |a, m| a.union(m.races))
}


/// The number of different Bonus Keywords this minion has now (Earthsong Shaman's "repeat for each").
fn own_bonus_keywords(c: &Ctx, eid: EntityId) -> i32 {
    let kw = c.minion(eid).map_or(Kw::NONE, |m| m.kw);
    BONUS_KWS.iter().filter(|k| kw.has(**k)).count() as i32
}

/// A random Magnetic minion of the type (Scrap Scraper / Clunker Junker).
fn is_magnetic_mech(d: &crate::cards::CardDef) -> bool {
    d.races.intersects(Races::MECH) && d.mech.has(Mech::MAGNETIC)
}

const NIGHTMARE: &str = "BG26_055";

// ---------------------------------------------------------------------------- scripts

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // ---------------------------------------------------------------- Mantid Queen
        // Venomous (keyword from the data). Start of Combat: for each of your minion types, +5/+5 and a random
        // Bonus Keyword (golden: twice for each type).
        (
            "BG22_402",
            Script {
                start_of_combat: Some(|c, me| {
                    let n = distinct_type_count(c, me.side);
                    for _ in 0..n {
                        for _ in 0..me.g() {
                            c.buff(me.eid, me.num(0), me.num(1));
                            give_random_bonus_keyword(c, me.eid);
                        }
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Reef Explorer
        // Battlecry: Discover a minion of a type you don't control.
        // (golden: two minions)
        (
            "BG23_016",
            Script {
                battlecry: Some(|c, me, _| {
                    // With a full hand it does not ask (2 of 2 logged, four of six times each).
                    if c.player_ref(me.side).is_some_and(|p| p.hand.len() >= c.g.cfg.hand_size) {
                        return;
                    }
                    // All of the lobby's types controlled: 1 Gold instead (1 of 1 logged).
                    let own = controlled_types(c, me.side);
                    let missing = Races(c.g.lobby_races.0 & !own.0);
                    if missing.is_none() {
                        for _ in 0..me.g() {
                            c.give_card(me.side, cid("BG28_521t"));
                        }
                        return;
                    }
                    let tier = c.tier(me.side);
                    for _ in 0..me.g() {
                        // Each card as likely as another, however many copies are left; none of two types of which you
                        // control one, but one of all types (326 such Discovers logged).
                        let left = |x: &CardId| c.g.pool.get(*x) > 0 && *x != c.generating_minion().unwrap_or(me.card);
                        let fits = |d: &crate::cards::CardDef| d.tier <= tier && d.races.intersects(missing) && (d.races == Races::ALL || !d.races.intersects(own));
                        let cands = c.g.universe.iter().copied().filter(|x| left(x) && fits(db().get(*x))).map(|x| (x, 1)).collect();
                        let options = c.weighted_distinct(cands, 3).into_iter().map(|x| c.new_item(me.side, x)).collect();
                        c.offer_discover(me.side, me.card, options);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Nether Drake
        // At the end of your turn, give your Dragons +2/+1 and improve this.
        // Normal: base 2, improved by the base once a turn; golden: base 4, improved twice a turn (the counter of
        // `flag::IMPROVES` is kept in the normal card's steps).
        (
            "BG24_003",
            Script {
                end_of_turn: Some(|c, me| {
                    let counter = c.minion(me.eid).map_or(0, |m| m.counter);
                    let k = me.g() + counter;
                    for e in c.friendly_where(me.side, |m| m.is(Races::DRAGON)) {
                        c.buff(e, me.num(0) * k, me.num(1) * k);
                    }
                    c.improve_after(me.side, me.eid, me.g());
                }),
                flags: flag::IMPROVES,
                // "At the end of your turn, give your Dragons +2/+1 and improve this."
                shown: Some(|_, sh| {
                    let k = sh.g() + sh.counter();
                    vec![sh.num(0) * k, sh.num(1) * k]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Peggy Sturdybone
        // Whenever a card is added to your hand, give another friendly Pirate +2/+2
        // (golden: twice).
        (
            "BG25_032",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::CardAdded { side, .. } if *side == me.side) {
                        return;
                    }
                    for _ in 0..me.g() {
                        let Some(t) = c.random_friendly_other(me, |m| m.is(Races::PIRATE)) else {
                            return;
                        };
                        c.buff(t, me.num(0), me.num(1));
                    }
                }),
                listens: ev::CARD_ADDED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Scrap Scraper
        // Deathrattle: Get a random Magnetic Mech (golden: 2).
        (
            "BG26_148",
            Script {
                deathrattle: Some(|c, me| {
                    for _ in 0..me.g() {
                        let Some(x) = c.random_minion(is_magnetic_mech) else {
                            return;
                        };
                        c.give_card(me.side, x);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Moon-Bacon Jazzer
        // Battlecry: Your Blood Gems give an extra +1 Health this game
        // (golden: +2 Health).
        (
            "BG26_159",
            Script {
                battlecry: Some(|c, me, _| {
                    if let Some(p) = c.player(me.side) {
                        p.stats.gem_hp = p.stats.gem_hp.saturating_add(me.num(0) * me.g());
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Prickly Piper
        // Deathrattle: Your Blood Gems give an extra +1 Attack this game
        // (golden: +2 Attack).
        (
            "BG26_160",
            Script {
                deathrattle: Some(|c, me| {
                    if let Some(p) = c.player(me.side) {
                        p.stats.gem_atk = p.stats.gem_atk.saturating_add(me.num(0) * me.g());
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Manasaber
        // Deathrattle: Summon two 0/1 Cublings with Taunt
        // (golden: four 0/1 Cublings; the tokens themselves are not golden).
        (
            "BG26_800",
            Script {
                deathrattle: Some(|c, me| {
                    summon_n(c, me, "BG26_800t", 2 * me.g() as usize, false)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Three Lil' Quilboar
        // Deathrattle: This plays 3 Blood Gems on all your Quilboar (golden: 6).
        (
            "BG26_867",
            Script {
                deathrattle: Some(|c, me| {
                    c.gem_rounds(me.side, me.num(0) * me.g(), |m| m.is(Races::QUILBOAR));
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Ignition Specialist
        // At the end of your turn, get 2 random Tavern spells (golden: 4).
        (
            "BG28_595",
            Script {
                end_of_turn: Some(|c, me| {
                    let tier = c.tier(me.side);
                    for _ in 0..me.num(0) * me.g() {
                        if let Some(s) =
                            c.random_spell(|d| d.tier <= tier && is_tavern_spell(d.cid))
                        {
                            c.give_card(me.side, s);
                        }
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Free Travel Winner
        // Mission: Once this minion survives combat, get a Triple Reward
        // (golden: 2 Triple Rewards).
        // In 535 real fights it came in none that was lost or tied, and in a third of those won: the minion
        // itself is there at the end.
        (
            "BG30_103",
            Script {
                start_of_turn: Some(|c, me| {
                    if !c.minion_mut(me.eid).is_some_and(|m| std::mem::take(&mut m.lived)) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        for _ in 0..me.g() {
                            give_triple_reward(c, me.side);
                        }
                    }
                }),
                // "Mission: Once this minion survives combat, get a Triple Reward."
                // (the normal text has no number; the golden one says "2 Triple Rewards")
                shown: Some(|_, sh| {
                    if sh.golden { vec![2] } else { vec![] }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Catacomb Crasher
        // Whenever you would summon an excess minion, give your minions +3/+2 permanently
        // (golden: +6/+4). The engine's SYS-EXCESS sends `Event::SummonExcess` when a summon fails.
        (
            "BG30_129",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::SummonExcess { side, .. } if *side == me.side) {
                        return;
                    }
                    for t in c.friendly(me.side) {
                        c.buff_perm(me.side, t, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                listens: ev::SUMMON_EXCESS,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Clunker Junker
        // Battlecry: Choose a friendly Mech. Discover a Mech to Magnetize to it
        // (golden: Discover 2 Mechs).
        //
        // battlecry_target picks the target; the Discover options are filtered to Magnetic Mechs, and `discover_pick`
        // magnetizes the choice straight onto the target (it does not enter the hand), built like Timewarped
        // Evolution's `offer_targeted_transform`/`take_transform_target`.
        (
            "BG29_503",
            Script {
                battlecry: Some(|c, me, t| {
                    if c.minion(t).is_none() {
                        return;
                    }
                    // Two options at Tier 2 (4 of 4 logged), never one above your Tier in 269.
                    let top = c.tier(me.side);
                    for _ in 0..me.g() {
                        offer_targeted_transform(c, me.side, me.card, t, 3, |d| is_magnetic_mech(d) && d.tier <= top);
                    }
                }),
                battlecry_target: TargetSpec::FriendlyRace(Races::MECH),
                discover_pick: Some(|c, side, source, item| {
                    if let (Some(t), Item::Minion(mut m)) = (take_transform_target(c, side, source), item)
                    {
                        // The option shows the Attack your Undead have this game; from there it does not come along (a
                        // Prosthetic Hand of 130/1 gave +3/+1, 5 of 5).
                        if m.races.intersects(Races::UNDEAD) {
                            let wide = c.player_ref(side).map_or(0, |p| p.stats.undead_atk).min(m.pbonus_atk.max(0));
                            m.add_stats(-wide, 0);
                        }
                        crate::recruit::magnetize_onto(c, side, t, m);
                    }
                    None
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Reverber Drake
        // Battlecry: Cast Echoing Roar (BG28_814) on a friendly minion (golden: twice).
        (
            "BG31_300",
            Script {
                battlecry: Some(|c, me, t| {
                    if c.minion(t).is_none() {
                        return;
                    }
                    for _ in 0..me.g() {
                        c.you_cast_on(me.side, cid("BG28_814"), t, 0);
                    }
                }),
                battlecry_target: TargetSpec::Friendly,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Efficient Engineer
        // Activate (1): Trigger another friendly minion's end of turn effects
        // (golden: twice). Drakkari Enchanter doubles these triggers as well: in every real
        // activation beside one the target gained twice, a golden Engineer's four times.
        (
            "BG31_301",
            Script {
                activate: Some((TargetSpec::FriendlyHas(crate::script::Hook::EndOfTurn), |c, me, t| {
                    let n = c.end_of_turn_mult(me.side);
                    let outer = c.gather();
                    // The second time of a golden one has what the first improved (a Nether Drake's +28 and +32, each
                    // twice with the Enchanter).
                    for _ in 0..me.g() {
                        c.run_minion_hook(me.side, t, |s| s.end_of_turn, n, "end of turn");
                    }
                    c.answer(outer);
                })),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Thundering Abomination
        // Whenever you summon an Undead, gain +3/+3 permanently (golden: +6/+6).
        // "(+9/+9 if it doesn't fit!)": an Undead whose summon fails (board full) goes through `Event::SummonExcess`,
        // which gives +9/+9 (golden +18/+18) instead of +3/+3.
        (
            "BG30_124",
            Script {
                on_event: Some(|c, me, e| match e {
                    Event::Summoned { side, eid } => {
                        if *side != me.side || *eid == me.eid {
                            return;
                        }
                        if c.minion(*eid).is_some_and(|m| m.races.intersects(Races::UNDEAD)) {
                            c.buff_perm(me.side, me.eid, me.num(0) * me.g(), me.num(1) * me.g());
                        }
                    }
                    Event::SummonExcess { side, card } => {
                        if *side != me.side {
                            return;
                        }
                        if db().get(*card).races.intersects(Races::UNDEAD) {
                            c.buff_perm(me.side, me.eid, me.num(2) * me.g(), me.num(3) * me.g());
                        }
                    }
                    _ => {}
                }),
                listens: ev::SUMMONED | ev::SUMMON_EXCESS,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Auto Assembler
        // Magnetic (data). Deathrattle: Summon an Ancestral Automaton
        // (golden: Golden Ancestral Automaton). The Automaton's global "+3/+2 for each other
        // Automaton summoned this game" comes from `PlayerStats::automatons_summoned` in `engine::bonus_of`
        // (SYS-ATTACHDEP).
        (
            "BG32_172",
            Script {
                deathrattle: Some(|c, me| {
                    summon_n(c, me, "BG_TTN_401", 1, me.golden)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Apprentice of Sefin
        // At the end of your turn, gain +2/+2 and a random Bonus Keyword
        // (golden: +4/+4 and two keywords).
        (
            "BG32_332",
            Script {
                end_of_turn: Some(|c, me| {
                    c.buff(me.eid, me.num(0) * me.g(), me.num(1) * me.g());
                    for _ in 0..me.g() {
                        give_random_bonus_keyword(c, me.eid);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Fire-forged Evoker
        // Start of Combat: Give your Dragons +2/+2. Improves permanently after you cast a
        // Tavern spell (golden: from +4/+4, improved twice per cast).
        (
            "BG32_822",
            Script {
                start_of_combat: Some(|c, me| {
                    let counter = c.minion(me.eid).map_or(0, |m| m.counter);
                    let k = me.g() + counter;
                    for e in c.friendly_where(me.side, |m| m.is(Races::DRAGON)) {
                        c.buff(e, me.num(0) * k, me.num(1) * k);
                    }
                }),
                on_event: Some(|c, me, e| {
                    if matches!(e, Event::SpellCast { side, tavern: true, .. } if *side == me.side)
                    {
                        c.counter_perm(me.side, me.eid, me.g());
                    }
                }),
                listens: ev::SPELL_CAST,
                flags: flag::IMPROVES,
                // "Start of Combat: Give your Dragons +2/+2. Improves permanently after you
                // cast a Tavern spell."
                shown: Some(|_, sh| {
                    let k = sh.g() + sh.counter();
                    vec![sh.num(0) * k, sh.num(1) * k]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Shadowdancer
        // Taunt (data). Deathrattle: Get a Staff of Enrichment (golden: 2).
        (
            "BG32_891",
            Script {
                deathrattle: Some(|c, me| give_n(c, me.side, "BG28_886", me.g() as usize)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Dream Inquisitor
        // Whenever you cast a Tavern spell, deal 1 damage to your hero and give your Demons
        // +1/+1 (golden: the Demon part twice; the damage stays 1).
        (
            "BG32_892",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::SpellCast { side, tavern: true, .. } if *side == me.side)
                    {
                        return;
                    }
                    // Golden: the damage comes twice too (a golden one's spell set a Tichondrius off
                    // twice in real games).
                    for _ in 0..me.g() {
                        c.hero_damage(me.side, me.num(0));
                        for d in c.friendly_where(me.side, |m| m.is(Races::DEMON)) {
                            c.buff(d, me.num(1), me.num(2));
                        }
                    }
                }),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Divine Sparkbot
        // Taunt, Divine Shield (data). Deathrattle: Get a Sanctify (golden: 2).
        (
            "BG33_809",
            Script {
                deathrattle: Some(|c, me| give_n(c, me.side, "BG33_817", me.g() as usize)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Wizened Captain
        // Whenever you cast a Tavern spell, give your Pirates +3/+2 (golden: twice).
        (
            "BG33_826",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::SpellCast { side, tavern: true, .. } if *side == me.side)
                    {
                        return;
                    }
                    for _ in 0..me.g() {
                        c.one_by_one(c.friendly_where(me.side, |m| m.is(Races::PIRATE)), |c, p| c.buff(p, me.num(0), me.num(1)));
                        c.flush();
                    }
                }),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Bloodsnout Warlord
        // Whenever a friendly Rally minion attacks, this plays 3 Blood Gems on all your
        // minions (golden: 6).
        (
            "BG33_884",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Attacks { side, attacker, .. } = e else {
                        return;
                    };
                    if *side != me.side
                        || !c
                            .minion(*attacker)
                            .is_some_and(|m| minion_has(m, Hook::Rally))
                    {
                        return;
                    }
                    c.gem_rounds(me.side, me.num(0) * me.g(), |_| true);
                }),
                listens: ev::ATTACKS,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Hog Watcher
        // Battlecry: Get a Blood Gem that also gives a Quilboar Divine Shield
        // (golden: 2).
        (
            "BG33_888",
            Script {
                battlecry: Some(|c, me, _| {
                    give_n(c, me.side, "BG20_GEM_DivineShield", me.g() as usize)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Primitive Painter
        // After you play a card from Tier 3 or below, give your Murlocs +4/+4
        // (golden: +8/+8, once).
        (
            "BG33_893",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::CardPlayed { side, card, .. } = e else {
                        return;
                    };
                    if *side != me.side || db().get(*card).tier == 0 || db().get(*card).tier > (me.num(0) as u8) {
                        return;
                    }
                    for m in c.friendly_where(me.side, |m| m.is(Races::MURLOC)) {
                        c.buff(m, me.num(1) * me.g(), me.num(2) * me.g());
                    }
                }),
                listens: ev::CARD_PLAYED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Junk Jouster
        // After you Magnetize a minion, give your minions +5/+5 (golden: +10/+10).
        (
            "BG34_175",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::Magnetized { side, .. } if *side == me.side) {
                        return;
                    }
                    for t in c.friendly(me.side) {
                        c.buff(t, me.num(0) * me.g(), me.num(1) * me.g());
                    }
                }),
                listens: ev::MAGNETIZED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Wintergrasp Ghoul
        // Deathrattle: Get a Tomb Turning (golden: 2).
        (
            "BG34_694",
            Script {
                deathrattle: Some(|c, me| give_n(c, me.side, "BG34_888", me.g() as usize)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Deepwater Chieftain
        // Battlecry and Deathrattle: Get a Deepwater Clan (golden: 2).
        (
            "BG35_143",
            Script {
                battlecry: Some(|c, me, _| give_n(c, me.side, "BG35_149", me.g() as usize)),
                deathrattle: Some(|c, me| give_n(c, me.side, "BG35_149", me.g() as usize)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Void Pup Trainer
        // Battlecry: Give minions in the Tavern from Tier 3 and below +3/+3 this game
        // (golden: +6/+6).
        // Meaning: a global aura giving +3/+3 to the Tier<=3 minions in the Tavern now and to those that enter it later
        // this game.
        // The engine's `PlayerStats::{tavern_tier_max, tavern_tier_atk, tavern_tier_hp}` express it; `bump_player_stat`
        // applies the increase to the instances in the Tavern (and on the board and in hand).
        (
            "BG35_152",
            Script {
                battlecry: Some(|c, me, _| {
                    c.buff_tavern_tier(me.side, me.num(0) as u8, me.num(1) * me.g(), me.num(2) * me.g());
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Earthsong Shaman
        // Windfury (data). At the end of your turn, this plays a Blood Gem on your other minions.
        // Repeat for each Bonus Keyword this has (golden: 2 each time).
        (
            "BG35_431",
            Script {
                end_of_turn: Some(|c, me| {
                    let n = 1 + own_bonus_keywords(c, me.eid);
                    c.gem_rounds(me.side, me.g() * n, |m| m.eid != me.eid);
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Bristleback Bully
        // Taunt (data). Deathrattle: Get a Blood Gem that also gives a Quilboar Taunt
        // (golden: 2).
        (
            "BG35_432",
            Script {
                deathrattle: Some(|c, me| give_n(c, me.side, "BG20_GEM_Taunt", me.g() as usize)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Redtusk Thornraiser
        // At the end of your turn, get a Blood Gem that also gives a Quilboar Reborn
        // (golden: 2).
        (
            "BG35_433",
            Script {
                end_of_turn: Some(|c, me| {
                    give_n(c, me.side, "BG20_GEM_Reborn", me.g() as usize)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Kangor's Apprentice
        // Deathrattle: Summon plain copies of your first 2 Mechs that died this combat
        // (golden: first 4).
        (
            "BGS_012",
            Script {
                deathrattle: Some(|c, me| {
                    let cards: Vec<CardId> = c.cs[me.side]
                        .dead
                        .iter()
                        .filter(|d| d.races.intersects(Races::MECH))
                        .map(|d| db().normal_of(d.card))
                        .take((me.num(0) as usize) * me.g() as usize)
                        .collect();
                    let mut pos = me.pos;
                    for card in cards {
                        c.summon_card(me.side, pos, card, 1);
                        pos += 1;
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Deflect-o-Bot
        // Divine Shield (data). Whenever you summon a Mech during combat, gain +2 Attack
        // and Divine Shield (golden: +4 Attack).
        (
            "BGS_071",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Summoned { side, eid } = e else {
                        return;
                    };
                    if !c.combat || *side != me.side {
                        return;
                    }
                    if !c
                        .minion(*eid)
                        .is_some_and(|m| m.races.intersects(Races::MECH))
                    {
                        return;
                    }
                    c.buff(me.eid, me.num(0) * me.g(), 0);
                    c.give_kw(me.eid, Kw::DIVINE_SHIELD);
                }),
                listens: ev::SUMMONED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- Monstrous Macaw
        // Rally: Trigger your left-most Deathrattle (except this minion's)
        // (golden: twice).
        (
            "BGS_078",
            Script {
                rally: Some(|c, me, _| {
                    for _ in 0..me.g() {
                        let left = c.boards[me.side]
                            .iter()
                            .find(|m| {
                                m.alive()
                                    && m.eid != me.eid
                                    && minion_has(m, Hook::Deathrattle)
                            })
                            .map(|m| m.eid);
                        let Some(t) = left else { return };
                        c.trigger_deathrattles(me.side, t);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Gentle Djinni
        // Taunt (data). Deathrattle: Get a random Elemental (golden: 2).
        (
            "BGS_121",
            Script {
                deathrattle: Some(|c, me| {
                    let tier = c.tier(me.side);
                    for _ in 0..me.g() {
                        let Some(x) = c.random_minion(|d| {
                            d.races.intersects(Races::ELEMENTAL) && d.tier <= tier
                        }) else {
                            return;
                        };
                        c.give_card(me.side, x);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Alleycat
        // Battlecry: Summon a 1/1 Cat (golden: a 2/2 Cat = the golden form of the normal token).
        (
            "BG_CFM_315",
            Script {
                battlecry: Some(|c, me, _| {
                    summon_n(c, me, "BG_CFM_315t", 1, me.golden)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Ancestral Automaton
        // Has +4/+2 for each other Ancestral Automaton you've summoned this game (wherever this
        // is); golden +8/+4 (37.2 server hotfix; the 37.2.0.258741 client text still says +3/+2). `engine::bonus_of`
        // works the stats out from `PlayerStats::automatons_summoned` (`Ctx::summon` counts, `bump_player_stat`
        // recalculates the board, hand and Tavern), so this card only registers a script (as Eternal Knight's
        // `("BG25_008", E)` does).
        ("BG_TTN_401", E),
        // ---------------------------------------------------------------- Echoing Roar
        // Give a friendly minion "At the end of your turn, gain +3/+3."
        // Implemented as an attached enchantment (like Darkmoon's Gruul Rules), the amounts kept in the attachment's
        // data (`give_gain`).
        (
            "BG28_814",
            Script {
                spell: Some(|c, me, t| super::give_gain(c, me, t, me.num(0), me.num(1))),
                spell_target: TargetSpec::Friendly,
                end_of_turn: Some(|c, me| super::gain(c, me, me.num(0), me.num(1))),
                // "Give a friendly minion \"At the end of your turn, gain +3/+3.\""
                shown: Some(|c, sh| shown_spell_stats(c, sh, sh.num(0), sh.num(1))),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Sanctify
        // Give your minions with Divine Shield +4/+2.
        (
            "BG33_817",
            Script {
                spell: Some(|c, me, _| {
                    for e in c.friendly_where(me.side, |m| m.has(Kw::DIVINE_SHIELD)) {
                        c.spell_buff(me, e, me.num(0), me.num(1));
                    }
                }),
                // "Give your minions with Divine Shield +4/+2."
                shown: Some(|c, sh| {
                    let (a, h) = c.spell_extra(sh.side);
                    vec![sh.num(0) + a, sh.num(1) + h]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Recurring Nightmare
        // Deathrattle: Give a different friendly Undead "Deathrattle: Summon a Recurring
        // Nightmare." (golden: Summon a Golden Recurring Nightmare.)
        //
        // The data has no enchantment card id for it: the engine's custom deathrattle descriptor
        // `Ctx::give_summon_deathrattle` is used (golden gives the golden id), and `run_deathrattles_inner` summons it
        // when the host dies; this card's own `deathrattle` only hangs it on the host.
        (
            NIGHTMARE,
            Script {
                deathrattle: Some(|c, me| {
                    let Some(t) = c.random_friendly_other(me, |m| m.is(Races::UNDEAD)) else {
                        return;
                    };
                    c.give_summon_deathrattle(t, cid(NIGHTMARE), me.golden, 1);
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- Deepwater Clan
        // Give a minion +2/+2. Give your Murlocs +2/+2.
        (
            "BG35_149",
            Script {
                spell: Some(|c, me, t| {
                    if c.find_any(t).is_some() {
                        spell_buff(c, me, t, me.num(0), me.num(1));
                    }
                    for e in c.friendly_where(me.side, |m| m.is(Races::MURLOC)) {
                        spell_buff(c, me, e, me.num(2), me.num(3));
                    }
                }),
                spell_target: TargetSpec::Friendly,
                // "Give a minion +2/+2. Give your Murlocs +2/+2."
                shown: Some(|c, sh| {
                    let (a, h) = c.spell_extra(sh.side);
                    let (a, h) = (sh.num(0) + a, sh.num(1) + h);
                    vec![a, h, a, h]
                }),
                ..E
            },
        ),
    ]
}
