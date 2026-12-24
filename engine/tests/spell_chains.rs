//! No spell sets off a chain that multiplies without end: a card that answers "your" casts with one of
//! its own, by a rule read wrong, fills minutes with one action (a training game hung on Timewarped Reflector).
mod common;

use common::*;
use hsbg_engine::cards::CardKind;
use hsbg_engine::event::ev;
use hsbg_engine::guard;
use hsbg_engine::script::registry;
use std::sync::mpsc;
use std::time::Duration;

#[test]
fn every_tavern_spell_ends_on_a_board_full_of_cards_that_answer_it() {
    let d = db();
    let cards = |kind: CardKind| (0..d.len()).map(|i| CardId(i as u32)).filter(move |&c| d.get(c).kind == kind && d.get(c).reachable);
    let answering: Vec<CardId> = cards(CardKind::Minion).filter(|&c| !d.get(c).is_golden() && registry().listens(c) & ev::SPELL_CAST != 0).collect();
    let spells: Vec<CardId> = cards(CardKind::TavernSpell).collect();
    assert!(answering.len() > 20 && spells.len() > 100);
    let (tell, told) = mpsc::channel();
    // a thread of its own, left behind when it does not come back
    let play = move || {
        guard::thread_started(guard::STACK);
        let base = game(285);
        for &a in &answering {
            for &s in &spells {
                tell.send(format!("{} on six golden {}", d.get(s).name, d.get(a).name)).unwrap();
                let mut g = base.clone();
                (g.turn, g.players[0].tier, g.players[0].gold) = (12, 6, 10);
                let mut board = vec![cid("BG35_883")]; // Balinda: your spells on friendly minions, more times
                board.resize(7, a);
                g.players[0].board = board.iter().map(|&c| g.with_recruit(0, |x| x.new_minion(0, d.golden_of(c)))).collect();
                let hand = g.players[0].hand.len();
                if g.with_recruit(0, |x| x.give_card(0, s)).is_none() || g.apply(0, Action::Play { hand, pos: 0 }).is_err() {
                    continue;
                }
                for _ in 0..12 {
                    let pick = match g.players[0].pending.last() {
                        Some(Pending::Target { options, .. }) => options.len() - 1, // the right-most: the longest way left
                        Some(_) => 0,
                        None => break,
                    };
                    if g.apply(0, Action::Choose(pick)).is_err() {
                        break;
                    }
                }
                let _ = g.apply(0, Action::EndTurn);
            }
        }
    };
    let t = std::thread::Builder::new().stack_size(guard::STACK).spawn(play).unwrap();
    let mut last = String::new();
    loop {
        match told.recv_timeout(Duration::from_secs(10)) {
            Ok(now) => last = now,
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Err(mpsc::RecvTimeoutError::Timeout) => panic!("still going after 10 s: {last}"),
        }
    }
    t.join().unwrap();
}
