//! What has grown this game, which the engine's observation leaves out: the numbers a player reads on the cards,
//! and those the game keeps for the player. Two cards of the same stats, one giving +1/+1 a turn and one +16/+16,
//! looked the same to the network, and so did a position with ten Undead bonuses and one without (2026-12-25).
//!
//! Only what the overlay can tell in a real game is here (side.rs `set_side`): a number the network learns from in the
//! arena and that is always 0 on a player's screen would teach it wrong.

use hsbg_engine::Game;
use hsbg_engine::actions::{N_BOARD, N_CHOICE, N_HAND, N_POWERS, N_SHOP};
use hsbg_engine::cards::{CardId, db};
use hsbg_engine::engine::Ctx;
use hsbg_engine::obs::N_OPP;
use hsbg_engine::script::{Shown, script};
use hsbg_engine::state::{Item, Minion, Pending, Player, PlayerStats};
use hsbg_engine::types::Races;

use crate::side::{BRANN, KNOCKOFF, LASTING, NEXT_TURN, PRIZES, SLAB, WINNER, WISDOMBALL};

/// Numbers read of a card's text.
const N_NUMBERS: usize = 4;
/// Of a card: those numbers as they stand, how far each is from the printed one, the Attack and Health it gains at the
/// end of each turn by spells cast on it (Echoing Roar: up to +250/+186 in the network's own games, and it saw only
/// that one had been cast) or, of a spell in hand, what it alone gives more (Squirky), what is left of a Mission whose text
/// does not say, or the Gold until a held card can be played, and how many keywords leave it at the start of the next
/// turn. Then what waits on it (`waits`).
pub const GROWN_F: usize = 2 * N_NUMBERS + 4 + WAITS;
/// The Attack and Health a won fight adds (Winner's Bread) and those that leave it with the turn; the turns until what was
/// given to it comes (of what comes every two turns, those counted; 1 for a card that is another each turn), or -1 when it
/// is held until the Tavern reaches its Tier; whether something ends with this turn: it dies, it is Golden, its Activate
/// waits for the next minion bought; the hats it wears, which another minion gets when it is sold; whether its Mission is
/// done.
const WAITS: usize = 8;
/// Of a Hero Power: the numbers of its text likewise, its counter, how many cards or minions it remembers, the turns until
/// it can be used, how often it was this turn, and what is counted of it beside it.
const POWER_F: usize = 2 * N_NUMBERS + 5;
const N_OWN: usize = N_BOARD + N_HAND + N_SHOP + N_CHOICE;
/// Trinkets, and Rewards, whose numbers are read.
const N_HELD: usize = 2;
/// Of a trinket or Reward: the numbers of its text likewise, and what it counts that is in none.
const HELD_F: usize = 2 * N_NUMBERS + 1;
/// How many numbers `tally` gives.
const COUNTS: usize = 57 + crate::side::LASTING.len() + 2 * Races::COUNT;
/// The player's: of its Hero Powers, then `tally`, then of its trinkets and Rewards.
pub const TALLY_F: usize = N_POWERS * POWER_F + COUNTS + 2 * N_HELD * HELD_F;
/// Of each opponent: the health the last combat cost it, and the triples it has made.
pub const THEIRS_F: usize = 2;
/// Everything here: of each own card (board, hand, shop, choice), of the player, for each opponent how many turns
/// ago its board was seen, then `THEIRS_F`.
pub const ALL_F: usize = N_OWN * GROWN_F + TALLY_F + N_OPP + N_OPP * THEIRS_F;

/// Observations are kept as f16, which ends at 65504.
const MOST: f32 = 60000.0;

fn changes(c: CardId) -> bool {
    script(c).is_some_and(|s| s.shown.is_some())
}

fn read(c: &Ctx, x: Shown, out: &mut [f32]) {
    let printed = &db().get(x.card).nums;
    let now = match script(x.card).and_then(|s| s.shown) {
        Some(f) => f(c, &x),
        None => return,
    };
    for (i, v) in now.into_iter().take(N_NUMBERS).enumerate() {
        out[i] = (v as f32).clamp(-MOST, MOST);
        out[N_NUMBERS + i] = (v as f32 - printed.get(i).copied().unwrap_or(0) as f32).clamp(-MOST, MOST);
    }
}

