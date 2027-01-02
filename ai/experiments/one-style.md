# Plays only one way

Leaning to Mechs: why, what was tried, and the little-bought cards.

## Plays only one way (2026-12-26)

The user reports: following the advice, several games are all Divine Shield Magnetic Mechs. Checking shows the network is like that; which guide the overlay picks has nothing to do with it.

- Playing on from 26 real openings, all 26 games with Mechs in the lobby end up playing Mechs. In the exam setting (`td9`, 4096 games, `fair`), 98% of the 2087 tables with Mechs end up playing Mechs, averaging 1.46; tables without Mechs average 1.78 and are mostly Dragons, Pirates or mixed.
- **It cannot play by following a guide**: on the same tables, given at the start a random guide that this table can play, the average drops from 1.61 to 3.51 (the bonus strength in the first row of the table below), and at the end it holds 20% of the core. Even a Mech guide costs 1.27 ± 0.09 places, Dragons 1.64, Pirates 1.84, Beasts and Undead 2.0, Murlocs 2.1, Quilboar 2.4, Elementals and Demons 2.5, Aberrations 3.2. So "Mechs are strongest" and "it has only practiced Mechs" cannot be told apart now: it has hardly played a game of any other way.
- Bonuses force it to buy, but then it does not know how to play what it bought. **Bonus strength** (win5, 1280 games per cell, core / level up / refresh / own tribe / refusing other tribes; first with the guide chosen at the start, second with it chosen only on turns 4–9; no guide is 1.65):

  | Strength | Placement | Mainly plays the guide's tribe | Core |
  | --- | --- | --- | --- |
  | 30 / 14 / 12 / 14 / 14 | 3.09, 2.69 | 0.77, 0.57 | 0.26, 0.25 |
  | 30 / 14 / 0 / 14 / 14 | 2.94, 2.56 | 0.74, 0.54 | 0.22, 0.20 |
  | 30 / 4 / 0 / 14 / 14 | 2.75, 2.43 | 0.75, 0.54 | 0.14, 0.14 |
  | 30 / 10 / 0 / 20 / 4 | 3.67, 2.97 | 0.92, 0.65 | 0.10, 0.10 |
  | 20 / 10 / 0 / 14 / 4 | 2.40, 2.12 | 0.57, 0.44 | 0.18, 0.17 |
  | 20 / 6 / 0 / 8 / 4 | 1.92, 1.78 | 0.38, 0.33 | 0.18, 0.18 |

  Refusing other tribes costs the most; the refresh bonus only loses: when the shop lacks the wanted card, refreshing overrides everything, and in a real game it spends 14 Gold on 17 refreshes without buying a single minion. The level-up bonus buys core (high-tier core only appears after leveling up). Looking only at "does the final board look like that board" misses this kind of error; strength must be measured together with placement and with choosing mid-game.
- **It is not Mechs that hold back leveling** (the user suspected: Mechs do not need high tiers, so it is stuck at a saddle point). In 2386 games `td9` played from turn 1: those ending on Mechs are at tier 3.65, 3.98, 4.05 on turns 7, 9, 11; those in lobbies without Mechs are at 3.46, 3.77, 3.85, lower in fact; all tribes stay around tier 4. Six ways of pushing it to level up alone were tried before, all with bad placements (see "Leveling up and the late game"). This is what a local optimum looks like: changing one step gains nothing; board, leveling and how to use them have to change together. Seats that follow a guide (whose come-together state says tier 6) change them together and reach tier 5 or higher by turn 14, so `guided` is also a try at this.

What was read:

- **AlphaStar** (Nature 2019, Fig. 3E): draw a build order and unit statistics from a human game, give them to the policy as a condition, and add a reward for doing likewise (each is on only 25% of the time). In a simplified setting Elo goes from 1400 to 1540; without human data it is only 149. The paper says this is to keep the ways of playing diverse, not just to learn faster. It does not compare what "condition" and "reward" are each worth.
- **PPO that follows instructions** (microRTS, 2610.11663): one network plays by 16 instructions, with another on top that picks the instruction. Against the strongest opponents the win rate goes from 0.61, 0.55, 0.01 to 0.93, 0.97, 0.34; each trained once. Its most important lesson: reaching the rate of compliance does not mean the instruction had an effect (what it would do anyway also counts), so compare the same position under a changed instruction. Our `own` has this flaw (Mech guides 1.0), so look at `core` and the placement per tribe as well.
- **AZdb** (chess, 2308.09175): one network with an ID, with rewards forcing different styles; picking the ID by opening is 50 Elo stronger than before; without picking, the single best is only 30 stronger.
- No paper was found that does this for Hearthstone Battlegrounds or auto battlers.

