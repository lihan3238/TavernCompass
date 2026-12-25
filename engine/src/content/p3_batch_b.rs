//! 37.0: minions and Tavern spells of its pool.

use super::*;

// ── 卡 id ────────────────────────────────────────────────────────────
const CHEFS_CHOICE: &str = "BG28_518";
/// Rimescale Priestess 的 Spellcraft 法术（普通/金色是独立卡 id，见数据 spellcraft 字段）。
const RIME_OR_REASON: &str = "BG33_319t";
const RIME_OR_REASON_G: &str = "BG33_319_Gt";

fn is_naga(c: &Ctx, eid: EntityId) -> bool {
    eid != 0 && c.find_any(eid).is_some_and(|m| m.is(Races::NAGA))
}

/// Get `n` random Tavern spells that give stats (Tier <= your Tavern Tier; the same tier
/// filter as hsrl2 Lantern Tender / Stash of the Scribe).
fn get_stat_spells(c: &mut Ctx, side: Side, n: i32) {
    let tier = c.tier(side);
    for _ in 0..n {
        if let Some(s) = c.random_spell(|d| d.tier <= tier && crate::script::is_stat_spell(d.cid))
        {
            c.give_card(side, s);
        }
    }
}

/// Cast `n` random Tavern spells (Tier <= your Tavern Tier). A spell that needs a target
/// prefers `source` when it is legal ("targets this if possible"), else a random legal one;
/// a Choose One spell takes a random mode (AT `content/quests.rs::Untamed Sorcery` 口径).
fn cast_random_tavern_spells(c: &mut Ctx, side: Side, source: EntityId, n: i32) {
    let tier = c.tier(side);
    for _ in 0..n {
        // The source may be gone after an earlier cast (Transform / destroy): stop there
        // (hsrl2 Cagey Conjurer rechecks before every cast).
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

// ── BG34_925 Seafloor Recruiter ──────────────────────────────────────
/// Rally: cast Chef's Choice on the minion to the right (golden: twice). No right neighbor
/// or a dead one -> nothing (hsrl2 `batch_rally2` same edge behavior).
fn seafloor_rally(c: &mut Ctx, me: Me, _defender: EntityId) {
    let Some((side, i)) = c.locate(me.eid) else {
        return;
    };
    let Some(right) = c.boards[side].get(i + 1) else {
        return;
    };
    if !right.alive() {
        return;
    }
    let target = right.eid;
    for _ in 0..me.g() {
        c.you_cast(me.side, cid(CHEFS_CHOICE), 0, target, 0);
    }
}

// ── BG35_921 Abyssal Bruiser ─────────────────────────────────────────
/// "Has +2/+1 for each Tavern spell you've cast this game": catch up when it enters the board
/// (the counter is player-level and may already be non-zero) and grow on every Tavern spell.
fn abyssal_bruiser_event(c: &mut Ctx, me: Me, e: &Event) {
    match e {
        Event::Summoned { side, eid } if *side == me.side && *eid == me.eid => {
            let n = c
                .player_ref(me.side)
                .map_or(0, |p| p.stats.tavern_spells_cast);
            if n > 0 {
                c.buff(me.eid, 2 * me.g() * n, me.g() * n);
            }
        }
        Event::SpellCast {
            side, tavern: true, ..
        } if *side == me.side => {
            c.buff(me.eid, 2 * me.g(), me.g());
        }
        _ => {}
    }
}

// ── BG36_622 Torrential Ruiner ───────────────────────────────────────
/// Whenever you cast a spell on a Naga, give your minions +2/+3 (golden +4/+6). "You cast"
/// = a spell aimed from hand (AT `aimed_at_me` 口径; effect casts don't count).
fn torrential_ruiner_event(c: &mut Ctx, me: Me, e: &Event) {
    let Event::SpellCast { side, target, .. } = e else {
        return;
    };
    if *side != me.side || !c.cast_from_hand || !is_naga(c, *target) {
        return;
    }
    for eid in c.friendly(me.side) {
        c.buff(eid, 2 * me.g(), 3 * me.g());
    }
}

// ── BG36_508 Cagey Conjurer ──────────────────────────────────────────
/// Activate (1): cast 2 random Tavern spells (golden: 4), targets this if possible.
fn cagey_conjurer_activate(c: &mut Ctx, me: Me, _target: EntityId) {
    let n = 2 * me.g();
    cast_random_tavern_spells(c, me.side, me.eid, n);
}

// ── BG36_921 Fleeing Fugitive ────────────────────────────────────────
/// Whenever you cast a spell on this, gain +1 Health (golden: +2).
fn fleeing_fugitive_event(c: &mut Ctx, me: Me, e: &Event) {
    if aimed_at_me(c, me, e) {
        c.buff(me.eid, 0, me.g());
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // ------------------------------------------------------------ 随从
        // Spellcraft minion: the spell is given by the engine (`Ctx::give_spellcraft`).
        ("BG33_319", E), // Rimescale Priestess
        (
            "BG34_925", // Seafloor Recruiter
            Script {
                rally: Some(seafloor_rally),
                ..E
            },
        ),
        (
            "BG35_921", // Abyssal Bruiser
            Script {
                on_event: Some(abyssal_bruiser_event),
                listens: ev::SUMMONED | ev::SPELL_CAST,
                ..E
            },
        ),
        (
            "BG36_508", // Cagey Conjurer
            Script {
                activate: Some((TargetSpec::None, cagey_conjurer_activate)),
                ..E
            },
        ),
        (
            "BG36_622", // Torrential Ruiner
            Script {
                on_event: Some(torrential_ruiner_event),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        (
            "BG36_921", // Fleeing Fugitive
            Script {
                on_event: Some(fleeing_fugitive_event),
                listens: ev::SPELL_CAST,
                ..E
            },
        ),
        // ------------------------------------------------------------ Rimescale Priestess 的
        // Spellcraft 法术：Get a random Tavern spell that gives stats (golden: 2).
        (
            RIME_OR_REASON,
            Script {
                spell: Some(|c, me, _| get_stat_spells(c, me.side, sc_g(me))),
                ..E
            },
        ),
        (
            RIME_OR_REASON_G,
            Script {
                spell: Some(|c, me, _| get_stat_spells(c, me.side, sc_g(me))),
                ..E
            },
        ),
        // ------------------------------------------------------------ 池内酒馆法术
        // Shifting Tide: give a minion +1/+1 twice; a Naga repeats it (four times in total).
        (
            "BG32_815",
            Script {
                spell_target: TargetSpec::Friendly,
                spell: Some(|c, me, t| {
                    let times = if is_naga(c, t) { 4 } else { 2 };
                    for _ in 0..times {
                        spell_buff(c, me, t, me.num(0), me.num(1));
                    }
                }),
                ..E
            },
        ),
        // Queen's Command: give your minions +2/+2; give all your Naga another +2/+2.
        (
            "BG35_922",
            Script {
                spell: Some(|c, me, _| {
                    for t in c.friendly(me.side) {
                        spell_buff(c, me, t, me.num(0), me.num(1));
                    }
                    for t in c.friendly_where(me.side, |m| m.is(Races::NAGA)) {
                        spell_buff(c, me, t, me.num(2), me.num(3));
                    }
                }),
                ..E
            },
        ),
    ]
}
