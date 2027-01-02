//! A player's recorded decisions (taverncompass/trace.py) replayed in the engine, as training
//! samples for the advisor's network (ai/tcai/human.py).
//!
//! Each decision is the recruit snapshot just before it, the action in the snapshot's terms, and
//! the snapshot after it (the next decision's, in the same turn). The snapshot becomes an engine
//! game (recruit.rs); the action becomes engine actions: one, or a few when the game took the
//! whole of it at once (a spell and its target, a Choose One and its mode). Each engine action
//! is a sample: the observation and the network's mask before it (`net_mask`) and the
//! action's index. A decision is kept when every action is legal and, if the outcome does not
//! depend on the random generator, the engine's board, hand, Gold and tier after it are the
//! log's. Otherwise it is dropped, with the reason.

use hsbg_engine::Game;
use hsbg_engine::actions::{A_CANCEL, A_END, A_FREEZE, A_MOVE, A_REFRESH, A_UPGRADE, Action, N_ACTIONS};
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::rng::Rng;
use hsbg_engine::state::{Continuation, Item, Pending};
use hsbg_engine::types::Kw;
use serde_json::{Value, json};

use crate::view::observe;
use crate::recruit::{Built, Snapshot, build};
use crate::side::SWAP;

/// What the network may choose (view.rs `choices`), and Freeze always: the player may have taken it back.
fn net_mask(g: &Game) -> Vec<bool> {
    let full = g.legal_mask(0);
    let mut m = full.clone();
    m[A_MOVE..].iter_mut().for_each(|x| *x = false);
    m[A_CANCEL] = false;
    if m.iter().any(|&x| x) { m } else { full }
}

/// What the after check compares: board (card, attack, health, golden) in order, hand cards
/// (with a minion's stats; in any order: cards an action makes arrive in the engine's order), Gold,
/// tier.
type View = (Vec<(CardId, i32, i32, bool)>, Vec<(CardId, i32, i32)>, i32, u8);

fn view(g: &Game) -> View {
    let pl = &g.players[0];
    let mut hand: Vec<_> = pl
        .hand
        .iter()
        .map(|h| match &h.item {
            Item::Minion(m) => (m.card, m.atk, m.hp),
            Item::Spell { card, .. } => (*card, 0, 0),
        })
        .collect();
    hand.sort_by_key(|h| (h.0.0, h.1, h.2));
    // A minion made Golden in place keeps its card in the log (Eyes of the Earth Mother).
    (pl.board.iter().map(|m| (db().normal_of(m.card), m.atk, m.hp, m.golden)).collect(), hand, pl.gold, pl.tier)
}

fn differs(a: &View, b: &View) -> Option<&'static str> {
    if a.0 != b.0 {
        Some("after: board")
    } else if a.1 != b.1 {
        Some("after: hand")
    } else if a.2 != b.2 {
        Some("after: gold")
    } else if a.3 != b.3 {
        Some("after: tier")
    } else {
        None
    }
}

/// The engine's index of the snapshot's element `i` (`ix`: the snapshot index of each engine one).
fn engine_index(ix: &[usize], a: &Value, key: &str) -> Option<usize> {
    let i = a[key].as_u64()? as usize;
    ix.iter().position(|&j| j == i)
}

/// The entity a target names, in the game as built.
fn target_eid(b: &Built, t: &Value) -> Option<u32> {
    let pl = &b.game.players[0];
    let i = t["i"].as_u64()? as usize;
    match t["z"].as_str()? {
        "board" => pl.board.get(b.board_ix.iter().position(|&j| j == i)?).map(|m| m.eid),
        "shop" => pl.shop.get(b.shop_ix.iter().position(|&j| j == i)?).map(|s| s.sid),
        "hand" => pl.hand.get(b.hand_ix.iter().position(|&j| j == i)?).map(|h| h.hid),
        _ => None,
    }
}

