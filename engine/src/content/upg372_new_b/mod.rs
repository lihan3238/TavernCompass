//! 37.2: the new minions, Mechs to neutrals.


use super::*;

const AUTOMATON: &str = "BG_TTN_401";
const UNHOLY_RITUAL: &str = "BG37_900";
const SANCTIFY: &str = "BG33_817";
const BIG_BRANN_PLAY: &str = "BGS_Treasures_030";

// ---------------------------------------------------------------------------- 通用 helper

/// 展示用：Mission 还剩多少（`shown` 钩子）。
fn mission_left_sh(c: &Ctx, sh: &crate::script::Shown) -> i32 {
    let goal = c.mission_goal(sh.card);
    let progress = sh.minion.map_or(0, |m| m.mission_progress);
    (goal - progress).max(0)
}

/// 随机一个「额外关键词」（Bonus Keyword），优先还没拥有的。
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

/// 战队中不同「额外关键词」的数量（37.2 的 Bonus Keyword 集）。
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

/// 把酒馆中 `picks` 张随机卡/全部卡的购买价减少 `amount`（下限 0）。
///
/// 用 `ShopSlot::price` 覆盖：`slot_price` 的随从与法术分支都读取该字段。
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
        // 用引擎当前价（已含 bg_cost / 饰品 / 已有覆盖）作为基数。
        let cur = c.g.slot_price(p, i).map(|x| x.0).unwrap_or(0);
        changes.push((i, (cur - amount).max(0)));
    }
    for (i, price) in changes {
        c.g.players[p].shop[i].price = Some(price);
    }
}