/// What waits on the minion: `GROWN_F`'s last.
fn waits(pl: &Player, turn: u32, m: &Minion, out: &mut [f32]) {
    for s in pl.scheduled.iter().filter(|s| s.target == m.eid) {
        if s.if_won {
            out[0] = (out[0] + s.a as f32).min(MOST);
            out[1] = (out[1] + s.b as f32).min(MOST);
        } else {
            out[4] = s.turns_left as f32;
        }
    }
    (out[2], out[3]) = ((m.temp_atk as f32).clamp(-MOST, MOST), (m.temp_hp as f32).clamp(-MOST, MOST));
    out[4] += m.cycle as f32;
    let slab = m.counter > 0 && db().get(db().normal_of(m.card)).id == SLAB;
    out[5] = (slab || m.doomed_turn == turn || pl.revert_golden.iter().any(|x| x.0 == m.eid)) as u8 as f32;
    out[6] = pl.hats.iter().filter(|&&x| x == m.eid).count() as f32;
    out[7] = m.mission_done as u8 as f32;
}

/// What is on the minion and in no text: the four of `GROWN_F` after those of the text.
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
    out
}

/// What the game keeps for the player (side.rs `set_side` reads each from the log). Every counter there is stands here by
/// name, seen or not, so that a new one does not compile before that is decided.
fn tally(g: &Game, p: usize) -> Vec<i32> {
    let pl = &g.players[p];
    let PlayerStats {
        undead_atk, undead_hp, volumizer_atk, volumizer_hp, automatons_summoned, baller_bonus, growing_ooze_bonus,
        spells_cast, tavern_spells_cast, battlecries_triggered, deathrattles_triggered, elementals_played, golden_played,
        cards_discarded, magnetized, tavern_tier_atk, tavern_tier_hp, tavern_elemental_atk, tavern_elemental_hp,
        spell_discount_next, refresh_atk, refresh_hp, spells_cast_turn, tavern_spells_cast_turn, minions_played_turn,
        elementals_played_turn, battlecries_turn, last_damage, combat_cards, beetle_atk, beetle_hp, eternal_knight_deaths,
        knight_bonus, race_bonus, tavern_race, beaten,
        // The engine's own observation shows these (obs.rs).
        gem_atk: _, gem_hp: _, spell_atk: _, spell_hp: _, tavern_atk: _, tavern_hp: _, won_last: _, lost_last: _,
        // The numbers on the cards they are for have them in.
        riders: _, minions_bought_turn: _, tavern_trinket_bonus: _, lobster_bonus: _,
        // The log told it in a third of the positions where there was some (2026-12-25).
        damage_taken_total: _,
        // No log tells them: always 0 on a player's screen, and the network would learn from what is never there.
        tavern_buffed: _, gold_spent_total: _, gold_spent_turn: _, refreshes: _, triples: _, spellcraft_cast_turn: _,
        elem_give_atk: _, elem_give_hp: _, combats_won: _, combats_lost: _, streak: _,
        // A fixed Tier, the cards that say "cast your last spell again" alone, and what `won_last` and `lost_last` leave.
        tavern_tier_max: _, last_spell_cast: _, last_spell_cast_data: _, tied_last: _,
    } = &pl.stats;
    let id = |c: CardId| db().get(c).id.as_str();
    let stacks = |x: &str| pl.effects.iter().filter(|e| id(e.card) == x).map(|e| e.stacks).sum::<i32>();
    let counter = |x: &str| pl.counters.iter().chain(&pl.turn_data).filter(|e| id(e.0) == x).map(|e| e.1).sum::<i32>();
    let due = |x: &str| pl.scheduled.iter().filter(|s| id(s.script) == x).fold([0; 4], |n, s| [n[0] + 1, n[1] + s.a, n[2] + s.b, s.turns_left as i32]);
    let beasts = race_bonus.iter().filter(|x| x.0 & Races::BEAST.0 != 0).fold((0, 0), |s, x| (s.0 + x.1, s.1 + x.2));
    let fodder = |i: usize| pl.fodder_queue.get(i).copied().unwrap_or(0) as i32;
    let owed = pl.owed.iter().fold([0; 2], |n, x| [n[0] + x.1.atk, n[1] + x.1.hp]);
    let time = due(NEXT_TURN[1]);
    let mut v = vec![
        *undead_atk, *undead_hp, beasts.0, beasts.1, *volumizer_atk, *volumizer_hp, *automatons_summoned, *baller_bonus, *growing_ooze_bonus,
        *spells_cast, *tavern_spells_cast, *battlecries_triggered, *deathrattles_triggered, *elementals_played, *golden_played,
        *cards_discarded, *magnetized, *tavern_tier_atk, *tavern_tier_hp, *tavern_elemental_atk, *tavern_elemental_hp, pl.tavern_turn_health,
        *spell_discount_next, pl.next_battlecry_discount, fodder(0), *refresh_atk, due(NEXT_TURN[0])[0],
    ];
    v.extend(LASTING.iter().map(|x| stacks(x)));
    v.push(pl.owed.len() as i32);
    for r in 0..Races::COUNT {
        let of = tavern_race.iter().filter(|x| x.0 >> r & 1 != 0).fold((0, 0), |s, x| (s.0 + x.1, s.1 + x.2));
        v.extend([of.0, of.1]);
    }
    v.extend([*spells_cast_turn, *tavern_spells_cast_turn, *minions_played_turn, *elementals_played_turn, *last_damage, *combat_cards, time[0]]);
    // What the whole Tavern and the Refreshes give, what is still to come, and what this turn has left.
    v.extend([*refresh_hp, fodder(1), fodder(2), time[1], time[2], due(WINNER)[3], owed[0], owed[1]]);
    v.extend([counter(KNOCKOFF), i32::from(counter(WISDOMBALL) == g.turn as i32), counter(BRANN), *battlecries_turn, *beaten as i32]);
    v.extend([*beetle_atk, *beetle_hp, *eternal_knight_deaths, *knight_bonus, pl.pending.len().saturating_sub(1) as i32]);
    v.extend(PRIZES.iter().map(|x| stacks(x)));
    v
}

