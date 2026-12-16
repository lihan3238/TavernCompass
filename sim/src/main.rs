//! bgsim: combat odds for the overlay.
//!
//! Reads one JSON request per line on stdin, writes one JSON answer per line on stdout:
//!   {"n": 10000, "seed": 7, "turn": 7, "a": SIDE, "b": SIDE, "ghost": false}
//!   SIDE = {"hero": "BG21_HERO_020", "powers": ["BG21_HERO_020p"], "tier": 6, "health": 30, "armor": 0,
//!           "minions": [{"card": "BG37_180_G", "atk": 11, "hp": 7, "max_hp": 7, "golden": true,
//!                        "kw": {"DIVINE_SHIELD": 1}, "data": [5, 5, 0, 0], "ench": ["BG32_172e"], "tier": 4}],
//!           "player": {"BACON_BLOODGEMBUFFATKVALUE": 1}, "deity": ["BGFYM_009", 13, 10],
//!           "power_data": {"BG22_HERO_305p": [9, 0, 8, 0]}, "secrets": ["TB_Bacon_Secrets_15"]}
//! `turn` is the game turn of the combat (hero powers that unlock on a turn check it). `deity` is
//! the side's Deity and its stats as the combat starts: it joins the fight when it awakens.
//! `data` is the minion's TAG_SCRIPT_DATA_NUM_1..4: the numbers its text shows now. A card that
//! improves keeps its state in the engine's `counter`; it is found by searching for the counter
//! whose shown numbers are these. `ench` are the minion's enchantments: those of a Magnetic
//! minion or a Dark Gift become attachments, whose effects (a Deathrattle...) the engine runs, and
//! so do Battlecruiser Upgrades, by `ench_data` (each enchantment's TAG_SCRIPT_DATA_NUM_1).
//! `ench_data2` are their TAG_SCRIPT_DATA_NUM_2: with the first, a Magnetic minion's stats, of
//! every copy magnetized onto this one (`stacked`).
//! Stats are not derived from either: `atk`/`hp` already contain everything. `power_data` is a
//! hero power's TAG_SCRIPT_DATA_NUM_1..4, read where the engine keeps that state (`POWER_DATA`).
//! Answer: {"n", "win", "tie", "loss", "dmg_win": [count per damage], "dmg_loss": [...],
//!          "truncated", "unknown": [card ids the engine does not have],
//!          "unmatched": [cards whose shown numbers no counter reproduces]}. Damage is uncapped
//! (tier + surviving minion tiers); the caller applies the early-game cap.
//! Side a is "us": win means a won.

use std::io::{BufRead, Write};

use hsbg_engine::Game;
use serde::Deserialize;
use serde_json::{Value, json};

mod side;
use side::{SideIn, blank_game, set_side};

#[derive(Deserialize)]
struct Request {
    #[serde(default = "default_n")]
    n: u32,
    #[serde(default)]
    seed: u64,
    a: SideIn,
    b: SideIn,
    #[serde(default)]
    ghost: bool,
    #[serde(default)]
    turn: u32,
}

fn default_n() -> u32 {
    1000
}

struct Tally {
    win: u32,
    tie: u32,
    loss: u32,
    truncated: u32,
    dmg_win: Vec<u32>,
    dmg_loss: Vec<u32>,
}

impl Tally {
    fn new() -> Self {
        Tally { win: 0, tie: 0, loss: 0, truncated: 0, dmg_win: vec![0; 64], dmg_loss: vec![0; 64] }
    }
    fn add(&mut self, o: &Tally) {
        (self.win, self.tie, self.loss, self.truncated) =
            (self.win + o.win, self.tie + o.tie, self.loss + o.loss, self.truncated + o.truncated);
        for d in 0..64 {
            self.dmg_win[d] += o.dmg_win[d];
            self.dmg_loss[d] += o.dmg_loss[d];
        }
    }
}

