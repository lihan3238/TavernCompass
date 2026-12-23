//! Real boards against real boards, as they stood: how strong a comp is once players have it, with
//! nobody's play in between, and what its minions keep from a fight.

use std::sync::Mutex;

use super::*;

#[derive(Deserialize)]
pub struct Job {
    meet: Vec<Meet>,
    #[serde(default = "four")]
    fights: u64,
    #[serde(default)]
    threads: usize,
}

#[derive(Deserialize)]
struct Meet {
    turn: u32,
    side: side::SideIn,
    opps: Vec<side::SideIn>,
}

fn four() -> u64 {
    4
}

fn one(x: &Meet, fights: u64) -> Value {
    let (mut won, mut n) = (0.0, 0u32);
    let mut gains: Vec<Vec<(i32, i32)>> = vec![];
    let mut blank = Game::new(1, RulesConfig::default());
    wipe(&mut blank, 0);
    wipe(&mut blank, 1);
    blank.turn = x.turn;
    side::set_side(&mut blank, 0, &x.side, &mut vec![], &mut vec![]);
    let mine: Vec<_> = blank.players[0].board.iter().map(|m| (m.eid, m.atk, m.hp)).collect();
    gains.resize(mine.len(), vec![]);
    for (k, o) in x.opps.iter().enumerate() {
        let mut g = blank.clone();
        side::set_side(&mut g, 1, o, &mut vec![], &mut vec![]);
        for j in 0..fights {
            let mut c = g.clone();
            c.rng = Rng::new((k as u64 * 7919 + j).wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
            won += match c.simulate_combat(0, Some(1), None).winner {
                0 => 1.0,
                2 => 0.5,
                _ => 0.0,
            };
            n += 1;
            for (got, b) in gains.iter_mut().zip(&mine) {
                if let Some(m) = c.players[0].board.iter().find(|m| m.eid == b.0) {
                    got.push((m.atk - b.1, m.hp - b.2));
                }
            }
        }
    }
    let mid = |v: &mut Vec<(i32, i32)>| {
        v.sort();
        v.get(v.len() / 2).copied().unwrap_or((0, 0))
    };
    json!({"share": won / f64::from(n.max(1)), "gains": gains.iter_mut().map(mid).collect::<Vec<_>>()})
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