/// The ways the action can be done in the engine, each a first action (later ones come from
/// what the engine then asks: `finish`), the likeliest first.
fn candidates(b: &Built, a: &Value) -> Result<Vec<usize>, &'static str> {
    let pl = &b.game.players[0];
    let one = |x: Action| Ok(vec![x.encode()]);
    let missing = "not in the engine's state";
    match a["k"].as_str().unwrap_or("") {
        "end" => Ok(vec![A_END]),
        "refresh" => Ok(vec![A_REFRESH]),
        "freeze" => Ok(vec![A_FREEZE]),
        "upgrade" => Ok(vec![A_UPGRADE]),
        "buy" => one(Action::Buy(engine_index(&b.shop_ix, a, "i").ok_or(missing)?)),
        "sell" => one(Action::Sell(engine_index(&b.board_ix, a, "i").ok_or(missing)?)),
        "activate" => one(Action::Activate(engine_index(&b.board_ix, a, "i").ok_or(missing)?)),
        "choose" => one(Action::Choose(a["i"].as_u64().ok_or("an offer the state does not show")? as usize)),
        "power" => {
            let card = a["card"].as_str().unwrap_or("");
            if card == SWAP.1 {
                let Some(Pending::Target { options, .. }) = pl.pending.last() else { return Err(missing) };
                let on = a.get("target").and_then(|t| target_eid(b, t)).and_then(|e| options.iter().position(|&o| o == e));
                return one(Action::Choose(on.ok_or("target not offered")?));
            }
            let slot = pl.powers.iter().position(|h| db().get(h.card).id == card).ok_or("hero power not in the engine's state")?;
            one(Action::HeroPower(slot))
        }
        "play" => {
            let h = engine_index(&b.hand_ix, a, "i").ok_or(missing)?;
            let Some(Item::Minion(m)) = pl.hand.get(h).map(|x| &x.item) else {
                return one(Action::Play { hand: h, pos: 0 });
            };
            // Where the snapshot puts it, among the engine's board (cards it lacks left out).
            let p = a["pos"].as_u64().unwrap_or(b.board_len as u64) as usize;
            let pos = b.board_ix.iter().filter(|&&j| j < p).count();
            let mut out = vec![Action::Play { hand: h, pos }.encode()];
            if m.has(Kw::MAGNETIC) {
                // Magnetized: onto the target, or onto the minion it was put left of.
                let host = match a.get("target") {
                    Some(t) => target_eid(b, t).and_then(|e| pl.board.iter().position(|x| x.eid == e)),
                    None => (pos < pl.board.len()).then_some(pos),
                };
                if let Some(board) = host {
                    out.push(Action::Magnetize { hand: h, board }.encode());
                }
            }
            Ok(out)
        }
        "move" => Err("a move"),
        _ => Err("an action the trace could not place"),
    }
}

/// One way of doing the action, from its first engine action: the samples (observation, mask,
/// index) and the game after it.
struct Done {
    steps: Vec<(hsbg_engine::obs::Observation, Vec<bool>, usize)>,
    game: Game,
}

fn finish(b: &Built, a: &Value, first: usize, seed: u64) -> Result<Done, &'static str> {
    let mut g = b.game.clone();
    g.rng = Rng::new(seed);
    for eid in &b.lived {
        let coin = g.rng.below(2) as i32;
        g.players[0].board.iter_mut().filter(|m| m.eid == *eid).for_each(|m| m.counter = coin);
    }
    let target = a.get("target").and_then(|t| target_eid(b, t));
    let (mut sub, mut aim) = (a["sub"].as_u64().map(|s| s as usize), target);
    let mut steps = vec![];
    let mut next = Some(first);
    while let Some(x) = next {
        let mask = net_mask(&g);
        if !mask[x] {
            return Err("illegal in the engine");
        }
        steps.push((observe(&g, 0), mask, x));
        if g.apply_index(0, x).is_err() {
            return Err("refused by the engine");
        }
        // What the engine asks next as part of this action: the Choose One mode, the target.
        next = match g.players[0].pending.last() {
            Some(Pending::ChooseOne { .. }) => match sub.take() {
                Some(s) => Some(Action::Choose(s).encode()),
                None => return Err("the engine asks for a mode"),
            },
            // A second target is an action of its own in the log.
            Some(Pending::Target { cont: Continuation::Followup { .. }, .. }) if steps.len() > 1 => None,
            Some(Pending::Target { options, .. }) => match aim.take() {
                Some(e) => Some(Action::Choose(options.iter().position(|&o| o == e).ok_or("target not offered")?).encode()),
                None => return Err("the engine asks for a target"),
            },
            _ => None,
        };
    }
    Ok(Done { steps, game: g })
}

