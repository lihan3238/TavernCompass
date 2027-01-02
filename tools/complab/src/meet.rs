//! Real boards against real boards, as they stood: how strong a comp is once players have it, with
//! nobody's play in between, and what its minions keep of a fight and of the next turn's start.

use std::collections::BTreeMap;
use std::sync::Mutex;

use super::*;

#[derive(Deserialize)]
pub struct Job {
    meet: Vec<Meet>,
    #[serde(default = "four")]
    fights: u64,
    threads: usize,
}

#[derive(Deserialize)]
struct Meet {
    turn: u32,
    /// The lobby's minion types (none given: any five).
    #[serde(default)]
    tribes: Vec<String>,
    side: side::SideIn,
    opps: Vec<side::SideIn>,
}

fn four() -> u64 {
    4
}

fn one(x: &Meet, fights: u64) -> Value {
    let (mut won, mut n) = (0.0, 0u32);
    let mut gains: Vec<BTreeMap<(i32, i32), u32>> = vec![];
    let mut blank = side::blank_game(&x.tribes, 1);
    blank.turn = x.turn;
    blank.cfg.triple_copies = 3;
    blank.players[2..].iter_mut().for_each(|p| p.alive = false); // nobody else's bananas
    side::set_side(&mut blank, 0, &x.side, &mut vec![], &mut vec![]);
    let mine: Vec<_> = blank.players[0].board.iter().map(|m| (m.eid, m.atk, m.hp)).collect();
    gains.resize(mine.len(), BTreeMap::new());
    for (k, o) in x.opps.iter().enumerate() {
        let mut g = blank.clone();
        side::set_side(&mut g, 1, o, &mut vec![], &mut vec![]);
        for j in 0..fights {
            let mut c = g.clone();
            c.rng = Rng::new((k as u64 * 7919 + j).wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
            let winner = c.simulate_combat(0, Some(1), None).winner;
            won += [1.0, 0.0, 0.5][winner as usize];
            n += 1;
            c.players[0].stats.won_last = winner == 0;
            c.start_turn();
            for (got, b) in gains.iter_mut().zip(&mine) {
                if let Some(m) = c.players[0].board.iter().find(|m| m.eid == b.0) {
                    *got.entry((m.atk - b.1, m.hp - b.2)).or_default() += 1;
                }
            }
        }
    }
    let list = |v: &BTreeMap<(i32, i32), u32>| v.iter().map(|(x, n)| (x.0, x.1, *n)).collect::<Vec<_>>();
    json!({"share": won / f64::from(n.max(1)), "gains": gains.iter().map(list).collect::<Vec<_>>()})
}

pub fn run_job(job: Job) {
    let out = Mutex::new(vec![Value::Null; job.meet.len()]);
    expert::spread(job.threads, job.meet.len(), |i| {
        let v = one(&job.meet[i], job.fights);
        out.lock().unwrap()[i] = v;
    });
    for v in out.into_inner().unwrap() {
        println!("{v}");
    }
}
