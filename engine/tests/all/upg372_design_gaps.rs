//! Engine tests of cards that need information from other games or hidden from the player: cross-game warband snapshots
//! (Thief/Master Thief) and guessing a hidden opposing warband (Holmes). The card data is `engine/data/cards.json`.

use hsbg_engine::actions::Action;
use hsbg_engine::cards::cid;
use hsbg_engine::state::{Item, Pending};
use hsbg_engine::types::Kw;
use hsbg_engine::{Game, RulesConfig};

fn game(seed: u64) -> Game {
    let mut g = Game::new(seed, RulesConfig::default());
    for p in 0..g.players.len() {
        if matches!(g.players[p].pending.last(), Some(Pending::HeroSelect { .. })) {
            g.apply(p, Action::Choose(0)).unwrap();
        }
    }
    (0..g.players.len()).for_each(|p| g.leave_visit(p)); // Eternus's
    for p in 0..g.players.len() {
        let pl = &mut g.players[p];
        pl.pending.clear();
        pl.hand.clear();
        pl.shop.clear();
        pl.board.clear();
        pl.last_board.clear();
        pl.gold = 99;
    }
    g
}

fn give(g: &mut Game, id: &str) {
    let card = cid(id);
    g.with_recruit(0, |c| c.give_card(0, card));
}

fn play_first(g: &mut Game, id: &str) {
    let card = cid(id);
    let hand = g.players[0]
        .hand
        .iter()
        .position(|h| h.item.card() == card)
        .expect("spell in hand");
    g.apply(0, Action::Play { hand, pos: 0 }).unwrap();
}

fn discover_options(g: &Game) -> Vec<Item> {
    match g.players[0].pending.last() {
        Some(Pending::Discover { options, .. }) => options.clone(),
        other => panic!("expected Discover, got {other:?}"),
    }
}

fn pick(g: &mut Game, idx: usize) {
    g.apply(0, Action::Choose(idx)).unwrap();
}

/// Timewarped Thief and Master Thief: a copy of a minion of the warband with its keywords, 20/20 or with its stats.
#[test]
fn thieves_discover_from_the_warband() {
    for (id, stats) in [("BG34_Treasure_902", (7, 9)), ("BG34_Treasure_966", (20, 20))] {
        let mut g = game(370201);
        give(&mut g, id);
        play_first(&mut g, id);
        assert!(g.players[0].pending.is_empty(), "no warband, no Discover");
        let mut m = g.with_recruit(0, |c| c.new_minion(0, cid("BG25_001")));
        m.set_stats(7, 9);
        m.kw = Kw::TAUNT;
        g.players[0].board = vec![m];
        give(&mut g, id);
        play_first(&mut g, id);
        assert_eq!(discover_options(&g).len(), 1);
        pick(&mut g, 0);
        let got = g.players[0].hand.iter().find_map(|h| h.item.as_minion()).expect("the minion in hand");
        assert_eq!((got.card, (got.atk, got.hp), got.kw), (cid("BG25_001"), stats, Kw::TAUNT));
    }
}

/// Timewarped Holmes shows two minions, one of the warband the next opponent fought with; it gives a copy (golden: two),
/// the other nothing.
#[test]
fn holmes_shows_a_right_and_a_wrong_minion() {
    let theirs = ["BG25_001", "BG19_010", "BG22_402"];
    for (id, copies) in [("BG37_Giant_910", 1), ("BG37_Giant_910_G", 2)] {
        for right in [true, false] {
            let mut g = game(370204);
            let holmes = g.with_recruit(0, |c| c.new_minion(0, cid(id)));
            g.players[0].board = vec![holmes];
            g.players[1].seen_board = theirs.iter().map(|x| g.with_recruit(1, |c| c.new_minion(1, cid(x)))).collect();
            // What they bought since is not known to anybody.
            g.players[1].board = vec![g.with_recruit(1, |c| c.new_minion(1, cid("BG20_100")))];
            (g.players[0].next_opponent, g.players[0].next_is_ghost) = (Some(1), false);
            g.apply(0, Action::Activate(0)).unwrap();
            let had: Vec<bool> = discover_options(&g).iter().map(|o| theirs.iter().any(|x| cid(x) == o.card())).collect();
            assert_eq!((had.len(), had.iter().filter(|x| **x).count()), (2, 1));
            let i = had.iter().position(|x| *x == right).unwrap();
            let card = discover_options(&g)[i].card();
            let before = g.players[0].hand.len();
            pick(&mut g, i);
            assert_eq!(g.players[0].hand.len() - before, if right { copies } else { 0 });
            assert!(g.players[0].hand.iter().skip(before).all(|h| h.item.card() == card));
        }
    }
}
