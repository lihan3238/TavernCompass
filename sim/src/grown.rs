//! What has grown this game, which the engine's observation leaves out: the numbers a player reads on the cards,
//! and those the game keeps for the player. Two cards of the same stats, one giving +1/+1 a turn and one +16/+16,
//! looked the same to the network, and so did a position with ten Undead bonuses and one without (2026-12-25).
//!
//! Only what the overlay can tell in a real game is here (side.rs `set_side`): a number the network learns from in the
//! arena and that is always 0 on a player's screen would teach it wrong.

use std::sync::LazyLock;

use hsbg_engine::Game;
use hsbg_engine::actions::{N_BOARD, N_CHOICE, N_HAND, N_POWERS, N_SHOP};
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::debug::text_numbers;
use hsbg_engine::engine::Ctx;
use hsbg_engine::obs::N_OPP;
use hsbg_engine::script::{Shown, script};
use hsbg_engine::state::{Item, Minion, Pending};
use hsbg_engine::types::Races;

/// Numbers read of a card's text.
const N_NUMBERS: usize = 4;
/// Of a card: those numbers as they stand, how far each is from the printed one, the Attack and Health it gains at the
/// end of each turn by spells cast on it (Echoing Roar: up to +250/+186 in the network's own games, and it saw only
/// that one had been cast), what is left of a Mission whose text does not say, or the Gold until a held card can be
/// played, and how many keywords leave it at the start of the next turn (Attack and Health that do were in none of 64
/// real games). Of a Hero Power the three after the text's are its counter, how many cards or minions it remembers,
/// and the turns until it can be used.
pub const GROWN_F: usize = 2 * N_NUMBERS + 4;
const N_OWN: usize = N_BOARD + N_HAND + N_SHOP + N_CHOICE;
/// Trinkets, and Rewards, whose numbers are read.
const N_HELD: usize = 2;
/// Of `tally`: what it lists first, what lasts, the minions owed, the Tavern's bonus of each type, then this turn, the
/// last combat and the next turn.
const COUNTS: usize = 27 + crate::side::LASTING.len() + 1 + 2 * Races::COUNT + 7;
/// The player's: the Hero Powers' numbers, then `tally`, then the numbers of its trinkets and Rewards.
pub const TALLY_F: usize = N_POWERS * GROWN_F + COUNTS + 2 * N_HELD * 2 * N_NUMBERS;
/// Of each opponent: the health the last combat cost it, and the triples it has made.
pub const THEIRS_F: usize = 2;
/// Everything here: of each own card (board, hand, shop, choice), of the player, for each opponent how many turns
/// ago its board was seen, then `THEIRS_F`.
pub const ALL_F: usize = N_OWN * GROWN_F + TALLY_F + N_OPP + N_OPP * THEIRS_F;

/// Observations are kept as f16, which ends at 65504.
const MOST: f32 = 60000.0;

/// The printed numbers of every card whose numbers change.
static PRINTED: LazyLock<Vec<Vec<i32>>> = LazyLock::new(|| {
    db().iter().map(|d| if changes(d.cid) { text_numbers(&d.text) } else { vec![] }).collect()
});

fn changes(c: CardId) -> bool {
    script(c).is_some_and(|s| s.shown.is_some())
}

fn read(c: &Ctx, x: Shown, out: &mut [f32]) {
    let Some(f) = script(x.card).and_then(|s| s.shown) else { return };
    let printed = &PRINTED[x.card.idx()];
    for (i, v) in f(c, &x).into_iter().take(N_NUMBERS).enumerate() {
        out[i] = (v as f32).clamp(-MOST, MOST);
        out[N_NUMBERS + i] = (v as f32 - printed.get(i).copied().unwrap_or(0) as f32).clamp(-MOST, MOST);
    }
}

/// What is on the minion and in no text: `GROWN_F`'s last four.
fn carried(c: &Ctx, m: &Minion, out: &mut [f32]) {
    for (i, a) in m.attached.iter().enumerate() {
        if crate::side::GAINS.iter().any(|(_, k)| *k == db().get(*a).id) {
            let d = m.attachment_data_at(i); // packed: content::gain_data
            out[0] = (out[0] + (d >> 16) as f32).min(MOST);
            out[1] = (out[1] + (d & 0xFFFF) as f32).min(MOST);
        }
    }
    if db().get(m.card).mission && !changes(m.card) {
        out[2] = (c.mission_goal_of(m.card) - m.mission_progress).max(0) as f32;
    }
    out[3] = m.temp_kw.0.count_ones() as f32;
}

