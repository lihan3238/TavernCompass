//! A copy of a game with another seed (`Game.seed`, `Game.rng`): what plans and rollouts play on.
use crate::common::finish;
use hsbg_engine::engine::Phase;
use hsbg_engine::rng::Rng;
use hsbg_engine::{Game, RulesConfig, bot};

/// The game when player 0 is to act on turn 6.
fn decision_point(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    while !(g.turn >= 6 && g.phase == Phase::Recruit && g.needs_action(0)) {
        for p in 0..8 {
            assert!(!g.needs_action(p) || bot::play_turn(&mut g, p));
        }
    }
    g
}

/// The whole state at the end of a copy played on with `seed` (None: with the game's own).
fn end(g: &Game, seed: Option<u64>) -> String {
    let mut g = g.clone();
    if let Some(s) = seed {
        (g.seed, g.rng) = (s, Rng::new(s));
    }
    finish(&mut g);
    format!("{:?}", g.players)
}

#[test]
fn copies_go_their_own_way_by_their_seed_alone() {
    let g = decision_point(520_000);
    let before = format!("{g:?}");
    assert_eq!(end(&g, Some(7)), end(&g, Some(7)));
    assert_eq!(end(&g, None), end(&g, None));
    assert_ne!(end(&g, Some(7)), end(&g, Some(8)));
    assert_ne!(end(&g, Some(7)), end(&g, None), "not the future of the original");
    assert_eq!(format!("{g:?}"), before, "the original is not touched");
}
