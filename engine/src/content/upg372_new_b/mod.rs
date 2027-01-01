//! 37.2: the new minions, Mechs to neutrals.


use super::*;

const AUTOMATON: &str = "BG_TTN_401";
const UNHOLY_RITUAL: &str = "BG37_900";
const SANCTIFY: &str = "BG33_817";
const BIG_BRANN_PLAY: &str = "BGS_Treasures_030";

// ---------------------------------------------------------------------------- common helpers

/// For display: how much of a Mission is left (the `shown` hook).
fn mission_left_sh(c: &Ctx, sh: &crate::script::Shown) -> i32 {
    let goal = c.mission_goal(sh.card);
    let progress = sh.minion.map_or(0, |m| m.mission_progress);
    (goal - progress).max(0)
}

/// A random Bonus Keyword, one not had yet if possible.
fn pick_bonus_kw(c: &mut Ctx, eid: EntityId) -> Option<Kw> {
    let have = c.find_any(eid).map(|m| m.kw).unwrap_or(Kw::NONE);
    let mut pool: Vec<Kw> = Kw::BONUS
        .iter()
        .copied()
        .filter(|k| !have.has(*k))
        .collect();
    if pool.is_empty() {
        pool = Kw::BONUS.to_vec();
    }
    c.g.rng.pick(&pool).copied()
}

/// The number of different Bonus Keywords in the warband (37.2's set).
fn distinct_bonus_kw(c: &Ctx, side: Side) -> i32 {
    Kw::BONUS
        .iter()
        .filter(|k| c.boards[side].iter().any(|m| m.alive() && m.kw.has(**k)))
        .count() as i32
}

/// "Your Undead have +N Attack this game (wherever they are)."
fn undead_atk(c: &mut Ctx, side: Side, n: i32) {
    c.bump_player_stat(side, |s| s.undead_atk = s.undead_atk.saturating_add(n));
}

/// Lower the price of `picks` random cards, or all cards, in the Tavern by `amount` (not below 0).
///
/// Overrides `ShopSlot::price`, which both the minion and the spell branch of `slot_price` read.
fn discount_tavern(c: &mut Ctx, side: Side, picks: usize, amount: i32) {
    if amount <= 0 {
        return;
    }
    let Some(p) = c.owner[side] else { return };
    let n = c.g.players[p].shop.len();
    if n == 0 {
        return;
    }
    let mut idx: Vec<usize> = (0..n).collect();
    c.g.rng.shuffle(&mut idx);
    let mut changes: Vec<(usize, i32)> = Vec::new();
    for &i in idx.iter().take(picks.min(n)) {
        // Start from the engine's current price (bg_cost / trinkets / earlier overrides included).
        let cur = c.g.slot_price(p, i).map(|x| x.0).unwrap_or(0);
        changes.push((i, (cur - amount).max(0)));
    }
    for (i, price) in changes {
        c.g.players[p].shop[i].price = Some(price);
    }
}

/// Cast a copy of the left-most Tavern spell card in hand (the card is kept).
/// A spell that needs a target takes `me.eid` if it can ("targets this if possible"), else a random legal one.
fn cast_leftmost_tavern_spell(c: &mut Ctx, me: Me) {
    let Some((card, data, hid)) = c.player_ref(me.side).and_then(|p| {
        p.hand.iter().find_map(|h| match &h.item {
            Item::Spell { card, data } if is_tavern_spell_instance(*card, *data) => {
                Some((*card, *data, h.hid))
            }
            _ => None,
        })
    }) else {
        return;
    };
    let spec = effect_target_spec(card).unwrap_or(TargetSpec::None);
    let target = if spec == TargetSpec::None {
        0
    } else {
        let opts = c.legal_targets(me.side, spec, me.eid);
        // Whatever type the spell asks for (an Arcane Absorption, which only Elementals take, in 4 of 4).
        if opts.contains(&me.eid) || matches!(spec, TargetSpec::FriendlyRace(_) | TargetSpec::AnyRace(_)) {
            me.eid
        } else {
            c.g.rng.pick(&opts).copied().unwrap_or(0)
        }
    };
    let opt = if script(card).is_some_and(|s| s.choose_one) {
        c.g.rng.below(2) as u8
    } else {
        0
    };
    // It is your cast: the game counts a Tavern spell each time, and who hears "you cast" does (29 turns' ends).
    // Balinda has it cast twice, and it gives the extra Squirky gave the card.
    let times = me.g() as u32 * c.balinda_times(me.side, target);
    c.you_cast_copy_of(me.side, hid, card, data, target, opt, times);
}

