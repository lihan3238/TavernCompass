# The program's bonuses to the network, and engine bugs

## Bonuses to the network (`sim/src/tactics.rs`)

Facts that the network cannot see and that can be computed exactly are turned into bonuses added to the policy, and learning pushes down the wrong ones. Each was measured on real positions and in the arena (J, 4 batches of seeds of 1024 games each, ± 0.03–0.04; below is the change in place, whole games and games taken over; negative is better).

| Bonus | Result | Verdict |
| --- | --- | --- |
| Whom to buff (`target`) | −0.039, −0.048. In 69 undecided fights from real games, picking by it wins 3.3 ± 1.4 points more often than the player's own pick | Adopted |
| Also net Gold earned (`gold`), sell the weakest first with a full hand (`hand`), keep free refreshes (`save`) | −0.051, −0.026 | Scaffold only, see below |
| How much to listen to `target`, how many trial fights, how far to scale a buff up relative to the stats of the whole board (for the overlay, 2026-12-26). On 380 unused real positions, a buff worth 4% of the board's stats was tried on every target, and the boards actually met that turn and the two after decide which is worth most | Win rate lost by choosing wrong: 6.0 points when picking at random; 4.4 with weight 100, 15 fights, scaled up to a quarter; 3.6 with weight 1000, 120 fights, scaled up to 12% (better by 0.9 ± 0.3). With the trinket "double the two lowest-Attack" 6.7 → 3.8 (better by 2.8 ± 0.4): scaled up too far, the lowest is no longer the lowest. Costs 8 ms more | Adopted in the overlay; training and exams still use the old values (8 times the fights is too slow), and the effect on place is not measured |
| Fewer trial fights for `target` (`ORDER` in `tactics.rs`, 2026-12-26). Each target fights 9 times first, and the top three go on to 15; the opponent's strength is searched in 4 steps starting from the ratio of the two sides' stats, no longer 9 steps from nothing | 1778 positions, compared with the result of 64 fights each: cost of choosing wrong 0.0070 → 0.0078 (0.050 at random), time down by a third. 6 fights first and then keeping three is 0.0094, over 40% less time; not searching the strength at all is 0.013 | Adopted; the overlay's fight count raised to 12 times, with time and accuracy unchanged |
| Holmes's guess of a minion (`guess`, the Murloc Holmes hero power and Timewarped Holmes): add 30 to the one that was seen on the next opponent | When only one of the two has been seen, it is the right one: 99% at 1 turn apart, 97% at 7 turns apart (2281 real boards). In 5 cases from real games the old advice was right 2 times, with the bonus 4 times; in the other one neither had been seen | Adopted |
| Rock Master Voone (every 3 turns, at end of turn, copies the leftmost card in hand): do not play the last card in hand on the turn it triggers | Taking over from real positions of turns 5–9, about 1800 games a side: difference 0.03 ± 0.06. The network in use cannot see how many turns are left; those that can (seen416, seen832) do not play differently either | Not added |
| Speed up by turning `target` off (`--tactics '{"target": 0}'`, 128 rounds) | A round goes from 32 → 21 seconds, but the network does not learn it by itself: `fair` worse by 0.025 ± 0.016, `giant` 0.060 ± 0.022, `start` 0.062 ± 0.026 | Does not work; try again once growth is visible |
| Selling the small minions that carry the fight (`hold`, 2026-12-27): when about to sell, trial-fight the board without each card against opponents seen, and subtract points from a card whose stats are below the board average, that sells for only the normal Gold, and whose loss costs much more than that of the least important card. It started from the first game `long-b` played alongside a player: with a board full of Deathrattles it told them 9 times in the last two turns to sell Titus Rivendare; in that fight keeping him wins 93%, without him 0 (the opponent's strength happened to fall right in between; against an ordinary opponent he is worth 0.16, out of 1) | All 9 changed to something else, but place did not change: `start` better by 0.0005 ± 0.007, `hard` worse by 0.006 ± 0.009, and the same at three times the force (0.004 ± 0.008, −0.003 ± 0.010; 8192 games each, 12–24% of games ended differently). Of 421 positions in 120 real games where it said "sell", it changes 9, and agreement with the real players goes from 84 to 82. Without looking at stats or caring about "good to sell" cards, 18 of the 31 changed were Timewarped Sr. Scouts bought to be sold | Does not work; the code is in Git history (`45775aa`) |
| Value Gold bought with health twice as much (weight 16 vs. 8) | Of 45 purchases by real players it also buys 38, but in the arena it is no better than 8 | Stay at 8 |
| Pick the 2-cost first in a Timewarp | Real players pick the 2-cost first 72% of the time; forcing it is worse by 0.221 and 0.070 | Does not work |
| Sell a minion to level up when two Gold short; with a full board, replace the smallest | Did not make it sell more correctly; after replacing, win rate −0.9 points | Does not work |
| Give keyword buffs first to minions that lack the keyword | Win rate −0.5 ± 0.6 points (15 cases) | No harm visible; not added |
| Automatic positioning before combat | 85 undecided real fights: without knowing the real opponent, no arrangement beats the player's own; only knowing it gains 3.8 points | Does not work |

### Into the program, or left to learning (asked for by the user, 2027-01-02)

Cause: the public version still recommended playing Them Apples (minions in the tavern get +1/+2) after the Gold was spent, a pure waste. The user: this kind of behavior should be learned, not handled by the program.

**The dividing line**: facts that can be computed exactly and that the network has no way to know go into the program (engine rules, win rates from trial fights, what the next opponent has carried), best as inputs; **trade-offs such as buying and selling, leveling up, refreshing and keeping cards belong to the network, and no rule is added when it is seen playing them wrong**: first check whether it is undertrained, cannot see, or loses nothing by doing so given how it plays on.

- **Them Apples is undertraining**: in 578 games, over the 489 positions with it in hand and not enough Gold to buy anything, `zero-b` at rounds 960, 1440 and 1920 recommends playing it 25, 4 and 0 times (the advice uses time-limited search, so a rerun can differ by one). Nobody taught it; the same recipe just went on training. The case that started this was `long-b` round 960, shipped in the public version then: 51 times, 47 of them gaining nothing. Replaying the user's game (public version, Mac): with no Gold, `long-b` recommends playing it all seven times, `zero-b` round 1920 twice, both on turns 6 and 7 when nearly out, so it is not completely fixed.
- **Search Through Time (Discover a minion of the current tier) and Enchanted Lasso (steal a random card in the tavern) are not saved by real players either**: of 309 and 307 copies played, 4% each were held for more than one turn, 2% and 6% in top-two games. `zero-b` round 1920 does something else before playing it more often than `long-b` does.
- **Flighty Scout (can also fight from the hand) is often kept by real players**: of 141 times it was still in hand at end of turn, `long-b` round 960 recommends playing it 69 times, `zero-b` round 1920 95 times. With room on the board, playing it and keeping it are equally strong; the difference is one more body when the board is full later. What keeping it is worth is being measured (`holdcard`, see "Being tried").
- **The five trade-offs the program had** (`lobbies.SCAFFOLD`: leveling up, refreshing, net Gold earned, sell first with a full hand, keep free refreshes) **are worth less the longer a network has learned, and nothing in the end**. Each network had learned with them; examined without (`fair` and `hard`, `--kin`, 2048 games each, seeds 32, 33, paired; places worse without them):

  | Network | Rounds | `fair` | `hard` | Average |
  | --- | --- | --- | --- | --- |
  | `control-1` | 160 | 0.302 | 0.232 | 0.267 ± 0.028 |
  | `zero` | 960 | 0.093 | 0.075 | 0.084 ± 0.029 |
  | `zero` | 1920 | 0.031 | 0.066 | 0.049 ± 0.028 |
  | `zero-b` | 960 | 0.056 | 0.032 | 0.044 ± 0.029 |
  | `zero-b` | 1920 | −0.011 | −0.025 | −0.018 ± 0.028 |

  From real positions, `zero-b` at round 1920 does as well without them too: `start` 0.068 ± 0.037 better, `taken` 0.059 ± 0.031 worse.

  The bar was: less than 0.05 worse at round 1920 of `zero-b`, and they go. So they are out of the overlay and of every exam, and the lines already trained go on without them. They stay as a scaffold for training from nothing (`ppo --wean FIRST LAST`), where they help: without them from scratch (`own`) is 0.22 places worse after 160 rounds.

**What others do** (originals read):

- **OpenAI Five** (1912.06680, appendices B, F.1): at the start many actions are scripted and are handed to the model one by one, "each one handed over raises the ceiling a little", at the price of the risk of learning and exploration. Handing over buyback all at once, the model was first worse than the script and dragged the whole way of playing down; phasing it in from 0% of games slowly to 100% was fine, backing off and slowing down if the score dropped. They think the remaining scripts should be handed over too, but those were already strong enough and it was not done.
- **SpireZero** (2611.37737, Slay the Spire 2): no handwritten game knowledge, reward almost only win or loss; trained to billions of decisions, it priced health, gold and potions by itself, the price of potions rising by more than half from act 1 to act 3; removing the small rewards for climbing floors and beating bosses and training nearly another billion decisions left it just as strong. What it cannot learn are cards that are useful only with partners: that is the first step bringing no gain, not a lack of far sight. Our `zero-b` round 1920 is 1 billion decisions, theirs 1.7–7.1 billion.
- **Generals.io** (2606.23348): handmade rewards speed up the early phase, 150 Elo ahead at 24 hours, 90 left at 48 hours (4 seeds); the final superhuman version uses only win or loss.
- **Leading first and then slowly letting go** is the common practice: JSRL (2204.02372), HuRL (2106.02757; without letting go a bias remains), Action Guidance (2010.03956; better than keeping the handmade reward throughout on two of three tasks).

**What it gains**: nothing in places so far (ours were preferences added to the scores, which a network learns to cancel). But no patch makes them wrong, and the way of playing can go where it finds on its own.

## Training led astray by engine bugs

The network exploits holes in the simulation, so check the engine before blaming training. These are all fixed:

- **What only real positions showed** (found by `tcai.aligned`, 2027-01-02, with every check of the rules passing): each Tavern spell with the number its text shows (input 10, always 0 in the arena: first choices changed in 3.6% of the decisions with such a spell, two decisions in three); Timewarped Hardlight without its Divine Shield; Scarlet Survivor without its shield in the Tavern; its and the Treasure Parrot's Mission as if not begun; a Putricide Creation of Tier 0. With the spells' numbers gone it came out that what Squirky adds to one spell in hand was seen nowhere; it is now, by the same two numbers in both.
- **Random Tavern spells** (given or cast) included those the client keeps out of them (`no_random`: Robust Evolution, the Bounties, the Invocations, Dragonstorm, 33 of the pool's 78): in 1,500 logged ones there was none. Every engine until 2027-01-02 had it, so what Wandering Willbreaker, Ignition Specialist and the like are worth was learned wrong.
- **What Tumultuous Growth casts on its minion** was not heard by a Surging Sanctifier or a Gatekeeper Amalgam there (15 of 274 plays gave more than the engine could; 2 now).
- **Timewarp gave too much**: it guaranteed two minions of the tribe with the most minions on board, while 130 real cases guarantee only one, and only with enough of them. 34% of the network's boards on turn 9 had Timewarped Interpreter, against 5 of 1541 real boards.
- **Growth lost**: Dragonstorm and Unholy Ritual counted once however many times they were cast; end-of-turn growth was dropped when moving a position. From turn 13 the stats gained per step were only 54% of the log's, 92% after the fix.
- "5 left" read as fully charged; Deathrattles that had been given away did not summon; 9 cards in the pool, the number of Bounties, the tier cap of three Discover cards, stacking Battlecry discounts.
- **Totals cut short** (2026-12-25 21:48 to the next day): a few running totals were added for the player without changing the length constant, and the last tribe's tavern bonuses did not reach the network; the assertion that checks it does not run in release builds. No training used those builds. The length is now computed from the list, and the assertion is always on.
- **Timewarped Holmes** drew three cards from the opponent's board, so almost any choice was right; the real one shows two, one right and one they do not have.
- **Easterly Winds** (after a refresh, +10/+10 to the tavern's minions) was not counted into "how much a refresh adds" in the arena but was in real games: the two disagreed in 10% of positions.
- The limit of 40 steps a turn was too low: from turn 9 half of real players' turns exceed it. Now 100.
- **First strike counted too early, and Deities stood in the wrong place** (2026-12-26): who attacks first was settled before the "Start of Combat" summons (32 wrong out of 1263 real fights), and an awakened Deity was always placed rightmost. Training and exams before `near` carry this; few games are affected, and the baselines are re-examined together when the arena is changed.
- The engine's early game is not inflated: from the same real openings, playing one turn with the real shop and with the engine's drawn shop gives the same stats.

How to check: compare the network's turn 9 and 12 boards with real ones (`take_marks` against `lobbies.met_boards`), and check the text and logs for each card that is far off; run `tools/enginecheck.py` and `tools/offercheck.py` against real games.
