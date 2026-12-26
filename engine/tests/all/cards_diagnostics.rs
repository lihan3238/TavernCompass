//! Driver stops and effect cutoffs must remain observable without inventing a result.
use hsbg_engine::RulesConfig;
use hsbg_engine::engine::{Ctx, Game, Phase};
use hsbg_engine::event::Event;

#[test]
fn a_seat_that_cannot_act_is_reported_and_places_nobody() {
    let mut g = crate::common::stuck_game(4600);
    assert!((0..2).all(|p| g.needs_action(p) && !hsbg_engine::bot::play_turn(&mut g, p)));
    assert_eq!(g.phase, Phase::HeroSelect);
    assert!(!g.is_over() && g.log.is_empty() && g.players.iter().all(|p| p.placement == 0));
}

#[test]
fn recruit_cutoff_counts_contexts_instead_of_every_rejected_emit() {
    let mut g = Game::new(
        4604,
        RulesConfig {
            num_players: 2,
            max_effect_depth: 1,
            ..RulesConfig::default()
        },
    );
    // Explicit guard fixture: the first event arrives at the configured depth cap.
    // Later rejected events in the same context must not inflate its diagnostic.
    for expected in [1, 2] {
        let mut c = Ctx::new(&mut g, [vec![], vec![]], [Some(0), None], false);
        c.depth = 1;
        for _ in 0..3 {
            c.emit(Event::CardAdded { side: 0, hid: 0 });
        }
        assert!(c.truncated);
        assert_eq!(c.g.truncated_recruit_contexts, expected);
    }
    assert_eq!(g.truncated_combats, 0);
    assert_eq!(g.truncated_recruit_contexts, 2);
}

#[test]
fn combat_cutoff_is_not_counted_as_a_recruit_context() {
    let mut g = Game::new(
        4605,
        RulesConfig {
            num_players: 2,
            max_effect_depth: 1,
            ..RulesConfig::default()
        },
    );
    let mut c = Ctx::new(&mut g, [vec![], vec![]], [Some(0), Some(1)], true);
    c.depth = 1;
    c.emit(Event::CardAdded { side: 0, hid: 0 });
    assert!(c.truncated);
    assert_eq!(c.g.truncated_recruit_contexts, 0);
}