/// A Prototype Builder in a fight, once there is space: an Ancestral Automaton with the Bonus Keywords it has then.
fn prototype(c: &mut Ctx, me: Me) {
    c.when_space(me.side, crate::engine::SpaceReq::By(me, |c, me| {
        let card = if me.golden { db().golden_of(cid(AUTOMATON)) } else { cid(AUTOMATON) };
        let mut m = c.new_minion(me.side, card);
        let has = c.minion(me.eid).map_or(Kw::NONE, |x| x.kw);
        for k in Kw::BONUS.into_iter().filter(|k| has.has(*k)) {
            m.give(k);
        }
        let pos = c.boards[me.side].len();
        c.summon(me.side, pos, m);
    }));
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // ================================================================ PIRATE
        // Cut-rate Crewman: data only (Taunt; `bg_cost=2` in the data overrides the price).
        // It is registered as `E` only for the pool coverage guard: `implemented()` does not take "This costs (2)." for
        // keyword-only text, though the data's `bg_cost` already expresses that cost (no behaviour script).
        ("BG37_238", E),
        // ---------------------------------------------------------------- BG37_031 Hostile Haggler
        // At the start of your turn, reduce the cost of two random cards in the Tavern by (1).
        (
            "BG37_031",
            Script {
                start_of_turn: Some(|c, me| {
                    // Normal -1, golden -2.
                    discount_tavern(c, me.side, 2, me.own(0));
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_232 Ruthless Pursuer
        // When you sell this, Refresh the Tavern with two extra Bounties that cost (1).
        (
            "BG37_232",
            Script {
                on_sell: Some(|c, me| {
                    c.refresh_shop(me.side);
                    for _ in 0..2 * me.g() {
                        if !c.shop_make_room(me.side) {
                            break;
                        }
                        let Some(&b) = c.g.rng.pick(&BOUNTIES) else {
                            break;
                        };
                        let Some(p) = c.owner[me.side] else { break };
                        let sid = c.g.alloc_eid();
                        let mut slot = crate::state::ShopSlot::new(sid, Item::spell(cid(b)));
                        slot.price = Some(me.num(0));
                        c.g.players[p].shop.push(slot);
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_231 Crooked Banker
        // Activate (1): Reduce the cost of cards in the Tavern by (1).
        (
            "BG37_231",
            Script {
                activate: Some((TargetSpec::None, |c, me, _| {
                    // Normal -1, golden -2.
                    discount_tavern(c, me.side, usize::MAX, me.own(1));
                })),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_033 Freedom Fighter
        // Whenever you buy a card that costs (2) or less, give your Pirates +4/+4
        // (golden: triggers twice).
        (
            "BG37_033",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Bought { side, price, .. } = e else {
                        return;
                    };
                    if *side != me.side || *price > me.num(0) {
                        return;
                    }
                    let (a, h) = (me.own(1), me.own(2));
                    for _ in 0..me.g() {
                        for t in c.friendly_where(me.side, |m| m.is(Races::PIRATE)) {
                            c.buff(t, a, h);
                        }
                    }
                }),
                listens: ev::BOUGHT,
                ..E
            },
        ),
        // BG37_314 Ambitious Cannoneer (Mission) is below.
        // ================================================================ MECHANICAL
        // ---------------------------------------------------------------- BG37_180 Bot Launcher
        // Divine Shield. Mission: Once 5 friendly minions lose Divine Shield, get two random
        // Magnetic Mechs (golden: four).
        (
            "BG37_180",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::ShieldLost { side, .. } if *side == me.side) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        // Normal 2, golden 4.
                        for _ in 0..2 * me.g() {
                            if let Some(card) = c
                                .random_minion(|d| {
                                    d.races.intersects(Races::MECH)
                                        && d.kw.has(Kw::MAGNETIC)
                                })
                            {
                                c.give_card(me.side, card);
                            }
                        }
                    }
                }),
                listens: ev::SHIELD_LOST,
                // "Divine Shield. Mission: ... (5 left!)"
                shown: Some(|c, sh| vec![c.mission_goal(sh.card), mission_left_sh(c, sh)]),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_018 Prototype Builder
        // Once you have space each combat, summon an Ancestral Automaton. Give it this minion's
        // Bonus Keywords. One that is Reborn does it again (13 of 13 fights).
        (
            "BG37_018",
            Script {
                start_of_combat: Some(prototype),
                on_event: Some(|c, me, e| {
                    if c.combat && matches!(e, Event::Summoned { eid, .. } if *eid == me.eid) {
                        prototype(c, me);
                    }
                }),
                listens: ev::SUMMONED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_019 Hammer Hero
        // After a friendly minion loses Divine Shield, give your minions +1/+1.
        // After you Magnetize, improve this.
        (
            "BG37_019",
            Script {
                on_event: Some(|c, me, e| match e {
                    Event::ShieldLost { side, .. } if *side == me.side => {
                        let counter = c.minion(me.eid).map_or(0, |m| m.counter);
                        let k = me.g().saturating_add(counter);
                        for t in c.friendly(me.side) {
                            c.buff(t, me.num(0).saturating_mul(k), me.num(1).saturating_mul(k));
                        }
                    }
                    Event::Magnetized { side, .. } if *side == me.side => {
                        c.counter_perm(me.side, me.eid, me.g());
                    }
                    _ => {}
                }),
                listens: ev::SHIELD_LOST | ev::MAGNETIZED,
                flags: flag::IMPROVES,
                // "After a friendly minion loses Divine Shield, give your minions +1/+1."
                shown: Some(|_, sh| {
                    let k = sh.g().saturating_add(sh.counter());
                    vec![sh.num(0).saturating_mul(k), sh.num(1).saturating_mul(k)]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_182 Defense Mechanism
        // Taunt. Whenever this is attacked, give a different friendly minion Divine Shield
        // (golden: two different friendly minions).
        (
            "BG37_182",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Attacks { defender, .. } = e else {
                        return;
                    };
                    if *defender != me.eid {
                        return;
                    }
                    let mut others = c.friendly_where(me.side, |m| m.eid != me.eid);
                    c.g.rng.shuffle(&mut others);
                    for &t in others.iter().take(me.g() as usize) {
                        c.give_kw(t, Kw::DIVINE_SHIELD);
                    }
                }),
                listens: ev::ATTACKS,
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_178 Light Generator
        // After a friendly minion loses Divine Shield, your Tavern spells give an extra
        // +1 Attack this game (golden +2).
        (
            "BG37_178",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::ShieldLost { side, .. } if *side == me.side) {
                        return;
                    }
                    let n = me.num(0) * me.g();
                    c.bump_player_stat(me.side, |s| {
                        s.spell_atk = s.spell_atk.saturating_add(n)
                    });
                }),
                listens: ev::SHIELD_LOST,
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_173 Surging Sanctifier
        // After you cast a spell on this, cast Sanctify (golden: twice).
        (
            "BG37_173",
            Script {
                on_event: Some(|c, me, e| {
                    if !aimed_at_me(c, me, e) {
                        return;
                    }
                    for _ in 0..me.g() {
                        c.you_cast(me.side, cid(SANCTIFY), 0, 0, 0);
                    }
                }),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        // ================================================================ MURLOC
        // ---------------------------------------------------------------- BG37_863 Greymist Infiltrator
        // Mission: Once this deals 15 damage, get a Big Brann Play (golden: two).
        (
            "BG37_863",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Damaged { source, amount, .. } = e else {
                        return;
                    };
                    if *source != me.eid || *amount <= 0 {
                        return;
                    }
                    if c.mission_advance(me.eid, *amount) {
                        for _ in 0..me.g() {
                            give_n(c, me.side, BIG_BRANN_PLAY, 1);
                        }
                    }
                }),
                listens: ev::DAMAGED,
                // "Mission: Once this deals 15 damage ... (15 left!)"
                shown: Some(|c, sh| vec![c.mission_goal(sh.card), mission_left_sh(c, sh)]),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_862 Squirky
        // Activate (0): Choose a Tavern spell in your hand that gives stats. It gives an extra
        // +3/+3 (golden +6/+6). `Ctx::boost_hand_spell` marks that hand card's id, and `spell_buff` reads the mark at
        // its next cast (SYS-HANDSPELL).
        (
            "BG37_862",
            Script {
                activate: Some((TargetSpec::HandStatSpell, |c, me, t| {
                    let (a, h) = (me.own(1), me.own(2));
                    c.boost_hand_spell(me.side, t, a, h);
                })),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_864 Ambitious Recruit
        // Battlecry: Give a minion in your hand +6/+6.
        // (Improved by Tavern spells you've cast this turn!)
        (
            "BG37_864",
            Script {
                battlecry: Some(|c, me, t| {
                    if c.find_any(t).is_none() {
                        return;
                    }
                    let n = c
                        .player_ref(me.side)
                        .map_or(0, |p| p.stats.tavern_spells_cast_turn);
                    let k = me.g().saturating_mul(1i32.saturating_add(n));
                    c.buff(t, me.num(0).saturating_mul(k), me.num(1).saturating_mul(k));
                }),
                battlecry_target: TargetSpec::HandMinion,
                // "Battlecry: Give a minion in your hand +6/+6."
                shown: Some(|c, sh| {
                    let n = c
                        .player_ref(sh.side)
                        .map_or(0, |p| p.stats.tavern_spells_cast_turn);
                    let k = sh.g().saturating_mul(1i32.saturating_add(n));
                    vec![sh.num(0).saturating_mul(k), sh.num(1).saturating_mul(k)]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_023 Bloodfin Scholar
        // At the end of your turn, cast a copy of the left-most Tavern spell in your hand
        // (targets this if possible). Golden: twice.
        (
            "BG37_023",
            Script {
                end_of_turn: Some(|c, me| cast_leftmost_tavern_spell(c, me)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_022 Gorloc Gardener
        // After you play 3 minions, get a random Tier 3 Tavern spell (golden: two; repeatable).
        (
            "BG37_022",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Played { side, played, .. } = e else {
                        return;
                    };
                    if *side != me.side || played.source == me.eid {
                        return;
                    }
                    let goal = me.own(0).max(1);
                    let Some(m) = c.minion_mut(me.eid) else { return };
                    m.counter += 1;
                    if m.counter < goal {
                        return;
                    }
                    m.counter = 0;
                    let tier = me.own(1).max(1) as u8;
                    for _ in 0..me.g() {
                        if let Some(s) = c
                            .random_spell(|d| d.tier == tier && is_tavern_spell(d.cid))
                        {
                            c.give_card(me.side, s);
                        }
                    }
                }),
                listens: ev::PLAYED,
                // "After you play 3 minions, get a random Tier 3 Tavern spell. (3 left!)"
                shown: Some(|_, sh| {
                    let goal = sh.own(0);
                    let tier = sh.own(1);
                    vec![goal, tier, (goal - sh.counter()).max(0)]
                }),
                ..E
            },
        ),
        // ================================================================ QUILBOAR
        // ---------------------------------------------------------------- BG37_037 Tenacious Thorn-witch
        // Mission: Once 8 spells are cast on this, your Blood Gems give an extra +2/+3 this game (golden +4/+6).
        (
            "BG37_037",
            Script {
                // "Cast on this", whoever casts: a Blood Gem an effect plays counts too (14 of 14).
                on_event: Some(|c, me, e| {
                    let on_me = match e {
                        Event::GemPlayed { side, target, cast } => *side == me.side && *target == me.eid && !cast,
                        Event::SpellCast { side, target, .. } => *side == me.side && *target == me.eid,
                        _ => false,
                    };
                    if on_me && c.mission_advance(me.eid, 1) {
                        // The eighth a Gem another card played: +2/+3, whatever the text says (golden +4/+6; 8 of 8
                        // logged). One you cast: +2/+2 (5 of 5).
                        let more = i32::from(matches!(e, Event::GemPlayed { .. })) * me.g();
                        gem_bonus(c, me.side, me.own(1), me.own(2) + more);
                    }
                }),
                listens: ev::SPELL_CAST | ev::GEM_PLAYED,
                // "Mission: Once 8 spells are cast on this, your Blood Gems give an extra
                // +2/+2 this game. (8 left!)"
                shown: Some(|c, sh| {
                    vec![
                        c.mission_goal(sh.card),
                        sh.own(1),
                        sh.own(2),
                        mission_left_sh(c, sh),
                    ]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_038 Brutal Bristlethorn
        // After you spend 5 Gold, gain a random Bonus Keyword until next turn.
        // (golden: two keywords; (5 left!))
        (
            "BG37_038",
            Script {
                on_event: Some(|c, me, e| {
                    let every = me.own(0).max(1);
                    gold_counter(c, me, e, every, |c, me| {
                        for _ in 0..me.g() {
                            if let Some(k) = pick_bonus_kw(c, me.eid) {
                                c.give_kw_temp(me.eid, k);
                            }
                        }
                    })
                }),
                listens: ev::GOLD_SPENT,
                // "After you spend 5 Gold, gain a random Bonus Keyword until next turn.
                // (5 left!)"
                shown: Some(|_, sh| {
                    let every = sh.own(0);
                    vec![every, (every - sh.counter()).max(0)]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_035 Dauntless Adventurer
        // Activate (1): This plays 2 Blood Gems on another minion.
        // (Improved by each different Bonus Keyword in your warband!)
        (
            "BG37_035",
            Script {
                activate: Some((TargetSpec::FriendlyOther, |c, me, t| {
                    let n = me.num(1)
                        .saturating_mul(me.g())
                        .saturating_mul(1i32.saturating_add(distinct_bonus_kw(c, me.side)));
                    gems_on(c, me.side, t, n);
                })),
                shown: Some(|c, sh| {
                    let base = sh.num(1);
                    let n = base
                        .saturating_mul(sh.g())
                        .saturating_mul(1i32.saturating_add(distinct_bonus_kw(c, sh.side)));
                    vec![sh.num(0), n]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_034 Voidtouched Geopriestess
        // Whenever a friendly minion gains a Bonus Keyword, this plays 2 Blood Gems on all your minions (golden: 4).
        (
            "BG37_034",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::KwGained { side, .. } if *side == me.side) {
                        return;
                    }
                    c.gem_rounds(me.side, me.num(0) * me.g(), |m| m.eid != me.eid);
                }),
                listens: ev::KW_GAINED,
                ..E
            },
        ),
        // ================================================================ UNDEAD
        // ---------------------------------------------------------------- BG37_041 Patrolling Gargoyle
        // Battlecry: Get an Unholy Ritual (golden: two).
        (
            "BG37_041",
            Script {
                battlecry: Some(|c, me, _| {
                    give_n(c, me.side, UNHOLY_RITUAL, me.g() as usize)
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_042 Crypt Crawler
        // Mission: Once 18 friendly minions die, your Undead have +10 Attack this game,
        // wherever they are. (golden +20)
        (
            "BG37_042",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::Died { side, .. } if *side == me.side) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        let n = me.own(1);
                        undead_atk(c, me.side, n);
                    }
                }),
                listens: ev::DIED,
                // "Mission: Once 18 friendly minions die, your Undead have +10 Attack this
                // game, wherever they are. (18 left!)"
                shown: Some(|c, sh| {
                    vec![
                        c.mission_goal(sh.card),
                        sh.own(1),
                        mission_left_sh(c, sh),
                    ]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_870 Graveyard Skulker
        // Activate (0): Destroy another friendly Undead to gain 2 Gold (golden 4).
        (
            "BG37_870",
            Script {
                activate: Some((TargetSpec::FriendlyRaceOther(Races::UNDEAD),
                    |c, me, t| {
                        if t == 0
                            || !c
                                .minion(t)
                                .is_some_and(|m| m.alive() && m.is(Races::UNDEAD))
                        {
                            return;
                        }
                        c.destroy(t);
                        c.resolve_deaths();
                        c.gain_gold(me.side, me.own(1));
                    },
                )),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_110 Ossifier
        // Whenever you cast a spell on this, summon a 1/1 Skeleton. (3 times per turn.)
        // (golden: two Skeletons)
        (
            "BG37_110",
            Script {
                on_event: Some(|c, me, e| {
                    if !aimed_at_me(c, me, e) {
                        return;
                    }
                    let limit = me.own(2);
                    if c.minion(me.eid).map_or(true, |m| m.counter >= limit) {
                        return;
                    }
                    c.counter_perm(me.side, me.eid, 1);
                    // They come when the spell has done its work: what it gives to all they do not have (a Natural
                    // Blessing cast three times: two of them).
                    c.once_cast.push((|c, me| summon_n(c, me, SKELETON, me.g() as usize, false), me));
                }),
                listens: ev::SPELL_CAST,
                flags: flag::TURN_USES,
                shown: Some(|_, sh| vec![sh.own(0), sh.own(1), (sh.own(2) - sh.counter()).max(0)]),
                start_of_turn: Some(|c, me| {
                    if let Some(m) = c.minion_mut(me.eid) {
                        m.counter = 0;
                    }
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_039 Saronite Colossus
        // Whenever you would summon an excess minion, give your highest-Health minion +10/+10
        // (golden +20/+20). The engine sends `Event::SummonExcess` for the excess summon (SYS-EXCESS).
        (
            "BG37_039",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::SummonExcess { side, .. } if *side == me.side) {
                        return;
                    }
                    let keyed: Vec<(EntityId, i64)> = c.boards[me.side]
                        .iter()
                        .filter(|m| m.alive())
                        .map(|m| (m.eid, m.hp as i64))
                        .collect();
                    if let Some(t) = c.pick_max(keyed) {
                        c.buff(t, me.own(0), me.own(1));
                    }
                }),
                listens: ev::SUMMON_EXCESS,
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_871 Scaretaker
        // Activate (1): Cast Unholy Ritual on another Undead (golden: twice).
        (
            "BG37_871",
            Script {
                activate: Some((TargetSpec::FriendlyRaceOther(Races::UNDEAD),
                    |c, me, t| {
                        // Your cast: Forsaken Weavers in the warband hear it (real games).
                        for _ in 0..me.g() {
                            c.you_cast_on(me.side, cid(UNHOLY_RITUAL), t, 0);
                        }
                    },
                )),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_876 Shackled Shade
        // Whenever a friendly Deathrattle minion dies, your Undead have +2 Attack this game
        // (wherever they are). (golden +4)
        (
            "BG37_876",
            Script {
                on_event: Some(|c, me, e| {
                    let Event::Died { side, eid, .. } = e else {
                        return;
                    };
                    if *side != me.side {
                        return;
                    }
                    if c.dead_record(me.side, *eid)
                        .is_some_and(|d| d.had_deathrattle)
                    {
                        let n = me.own(0);
                        undead_atk(c, me.side, n);
                    }
                }),
                listens: ev::DIED,
                ..E
            },
        ),
        // ================================================================ neutral
        // ---------------------------------------------------------------- BG37_400 Patron Gatherer
        // Mission: Fill your warband to give your minions +2/+1 permanently. (golden +4/+2)
        (
            "BG37_400",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::Summoned { side, .. } if *side == me.side) {
                        return;
                    }
                    if !c.board_full(me.side) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        let (a, h) = (me.own(0), me.own(1));
                        for t in c.friendly(me.side) {
                            c.buff_perm(me.side, t, a, h);
                        }
                    }
                }),
                listens: ev::SUMMONED,
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_001 Obsessive Artisan
        // Mission: Buy 5 cards to Discover a Tier 4 minion. (5 left!)
        // (golden: Discover twice)
        (
            "BG37_001",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::Bought { side, .. } if *side == me.side) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        for _ in 0..me.g() {
                            let tier = me.num(1) as u8;
                            c.discover_minion(me.side, me.card, 3, |d| d.tier == tier);
                        }
                    }
                }),
                listens: ev::BOUGHT,
                // "Mission: Buy 5 cards to Discover a Tier 4 minion. (5 left!)"
                shown: Some(|c, sh| {
                    vec![c.mission_goal(sh.card), sh.num(1), mission_left_sh(c, sh)]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_312 Temple Keeper
        // Activate (0): Give another minion 2 random Bonus Keywords until next turn.
        // (golden: 4)
        (
            "BG37_312",
            Script {
                activate: Some((TargetSpec::FriendlyOther,
                    |c, me, t| {
                        for _ in 0..me.own(1) {
                            if let Some(k) = pick_bonus_kw(c, t) {
                                c.give_kw_temp(t, k);
                            }
                        }
                    },
                )),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_318 Eclectic Musician
        // At the end of your turn, give a friendly minion of each type +3/+3 and improve this.
        // (golden +6/+6)
        (
            "BG37_318",
            Script {
                end_of_turn: Some(|c, me| {
                    let counter = c.minion(me.eid).map_or(0, |m| m.counter);
                    let k = me.g().saturating_add(counter);
                    let (a, h) = (me.num(0).saturating_mul(k), me.num(1).saturating_mul(k));
                    for (t, _) in one_minion_per_type(c, me.side, |_| true) {
                        c.buff(t, a, h);
                    }
                    c.improve_after(me.side, me.eid, me.g());
                }),
                flags: flag::IMPROVES,
                // "At the end of your turn, give a friendly minion of each type +3/+3 and
                // improve this."
                shown: Some(|_, sh| {
                    let k = sh.g().saturating_add(sh.counter());
                    vec![sh.num(0).saturating_mul(k), sh.num(1).saturating_mul(k)]
                }),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_314 Ambitious Cannoneer
        // Mission: End your turn with this at 7 Attack or higher to increase your maximum Gold
        // by 1. (golden +2)
        (
            "BG37_314",
            Script {
                end_of_turn: Some(|c, me| {
                    let threshold = me.own(0);
                    let atk = c.minion(me.eid).map_or(0, |m| m.atk);
                    if atk < threshold {
                        return;
                    }
                    // One turn completes it.
                    let goal = c.mission_goal(me.card);
                    if c.mission_advance(me.eid, goal) {
                        c.add_max_gold(me.side, me.own(1));
                    }
                }),
                ..E
            },
        ),
    ]
}
