//! What each card does, card by card: the card is put on the board (normal and golden), into the hand and
//! the Tavern (or made the Hero Power, a Trinket, a Quest Reward) of a player who then takes random legal
//! actions for some turns, fights included, among random other cards.
//!
//!   cargo run --release --example probe                       one line per card: a digest of all it did
//!   cargo run --release --features watch --example probe     which numbers of its text its script reads
//!
//! The digests show whether a change of the code changed what a card does. With `watch` the line is
//! "BG30_124 0+ 1+ 2- 3-": the third and fourth number are written into the script (or the games never came to
//! them), so a balance patch that changes them needs the script changed too (tools/patch.py `measure`).
use hsbg_engine::actions::Action;
use hsbg_engine::cards::{CardDef, CardKind, cid, db};
use hsbg_engine::config::ContentMode;
use hsbg_engine::rng::Rng;
use hsbg_engine::script::script;
use hsbg_engine::state::{Item, Pending, ShopSlot};
use hsbg_engine::{Game, RulesConfig};
use std::hash::{DefaultHasher, Hasher};
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};

/// Turns played and actions a turn, in the seeds of each kind (`seed % 4`): at random; the same with much
/// Gold and spells, aimed at the card when they can be; a full warband and more to summon; from turn 1.
const KINDS: [(u32, usize); 4] = [(3, 30), (2, 60), (3, 30), (9, 6)];
/// In hand: cheap spells to aim (Banana), minions that summon more than there is room for (Alleycat, Leeroy's
/// Skeletons), a Mech to Magnetize.
const HAND: [[&str; 4]; 2] = [["BG28_897"; 4], ["BG_CFM_315", "BG28_300", "BG_CFM_315", "BG_DEEP_015"]];

/// A digest of everything player 0 has after each action.
fn play(d: &CardDef, seed: u64) -> u64 {
    let kind = (seed % 4) as usize;
    let (turns, actions) = KINDS[kind];
    let cfg = RulesConfig { timewarp_enabled: true, content: ContentMode::AllVanilla, ..RulesConfig::default() };
    let mut g = Game::new(seed, cfg);
    let mut rng = Rng::new(seed ^ u64::from(d.dbf));
    for p in 0..8 {
        g.apply(p, Action::Choose(0)).unwrap();
        let pl = &mut g.players[p];
        pl.hero = Some(cid("TB_BaconShop_HERO_34"));
        pl.pending.clear();
        pl.hand.clear();
        pl.board.clear();
        pl.powers.clear();
        pl.set_hero_power(0, cid("TB_BaconShop_HP_035"));
        if kind != 3 {
            (pl.tier, pl.gold, pl.health) = (5, if kind == 1 { 200 } else { 40 }, 60);
        }
    }
    if kind != 3 {
        g.turn = 8;
    }
    let pool: Vec<_> = db().iter().filter(|x| x.pools.minion && x.kind == CardKind::Minion).map(|x| x.cid).collect();
    for p in 0..8 {
        for _ in 0..if kind == 2 { 5 } else { 3 } {
            let card = pool[rng.below(pool.len())];
            let mut m = g.with_recruit(p, |c| c.new_minion(0, card));
            m.set_stats(25, 25);
            g.players[p].board.push(m);
        }
    }
    if let Some(hand) = HAND.get(kind.wrapping_sub(1)) {
        for x in hand {
            g.with_recruit(0, |c| c.give_card(0, cid(x)));
        }
    }
    let golden = db().golden_of(d.cid);
    if d.is_minion() {
        for card in [d.cid, golden] {
            let m = g.with_recruit(0, |c| c.new_minion(0, card));
            g.players[0].board.push(m);
        }
        let m = g.with_recruit(0, |c| c.new_minion(0, d.cid));
        g.players[0].shop.insert(0, ShopSlot::new(m.eid, Item::Minion(m)));
        for card in [d.cid, golden] {
            g.with_recruit(0, |c| c.give_card(0, card));
        }
    } else {
        match d.kind {
            CardKind::HeroPower => g.players[0].set_hero_power(0, d.cid),
            CardKind::TrinketLesser | CardKind::TrinketGreater => g.players[0].trinkets.push(d.cid),
            CardKind::QuestReward => g.players[0].rewards.push(d.cid),
            _ => {
                for _ in 0..3 {
                    g.with_recruit(0, |c| c.give_card(0, d.cid));
                }
            }
        }
    }
    let mut h = DefaultHasher::new();
    let last = g.turn + turns;
    let mut done = 0;
    while !g.is_over() && g.turn < last && done < 1000 {
        for p in 1..8 {
            while g.needs_action(p) {
                let legal = g.legal_actions(p);
                let end = Action::EndTurn.encode();
                let a = if legal.contains(&end) { end } else { legal[0] };
                if g.apply_index(p, a).is_err() {
                    return h.finish();
                }
            }
        }
        if !g.needs_action(0) {
            break;
        }
        let legal = g.legal_actions(0);
        let end = Action::EndTurn.encode();
        done += 1;
        let mine = |eid| g.players[0].board.iter().any(|m| m.eid == eid && db().normal_of(m.card) == d.cid);
        let aimed = match g.players[0].pending.last() {
            Some(Pending::Target { options, .. }) if kind == 1 && done % 4 != 0 => options.iter().position(|&x| mine(x)),
            _ => None,
        };
        let a = if let Some(i) = aimed {
            Action::Choose(i).encode()
        } else if legal.contains(&end) && done % actions == 0 {
            end
        } else {
            legal[rng.below(legal.len())]
        };
        if g.apply_index(0, a).is_err() {
            break;
        }
        h.write(&serde_json::to_vec(&g.players[0]).unwrap());
    }
    h.finish()
}

