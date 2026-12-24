//! P3 系统类内容回归：Queen Azshara 主技能（`BG22_HERO_007p/+p2`）+ Dark Paradox 37 决策
//! （**保持 5 形态机制**）。
//!
//! 运行：`cargo test --release --test p3_systems`


use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardId, cid, db};
use hsbg_engine::script::{flag, script};
use hsbg_engine::state::{Minion, Pending};
use hsbg_engine::types::{PlayerId, Races};
use hsbg_engine::{Game, RulesConfig};

const AZSHARA: &str = "BG22_HERO_007";
const AMBITION: &str = "BG22_HERO_007p";
const CONQUEST: &str = "BG22_HERO_007p2";

// ══════════════════════════════════════════════════════════════════════
// 工具
// ══════════════════════════════════════════════════════════════════════

fn minion(g: &mut Game, p: PlayerId, id: &str) -> Minion {
    g.with_recruit(p, |c| c.new_minion(0, cid(id)))
}

fn set_board(g: &mut Game, p: PlayerId, ids: &[&str]) {
    let b: Vec<Minion> = ids.iter().map(|id| minion(g, p, id)).collect();
    g.players[p].board = b;
}

fn power_cards(g: &Game, p: PlayerId) -> Vec<CardId> {
    g.players[p].powers.iter().map(|h| h.card).collect()
}

/// 8 个座位全部是 Queen Azshara 的游戏（`hero_pool` 强制），过英雄选择、进入第 1 回合。
fn azshara_game(seed: u64) -> Game {
    let cfg = RulesConfig {
        hero_pool: vec![AZSHARA.to_string()],
        ..RulesConfig::default()
    };
    let mut g = Game::new(seed, cfg);
    for p in 0..8 {
        g.apply(p, Action::Choose(0)).unwrap();
    }
    assert_eq!(g.turn, 1);
    for p in 0..8 {
        assert_eq!(g.players[p].hero, Some(cid(AZSHARA)));
    }
    g
}

fn end_turn_all(g: &mut Game) {
    for p in 0..8 {
        while g.players[p].pending.last().is_some() {
            g.apply(p, Action::Choose(0)).unwrap();
        }
        if g.needs_action(p) {
            g.apply(p, Action::EndTurn).unwrap();
        }
    }
}

// ══════════════════════════════════════════════════════════════════════
// 1. Queen Azshara 主技能：注册 / 英雄可抽到
// ══════════════════════════════════════════════════════════════════════

#[test]
fn azshara_hero_and_powers_are_registered() {
    let d = db();
    let hero = d.get(cid(AZSHARA));
    // 37.0.2 英雄池轮换：Azshara 已不在 hero pool，但卡牌/技能脚本仍需注册。
    assert!(hero.kind == hsbg_engine::cards::CardKind::Hero);
    assert_eq!(hero.hero_power, Some(cid(AMBITION)));
    // 37.0.0 卡面：主技能 0 费被动、Naga Conquest 1 费主动。
    assert_eq!(d.get(cid(AMBITION)).cost, 0);
    assert_eq!(d.get(cid(CONQUEST)).cost, 1);

    let amb = script(cid(AMBITION)).expect("主技能脚本已注册");
    assert!(amb.flags & flag::PASSIVE != 0, "主技能是被动");
    assert_eq!(amb.hero_power_uses, 0);
    assert!(amb.hero_power.is_none(), "被动技能不可点击");
    assert!(
        amb.on_event.is_some() && amb.listens != 0,
        "总攻检查点监听器"
    );

    let conq = script(cid(CONQUEST)).expect("Naga Conquest 脚本已注册");
    assert!(conq.hero_power.is_some());
    assert_eq!(conq.hero_power_uses, 1, "每回合 1 次");
}

#[test]
fn naga_lobby_is_forced_when_configured() {
    // 37.2：Azshara 回到英雄池；显式配置 NAGA 时按配置进入大厅。
    let cfg = RulesConfig {
        lobby_types: vec!["NAGA".to_string()],
        ..RulesConfig::default()
    };
    let g = Game::new(0, cfg);
    assert!(g.lobby_races.intersects(Races::NAGA));
    assert!(g.lobby_heroes().any(|c| c.id == AZSHARA));
}

#[test]
fn naga_lobby_gates_naga_pool() {
    let d = db();
    let naga_forms = |g: &Game| {
        g.universe
            .iter()
            .filter(|c| {
                let r = d.get(**c).races;
                r != Races::ALL && r.intersects(Races::NAGA)
            })
            .count()
    };
    let cfg = RulesConfig {
        lobby_types: vec!["NAGA".to_string()],
        lobby_races: 1,
        ..RulesConfig::default()
    };
    let g = Game::new(0, cfg);
    assert!(g.lobby_races.intersects(Races::NAGA));
    assert_eq!(naga_forms(&g), 2, "NAGA 大厅的 2 张双种族 Naga 卡");

    let cfg = RulesConfig {
        lobby_types: vec!["MURLOC".to_string()],
        lobby_races: 1,
        ..RulesConfig::default()
    };
    let g = Game::new(0, cfg);
    assert_eq!(naga_forms(&g), 0);
}

