//! 37.2: the Tavern spells and the Timewarped Power spells that came with it.


use super::*;

fn sp(f: crate::script::FxT) -> Script {
    Script {
        spell: Some(f),
        ..E
    }
}

fn tsp(spec: TargetSpec, f: crate::script::FxT) -> Script {
    Script {
        spell: Some(f),
        spell_target: spec,
        ..E
    }
}

/// "Cast `n` random Tavern spells (targeting `source` if possible)".
/// The same logic as `content/p3_batch_b.rs::cast_random_tavern_spells` (that function is private, so it is repeated
/// here; Choose One takes a random mode).
fn cast_random_tavern_spells(c: &mut Ctx, side: Side, source: EntityId, n: i32) {
    let tier = c.tier(side);
    for _ in 0..n.max(0) {
        if source != 0 && c.find_any(source).is_none() {
            break;
        }
        let Some(s) = c.random_spell(|d| d.tier <= tier) else {
            break;
        };
        let spec = effect_target_spec(s).unwrap_or(TargetSpec::None);
        let target = if spec == TargetSpec::None {
            0
        } else {
            let opts = c.legal_targets(side, spec, source);
            if source != 0 && opts.contains(&source) {
                source
            } else {
                c.g.rng.pick(&opts).copied().unwrap_or(0)
            }
        };
        let choose = script(s).is_some_and(|x| x.choose_one);
        let opt = if choose { c.g.rng.below(2) as u8 } else { 0 };
        c.you_cast(side, s, 0, target, opt);
    }
}

/// "Power of X" Timewarp spell: make the named Hero Power the second one
/// (`Casts When Bought`). The same as `hero_powers.rs::power_of()` (that function is private).
fn power_of() -> Script {
    Script {
        spell: Some(|c, me, _| {
            if let Some(hp) = named_power(me.card) {
                storm_replaced(c, me.side, 1);
                c.set_hero_power(me.side, 1, hp);
            }
        }),
        flags: flag::CAST_ON_BUY,
        ..E
    }
}

/// What a spell that gives +a/+h prints: the card's numbers and the Tavern-spell extra.
fn printed(c: &Ctx, sh: &crate::script::Shown) -> Vec<i32> {
    shown_spell_stats(c, sh, sh.own(0), sh.own(1))
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // Command the Elements: get all 4 Elemental Invocations.
        (
            "BG37_894",
            sp(|c, me, _| {
                for id in ["BG37_890", "BG37_891", "BG37_892", "BG37_893"] {
                    give_n(c, me.side, id, 1);
                }
            }),
        ),
        // Dragonstorm: give your Dragons "At the end of your turn, gain +2/+2".
        // The spell card itself is the attachment, the gain so far its data (`give_gain`).
        (
            "BG37_311",
            Script {
                spell: Some(|c, me, _| {
                    let dragons = c.friendly_where(me.side, |m| m.is(Races::DRAGON));
                    for e in dragons {
                        super::give_gain(c, me, e, me.own(0), me.own(1));
                    }
                }),
                end_of_turn: Some(|c, me| super::gain(c, me, me.own(0), me.own(1))),
                shown: Some(printed),
                ..E
            },
        ),
        // Invocation of Water: +6/+6; if Elemental, Divine Shield until next turn.
        (
            "BG37_890",
            Script {
                shown: Some(printed),
                ..tsp(TargetSpec::FriendlyOrTavern, |c, me, t| {
                spell_buff(c, me, t, me.own(0), me.own(1));
                if c.find_any(t).is_some_and(|m| m.is(Races::ELEMENTAL)) {
                    c.give_kw_temp(t, Kw::DIVINE_SHIELD);
                }
            })
            },
        ),
        // Invocation of Earth: +3/+3; if Elemental, Taunt until next turn.
        (
            "BG37_891",
            Script {
                shown: Some(printed),
                ..tsp(TargetSpec::FriendlyOrTavern, |c, me, t| {
                spell_buff(c, me, t, me.own(0), me.own(1));
                if c.find_any(t).is_some_and(|m| m.is(Races::ELEMENTAL)) {
                    c.give_kw_temp(t, Kw::TAUNT);
                }
            })
            },
        ),
        // Invocation of Fire: +4/+4; if Elemental, Reborn until next turn.
        (
            "BG37_892",
            Script {
                shown: Some(printed),
                ..tsp(TargetSpec::FriendlyOrTavern, |c, me, t| {
                spell_buff(c, me, t, me.own(0), me.own(1));
                if c.find_any(t).is_some_and(|m| m.is(Races::ELEMENTAL)) {
                    c.give_kw_temp(t, Kw::REBORN);
                }
            })
            },
        ),
        // Invocation of Air: +5/+5; if Elemental, Windfury until next turn.
        (
            "BG37_893",
            Script {
                shown: Some(printed),
                ..tsp(TargetSpec::FriendlyOrTavern, |c, me, t| {
                spell_buff(c, me, t, me.own(0), me.own(1));
                if c.find_any(t).is_some_and(|m| m.is(Races::ELEMENTAL)) {
                    c.give_kw_temp(t, Kw::WINDFURY);
                }
            })
            },
        ),
        // Tumultuous Growth: choose a minion; cast 2 random Tavern spells (targeting it if possible).
        (
            "BG37_901",
            tsp(TargetSpec::FriendlyOrTavern, |c, me, t| {
                let n = me.own(0);
                cast_random_tavern_spells(c, me.side, t, n);
            }),
        ),
        // Unholy Ritual: give an Undead "Deathrattle: Summon one 1/1 Skeleton." (37.2 server
        // hotfix; the 37.2.0.258741 client text still says two.)
        (
            "BG37_900",
            Script {
                // Each cast gives one more Deathrattle.
                spell: Some(|c, me, t| {
                    if let Some(m) = c.find_any_mut(t) {
                        m.attach(me.card, 0);
                    }
                }),
                spell_target: TargetSpec::AnyRace(Races::UNDEAD),
                deathrattle: Some(|c, me| {
                    summon_n(c, me, SKELETON, 1, me.golden);
                }),
                ..E
            },
        ),
        // Goldrinn's Blessing: your Beasts have +2/+2 this game (wherever they are), and what your
        // Tavern spells give extra (+4/+4 with a bonus of 2 in a real game).
        // SYS-RACEBONUS: PlayerStats::race_bonus applies to current/future Beasts.
        (
            "BG37_320",
            Script {
                shown: Some(printed),
                ..sp(|c, me, _| {
                let (a, h) = c.spell_stats_extra(me);
                c.bump_race_bonus(
                    me.side,
                    Races::BEAST,
                    me.own(0) + a,
                    me.own(1) + h,
                );
            })
            },
        ),
        // Timewarp "Power of X" spells: make the named Hero Power your second Hero Power.
        ("BG37_HeroPowerSpell_000", power_of()),
        ("BG37_HeroPowerSpell_001", power_of()),
        ("BG37_HeroPowerSpell_003", power_of()),
        ("BG37_HeroPowerSpell_004", power_of()),
        ("BG37_HeroPowerSpell_005", power_of()),
    ]
}