/// The digests of `n` games with the card; None where one ended in a panic.
fn digest(d: &CardDef, n: u64) -> Vec<Option<u64>> {
    (0..n).map(|s| std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| play(d, 1 + s))).ok()).collect()
}

fn line(d: &CardDef, n: u64) -> String {
    #[cfg(feature = "watch")]
    hsbg_engine::cards::watch(d.cid);
    let all = digest(d, n);
    #[cfg(not(feature = "watch"))]
    let all = all.iter().map(|x| x.map_or("panic".into(), |x| format!("{:08x}", x as u32)));
    #[cfg(feature = "watch")]
    let all = {
        drop(all);
        let read = |k| hsbg_engine::cards::was_read(k) || by_rule(&d.text, k);
        (0..d.nums.len()).map(move |k| format!("{k}{}", if read(k) { "+" } else { "-" }))
    };
    format!("{} {}", d.id, all.collect::<Vec<String>>().join(" "))
}

/// Whether a rule reads this number of the text (`CardDb::avenge`, `hero_power_unlock_turn`...) or the card
/// it names has it ("a 2/1 Hand": the token's own stats).
#[cfg(feature = "watch")]
fn by_rule(text: &str, k: usize) -> bool {
    let at = text.char_indices().filter(|(i, c)| {
        c.is_ascii_digit() && !text[..*i].ends_with(|x: char| x.is_ascii_digit())
    });
    let Some((i, _)) = at.clone().nth(k) else { return false };
    let end = text[i..].find(|c: char| !c.is_ascii_digit()).map_or(text.len(), |n| i + n);
    let (before, after) = (&text[..i], &text[end..]);
    let named = |x: &str| x.starts_with(' ') && x[1..].starts_with(|c: char| c.is_ascii_uppercase());
    let digits = |x: &str| x.find(|c: char| !c.is_ascii_digit()).unwrap_or(x.len());
    let rule = ["Avenge (", "Activate (", "Deity (", "Unlocks on Turn ", "Unlocks at Tier ", "This costs ("];
    let first = after.strip_prefix('/').is_some_and(|x| digits(x) > 0 && named(&x[digits(x)..])) && !before.ends_with('+');
    let second = before.ends_with('/') && !before.contains('+') && named(after);
    rule.iter().any(|x| before.ends_with(x)) || first || second || [" left", " turns left", " Gold left"].iter().any(|x| after.starts_with(x))
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let n = args.first().and_then(|x| x.parse().ok()).unwrap_or(6);
    let only = |d: &CardDef| args.len() < 2 || args[1..].contains(&d.id);
    let cards: Vec<&CardDef> = db()
        .iter()
        .filter(|d| !d.is_golden() && script(d.cid).is_some() && only(d))
        .filter(|d| !matches!(d.kind, CardKind::Hero))
        .collect();
    std::panic::set_hook(Box::new(|_| {}));
    let next = AtomicUsize::new(0);
    let threads = std::thread::available_parallelism().map_or(4, |x| x.get() / 2).max(1);
    let mut out: Vec<(usize, String)> = std::thread::scope(|s| {
        let work = || {
            let mut got = vec![];
            while let Some((i, d)) = cards.get(next.fetch_add(1, Relaxed)).map(|d| (d.cid.idx(), *d)) {
                got.push((i, line(d, n)));
            }
            got
        };
        let all: Vec<_> = (0..threads)
            .map(|_| std::thread::Builder::new().stack_size(64 << 20).spawn_scoped(s, work).unwrap())
            .collect();
        all.into_iter().flat_map(|t| t.join().unwrap()).collect()
    });
    out.sort();
    for (_, l) in out {
        println!("{l}");
    }
}
