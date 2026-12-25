//! bgsim: combat odds for the overlay.
//!
//! Reads one JSON request per line on stdin, writes one JSON answer per line on stdout:
//!   {"n": 10000, "seed": 7, "turn": 7, "a": SIDE, "b": SIDE, "ghost": false}
//!   SIDE = {"hero": "BG21_HERO_020", "powers": ["BG21_HERO_020p"], "tier": 6, "health": 30, "armor": 0,
//!           "minions": [{"card": "BG37_180_G", "atk": 11, "hp": 7, "max_hp": 7, "golden": true,
//!                        "kw": {"DIVINE_SHIELD": 1}, "data": [5, 5, 0, 0], "ench": ["BG32_172e"], "tier": 4}],
//!           "player": {"BACON_BLOODGEMBUFFATKVALUE": 1}, "deity": ["BGFYM_009", 13, 10],
//!           "power_data": {"BG22_HERO_305p": [9, 0, 8, 0]}, "extra_data": {"BG30_MagicItem_434": [2, 0, 0]},
//!           "secrets": ["TB_Bacon_Secrets_15"]}
//! `turn` is the game turn of the combat (hero powers that unlock on a turn check it). `deity` is
//! the side's Deity and its stats as the combat starts: it joins the fight when it awakens.
//! `data` is the minion's TAG_SCRIPT_DATA_NUM_1..4: the numbers its text shows now. A card that
//! improves keeps its state in the engine's `counter`; it is found by searching for the counter
//! whose shown numbers are these. `ench` are the minion's enchantments: those of a Magnetic
//! minion or a Dark Gift become attachments, whose effects (a Deathrattle...) the engine runs, and
//! so do Battlecruiser Upgrades, by `ench_data` (each enchantment's TAG_SCRIPT_DATA_NUM_1).
//! `ench_data2` are their TAG_SCRIPT_DATA_NUM_2: with the first, a Magnetic minion's stats, of
//! every copy magnetized onto this one (`stacked`). `parts` are the client numbers of the two cards an
//! assembled Creation is made of.
//! Stats are not derived from either: `atk`/`hp` already contain everything. `power_data` is a
//! hero power's TAG_SCRIPT_DATA_NUM_1..4, read where the engine keeps that state (`POWER_DATA`), `extra_data`
//! a Reward's or a trinket's NUM_1..3 (`held_counter`).
//! Answer: {"n", "win", "tie", "loss", "dmg_win": [count per damage], "dmg_loss": [...],
//!          "truncated", "unknown": [card ids the engine lacks or has no effect for],
//!          "unmatched": [cards whose shown numbers no counter reproduces]}. Damage is uncapped
//! (tier + surviving minion tiers); the caller applies the early-game cap.
//! Side a is "us": win means a won.
//! Other requests: `infer`, `advise` and `plan` (below), `replay` (replay.rs: a player's recorded
//! decisions as training samples).

use std::collections::HashMap;
use std::io::{BufRead, Write};
use std::path::Path;

use hsbg_engine::{Game, guard};
use serde::Deserialize;
use serde_json::{Value, json};

mod advise;
mod comp;
mod grown;
mod net;
mod plan;
mod recruit;
mod replay;
mod side;
mod tactics;
use net::Net;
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