/// 施放手牌中最左边的酒馆法术牌的一张复制（不消耗原牌）。
/// 需要目标时尽量以 `me.eid` 为目标（"targets this if possible"），否则随机合法目标。
fn cast_leftmost_tavern_spell(c: &mut Ctx, me: Me) {
    let Some((card, data)) = c.player_ref(me.side).and_then(|p| {
        p.hand.iter().find_map(|h| match &h.item {
            Item::Spell { card, data } if is_tavern_spell_instance(*card, *data) => {
                Some((*card, *data))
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
        if opts.contains(&me.eid) {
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
    // "cast a copy"：由本随从施放（不算「you cast」）。
    for _ in 0..me.g() {
        c.cast_spell(me.side, card, data, target, opt);
    }
}

pub fn scripts() -> Vec<(&'static str, Script)> {
    vec![
        // ================================================================ PIRATE
        // Cut-rate Crewman：纯数据（Taunt；数据 `bg_cost=2` 覆盖买价）。
        // `E` 注册只为池覆盖守卫：`implemented()` 不把 "This costs (2)." 认作纯关键词文本，
        // 而该费用语义已由数据 `bg_cost` 表达（无行为脚本）。见模块头注释。
        ("BG37_238", E),
        // ---------------------------------------------------------------- BG37_031 Hostile Haggler
        // At the start of your turn, reduce the cost of two random cards in the Tavern by (1).
        (
            "BG37_031",
            Script {
                start_of_turn: Some(|c, me| {
                    // 普通 -1，金色 -2。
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
                    // 普通 -1，金色 -2。
                    discount_tavern(c, me.side, usize::MAX, me.own(1));
                })),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_033 Freedom Fighter
        // Whenever you buy a card that costs (2) or less, give your Pirates +4/+4
        // （金色触发两次）。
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
        // BG37_314 Ambitious Cannoneer（Mission）见下。
        // ================================================================ MECHANICAL
        // ---------------------------------------------------------------- BG37_180 Bot Launcher
        // Divine Shield. Mission: Once 5 friendly minions lose Divine Shield, get two random
        // Magnetic Mechs （金色四张）。
        (
            "BG37_180",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::ShieldLost { side, .. } if *side == me.side) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        // 普通 2 张，金色 4 张。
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
        // Bonus Keywords.
        (
            "BG37_018",
            Script {
                start_of_combat: Some(|c, me| {
                    let card = if me.golden {
                        db().golden_of(cid(AUTOMATON))
                    } else {
                        cid(AUTOMATON)
                    };
                    let mut m = c.new_minion(me.side, card);
                    // 复制本随从当前的「额外关键词」。
                    if let Some(src) = c.minion(me.eid) {
                        let mut bonus = Kw::NONE;
                        for k in Kw::BONUS {
                            if src.kw.has(k) {
                                bonus = bonus.union(k);
                            }
                        }
                        if bonus != Kw::NONE {
                            m.give(bonus);
                        }
                    }
                    c.when_space(me.side, crate::engine::SpaceReq::Minion(m));
                }),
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
        // （金色两个不同的友方随从）。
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
        // +1 Attack this game （金色 +2）。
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
        // After you cast a spell on this, cast Sanctify （金色两次）。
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
        // Mission: Once this deals 15 damage, get a Big Brann Play （金色两张）。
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
        // +3/+3 （金色 +6/+6）。用 `Ctx::boost_hand_spell` 标记该手牌 id，下次施放时由
        // `spell_buff` 读取（SYS-HANDSPELL）。目标筛选暂用 `TargetSpec::Hand` + 处理器校验
        // （引擎如加 `HandStatSpell` spec 可改为直接限定合法目标，见汇报）。
        (
            "BG37_862",
            Script {
                activate: Some((TargetSpec::Hand, |c, me, t| {
                    let ok = c.player_ref(me.side).is_some_and(|p| {
                        p.hand.iter().any(|h| {
                            h.hid == t
                                && matches!(
                                    &h.item,
                                    Item::Spell { card, data }
                                        if is_tavern_spell_instance(*card, *data)
                                            && crate::script::is_stat_spell(*card)
                                )
                        })
                    });
                    if !ok {
                        return;
                    }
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
        // (targets this if possible). 金色触发两次。
        (
            "BG37_023",
            Script {
                end_of_turn: Some(|c, me| cast_leftmost_tavern_spell(c, me)),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_022 Gorloc Gardener
        // After you play 3 minions, get a random Tier 3 Tavern spell （金色两张，可重复）。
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
        // Mission: Once 8 spells are cast on this, your Blood Gems give an extra +2/+3 this game
        // （金色 +4/+6）。
        (
            "BG37_037",
            Script {
                on_event: Some(|c, me, e| {
                    if !aimed_at_me(c, me, e) {
                        return;
                    }
                    if c.mission_advance(me.eid, 1) {
                        let (a, h) = (me.own(1), me.own(2));
                        gem_bonus(c, me.side, a, h);
                    }
                }),
                listens: ev::SPELL_CAST,
                // "Mission: Once 8 spells are cast on this, your Blood Gems give an extra
                // +2/+3 this game. (8 left!)"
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
        // （金色两个关键词；(5 left!)）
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
        // Whenever a friendly minion gains a Bonus Keyword, this plays 2 Blood Gems on all your
        // minions （金色 4 张）。
        (
            "BG37_034",
            Script {
                on_event: Some(|c, me, e| {
                    if !matches!(e, Event::KwGained { side, .. } if *side == me.side) {
                        return;
                    }
                    for _ in 0..me.num(0) * me.g() {
                        for t in c.friendly_where(me.side, |m| m.eid != me.eid) {
                            c.play_gem(me.side, t);
                        }
                    }
                }),
                listens: ev::KW_GAINED,
                ..E
            },
        ),
        // ================================================================ UNDEAD
        // ---------------------------------------------------------------- BG37_041 Patrolling Gargoyle
        // Battlecry: Get an Unholy Ritual （金色两张）。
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
        // wherever they are. （金色 +20）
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
        // Activate (0): Destroy another friendly Undead to gain 2 Gold （金色 4）。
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
        // （金色两个骷髅）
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
                    summon_n(c, me, SKELETON, me.g() as usize, false);
                }),
                listens: ev::SPELL_CAST,
                flags: flag::TURN_USES,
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
        // （金色 +20/+20）。过量召唤由引擎发 `Event::SummonExcess`（SYS-EXCESS）。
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
        // Activate (1): Cast Unholy Ritual on another Undead （金色两次）。
        (
            "BG37_871",
            Script {
                activate: Some((TargetSpec::FriendlyRaceOther(Races::UNDEAD),
                    |c, me, t| {
                        // Your cast: Forsaken Weavers in the warband hear it (real games).
                        for _ in 0..me.g() {
                            c.you_cast_on(me.side, cid(UNHOLY_RITUAL), t);
                        }
                    },
                )),
                ..E
            },
        ),
        // ---------------------------------------------------------------- BG37_876 Shackled Shade
        // Whenever a friendly Deathrattle minion dies, your Undead have +2 Attack this game
        // (wherever they are). （金色 +4）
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
        // ================================================================ 中立
        // ---------------------------------------------------------------- BG37_400 Patron Gatherer
        // Mission: Fill your warband to give your minions +2/+1 permanently. （金色 +4/+2）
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
        // （金色发现两次）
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
        // （金色 4 个）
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
        // （金色 +6/+6）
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
                    c.counter_perm(me.side, me.eid, me.g());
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
        // by 1. （金色 +2）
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