/// Whether the engine has every card of our board, hand and Tavern (the opponents' may lack some).
fn complete(b: &Built, s: &Snapshot) -> bool {
    b.board_ix.len() == s.me.minions.len().min(7) && b.hand_ix.len() == s.hand.len() && b.shop_ix.len() == s.shop.len().min(b.game.cfg.shop_max_cards)
}

fn hex(v: &[half::f16]) -> String {
    v.iter().flat_map(|x| x.to_le_bytes()).map(|b| format!("{b:02x}")).collect()
}

fn one(item: &Value, seed: u64) -> Value {
    let drop = |r: &str| json!({"drop": r});
    let Ok(snap) = serde_json::from_value::<Snapshot>(item["state"].clone()) else { return drop("bad state") };
    let b = match build(&snap, seed) {
        Ok(b) => b,
        Err(_) => return drop("state not buildable"),
    };
    if !complete(&b, &snap) {
        return json!({"drop": "card unknown to the engine", "unknown": b.unknown});
    }
    let a = &item["action"];
    let firsts = match candidates(&b, a) {
        Ok(c) => c,
        Err(r) => return drop(r),
    };
    // The log's state after, as the engine has it (None: no check).
    let after = item.get("after").filter(|v| !v.is_null()).and_then(|v| serde_json::from_value::<Snapshot>(v.clone()).ok());
    let after = after.and_then(|s| build(&s, seed).ok().filter(|x| complete(x, &s))).map(|x| view(&x.game));
    let mut first_err = None;
    let mut detail = Value::Null;
    for &x in &firsts {
        let done = match finish(&b, a, x, seed ^ 0x5EED) {
            Ok(d) => d,
            Err(r) => {
                first_err.get_or_insert(r);
                continue;
            }
        };
        // Deterministic: other seeds end the same way. Only then can the log say it is right.
        let same = [0xD1CE, 0xB0A7, 0xC0DE]
            .iter()
            .all(|k| finish(&b, a, x, seed ^ k).is_ok_and(|d| view(&d.game) == view(&done.game)));
        let checked = same && after.is_some();
        if checked && let Some(r) = differs(&view(&done.game), after.as_ref().unwrap()) {
            if first_err.is_none() {
                detail = json!({"engine": show(&view(&done.game)), "log": show(after.as_ref().unwrap())});
            }
            first_err.get_or_insert(r);
            continue;
        }
        let steps: Vec<Value> = done
            .steps
            .iter()
            .map(|(o, m, i)| {
                let f: Vec<half::f16> = o.floats.iter().map(|&v| half::f16::from_f32(v)).collect();
                json!({"a": i, "f": hex(&f), "c": o.cards, "m": m.iter().map(|&x| if x { '1' } else { '0' }).collect::<String>()})
            })
            .collect();
        return json!({"steps": steps, "checked": checked});
    }
    json!({"drop": first_err.unwrap_or("no way to do it"), "detail": detail})
}

/// A view as text, for the reasons a check failed.
fn show(v: &View) -> Value {
    let id = |c: CardId| db().get(c).id.clone();
    json!({"board": v.0.iter().map(|m| format!("{} {}/{}{}", id(m.0), m.1, m.2, if m.3 { " G" } else { "" })).collect::<Vec<_>>(),
           "hand": v.1.iter().map(|h| format!("{} {}/{}", id(h.0), h.1, h.2)).collect::<Vec<_>>(), "gold": v.2, "tier": v.3})
}