**Placement alone does not teach it to follow** (`guided`, rounds 416 to 576, compared with `td9` at the same number of rounds, 8192 games per cell):

| | `td9` | `guided` |
| --- | --- | --- |
| Chosen at the start: placement, `own`, `core` | 2.71, 0.63, 0.16 | 1.74, 0.32, 0.08 |
| Chosen mid-game: placement, `own`, `core` | 2.32, 0.47, 0.14 | 1.70, 0.29, 0.08 |
| Free choice `fair`, `hard` | 1.629, 2.715 | 1.637, 2.744 (worse by 0.008 ± 0.013, 0.029 ± 0.019) |
| Tables with Mechs ending on Mechs under free choice | 98% | 98% |

- With a guide chosen, what it learns is to override the bonus and play Mechs as before (at tables with a guide chosen and Mechs present, 96% still end on Mechs). The tier on turn 14 also falls back from 5.05 to 4.15. Placement improves by nearly one place, which is no use to the overlay's "play the chosen board": the player wants it followed. A bigger bonus only gets a harder counteraction.
- With a quarter of the seats following guides, free choice gets neither worse nor more diverse.
- **The cost of following** (old measure `Comp::like`: from turn 8 on, what fraction of the board is this comp, 1 being all core; sampled from the policy, about 1000 games): `td9` follows at 0.30, placing 3.33; `guided` follows at 0.17, placing 2.05. The reward's weight has to reach 2.8 for these two styles to break even; a well-played board is about 0.6, and at weight 2 what it scores above going around is worth 3 places. So `heed` uses 2, not the 1 first thought of.

**The cost of each guide** (`runs/byguide.txt`, the 23 in use, following it on the same set of tables paired against free choice, 130–710 games each):

- Given a random guide at the start, `td9` loses 0.7–2.1 places, most on Growth Undead and Attack Undead (1.9, 2.1), and only the two neutral ones cost almost nothing (0.1, 0.2; they have no own-tribe bonus, so the network most likely just plays its own way).
- Taking over real players' positions and picking the closest guide, most cost only 0.2–0.9 places, and the core gathered also rises to 0.1–0.5 (when given at the start, 0.06–0.33): most of the cost comes from a poorly timed choice, not from the guide itself.
- `guided` loses only 0–0.3 places on every guide, but its core is only 0.02–0.13 (0.22 and 0.37 for Mechs): it learned to go around, so its small loss does not show that a guide is good.
- **The cost has nothing to do with the guide's strength** (the user suspected: the guides are badly designed, hence the conflict with a smart network): across the 23 guides the rank correlation between cost and simulated strength is 0.10 (90% interval −0.32 to 0.49), and 0.35 when picking the closest guide (−0.12 to 0.73, 17 guides); nor with how hard it is to assemble (0.06, 0.11). The two strongest (Neutral Lightfang 98%, Scaling Dragons (Scaled Sovereign) 97%) still cost 0.2 and 0.9 places when followed. So mainly the network cannot play them; stronger guides will not solve it by themselves, it has to be taught.

**A reward of fixed weight is not enough** (`heed`, weight 2, same rounds): chosen at the start 1.93, `own` 0.42, `core` 0.13; chosen mid-game 1.84, 0.36, 0.12; `fair` 1.641, `hard` 2.761. Following degree 0.22 at 2.36, exactly between `td9` and `guided`.

**How well real players follow** (those of 2334 positions from turn 8 on, each scored against the closest guide, so biased high): 0.38 on turn 8, 0.50 on turn 10, 0.57 from turn 12 on; the core is 25% on turn 8 and nearly half from turn 12 on. The network reaches 0.30 on the bonus alone, and a fixed rule that plays randomly reaches 0.28 on the same bonus: that is not learned, it is pushed out.