/// Runs `range` of the combat set up in `g`.
fn run_range(g: &Game, seed: u64, ghost: bool, range: std::ops::Range<u32>) -> Tally {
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
        let d = (out.damage.max(0) as usize).min(63);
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
                guard::spawn(sc, move || run_range(g, seed, ghost, lo..hi))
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

/// The sizes the network reads the observation by (model.py's `L`; tcarena.layout() in training).
fn layout() -> Value {
    use hsbg_engine::actions::{N_ACTIONS, N_BOARD, N_CHOICE, N_HAND, N_POWERS, N_SHOP};
    use hsbg_engine::obs::*;
    json!({"OBS_FLOATS": comp::NET_FLOATS, "OBS_CARDS": comp::NET_CARDS, "GOAL_G": comp::GOAL_G, "GOAL_C": comp::GOAL_C, "N_GIFT": comp::N_GIFT, "GROWN_F": grown::GROWN_F, "TALLY_F": grown::TALLY_F, "N_MORE": comp::N_MORE, "THEIRS_F": grown::THEIRS_F, "N_ACTIONS": N_ACTIONS, "GLOBAL_F": GLOBAL_F,
           "N_QUESTS": N_QUESTS, "QUEST_F": QUEST_F, "PENDING_KINDS": PENDING_KINDS, "MINION_F": MINION_F,
           "ITEM_F": ITEM_F, "OPP_F": OPP_F, "N_OPP": N_OPP, "N_BOARD": N_BOARD, "N_HAND": N_HAND, "N_SHOP": N_SHOP,
           "N_CHOICE": N_CHOICE, "N_POWERS": N_POWERS, "N_SECRETS": N_SECRETS,
           "N_CARDS": hsbg_engine::cards::db().len() + 1})
}

/// Networks by file, loaded on first use.
struct Nets(HashMap<String, Result<Net, String>>);

impl Nets {
    fn get(&mut self, path: &str) -> Result<&Net, String> {
        self.0.entry(path.to_string()).or_insert_with(|| Net::load(Path::new(path))).as_ref().map_err(|e| e.clone())
    }
}

/// `{"net": PATH, "infer": [{"floats": [...], "cards": [...]}]}`: the network's outputs for given
/// observations, every token computed (for checking it against PyTorch: ai/tcai/export.py).
fn infer(nets: &mut Nets, v: &Value) -> Result<Value, String> {
    let net = nets.get(v["net"].as_str().ok_or("no net")?)?;
    let obs: Vec<(Vec<f32>, Vec<i32>)> = v["infer"]
        .as_array()
        .ok_or("no observations")?
        .iter()
        .map(|o| (serde_json::from_value(o["floats"].clone()).unwrap_or_default(), serde_json::from_value(o["cards"].clone()).unwrap_or_default()))
        .collect();
    let (nf, nc) = (comp::NET_FLOATS, comp::NET_CARDS);
    if obs.iter().any(|(f, c)| f.len() != nf || c.len() != nc) {
        return Err(format!("an observation is {nf} floats and {nc} cards"));
    }
    let inputs: Vec<net::Input> = obs.iter().map(|(f, c)| net::Input { floats: f, cards: c, legal: None }).collect();
    let out = net.forward(&inputs, true);
    Ok(json!(out.iter().map(|o| json!({"logits": o.logits, "value": o.value, "places": o.places})).collect::<Vec<_>>()))
}

/// The engine's view of a recruit snapshot (seat 0): what tests compare with the log.
fn dump(b: &recruit::Built) -> Value {
    use hsbg_engine::cards::{CardId, db};
    use hsbg_engine::state::{Item, Minion};
    let g = &b.game;
    let pl = &g.players[0];
    let id = |c: CardId| db().get(c).id.clone();
    let minion = |m: &Minion| json!({"card": id(m.card), "atk": m.atk, "hp": m.hp, "golden": m.golden});
    let item = |it: &Item| match it {
        Item::Minion(m) => minion(m),
        Item::Spell { card, .. } => json!({"card": id(*card), "spell": true}),
    };
    let opps: Vec<Value> = (1..g.players.len())
        .map(|k| {
            let o = &g.players[k];
            json!({"seat": b.seats.get(k - 1), "hero": o.hero.map(id), "health": o.health, "armor": o.armor, "tier": o.tier,
                   "alive": o.alive, "seen": g.known_board(0, k).0.iter().map(minion).collect::<Vec<_>>()})
        })
        .collect();
    json!({"turn": g.turn, "tier": pl.tier, "gold": pl.gold, "health": pl.health, "armor": pl.armor,
           "hero": pl.hero.map(id), "powers": pl.powers.iter().map(|h| id(h.card)).collect::<Vec<_>>(),
           "upgrade": g.upgrade_price(0), "refresh": g.refresh_price(0), "frozen": pl.is_frozen(),
           "board": pl.board.iter().map(minion).collect::<Vec<_>>(),
           "hand": pl.hand.iter().map(|h| item(&h.item)).collect::<Vec<_>>(),
           "shop": pl.shop.iter().map(|s| item(&s.item)).collect::<Vec<_>>(),
           "lobby": hsbg_engine::types::Races::NAMES.iter().enumerate().filter(|(i, _)| g.lobby_races.0 >> i & 1 == 1)
               .map(|(_, n)| *n).collect::<Vec<_>>(),
           "next": pl.next_opponent.and_then(|k| b.seats.get(k - 1)), "ghost": pl.next_is_ghost,
           "pending": pl.pending.last().map(|p| p.len()), "opponents": opps,
           "unknown": b.unknown, "unmatched": b.unmatched})
}

/// The comp to follow, from `"comp": {"core": [card ids], ...}` (comp.rs `Comp::from_json`; none
/// without the key), and the ids the engine does not have.
fn comp_of(v: &Value) -> (Option<comp::Comp>, Vec<String>) {
    let c = &v["comp"];
    if !c.is_object() {
        return (None, vec![]);
    }
    let (comp, unknown) = comp::Comp::from_json(c);
    (Some(comp), unknown)
}

/// `{"advise": SNAPSHOT, "net": PATH, "ms": 150, "seed": 1, "comp": COMP}`: the advisor's answer
/// (advise.rs), following the comp when there is one (`"tactics": {"gold": 0, ...}` to measure with
/// other weights than tactics.rs LIVE); with `"dump": true` instead the engine state
/// the snapshot became.
fn advise(nets: &mut Nets, v: &Value) -> Result<Value, String> {
    let snap: recruit::Snapshot = serde_json::from_value(v["advise"].clone()).map_err(|e| format!("bad snapshot: {e}"))?;
    let seed = v["seed"].as_u64().unwrap_or(1);
    let built = recruit::build(&snap, seed)?;
    if v["dump"].as_bool().unwrap_or(false) {
        return Ok(dump(&built));
    }
    let net = nets.get(v["net"].as_str().ok_or("no net")?)?;
    let (comp, comp_unknown) = comp_of(v);
    let tactics = tactics::Tactics::from_json(&v["tactics"]);
    let budget = advise::Budget { ms: v["ms"].as_u64().unwrap_or(150), seed, tactics, width: 16, fights: 16, comp };
    let mut out = advise::advise(net, &built, &budget);
    if !comp_unknown.is_empty() {
        out["comp_unknown"] = json!(comp_unknown);
    }
    Ok(out)
}

/// `{"plan": SNAPSHOT, "net": PATH, "ms": 15000, "rollouts": 16, "seed": 1, "comp": COMP}`: the
/// network's rollouts from the snapshot to the end of the game (plan.rs), following the comp when
/// there is one.
fn plan(nets: &mut Nets, v: &Value) -> Result<Value, String> {
    let snap: recruit::Snapshot = serde_json::from_value(v["plan"].clone()).map_err(|e| format!("bad snapshot: {e}"))?;
    let seed = v["seed"].as_u64().unwrap_or(1);
    let built = recruit::build(&snap, seed)?;
    let net = nets.get(v["net"].as_str().ok_or("no net")?)?;
    let (ms, rollouts) = (v["ms"].as_u64().unwrap_or(15000), v["rollouts"].as_u64().unwrap_or(16) as usize);
    let budget = plan::Budget { ms, rollouts, seed, comp: comp_of(v).0 };
    Ok(plan::plan(net, &built, &budget))
}

fn handle(nets: &mut Nets, line: &str) -> Value {
    let v: Value = match serde_json::from_str(line) {
        Ok(v) => v,
        Err(e) => return json!({"error": format!("bad request: {e}")}),
    };
    let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        if v.get("infer").is_some() {
            infer(nets, &v).unwrap_or_else(|e| json!({"error": e}))
        } else if v.get("advise").is_some() {
            advise(nets, &v).unwrap_or_else(|e| json!({"error": e}))
        } else if v.get("plan").is_some() {
            plan(nets, &v).unwrap_or_else(|e| json!({"error": e}))
        } else if v.get("replay").is_some() {
            replay::replay(&v)
        } else {
            match serde_json::from_value::<Request>(v.clone()) {
                Ok(req) => answer(req),
                Err(e) => json!({"error": format!("bad request: {e}")}),
            }
        }
    }));
    run.unwrap_or_else(|_| json!({"error": "engine panic"}))
}

fn main() {
    if std::env::args().nth(1).as_deref() == Some("--layout") {
        println!("{}", layout());
        return;
    }
    std::thread::scope(|s| guard::spawn(s, serve).join().expect("the thread that answers panicked"));
}

fn serve() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    let mut nets = Nets(HashMap::new());
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        if line.trim().is_empty() {
            continue;
        }
        let reply = handle(&mut nets, &line);
        if writeln!(out, "{reply}").and_then(|_| out.flush()).is_err() {
            break;
        }
    }
}