/// {"was": total stats on the board before the action, "got": [[after it, the hero's Health and Armor then], ...]}:
/// one outcome for each seed, a single one when chance has no part in it, so that the log's can be looked for among
/// what the engine can give (`real`, the total the log has then: more are tried until one gives it), with `show` also
/// [its minions, [id, Attack, Health] each, and what the engine did, line by line]; empty when the engine cannot take the action. What tools/enginecheck.py compares with the log. Of two readings of the action the one that leaves as many minions as the log (`size`), else the first.
fn audit(item: &Value, seed: u64) -> Value {
    let stats = |g: &Game| g.players[0].board.iter().map(|m| i64::from(m.atk) + i64::from(m.hp)).sum::<i64>();
    let Some(mut b) = serde_json::from_value::<Snapshot>(item["state"].clone()).ok().and_then(|s| build(&s, seed).ok()) else {
        return json!({"was": null, "got": []});
    };
    (b.game.cfg.record_log, b.game.log) = (item["show"] == true, vec![]);
    let nth = |k: u64| seed ^ (k * 7919 + 1);
    let end = |x: usize, k: u64| finish(&b, &item["action"], x, nth(k)).ok().map(|d| d.game);
    let (ends, show) = (item["action"]["k"] == "end", item["show"] == true);
    // At a turn's end: what went into the fight, not what came out of it.
    let of = |g: &Game| {
        let pl = &g.players[0];
        let went: i64 = pl.last_board.iter().map(|m| i64::from(m.atk) + i64::from(m.hp)).sum();
        let board = if ends { &pl.last_board } else { &pl.board };
        let each = show.then(|| (board.iter().map(|m| (db().get(m.card.base()).id.clone(), m.atk, m.hp)).collect::<Vec<_>>(), g.log.clone()));
        (if ends { went } else { stats(g) }, pl.health + pl.armor, each)
    };
    let size = item["size"].as_u64();
    let read = |x: &usize| (0..FEW).find_map(|k| end(*x, k)).map(|g| g.players[0].board.len() as u64);
    let firsts = candidates(&b, &item["action"]).unwrap_or_default();
    let x = firsts.iter().find(|x| size.is_some() && read(x) == size).or_else(|| firsts.iter().find(|x| read(x).is_some()));
    let Some(&x) = x else { return json!({"was": stats(&b.game), "got": []}) };
    // Chance has a part when it was asked for a number (one Chromadrake in five gives stats: four tries alike
    // did not tell).
    let first = end(x, 0);
    let chance = first.as_ref().is_some_and(|g| g.rng != Rng::new(nth(0)));
    let mut got: Vec<_> = first.into_iter().chain((1..if chance { MANY } else { 1 }).filter_map(|k| end(x, k))).map(|g| of(&g)).collect();
    if let Some(real) = item["real"].as_i64().filter(|r| chance && got.iter().all(|x| x.0 != *r)) {
        got.extend((MANY..MOST).filter_map(|k| end(x, k)).map(|g| of(&g)).find(|x| x.0 == real));
    }
    json!({"was": stats(&b.game), "got": got})
}
/// Seeds that find the legal action the game had, and those that show what chance can do.
const FEW: u64 = 4;
const MANY: u64 = 256;
/// So many are tried for an outcome the game had: of two random spells cast by a random card, one in 100000.
const MOST: u64 = 1 << 18;

