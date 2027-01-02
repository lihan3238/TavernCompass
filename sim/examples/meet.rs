//! What minions keep of a fight and of the next turn's start, for tools/enginecheck.py to hold against real games.
//!
//! Stdin: {"meet": [{"turn": 13, "tribes": [...], "side": SIDE, "opp": SIDE}, ...], "fights": 200}. Stdout, a line for each:
//! [[[atk, hp, in how many fights it kept that], ...] per minion of `side`].

#[allow(dead_code)]
#[path = "../src/side.rs"]
mod side;

use std::collections::BTreeMap;

use hsbg_engine::rng::Rng;
use serde::Deserialize;

#[derive(Deserialize)]
struct Job {
    meet: Vec<Meet>,
    fights: u64,
}

#[derive(Deserialize)]
struct Meet {
    turn: u32,
    /// The lobby's minion types (none given: any five).
    #[serde(default)]
    tribes: Vec<String>,
    side: side::SideIn,
    opp: side::SideIn,
}

fn kept(x: &Meet, fights: u64) -> Vec<Vec<(i32, i32, u32)>> {
    let mut g = side::blank_game(&x.tribes, 1);
    g.turn = x.turn;
    g.cfg.triple_copies = 3;
    g.players[2..].iter_mut().for_each(|p| p.alive = false); // nobody else's bananas
    side::set_side(&mut g, 0, &x.side, &mut vec![], &mut vec![]);
    let mine: Vec<_> = g.players[0].board.iter().map(|m| (m.eid, m.atk, m.hp)).collect();
    side::set_side(&mut g, 1, &x.opp, &mut vec![], &mut vec![]);
    let mut gains: Vec<BTreeMap<(i32, i32), u32>> = vec![BTreeMap::new(); mine.len()];
    for j in 0..fights {
        let mut c = g.clone();
        c.rng = Rng::new(j.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
        let winner = c.simulate_combat(0, Some(1), None).winner;
        c.players[0].stats.won_last = winner == 0;
        c.start_turn();
        for (got, b) in gains.iter_mut().zip(&mine) {
            if let Some(m) = c.players[0].board.iter().find(|m| m.eid == b.0) {
                *got.entry((m.atk - b.1, m.hp - b.2)).or_default() += 1;
            }
        }
    }
    gains.iter().map(|v| v.iter().map(|(x, n)| (x.0, x.1, *n)).collect()).collect()
}

fn main() {
    let job: Job = serde_json::from_reader(std::io::stdin()).expect("bad job");
    for x in &job.meet {
        println!("{}", serde_json::to_string(&kept(x, job.fights)).unwrap());
    }
}