#[test]
fn azshara_conquest_triggers_at_30_total_attack() {
    let mut g = azshara_game(1);
    assert_eq!(power_cards(&g, 0), vec![cid(AMBITION)]);

    // 4 只**不同**随从（同 id 会在回合开始三连合成 → 减员），总攻 7+7+8+7 = 29；
    // 高血量保证战斗不减员，专注于阈值语义。
    set_board(&mut g, 0, &["BG23_000", "BG23_002", "BG23_004", "BG23_007"]);
    for (i, atk) in [7, 7, 8, 7].into_iter().enumerate() {
        let m = &mut g.players[0].board[i];
        m.atk = atk;
        m.max_hp = 200;
        m.hp = 200;
    }
    end_turn_all(&mut g); // 29 < 30：检查点不触发
    assert_eq!(power_cards(&g, 0), vec![cid(AMBITION)]);
    assert_eq!(g.players[0].board.len(), 4, "战斗/三连不应减员");

    // 30 总攻：下一次检查点（回合结束）把主技能替换成 Naga Conquest。
    g.players[0].board[0].atk = 8;
    end_turn_all(&mut g);
    assert_eq!(power_cards(&g, 0), vec![cid(CONQUEST)]);
    // 一次性：再达到更高总攻也不会变出第二个技能。
    assert_eq!(g.players[0].powers.len(), 1);
}

// ══════════════════════════════════════════════════════════════════════
// 2. Naga Conquest：花 1 金 Discover 一张 Naga
// ══════════════════════════════════════════════════════════════════════

#[test]
fn naga_conquest_discovers_a_naga_for_one_gold() {
    let mut g = azshara_game(2);
    g.players[0].set_hero_power(0, cid(CONQUEST));
    g.players[0].gold = 10;
    g.players[0].tier = 4;

    g.apply(0, Action::HeroPower(0))
        .expect("Naga Conquest 可用");
    let Some(Pending::Discover { options, .. }) = g.players[0].pending.last().cloned() else {
        panic!("应打开 Discover 三选一");
    };
    assert_eq!(options.len(), 3);
    let mut offered: Vec<CardId> = vec![];
    for item in &options {
        let m = item.as_minion().expect("Naga Discover 只给随从");
        assert!(
            m.races.intersects(Races::NAGA),
            "{} 不是 Naga",
            db().get(m.card).id
        );
        // 卡面无 tier 限定：标准局上限 Tier 6（Tier 7 需该玩家已解锁 Tier 7）。
        assert!(m.tier <= 6, "{} Tier {}", db().get(m.card).id, m.tier);
        offered.push(m.card);
    }

    let pool_before = g.pool.get(offered[0]);
    g.apply(0, Action::Choose(0)).expect("选择第一张 Naga");
    assert_eq!(g.players[0].gold, 9, "Naga Conquest 花 1 金");

    let picked = &g.players[0].hand.last().expect("Naga 已入手").item;
    let m = picked.as_minion().expect("入手的是随从");
    assert!(m.races.intersects(Races::NAGA));
    assert_eq!(m.card, offered[0], "入手的就是选中的那张");
    assert_eq!(
        g.pool.get(m.card),
        pool_before - 1,
        "选中的随从占用共享池 1 张"
    );

    // 每回合 1 次：同一回合第二次使用被拒绝。
    assert!(g.apply(0, Action::HeroPower(0)).is_err());
}

#[test]
fn naga_conquest_requires_gold() {
    let mut g = azshara_game(4);
    g.players[0].set_hero_power(0, cid(CONQUEST));
    g.players[0].gold = 0;
    assert!(g.apply(0, Action::HeroPower(0)).is_err(), "0 金不可用");
    g.players[0].gold = 1;
    assert!(g.apply(0, Action::HeroPower(0)).is_ok());
}

// ══════════════════════════════════════════════════════════════════════
// 4. 英雄技能系统原语（P3 批次 A/B 可能复用的最小能力）
// ══════════════════════════════════════════════════════════════════════

/// 被动技能替换（`set_hero_power`）在招募期可用，且新技能的可点击性/费用立即生效。
#[test]
fn hero_power_replacement_takes_effect_immediately() {
    let mut g = azshara_game(5);
    g.players[0].gold = 10;
    // 被动技能没有 hero_power hook：不可点击。
    assert!(g.apply(0, Action::HeroPower(0)).is_err());
    // 替换成主动版本后立即可以点击（费用取数据 cost=1）。
    g.players[0].set_hero_power(0, cid(CONQUEST));
    assert_eq!(g.hero_power_price(0, 0), Some(1));
    assert!(g.apply(0, Action::HeroPower(0)).is_ok());
}