/// Runs `range` of the combat set up in `g` (`raised`: see answer).
fn run_range(g: &Game, seed: u64, ghost: bool, raised: Option<(usize, i32)>, range: std::ops::Range<u32>) -> Tally {
    let mut t = Tally::new();
    for i in range {
        let mut c = g.clone();
        c.rng = hsbg_engine::rng::Rng::new(seed ^ (0x9E37_79B9u64.wrapping_mul(i as u64 + 1)));
        let out = if ghost {
            c.ghost_player = Some(1);
            let board = c.players[1].board.clone();
            let tier = c.players[1].tier;
            c.simulate_combat(0, None, Some((board, tier)))
        } else {
            c.simulate_combat(0, Some(1), None)
        };
        if out.truncated {
            t.truncated += 1;
        }
        let lowered = match raised {
            Some((lo, diff)) if out.winner == lo as u8 => diff,
            _ => 0,
        };
        let d = ((out.damage - lowered).max(0) as usize).min(63);
        match out.winner {
            0 => {
                t.win += 1;
                t.dmg_win[d] += 1;
            }
            1 => {
                t.loss += 1;
                t.dmg_loss[d] += 1;
            }
            _ => t.tie += 1,
        }
    }
    t
}

fn answer(req: Request) -> Value {
    let (mut unknown, mut unmatched) = (vec![], vec![]);
    let mut g = blank_game(req.seed);
    if req.turn > 0 {
        g.turn = req.turn;
    }
    set_side(&mut g, 0, &req.a, &mut unknown, &mut unmatched);
    set_side(&mut g, 1, &req.b, &mut unknown, &mut unmatched);
    // With as many minions on each side, the game flips a coin for who attacks first; the engine
    // lets the higher Tavern Tier go first (combat.rs first_attacker), which the logged combats
    // contradict (equal counts, tiers apart: the lower tier attacked first 7 times of 10). So
    // the lower side fights at the higher tier, and when it wins its damage loses the difference
    // (the winner's tier counts in it). Its effects that pick by Tavern Tier pick a tier higher.
    let raised = if g.players[0].board.len() == g.players[1].board.len() && g.players[0].tier != g.players[1].tier {
        let lo = usize::from(g.players[1].tier < g.players[0].tier);
        let diff = g.players[1 - lo].tier - g.players[lo].tier;
        g.players[lo].tier += diff;
        Some((lo, diff as i32))
    } else {
        None
    };
    let n = req.n.clamp(1, 20000);
    // The runs are split between threads (half the cores, at most 4: the game needs the rest);
    // each run's seed depends only on its index, so the answer is the same however many.
    let threads = std::thread::available_parallelism().map_or(1, |c| (c.get() / 2).clamp(1, 4)).min(n as usize);
    let (g, ghost) = (&g, req.ghost);
    let seed = req.seed;
    let parts: Vec<Tally> = std::thread::scope(|sc| {
        let handles: Vec<_> = (0..threads)
            .map(|t| {
                let (lo, hi) = (n * t as u32 / threads as u32, n * (t as u32 + 1) / threads as u32);
                sc.spawn(move || run_range(g, seed, ghost, raised, lo..hi))
            })
            .collect();
        handles.into_iter().map(|h| h.join().expect("a simulation thread panicked")).collect()
    });
    let mut all = Tally::new();
    for p in parts {
        all.add(&p);
    }
    let Tally { win, tie, loss, truncated, dmg_win, dmg_loss } = all;
    let trim = |v: Vec<u32>| {
        let end = v.iter().rposition(|x| *x > 0).map_or(0, |i| i + 1);
        v[..end].to_vec()
    };
    json!({"n": n, "win": win, "tie": tie, "loss": loss, "dmg_win": trim(dmg_win), "dmg_loss": trim(dmg_loss),
           "truncated": truncated, "unknown": unknown, "unmatched": unmatched})
}

fn main() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = match serde_json::from_str::<Request>(&line) {
            Ok(req) => match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| answer(req))) {
                Ok(v) => v,
                Err(_) => json!({"error": "engine panic"}),
            },
            Err(e) => json!({"error": format!("bad request: {e}")}),
        };
        if writeln!(out, "{reply}").and_then(|_| out.flush()).is_err() {
            break;
        }
    }
}
