//! Shared fixtures (`use crate::common::*;`).
#![allow(dead_code, unused_imports)]

pub use hsbg_engine::actions::Action;
pub use hsbg_engine::cards::{CardId, cid, db};
pub use hsbg_engine::engine::Ctx;
pub use hsbg_engine::state::{Item, Minion, Pending};
pub use hsbg_engine::types::{Kw, PlayerId, Races};
pub use hsbg_engine::{Game, RulesConfig};

/// A game past hero selection, turn 1 recruit phase, with Aberrations in the lobby (so every
/// player has a Deity). Every seat is pinned to Patchwerk (a passive hero) with the picked
/// heroes' start effects undone; triples are off (`triple_copies = 99`) so that tests can
/// use several copies of a minion.
pub fn game(seed: u64) -> Game {
    let cfg = RulesConfig {
        lobby_types: vec!["ABERRATION".into()],
        ..RulesConfig::default()
    };
    let mut g = Game::new(seed, cfg);
    for p in 0..8 {
        g.apply(p, Action::Choose(0)).unwrap();
    }
    for p in 0..8 {
        g.players[p].hero = Some(cid("TB_BaconShop_HERO_34"));
        g.leave_visit(p); // Eternus's
        g.players[p].pending.clear();
        g.players[p].hand.clear();
        g.players[p].stats = Default::default();
        g.players[p].effects.clear();
        g.players[p].quests.clear();
        g.players[p].counters.clear();
        g.players[p].max_gold_bonus = 0;
        g.players[p].skipping = false;
        g.players[p].board.clear();
        g.players[p].powers.clear();
        g.players[p].set_hero_power(0, cid("TB_BaconShop_HP_035"));
    }
    g.cfg.triple_copies = 99;
    g
}

/// A fresh minion of card `id` owned by player `p` (not placed anywhere).
pub fn minion(g: &mut Game, p: PlayerId, id: &str) -> Minion {
    g.with_recruit(p, |c| c.new_minion(0, cid(id)))
}

/// Replace player `p`'s warband with fresh minions (no Battlecries, no events).
pub fn set_board(g: &mut Game, p: PlayerId, ids: &[&str]) {
    let b: Vec<Minion> = ids.iter().map(|id| minion(g, p, id)).collect();
    g.players[p].board = b;
}

/// (attack, health) of player `p`'s warband, left to right.
pub fn stats(g: &Game, p: PlayerId) -> Vec<(i32, i32)> {
    g.players[p].board.iter().map(|m| (m.atk, m.hp)).collect()
}

/// Put card `id` into player `p`'s hand; returns its hand id.
pub fn give(g: &mut Game, p: PlayerId, id: &str) -> u32 {
    g.with_recruit(p, |c| c.give_card(0, cid(id)).unwrap())
}

/// Play the last hand card at the right end of the warband (a spell: just cast it).
pub fn play_last(g: &mut Game, p: PlayerId) {
    let hand = g.players[p].hand.len() - 1;
    let pos = g.players[p].board.len();
    g.apply(p, Action::Play { hand, pos }).unwrap();
}

/// Cast the last hand card on the friendly minion at `board_idx`.
pub fn cast_on(g: &mut Game, p: PlayerId, board_idx: usize) {
    let hand = g.players[p].hand.len() - 1;
    g.apply(p, Action::Play { hand, pos: 0 }).unwrap();
    let eid = g.players[p].board[board_idx].eid;
    let Some(Pending::Target { options, .. }) = g.players[p].pending.last() else {
        panic!("expected a target choice")
    };
    let i = options.iter().position(|e| *e == eid).unwrap();
    g.apply(p, Action::Choose(i)).unwrap();
}

/// Everyone answers pending choices with option 0 and ends the turn (combat follows and
/// the next turn starts).
pub fn end_turn_all(g: &mut Game) {
    for p in 0..8 {
        while g.players[p].pending.last().is_some() {
            g.apply(p, Action::Choose(0)).unwrap();
        }
        if g.needs_action(p) {
            g.apply(p, Action::EndTurn).unwrap();
        }
    }
}

/// A combat context between players 0 and 1 on copies of their warbands: drive it by hand
/// (`c.destroy(eid); c.resolve_deaths();`, `hsbg_engine::combat::attack_now`...). Persistent
/// effects ("permanently", cards gained) reach the players when it is dropped.
pub fn combat_ctx(g: &mut Game) -> Ctx<'_> {
    let boards = [g.players[0].board.clone(), g.players[1].board.clone()];
    Ctx::new(g, boards, [Some(0), Some(1)], true)
}

/// Run a whole combat between players 0 and 1 (warbands are restored afterwards).
pub fn fight(g: &mut Game) -> hsbg_engine::combat::CombatOutcome {
    g.simulate_combat(0, Some(1), None)
}

/// Leave player `p`'s Timewarp visit: only possible once nothing on offer can be paid for.
pub fn leave_timewarp(g: &mut Game, p: PlayerId) {
    let Some(Pending::Timewarp { options, .. }) = g.players[p].pending.last_mut() else {
        panic!("no visit");
    };
    options.iter_mut().for_each(|o| o.1 = 99);
    let n = options.len();
    g.apply(p, Action::Choose(n)).unwrap();
}

/// A card's text with the numbers `Script::shown` gives it now; None as printed.
pub fn live_text(c: &Ctx, sh: &hsbg_engine::script::Shown) -> Option<String> {
    let d = db().get(sh.card);
    let now = hsbg_engine::script::script(sh.card).and_then(|s| s.shown)?(c, sh);
    if now.len() != d.nums.len() || now == d.nums {
        return None;
    }
    let mut now = now.iter();
    let mut out = String::new();
    let mut in_number = false;
    for x in d.text.chars() {
        match (x.is_ascii_digit(), in_number) {
            (true, false) => out += &now.next().unwrap().to_string(),
            (true, true) => {}
            (false, _) => out.push(x),
        }
        in_number = x.is_ascii_digit();
    }
    Some(out)
}

/// Every seat still choosing a hero is offered only this one, and takes it.
pub fn start_as(g: &mut Game, hero: &str) {
    for p in 0..g.players.len() {
        if let Some(Pending::HeroSelect { options }) = g.players[p].pending.last_mut() {
            *options = vec![cid(hero)];
            g.apply(p, Action::Choose(0)).unwrap();
        }
    }
}

/// A two-seat game whose heroes nobody can choose: every seat needs an action and none is legal.
pub fn stuck_game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig { num_players: 2, record_log: false, ..RulesConfig::default() });
    for p in &mut g.players {
        p.pending = vec![Pending::HeroSelect { options: vec![] }];
    }
    g
}

/// Bots in every seat until the game is over.
pub fn run_bot_game(seed: u64, cfg: RulesConfig) -> Game {
    let mut g = Game::new(seed, cfg);
    finish(&mut g);
    g
}

/// Bots play the rest of the game.
pub fn finish(g: &mut Game) {
    while !g.is_over() {
        let acted = (0..g.players.len()).filter(|&p| g.needs_action(p) && hsbg_engine::bot::play_turn(g, p)).count();
        assert!(g.is_over() || acted > 0, "nobody can act on turn {}", g.turn);
    }
}