/// What the engine lets the player do now, for tools/optioncheck.py to compare with what the game lists: the
/// buttons, the snapshot's cards that can be bought, and per card in hand, Hero Power and minion on board, null (it
/// cannot be used), true (it can, without a target) or the targets it takes, each [zone, the snapshot's index].
fn legal(item: &Value, seed: u64) -> Value {
    let Some(snap) = serde_json::from_value::<Snapshot>(item["state"].clone()).ok() else { return json!({"drop": "bad state"}) };
    let Some(b) = build(&snap, seed).ok().filter(|b| complete(b, &snap)) else { return json!({"drop": "state not buildable"}) };
    let g = &b.game;
    let pl = &g.players[0];
    if !pl.pending.is_empty() {
        return json!({"drop": "a choice is open"});
    }
    let m = g.legal_mask(0);
    let place = |e: u32| {
        let at = |z: &str, ix: &[usize], k: Option<usize>| k.map(|k| json!([z, ix[k]]));
        at("board", &b.board_ix, pl.board.iter().position(|x| x.eid == e))
            .or_else(|| at("shop", &b.shop_ix, pl.shop.iter().position(|x| x.sid == e)))
            .or_else(|| at("hand", &b.hand_ix, pl.hand.iter().position(|x| x.hid == e)))
    };
    let of = |a: Action| {
        let a = a.encode();
        if !m[a] {
            return Value::Null;
        }
        let mut after = g.clone();
        if after.apply_index(0, a).is_err() {
            return Value::Null;
        }
        match after.players[0].pending.last() {
            Some(Pending::Target { options, .. }) => json!(options.iter().filter_map(|&e| place(e)).collect::<Vec<_>>()),
            Some(Pending::ChooseOne { .. }) => json!("a mode"),
            _ => json!(true),
        }
    };
    // On a full board there is still the minion to attach it to.
    let magnetic = |hand: usize| (0..pl.board.len()).any(|board| m[Action::Magnetize { hand, board }.encode()]);
    // Of two alike the one that can still be used.
    let mut powers = serde_json::Map::new();
    for (i, h) in pl.powers.iter().enumerate() {
        let v = powers.entry(db().get(h.card).id.clone()).or_insert(Value::Null);
        if v.is_null() {
            *v = of(Action::HeroPower(i));
        }
    }
    json!({"refresh": m[A_REFRESH], "freeze": m[A_FREEZE], "upgrade": m[A_UPGRADE],
           "buy": (0..pl.shop.len()).filter(|&i| m[Action::Buy(i).encode()]).map(|i| b.shop_ix[i]).collect::<Vec<_>>(),
           "hand": (0..pl.hand.len()).map(|h| (b.hand_ix[h].to_string(), if magnetic(h) { json!(true) } else { of(Action::Play { hand: h, pos: 0 }) })).collect::<serde_json::Map<_, _>>(),
           "board": (0..pl.board.len()).map(|i| (b.board_ix[i].to_string(), of(Action::Activate(i)))).collect::<serde_json::Map<_, _>>(),
           "powers": powers})
}