fn on_minion(m: &Minion) -> Shown<'_> {
    Shown { side: 0, card: m.card, golden: m.golden, minion: Some(m), data: 0 }
}

fn on_card(card: CardId, data: i32) -> Shown<'static> {
    Shown { side: 0, card, golden: db().get(card).normal.is_some(), minion: None, data }
}

/// Seat `p`'s cards by their place among the network's tokens (board, hand, shop, choice).
fn own(g: &Game, p: usize) -> Vec<(usize, Shown<'_>)> {
    let pl = &g.players[p];
    let of = |x| match x {
        &Item::Spell { card, data } => on_card(card, data),
        Item::Minion(m) => on_minion(m),
    };
    let mut out: Vec<(usize, Shown)> = pl.board.iter().take(N_BOARD).map(on_minion).enumerate().collect();
    out.extend(pl.hand.iter().take(N_HAND).enumerate().map(|(i, h)| (N_BOARD + i, of(&h.item))));
    out.extend(pl.tavern().iter().take(N_SHOP).enumerate().map(|(i, s)| (N_BOARD + N_HAND + i, of(&s.item))));
    let at = N_BOARD + N_HAND + N_SHOP;
    match pl.pending.last() {
        Some(Pending::Discover { options, .. }) => out.extend(options.iter().take(N_CHOICE).enumerate().map(|(i, x)| (at + i, of(x)))),
        Some(Pending::Timewarp { options, .. }) => out.extend(options.iter().take(N_CHOICE).enumerate().map(|(i, x)| (at + i, of(&x.0)))),
        _ => {}
    }
    let carries = |m: &Minion| !m.attached.is_empty() || db().get(m.card).mission || m.temp_kw.0 != 0;
    out.retain(|(_, x)| changes(x.card) || x.minion.is_some_and(carries));
    out
}

/// What the game keeps for the player (side.rs `set_side` reads each from the log). Not the damage taken: the log
/// told it in a third of the positions where there was some (2026-12-25).
fn tally(g: &Game, p: usize) -> Vec<i32> {
    let (pl, st) = (&g.players[p], &g.players[p].stats);
    let stacks = |id: &str| pl.effects.iter().filter(|e| db().get(e.card).id == id).map(|e| e.stacks).sum::<i32>();
    let due = |id: &str| pl.scheduled.iter().filter(|s| db().get(s.script).id == id).count() as i32;
    let beasts = st.race_bonus.iter().filter(|x| x.0 & Races::BEAST.0 != 0).fold((0, 0), |s, x| (s.0 + x.1, s.1 + x.2));
    let mut v = vec![
        st.undead_atk, st.undead_hp, beasts.0, beasts.1, st.volumizer_atk, st.volumizer_hp,
        st.automatons_summoned, st.baller_bonus, st.growing_ooze_bonus,
        st.spells_cast, st.tavern_spells_cast, st.battlecries_triggered, st.deathrattles_triggered,
        st.elementals_played, st.golden_played, st.cards_discarded, st.magnetized,
        st.tavern_tier_atk, st.tavern_tier_hp, st.tavern_elemental_atk, st.tavern_elemental_hp, pl.tavern_turn_health,
        st.spell_discount_next, pl.next_battlecry_discount, pl.fodder_queue.first().copied().unwrap_or(0) as i32,
        crate::side::REFRESH_GAINS.iter().map(|(id, n)| n * stacks(id)).sum(),
        due(crate::side::NEXT_TURN[0]),
    ];
    v.extend(crate::side::LASTING.iter().map(|id| stacks(id)));
    v.push(pl.owed.len() as i32);
    for r in 0..Races::COUNT {
        let of = st.tavern_race.iter().filter(|x| x.0 >> r & 1 != 0).fold((0, 0), |s, x| (s.0 + x.1, s.1 + x.2));
        v.extend([of.0, of.1]);
    }
    v.extend([st.spells_cast_turn, st.tavern_spells_cast_turn, st.minions_played_turn, st.elementals_played_turn, st.last_damage, st.combat_cards,
              due(crate::side::NEXT_TURN[1])]);
    v
}