/// Fills `out` (ALL_F numbers, zero) with what has grown for seat `p`.
pub fn observe(g: &Game, p: usize, out: &mut [f32]) {
    let (cards, rest) = out.split_at_mut(N_OWN * GROWN_F);
    let (mine, seen) = rest.split_at_mut(TALLY_F);
    let (powers, mine) = mine.split_at_mut(N_POWERS * POWER_F);
    let (counts, numbers) = mine.split_at_mut(COUNTS);
    let (mut own, pl) = (own(g, p), &g.players[p]);
    let counted = |c: CardId| pl.counters.iter().chain(&pl.turn_data).chain(&pl.levels).filter(|x| x.0 == c).map(|x| x.1).sum::<i32>();
    let held = [&pl.trinkets, &pl.rewards].into_iter().enumerate().flat_map(|(k, v)| v.iter().take(N_HELD).enumerate().map(move |(i, &c)| (k * N_HELD + i, c)));
    let held: Vec<(usize, CardId)> = held.collect();
    for (h, out) in pl.powers.iter().take(N_POWERS).zip(powers.chunks_exact_mut(POWER_F)) {
        let is = [h.counter + h.level, (h.memory.len() + h.values.len()) as i32, h.cooldown as i32, h.uses_turn as i32, counted(h.card)];
        out[2 * N_NUMBERS..].iter_mut().zip(is).for_each(|(x, v)| *x = (v as f32).clamp(-MOST, MOST));
    }
    for (h, out) in pl.hand.iter().take(N_HAND).zip(cards.chunks_exact_mut(GROWN_F).skip(N_BOARD)) {
        out[2 * N_NUMBERS + 2] = h.held_gold as f32;
        // What this spell alone gives more (Squirky), where a minion has what it gains each turn.
        if let Some(x) = pl.hand_spell_bonus.iter().find(|x| x.0 == h.hid) {
            (out[2 * N_NUMBERS], out[2 * N_NUMBERS + 1]) = ((x.1 as f32).min(MOST), (x.2 as f32).min(MOST));
        }
    }
    for &(i, h) in &held {
        let due = pl.scheduled.iter().filter(|s| s.script == h).map(|s| s.turns_left as i32).sum::<i32>();
        numbers[i * HELD_F + HELD_F - 1] = ((counted(h) + due) as f32).clamp(-MOST, MOST);
    }
    for (i, x) in &own {
        if let Some(m) = x.minion {
            waits(pl, g.turn, m, &mut cards[(i + 1) * GROWN_F - WAITS..(i + 1) * GROWN_F]);
        }
    }
    for (i, h) in pl.hand.iter().take(N_HAND).enumerate() {
        let on = &mut cards[(N_BOARD + i + 1) * GROWN_F - WAITS + 4];
        *on = if h.held && h.held_gold == 0 { -1.0 } else { *on + h.evolves as u8 as f32 };
    }
    let carries = |m: &Minion| !m.attached.is_empty() || db().get(m.card).mission || m.temp_kw.0 != 0;
    own.retain(|(_, x)| changes(x.card) || x.minion.is_some_and(carries));
    let held: Vec<(usize, CardId)> = held.into_iter().filter(|x| changes(x.1)).collect();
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
                read(c, on_card(h.card, 0), &mut powers[i * POWER_F..(i + 1) * POWER_F]);
            }
            for (i, h) in held {
                read(c, on_card(h, 0), &mut numbers[i * HELD_F..(i + 1) * HELD_F]);
            }
        });
    }
    let v = tally(g, p);
    assert_eq!(v.len(), COUNTS);
    counts.iter_mut().zip(v).for_each(|(x, v)| *x = (v as f32).clamp(-MOST, MOST));
    // The opponents in the order of the engine's observation.
    let (seen, theirs) = seen.split_at_mut(N_OPP);
    let theirs = &mut theirs[..N_OPP * THEIRS_F];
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
        let mut g = blank_game(&[], 1);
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
        assert_eq!(with("BG28_814e", 250, 186)[2 * N_NUMBERS..2 * N_NUMBERS + 4], [250.0, 186.0, 0.0, 0.0]);
        assert_eq!(with("BG37_311e", 93, 50)[2 * N_NUMBERS..2 * N_NUMBERS + 4], [93.0, 50.0, 0.0, 0.0]);
        // Ambitious Cannoneer: End your turn with this at 6 Attack or higher.
        let left = |n: i32| seen(json!({"tier": 5, "minions": [{"card": "BG37_314", "atk": 4, "hp": 9, "tier": 4, "data": [n, 0, 0, 0]}]})).1[2 * N_NUMBERS + 2];
        assert_eq!((left(1), left(0)), (1.0, 0.0));
    }

    #[test]
    fn what_leaves_with_the_turn_is_seen() {
        // Temple Keeper gave it Reborn and Taunt until next turn; the printed Taunt of the second one stays.
        let of = |card: &str| json!({"tier": 5, "minions": [{"card": card, "atk": 4, "hp": 9, "tier": 5, "ench": ["BG37_312e2", "BG37_312e3"], "kw": {"REBORN": 1, "TAUNT": 1}}]});
        assert_eq!(seen(of("BG26_146")).1[2 * N_NUMBERS + 3], 2.0);
        assert_eq!(seen(of("BG37_326")).1[2 * N_NUMBERS + 3], if db().get(db().id("BG37_326")).kw.has(hsbg_engine::types::Kw::TAUNT) { 1.0 } else { 2.0 });
    }

    #[test]
    fn what_a_spell_in_hand_gives_more_than_others_is_seen() {
        let (mut g, _) = seen(json!({"tier": 5}));
        g.with_recruit(0, |c| {
            c.add_to_hand(0, Item::Spell { card: db().id("BG28_897"), data: 0 });
        });
        let of = |g: &Game| {
            let mut f = vec![0.0; ALL_F];
            observe(g, 0, &mut f);
            f[N_BOARD * GROWN_F + 2 * N_NUMBERS..][..2].to_vec()
        };
        assert_eq!(of(&g), [0.0, 0.0]);
        let hid = g.players[0].hand[0].hid;
        g.with_recruit(0, |c| c.boost_hand_spell(0, hid, 3, 4));
        assert_eq!(of(&g), [3.0, 4.0]);
    }

    #[test]
    fn the_numbers_of_trinkets_and_rewards_are_seen() {
        let with = |n: i32| seen(json!({"tier": 5, "extras": ["BG28_Reward_509"], "extra_data": {"BG28_Reward_509": [n]}})).1;
        let at = N_OWN * GROWN_F + N_POWERS * POWER_F + COUNTS + N_HELD * HELD_F;
        assert_ne!(with(3)[at..at + 2 * N_NUMBERS], with(1)[at..at + 2 * N_NUMBERS]);
    }

    #[test]
    fn what_the_game_keeps_for_the_player_is_seen() {
        let (g, none) = seen(json!({"tier": 5}));
        assert_eq!(tally(&g, 0).len(), COUNTS);
        assert!(none.iter().all(|&x| x == 0.0));
        let tags = ["UNDEAD_ATK", "BEAST_HP", "4468", "AUTOMATONS", "BALLERS", "3088", "3873", "TAVERN3_ATK", "ELEMENTAL_HP", "SPELL_OFF",
                    "BATTLECRY_OFF", "TURN_TAVERN", "REFRESH_ATK", "BG34_Treasure_900", "BG28_884", "DEMON_TAVERN_ATK",
                    "430", "5088", "NUM_MINIONS_PLAYED_THIS_TURN", "ELEMENTALS_TURN", "COMBAT_CARDS", "TIME_ATK", "TIME_HP", "REFRESH_HP",
                    "BG34_Treasure_606", "BG30_802", "BG37_Giant_887", "BGS_Treasures_030", "3236", "BEETLE_HP", "KNIGHTS", "KNIGHT_BONUS",
                    "BGS_Treasures_022", "BGS_Treasures_033"];
        let mut places = std::collections::HashSet::new();
        for t in tags {
            let (_, f) = seen(json!({"tier": 5, "player": {t: 10}}));
            let at: Vec<usize> = f.iter().enumerate().filter(|(_, x)| **x != 0.0).map(|(i, _)| i).collect();
            assert!(at.iter().all(|i| (N_OWN * GROWN_F..N_OWN * GROWN_F + TALLY_F).contains(i)), "{t}");
            assert!(at.iter().filter(|i| places.insert(**i)).count() > 0, "{t} has no place of its own");
        }
    }

    #[test]
    fn what_waits_on_a_minion_is_seen() {
        // Winner's Bread: a won fight adds 4/6.
        let bread = json!({"tier": 5, "minions": [{"card": "BG26_146", "atk": 4, "hp": 9, "tier": 5, "ench": ["BG36_883e"], "ench_data": [4], "ench_data2": [6]}]});
        assert_eq!(seen(bread).1[GROWN_F - WAITS..GROWN_F], [4.0, 6.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]);
        // And how often a power was used this turn.
        let used = |n: u32| {
            let (mut g, _) = seen(json!({"tier": 5, "powers": ["TB_BaconShop_HP_068"]}));
            g.players[0].powers[0].uses_turn = n;
            let mut f = vec![0.0; ALL_F];
            observe(&g, 0, &mut f);
            f[N_OWN * GROWN_F + POWER_F - 2]
        };
        assert_eq!((used(0), used(2)), (0.0, 2.0));
    }
}