/// What the action leaves the player with, once per seed: Gold, prices, hand, Tavern (card, price, stats) and
/// the choice then open; before it, `was`. What tools/offercheck.py compares with the log: the numbers
/// one by one, the cards drawn as distributions.
fn offers(item: &Value, seed: u64, seeds: u64) -> Value {
    let id = |c: CardId| db().get(db().normal_of(c)).id.as_str();
    let see = |g: &Game| {
        let pl = &g.players[0];
        let ids = |v: &[Item]| v.iter().map(|x| id(x.card())).collect::<Vec<_>>();
        let choice = match pl.pending.last() {
            None => Value::Null,
            Some(Pending::Discover { options, .. }) => json!(["discover", ids(options)]),
            Some(Pending::HeroPowerChoice { options, .. }) => json!(["discover", options.iter().map(|c| id(*c)).collect::<Vec<_>>()]),
            Some(Pending::Timewarp { options, .. }) => json!(["timewarp", options.iter().map(|x| id(x.0.card())).collect::<Vec<_>>()]),
            Some(Pending::Trinket { options, .. }) => json!(["trinket", options.iter().map(|c| id(*c)).collect::<Vec<_>>()]),
            Some(Pending::Quest { options, .. }) => json!(["quest", options.iter().map(|x| id(x.0)).collect::<Vec<_>>()]),
            Some(p) => json!([format!("{p:?}").split([' ', '{']).next().unwrap_or(""), []]),
        };
        // A visit to the Timewarp shows its Chronum as the Gold.
        let gold = if let Some(Pending::Timewarp { chronum, .. }) = pl.pending.last() { *chronum } else { pl.gold };
        json!({"gold": gold, "tier": pl.tier, "upgrade": g.upgrade_price(0), "refresh": g.refresh_price(0), "free": pl.free_refreshes,
               "hand": pl.hand.iter().map(|h| &h.item).chain(&pl.hand_queue).map(|x| id(x.card())).collect::<Vec<_>>(), "board": pl.board.iter().map(|m| id(m.card)).collect::<Vec<_>>(),
               "shop": (0..pl.shop.len()).map(|i| json!([id(pl.shop[i].item.card()), g.slot_price(0, i).map(|x| x.0), pl.shop[i].item.as_minion().map(|m| (m.atk, m.hp))])).collect::<Vec<_>>(), "choice": choice})
    };
    let Some(b) = serde_json::from_value::<Snapshot>(item["state"].clone()).ok().and_then(|s| build(&s, seed).ok()) else {
        return json!({"drop": "state not buildable"});
    };
    if item["action"]["k"] == "visit" {
        // What the Timewarp the player stands in could have offered.
        let major = item["action"]["major"].as_bool().unwrap_or(false);
        let one = |k: u64| {
            let mut g = b.game.clone();
            g.rng = Rng::new(seed ^ (k * 7919 + 1));
            let got = g.with_recruit(0, |c| hsbg_engine::content::timewarp::offer(c, 0, major));
            json!({"choice": ["timewarp", got.iter().map(|x| id(x.0.card())).collect::<Vec<_>>()]})
        };
        return json!({"after": (0..seeds).map(one).collect::<Vec<_>>()});
    }
    let firsts = match candidates(&b, &item["action"]) {
        Ok(c) => c,
        Err(r) => return json!({"drop": r}),
    };
    let mut why = "no way to do it";
    let mut read: Vec<Vec<Game>> = vec![];
    for x in firsts {
        let nth = |k: u64| seed ^ (k * 7919 + 1);
        // What the choices still to come offer is drawn when the state is built.
        let state = || serde_json::from_value::<Snapshot>(item["state"].clone()).ok();
        let again = |k: u64| if b.game.players[0].pending.len() > 1 { state().and_then(|s| build(&s, nth(k)).ok()) } else { None };
        let done: Vec<_> = (0..seeds).map(|k| finish(again(k).as_ref().unwrap_or(&b), &item["action"], x, nth(k))).collect();
        why = done.iter().find_map(|d| d.as_ref().err().copied()).unwrap_or(why);
        read.push(done.into_iter().filter_map(|d| d.ok().map(|d| d.game)).collect());
    }
    read.retain(|v| !v.is_empty());
    let Some(v) = read.iter().find(|v| item["size"].as_u64() == Some(v[0].players[0].board.len() as u64)).or(read.first()) else {
        return json!({"drop": why});
    };
    json!({"was": see(&b.game), "unknown": b.unknown, "after": v.iter().map(see).collect::<Vec<_>>()})
}

/// `{"replay": [{"state": SNAPSHOT, "action": ACTION, "after": SNAPSHOT|null}, ...], "seed": 1}`:
/// per decision {"steps": [{"a": index, "f": f16 floats as hex, "c": cards, "m": mask as 0/1}],
/// "checked": bool} or {"drop": reason}.
pub fn replay(v: &Value) -> Value {
    let seed = v["seed"].as_u64().unwrap_or(1);
    let items = v["replay"].as_array().map(|a| a.as_slice()).unwrap_or(&[]);
    debug_assert_eq!(N_ACTIONS, 245);
    if v["audit"].as_bool().unwrap_or(false) {
        return json!(items.iter().map(|x| audit(x, seed)).collect::<Vec<_>>());
    }
    if v["legal"].as_bool().unwrap_or(false) {
        return json!(items.iter().map(|x| legal(x, seed)).collect::<Vec<_>>());
    }
    if let Some(n) = v["offers"].as_u64() {
        // Each decision its own seeds: draws shared by all would lean their sum the same way.
        let own = |i: usize| seed.wrapping_add(i as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        return json!(items.iter().enumerate().map(|(i, x)| offers(x, own(i), n)).collect::<Vec<_>>());
    }
    json!(items.iter().map(|x| one(x, seed)).collect::<Vec<_>>())
}