/// Fills `out` (ALL_F numbers, zero) with what has grown for seat `p`.
pub fn observe(g: &Game, p: usize, out: &mut [f32]) {
    let (cards, rest) = out.split_at_mut(N_OWN * GROWN_F);
    let (mine, seen) = rest.split_at_mut(TALLY_F);
    let (powers, mine) = mine.split_at_mut(N_POWERS * GROWN_F);
    let (counts, numbers) = mine.split_at_mut(COUNTS);
    let (own, pl) = (own(g, p), &g.players[p]);
    let held = [&pl.trinkets, &pl.rewards].into_iter().enumerate().flat_map(|(k, v)| v.iter().take(N_HELD).enumerate().map(move |(i, &c)| (k * N_HELD + i, c)));
    let held: Vec<(usize, CardId)> = held.filter(|x| changes(x.1)).collect();
    for (h, out) in pl.powers.iter().take(N_POWERS).zip(powers.chunks_exact_mut(GROWN_F)) {
        let is = [h.counter + h.level, (h.memory.len() + h.values.len()) as i32, h.cooldown as i32];
        out[2 * N_NUMBERS..].iter_mut().zip(is).for_each(|(x, v)| *x = v as f32);
    }
    for (h, out) in pl.hand.iter().take(N_HAND).zip(cards.chunks_exact_mut(GROWN_F).skip(N_BOARD)) {
        out[2 * N_NUMBERS + 2] = h.held_gold as f32;
    }
    if !own.is_empty() || !held.is_empty() || pl.powers.iter().any(|h| changes(h.card)) {
        // The numbers are worked out as the game does it, on a copy.
        g.clone().with_recruit(p, |c| {
            for (i, x) in own {
                let (text, on) = cards[i * GROWN_F..(i + 1) * GROWN_F].split_at_mut(2 * N_NUMBERS);
                if let Some(m) = x.minion {
                    carried(c, m, on);
                }
                read(c, x, text);
            }
            for (i, h) in pl.powers.iter().take(N_POWERS).enumerate() {
                read(c, on_card(h.card, 0), &mut powers[i * GROWN_F..(i + 1) * GROWN_F]);
            }
            for (i, h) in held {
                read(c, on_card(h, 0), &mut numbers[i * 2 * N_NUMBERS..(i + 1) * 2 * N_NUMBERS]);
            }
        });
    }
    let v = tally(g, p);
    assert_eq!(v.len(), COUNTS);
    counts.iter_mut().zip(v).for_each(|(x, v)| *x = (v as f32).clamp(-MOST, MOST));
    // The opponents in the order of the engine's observation.
    let (seen, theirs) = seen.split_at_mut(N_OPP);
    for (k, (x, y)) in seen.iter_mut().zip(theirs.chunks_exact_mut(THEIRS_F)).enumerate().take(g.players.len() - 1) {
        let q = (p + k + 1) % g.players.len();
        let (board, turn) = g.known_board(p, q);
        *x = if board.is_empty() { 0.0 } else { g.turn.saturating_sub(turn) as f32 };
        let st = &g.players[q].stats;
        y.copy_from_slice(&[(-st.last_damage).max(0) as f32, st.triples as f32]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::side::{SideIn, blank_game, set_side};
    use serde_json::json;

    /// What the network sees of a side as the log gives it.
    fn seen(side: serde_json::Value) -> (Game, Vec<f32>) {
        let mut g = blank_game(1);
        g.players[0].shop.clear();
        g.players[0].pending.clear();
        let s: SideIn = serde_json::from_value(side).unwrap();
        set_side(&mut g, 0, &s, &mut vec![], &mut vec![]);
        let mut f = vec![0.0; ALL_F];
        observe(&g, 0, &mut f);
        (g, f)
    }

    #[test]
    fn what_a_card_gives_now_is_seen_and_how_far_it_grew() {
        // Timewarped Painter, +9/+9 a turn; printed, it gives +1/+1.
        let painter = |a: i32| json!({"tier": 5, "minions": [{"card": "BG34_Giant_319", "atk": 4, "hp": 9, "tier": 5, "data": [a, a, a - 1, 0]}]});
        let (grown, fresh) = (seen(painter(9)).1, seen(painter(1)).1);
        assert!(grown[..N_NUMBERS].contains(&9.0) && grown[N_NUMBERS..2 * N_NUMBERS].contains(&8.0), "{:?}", &grown[..GROWN_F]);
        assert!(fresh[..N_NUMBERS].contains(&1.0) && fresh[N_NUMBERS..GROWN_F].iter().all(|&x| x == 0.0), "{:?}", &fresh[..GROWN_F]);
        // It stands on the first token of the board, nowhere else.
        assert!(grown[GROWN_F..N_OWN * GROWN_F].iter().all(|&x| x == 0.0));
    }

    #[test]
    fn what_a_minion_gains_each_turn_is_seen() {
        let with = |ench: &str, a: i32, h: i32| seen(json!({"tier": 5, "minions": [{"card": "BG26_146", "atk": 4, "hp": 9, "tier": 5, "ench": [ench], "ench_data": [a], "ench_data2": [h]}]})).1;
        assert_eq!(with("BG28_814e", 250, 186)[2 * N_NUMBERS..GROWN_F], [250.0, 186.0, 0.0, 0.0]);
        assert_eq!(with("BG37_311e", 93, 50)[2 * N_NUMBERS..GROWN_F], [93.0, 50.0, 0.0, 0.0]);
        // Ambitious Cannoneer: End your turn with this at 6 Attack or higher.
        let left = |n: i32| seen(json!({"tier": 5, "minions": [{"card": "BG37_314", "atk": 4, "hp": 9, "tier": 4, "data": [n, 0, 0, 0]}]})).1[2 * N_NUMBERS + 2];
        assert_eq!((left(1), left(0)), (1.0, 0.0));
    }

    #[test]
    fn what_leaves_with_the_turn_is_seen() {
        // Temple Keeper gave it Reborn and Taunt until next turn; the printed Taunt of the second one stays.
        let of = |card: &str| json!({"tier": 5, "minions": [{"card": card, "atk": 4, "hp": 9, "tier": 5, "ench": ["BG37_312e2", "BG37_312e3"], "kw": {"REBORN": 1, "TAUNT": 1}}]});
        assert_eq!(seen(of("BG26_146")).1[GROWN_F - 1], 2.0);
        assert_eq!(seen(of("BG37_326")).1[GROWN_F - 1], if db().get(db().id("BG37_326")).kw.has(hsbg_engine::types::Kw::TAUNT) { 1.0 } else { 2.0 });
    }

    #[test]
    fn a_refresh_gain_counts_whatever_gave_it() {
        let mut g = seen(json!({"tier": 5, "player": {"REFRESH_ATK": 16}})).0;
        let at = |g: &Game| tally(g, 0)[25];
        assert_eq!(at(&g), 16);
        g.players[0].effects.push(hsbg_engine::state::PlayerEffect { card: db().id("BG34_444"), stacks: 1 });
        assert_eq!(at(&g), 26); // Easterly Winds, which only the arena's games name
    }

    #[test]
    fn the_numbers_of_trinkets_and_rewards_are_seen() {
        let with = |n: i32| seen(json!({"tier": 5, "extras": ["BG28_Reward_509"], "extra_data": {"BG28_Reward_509": [n]}})).1;
        let at = N_OWN * GROWN_F + N_POWERS * GROWN_F + COUNTS + N_HELD * 2 * N_NUMBERS;
        assert_ne!(with(3)[at..at + 2 * N_NUMBERS], with(1)[at..at + 2 * N_NUMBERS]);
    }

    #[test]
    fn what_the_game_keeps_for_the_player_is_seen() {
        let (g, none) = seen(json!({"tier": 5}));
        assert_eq!(tally(&g, 0).len(), COUNTS);
        assert!(none.iter().all(|&x| x == 0.0));
        let tags = ["UNDEAD_ATK", "BEAST_HP", "4468", "AUTOMATONS", "BALLERS", "3088", "3873", "TAVERN3_ATK", "ELEMENTAL_HP", "SPELL_OFF",
                    "BATTLECRY_OFF", "TURN_TAVERN", "REFRESH_ATK", "BG34_Treasure_900", "BG28_884", "DEMON_TAVERN_ATK",
                    "430", "5088", "NUM_MINIONS_PLAYED_THIS_TURN", "ELEMENTALS_TURN", "COMBAT_CARDS", "BG31_881"];
        let mut places = std::collections::HashSet::new();
        for t in tags {
            let (_, f) = seen(json!({"tier": 5, "player": {t: 10}}));
            let at: Vec<usize> = f.iter().enumerate().filter(|(_, x)| **x != 0.0).map(|(i, _)| i).collect();
            assert_eq!(at.len(), 1, "{t}");
            assert!((N_OWN * GROWN_F..N_OWN * GROWN_F + TALLY_F).contains(&at[0]) && places.insert(at[0]), "{t}");
        }
    }
}