**A weight that raises itself is not enough either** (`kept`, same rounds): the weight hits its cap of 10 around round 475, and the following degree only goes from 0.29 to 0.31, short of the target 0.35. What it learns is to gather the tribe: `own` 0.99 chosen at the start, 0.92 mid-game (`td9` 0.63, 0.47), `core` only 0.11, 0.13 (`td9` 0.16, 0.14), placement 4.60, 3.81 (`td9` 2.71, 2.32). Free choice also gets worse: `fair` 1.661, `unseen` 1.325, `hard` 2.810, `start` 3.932, all worse than `td9`. Two flaws: in the old measure gathering the own tribe also counts half, so it was changed to count core only (`Comp::kept`; picking a guide still uses the old measure `Comp::like`); and raising to the cap without reaching the target means it cannot build a complete board by itself, not that the reward is too small, and this is not tried further: giving real players' turn 5–10 positions the closest guide (8192 games per cell), the current network's core still only reaches 0.23–0.29, at a cost of 0.05–0.5 places.

Method (`heed`, `kept`): the following degree gets its own return, with its own value head and advantage, which times the weight is added to the placement advantage, so the value need not be relearned when the weight changes; the weight adjusts itself to a target (2610.11663's way: raise it when the success rate is below 0.8. It normalizes the two advantages separately, with a weight cap of 1; ours adds raw numbers, so the weight has to be several times larger to match). Free-choice seats still carry no guide, and one network is shared by both styles. Two questions to answer:

1. Does following a guide, and really having that board, improve placement clearly.
2. After the other tribes are practiced, does free choice still play Mechs 98% of the time (the exam's `leaning`). If placement is unchanged and it is still Mechs, Mechs really are strongest in this exam setting, and what has to change is the exam setting (whether opponents counter Divine Shield and Poisonous, see "The opponents have no type"), not the way of learning.

## Taking over the board a player has (2027-01-02)

The user reports: whatever board the player has, the advice now turns it into Mechs. Measured on real positions no network has trained on, in lobbies that have Mechs (main tribe: three minions of it and more than of any other).

**It does, far more than players do.**

- **Single steps** (`runs/pick.py`, `picknet.py`; 3197 decisions of 132 games where the main tribe is another and both a card of it and a Mech can be bought): players buy the Mech in 0.4 ± 0.1% and their own in 9.7 ± 0.9%; `zero-b` round 2104 in 1.8 ± 0.5% and 2.0 ± 0.4%, round 2880 in 2.1 ± 0.5% and 3.4 ± 0.6%.
- **Played to the end** (`runs/takeover.py`, `zero-b` round 2880, 51 positions of another tribe and 40 of none, 48 games; 16 times each, the same luck and `fair` opponents for every way; "no Mechs" neither buys nor chooses one while there is anything else):

  | Taken over on turn | Ends as Mechs | Real players | Place | Worse by with no Mechs | And then without any main tribe |
  | --- | --- | --- | --- | --- | --- |
  | another tribe, 6 (9 positions) | 0.90 ± 0.03 | 0.14 (turns 5–6) | 2.06 | 1.54 ± 0.46 | 0.68 |
  | another tribe, 8 (21) | 0.58 ± 0.06 | 0.11 (turns 7–8) | 2.71 | 0.46 ± 0.14 | 0.57 |
  | another tribe, 10 (21) | 0.00 | 0.02 (turns 9–10) | 3.16 | 0.09 ± 0.02 | 0.22 |
  | no tribe yet, 6 (28) | 0.92 ± 0.03 | 0.51 | 2.15 | 1.56 ± 0.18 | 0.63 |

  A mild push does nothing: 3 less on the score of every Mech leaves as many games Mechs.
- **So for this network the pivot is right, and that says little about the boards**: kept from Mechs it does not build the player's tribe, it ends with no tribe at all. These prices are the most that staying can cost, not what it has to. In lobbies with Mechs it has hardly ever played anything else, so its judgement that the rest is worse is a judgement of its own play.
- Players' own share of Mechs is swollen by the overlay itself: those positions are of people who use it.

**What was read** (notes: `runs/research_notes/2027-01 接手与架构/`, this machine): no paper has one network go on with a stranger's half-built plan at no cost in a competitive game with much luck. What bears on it:

- A bonus for obeying gets overridden or gamed (ours: `guided`, `heed`, `kept`); two commands that met their quota had changed nothing (microRTS, 2610.11663). Following can only be measured in paired games from one position.
- **Hindsight labels** (teach "this is how one gets to the board reached four turns later") teach reaching a board, not placing well (2206.03378), and the boards reached were partly reached by luck: in 2048, 0.57 against 0.81 once luck is taken out (2205.15967). Not done.
- **A plan token inside the network**: on the game's own reward alone the hierarchy "does not outperform flat agents" (NetHack, 2509.00338). Not done.
- **Being as close to the human as possible unless clearly worse** is what helped real people in shared control (1802.01744, 12 people). So the overlay should go on with the board unless the pivot is worth more than a limit, and say what each costs. That needs values that are right for both.

**The design: staying is a rule of the seat's game, not a wish** (`--closed`, branch `closed`, `Arena.set_closed`). Some of the network's seats may take no more of some cards: they cannot buy or choose them, and the input says which. The reward is placement as ever. What is closed goes **by the card, not by the tribe** (asked for by the user). What differs from what failed:

- `guided`, `heed`, `kept` paid for following, so that the network learnt to earn the pay and go its way; here there is nothing to get around.
- `practise` did not tell the network what it was made to do, so that its values went wrong; here policy and value both see it.
- `nomech` and `shade` took Mechs out of whole lobbies; here they are in the lobby, in the pool and in the opponents' hands.

One network then gives V(position, cards closed) for both ways, and the difference is the price the overlay can show. The network still knows nothing of guides: what is closed comes from the board alone.

**Which cards go with a board** (`tcai.goes`, learnt from the 2,672 seats of the lobbies trained on): how much oftener a card comes, three turns later or more, to who has another on the board than to anybody at that stage; averaged over the board. 0 is as often as chance. Below a number drawn for every seat (−0.3 to 0.1) a card is closed for the rest of the game; of the seats from turn 1 half have what does not go with a late board a real player had, half have up to 70% of the lobby's cards closed at random. On held-out players, 618 boards of turns 5–9:

| What is closed | Of the lobby's minions | Of the player's last board, still open | Of the Mechs, to boards of another tribe |
| --- | --- | --- | --- |
| types it has fewer than two of | 57% | 0.82 | 1.00 |
| cards that stand together with its own less than by chance, the same share | 57% | about 0.80 | 0.93 |
| **cards that come later to others, under −0.15** | 57% | **0.88** | 0.92 |
| the same, under 0 | 68% | 0.78 | 0.98 |

Cards that only *stand together* are the wrong measure: the late cards of a build seldom share a board with its first ones, so it closed what the player was going to need.

**What staying costs round 2880 of `zero-b`**, which has never practised it (`runs/takeover.py`, 204 positions of 74 games of turns 6–9 in lobbies with Mechs, 4 times each, the same luck; "goes with": how well the last board goes with the one taken over, by the same table):

| | Place | Worse than free | Ends as Mechs | Goes with |
| --- | --- | --- | --- | --- |
| another tribe begun (110), free | 2.46 ± 0.13 | | 0.57 | −0.02 |
| **closed by card, under −0.15** | 3.30 ± 0.14 | **0.84 ± 0.10** | 0.32 | 0.25 |
| closed by card, under 0 | 3.78 ± 0.17 | 1.32 ± 0.12 | 0.26 | 0.31 |
| closed by type | 3.39 ± 0.17 | 0.93 ± 0.13 | 0.25 | 0.23 |
| no tribe begun (94), free | 2.30 ± 0.13 | | 0.83 | 0.12 |
| **closed by card, under −0.15** | 3.08 ± 0.16 | **0.78 ± 0.10** | 0.73 | 0.21 |
| closed by type | 3.52 ± 0.20 | 1.22 ± 0.14 | 0.59 | 0.17 |

- By the card staying is cheaper than by the type and the board ends at least as near to the one begun. So −0.15 is what the exam and the overlay go by.
- By turn, another tribe begun: 1.02 ± 0.29 on turn 6, 0.85, 1.03, 0.55 ± 0.12 on turn 9. Players themselves came 3.52nd from these positions, against other opponents.
- Some Mechs stay open to most boards, because players of other tribes do use them, and this network makes three of them into its main tribe whenever it can. That is no fault of the rule: how near the board stays is told by "goes with", not by the tribe.

## The little-bought cards (2026-12-27)

The user suspects: cards used little in training are hard to learn. **Half right: what is missing is not seeing them but how to use them after buying and collecting several.** All measures are in `runs/rare*.py`, network `td9`; the real games are all 142 games, 19319 decisions with something affordable.

- **Buying is extremely concentrated**: in the 128 games it played itself (the other 7 seats are real recordings, sampled from the policy), of the 173 minions appearing more than 20 times, 12 take half of the purchases and 43 take 90%; 104 are bought less than once per 100 sightings, and the least-bought half takes only 0.7%. Of the 92 that real players bought more than 10 times in the same positions, `td9` buys 41 at less than a fifth of the real players' rate, `long-b` 32: Titus Rivendare is bought 40 times by real players and 0 times by both networks; Brann Bronzebeard 23 times against 0.7 and 0.6.
- **Tier 1–4 cards are not unseen**: the least-bought fifth appears about as often as the most-bought (10 thousand and 20 thousand times). With the ID hidden and only the text left, the network wants to buy more (the two least-bought fifths 0.45% → 1.2%, 0.33% → 1.6%): what it learned is "not this one", not nothing. The length of the ID vector has little to do with how often a card is bought or seen (rank correlation 0.05, −0.24), so changing the optimizer or taking bigger steps on rare cards does not treat this flaw.
- **Tier 5–7 cards really are unseen**: playing from turn 1, each tier 5 minion appears 0.14 times per game (once is one decision that can afford it), tier 6 0.03 times, tier 7 never; for real players tier 5 is 1.5 times and tier 6 0.9 times, and tier 7 almost never either. Of the guides' 55 core cards, 24 appear 20 times or more. In training only the half of the seats that take over real players' turn 5–10 positions see them.
- **The value estimate is no worse**: when the board is swapped to cards it does not buy, the surprise in final placement is −0.06 ± 0.17 larger (with the turn's effect removed, error computed per game), with no underestimate either (the real placement is 0.35 ± 0.34 worse than predicted). The flaw is in the policy, not the value network.
- **What it has not learned is "collecting together"** (`runs/rare_chain.py`: in real positions where a card of some guide is offered, count how many of the same guide are already in hand and on board; errors per game):

  | Already have | Cards it does not buy: real players, `td9`, `long-l` | Cards it often buys: real players, `td9`, `long-l` |
  | --- | --- | --- |
  | 0 | 0.016, 0.022, 0.021 (± 0.002) | 0.020, 0.048, 0.050 (± 0.006) |
  | 1 | 0.042, 0.029, 0.025 (± 0.005) | 0.030, 0.051, 0.053 (± 0.010) |
  | 2 or more | **0.113, 0.037, 0.036** (± 0.010) | 0.083, 0.050, 0.066 (± 0.016) |

  Once real players have two, they want the third 7 times as much as before, the network only 1.7 times.
- **More training does not make up for it**: `long-s` from round 320 to round 700 (200 million decisions), on the "2 or more" row, the cards it often buys go from 0.063 to 0.084, nearly catching real players; the cards it does not buy go from 0.048 to 0.041, not moving.
- **Its preferences are not all wrong either**: after turn 9, the least-bought half of the cards makes up 13% ± 2% of first-place boards and 26% ± 4% of seventh-place boards. These cards are indeed a bit weaker on average, and winners use them too.
- **Mostly given up for nothing** (`runs/rare_worth.py`, about 2000 positions on turns 3–11, same luck, the network plays everything afterwards, two batches of seeds): forcing it to buy a card it hardly ever buys costs 0.069 ± 0.014 places; forcing it to buy one it often buys but does not want now costs 0.041 ± 0.017. The difference 0.03 ± 0.02 cannot be told apart. This batch is almost all tier 1–3 cards; taking over from real players' turn 5–10 positions, `long-l` loses 0.014 ± 0.031 on cards it does not buy and 0.024 ± 0.038 on cards it often buys. So practicing these cards costs little, and that is also why nothing pushes it back: the gain of buying one is so small it drowns in luck, and only shows with several together.

**Similar AIs do this too; what the literature says** (all read in the original):

- **SpireZero** (Slay the Spire 2, 2611.37737) measures it most clearly: cards that are useful only with several partners are almost never taken, and another AI with a different network, input and search ignores the same ones; after one card is nerfed, interest halves within 35 million decisions, and after it is restored it takes 400–500 million decisions to get back to half, more than 10 times slower. **It is curable**: in half of the training games it is forced to take a family of cards on sight, **the forced steps do not count in the policy gradient**, and it then starts taking them by itself in other games, in order of dependency (first those useful alone, then those that rely on them). It does not report whether the win rate rises as a result.
- **Being able to use them is not being stronger**: SpireNet (2612.14299) practices combat for a set of little-used cards; combat win rate rises 6.8 points, full runs only 0.9 ± 2.9; pushing it to take more, usage goes from 0.65% to 33% and win rate +0.6 (interval includes 0), and pushing harder loses 12.6 points. AlphaDefect (2611.31076) forces a certain deck and is 6–12 points worse; training on human positions biased to cards it rarely takes makes play more diverse, with no significant change in strength.
- **Allocating practice by learning progress or by where it loses** (dynamic targets): useful for robot walking (2601.17428); in the best-controlled trial in Slay the Spire 2 (2611.12088, two characters with 3 seeds each, 18 training runs), one character's win rate goes 6.97% → 10.55%, the other shows no difference; even allocation equals no allocation.
- **Changing the gradient**: multiplying the advantage by "surprise" before deciding whether to learn (2605.11908) is shown on bandits to escape "chosen less, so chosen even less", has a counterexample with shared parameters, and was tried only on handwritten-digit bandits; it is a close relative of `--doubt`, which had no effect here. It also has to draw the action first to have anything to learn.
- **Muon** (an optimizer fairer to rare classes, 2509.26030): the evidence is all in learning with known answers. AlphaDefect uses it from the start for several characters without a separate comparison; another character switched halfway and lost 5 points of training win rate, then switched back. As measured above, the IDs show no sign of failing to learn. Not tried: this means moving the ID vectors to it as well; the hidden-layer matrices have been learning with Muon since 12-22 (`ppo.optimizers`).

**Method: practice cards by whole family** (`--practise 0.3`, the arena's `set_practice`). 30% of the seats get one family of cards each game: 20 guides plus 149 boards of real top-four players after turn 7, covering 211 of the 252 minions. Buy on sight, pick on Discover (up to three), and no selling it while there is something else on board to sell; **the network does not know it is practicing, and the forced steps get advantage 0**, staying out of the policy gradient, while other actions learn as usual. This is where it differs from `guided`, `heed` and `kept`: in those three the bonus stayed in the gradient, and what it learned was to override the bonus.

- **The target shifts with how much is learned**: each round, purchases in free choice are counted, and the farther a family is from the real players' average (3 purchases per 100 sightings), the more likely it is drawn; once the network buys it by itself, it gives way. Seats that take over real positions practice first the families already on board (each card there quadruples the chance), so tiers 5–7 also get practiced.
- **How to judge** (written down beforehand): start from `runs/start-s.pt`, other parameters as `long-s`, compare with its checkpoint at the same round, first look at round 320.
  1. In the table above, "2 or more, cards it does not buy" at 0.07 or higher counts as learning the synergy; less than 0.015 above `long-s` at the same round (0.048 at round 320) counts as useless, stop.
  2. `fair`, `hard` no worse by 0.03 (8192 games each). Going by similar AIs' results, **better placement is not expected**; what is wanted is more lines it can play: `guided`, `midway` placement and `core`, and the exam with IDs hidden.
  3. If item 1 is met and item 2 is not broken, train to 960 rounds and run a big exam against `long-s`.
- **Result: useless, and the opposite** (2026-12-28, round 320, 170 million decisions; exams 8192 games each, standard error of differences 0.010–0.021). Items 1 and 2 both fail; it stops here.

  | | `long-s` round 320 | `practise` round 320 |
  | --- | --- | --- |
  | 2 or more, cards it does not buy (real players 0.106) | 0.048 ± 0.009 | **0.015 ± 0.004** |
  | 2 or more, cards it often buys (real players 0.093) | 0.063 ± 0.015 | 0.036 ± 0.010 |
  | `fair`, `unseen`, `hard`, `start` | 1.552, 1.210, 2.604, 3.828 | 1.598, 1.268, 2.717, 3.861 |
  | IDs hidden: `fair`, `hard`, `start` | 1.650, 2.798, 3.904 | 1.728, 2.918, 3.979 |
  | `guided` placement (`own`, `core`) | 2.679 (0.60, 0.15) | 2.036 (0.52, 0.19) |
  | `midway` placement (`own`, `core`) | 2.300 (0.47, 0.14) | 1.887 (0.40, 0.18) |

  - Minions bought less than once per 100 sightings go from 127 (round 40) to 151: the longer it trains, the less it buys them under free choice.
  - Most likely the value estimate led it astray: it does not know this seat may not sell, so the more of a family in hand, the higher it overestimates, and endings always fall short of the estimate; what it would then buy willingly also looks like a loss (measured 0.12, 0.13 places at round 60, see "How to measure" below), and while the forced steps stay out of the gradient, these do not. Not verified separately. SpireZero's method has no "no selling".
  - `guided` and `midway` placements improve by 0.64 and 0.41, much more than the difference between two trainings with the same parameters (0.17, 0.12), so it is real; but it is most likely going around the guide again: `own` is lower, and playing Mechs goes from 72% and 84% to 83% and 92%. `core` is only 0.04 higher.
- **The next one registered, which did not pass the check before training and is not trained**: let the forced steps learn too, by the sign of the advantage (now 0).
  - Why this might be needed: practice seats are forced to buy whenever they see the same family, and those actions do not enter the policy; what can teach it "I want the third" is only the occasional purchase by a free seat, which buys only 1–3 times in 100. The policy gradient carries the action's own probability, and the smaller the probability, the slower the learning; NeuRD (1906.00190) removes this probability, keeps up when the opponent changes, and beats policy gradient on three small poker games. The forced step does not depend on a draw, and learning it directly by its advantage amounts to removing the probability.
  - Unlike `--stray`: that is one random side step with everything after as usual, which cannot assemble a synergy, and was useless over 160 rounds; here the later cards get bought too, and the advantage includes the synergy's value.
  - Risk: forced buying costs 0.07 places on average, so most of the time it would still learn "don't buy"; what to look at is whether the advantage is positive when two or more are already held. Measure this before training; if not positive, do not train.
  - How to measure: the change in value estimate cannot be used. The estimate does not know this seat is practicing cards and may not sell, and the more of the family in hand, the more it overestimates: at round 60, with two or with three or more in hand, forced buys lose 0.11 and 0.17 places, but willing buys also lose 0.12 and 0.13 (`runs/rare_gain.py`, 246 tables, 1006 forced and 4581 willing; no player pacing was given that time, so the network leveled slowly). So play each line out to the end with the same luck (`HELD=2 runs/rare_worth.py`), about 1000 positions each for `long-l` and the card-practicing network. **Train only if buying is better by 0.05 places or more on average, beyond two standard errors**.
  - **The measurement shows no gain** (2026-12-28, two or more of the same family already held, the network plays on by itself, half from turn 1 and half taking over real players' positions): `long-l`, 2215 positions, buying is worse by 0.029 ± 0.017 places; the card-practicing network, 1935 positions, worse by 0.040 ± 0.017. That is more than four standard errors from "better by 0.05", and learning from this advantage would only teach "don't buy".
- **Taken together**: the little-bought cards are not learned, and not because of too little practice or too small a gradient, but because **the current network gets no payoff even with the whole set bought**, so there is nothing to learn. Real players want the third card because they will use it afterwards (positioning, triggers, trading). To try again, "playing well once the set is bought" has to hold first: the measure is, with the same luck, to replace the following turns with play that can use them (search, or following what real players did next); only if having the set beats not buying by 0.05 places or more is it worth teaching it to buy.
