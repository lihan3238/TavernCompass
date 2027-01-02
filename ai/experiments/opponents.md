# Opponents, training tables and the exam setting

## Opponents and training tables

| What was tried | Result | Verdict |
| --- | --- | --- |
| Lobbies of the network only (l11) | Went astray: still tier 2.9 on turn 10, winners' boards all tier 1–3 cards that real late games do not have; with 4 engine bots beside it the same network rose to tier 4.9 | No effect; it can only take half |
| Add engine bots at the table (l12) | Stronger than the start (against l1 3.52 → 3.30) | Later replaced by real-player seats |
| All 7 opponents real recordings (B, 48 rounds) | Against held-out players with doubled late game 2.58 → 2.41 ± 0.06, value accuracy worse (correlation 0.44 → 0.35) | Real-player seats adopted |
| B plus late stats times 1–3 (C), plus leveling at real players' pace first in half the games (D) | 2.49, 2.50, neither better than B | No effect |
| After a recording ends, continue growing from another real player's board (K, 72 rounds) | Only 23% recordings left on turn 14, opponents' median stats 659 against real 3781; 3058 after continuing. Network 2.57 → 2.47, leveling falls as before | Superseded by calibration |
| 30% of opponents hold the strongest 10% of boards from turn 8 on (N, 48 rounds) | Against super boards 2.54 to 2.55 ± 0.05 | No effect |
| Draw the boards as actually met, uncalibrated (`--met`, p4) | Too hard: those alive late are strong to begin with, which amounts to selecting twice. Median stats of opponents alive on turn 13 6249, real 2524; the network stops at safely taking 2nd or 3rd | Void; J through W were all trained on tables too hard |
| **Calibrate to the strength actually met** (`lobbies.met`, `tcai.calibrate`) | Average rank of living opponents among real boards is 0.49–0.51 on turns 3–14. The player's own 62 boards put in place 5.30 ± 0.32, real 4.37, so it is not too lenient | Adopted |
| 7 calibrated seats, no self-play (f2) | 0.105 ± 0.017 better than J, flat after about 50 million decisions | See next |
| **Half sharing the table with itself, half with calibrated seats** (mix1; half each by table, actually 30% and 70% by games learned from) | Another 0.06 better from f2 at round 160 (engine rules changed twice in between, so not all of it can be credited) | Adopted |
| **No opponent to memorize** (`--players 2000 --vary 0.15`, asked for by the user): real-player seats go from 400 to 2000, attack and health vary by 15%. Before, turn 13 had only 30 different boards, now 2000, average strength unchanged (1–3% difference) | 160 rounds from mix1 round 416, against `seen416r` without it: `unseen` 1.534 → 1.510, `fair` 1.845 → 1.831, `start` 3.679 → 3.648, `giant` 3.153 → 3.159 (± 0.014–0.026) | Adopted, default |
| **Half the seats play on from real players' turn 5–10 positions** (`--starts`) | Playing on from held-out real positions: 48 rounds 3.24 → 2.93; J without it is 2.95 after 96 rounds | Adopted |
| Mix half a guide's core into taken-over positions (M, 72 rounds; p2) | Playing on from half a set 2.79 against 2.74 ± 0.08, following the guide 2.22 against 2.15 | No effect |
| Practice the late game specifically (`--starts-turns 8 12`, from mix1 round 416, 64 rounds) | The three settings differ by 0.003–0.024 ± 0.016–0.025, stats per turn the same too | Retry later: once growth is visible |

### The opponents have no type (2026-12-26)

`lobbies.met` draws another real board of similar strength each turn, so the made-up opponents are coherent only in strength. Using the real sample (2334 boards, 819 people), compare the same person across two turns:

| Turns 11–14, looking again 1–3 turns later | Minions still there | Growth per turn | Got weaker |
| --- | --- | --- | --- |
| Opponents actually met (14–20 pairs) | 73–82% | 1.30–1.33 times | 0% |
| The sample's players themselves (47–114 pairs) | 78–86% | 1.49–1.59 times | 2–4% |
| Made up | 4–9% | 1.04–1.21 times | 39–42% |

- Turns 7–10 are the same: real players keep 51–73%, the made-up ones 2–3%; each turn 20% of made-up ones get weaker, 5% of real ones. Turns 3–6 grow about equally fast, only the minions do not match.
- **The opponents one would meet still get stronger late**: over all made-up opponents, median stats on turns 14–18 stop at 420–520, but most of those should be out long before. When `td9` plays `fair`, the median stats of opponents still alive on turns 13–16 are 1232, 2330, 2862, 3444; actually met on turns 13 and 14 are 2364, 2858. Only 37% of games reach turn 15. Late strength need not change.
- **What beats us is opponents strong on turns 9–12** (`runs/rivals.py`, `td9`, 4096 games in each of the two exam settings, split in thirds by strength): in `fair` 17–30% of the third strongest in this span place above us, the rest 0.3–7%; in `hard` 48–62% against 2–28%. Early strength makes much less difference.
- **Opponent strength explains only 12% (`fair`) and 14% (`hard`) of the placement variance**, getting weaker and swinging between strong and weak another 0.3% at most. So choosing opponents tunes only a small part; the rest is luck and one's own play.
- **Average difficulty is about right**: in `next416` training, at the tables with real-player seats, first place accounts for 48% of decisions, and those with an estimate above 0.8 and the game essentially decided only 4.3%. So overall it is not too easy.
- The exam settings `fair` and `hard` use the same kind of opponent, so a change to opponents needs a new exam setting to show whether it is good or bad; keep the old exam settings to see whether anything got worse.
- Chaining real players' boards cannot give coherent opponents: only 2% of boards on turns 7–10 and 1% on turns 11–14 find a next one that keeps 60% of the minions and grows plausibly. It would have to start from one real board, keep the minions, swap 20–30% each turn, grow at the real rate, then adjust to the strength that turn should have.

Survey (2026-12-26, agents read the full texts; AutoTavern's numbers checked against the original):

- **The weakest evidence is for picking opponents by win rate**. In AlphaStar preferring hard opponents scores 1273, picking evenly 1143 (10¹⁰ steps, two players, with counter relations); in two small-budget card games it was useless (Gin Rummy, 2607.06854; Indian Rummy, 2606.21975). Picking by p(1 − p) (2408.15099): our probability of first place is about 0.24 at both `--hard` 1.0 and 0.6, already at the peak, and 0.16 at 0.35.
- **AutoTavern, the one most like us** (2610.33845): its opponents are also another board each turn; hiding the opponent's board costs only 0.14 places. For its training and results see "Compared with AutoTavern".
- No study was found on whether coherent or incoherent opponents are better.

The order that follows:

1. **Scramble the opponent board shown to the network**: measured (`runs/blind.py`, `td9`, 4096 games per cell, paired by table). Swapped for another table's board, `fair` is worse by 0.004 ± 0.016, `hard` by 0.038 ± 0.024; hidden entirely, `fair` is worse by −0.009 ± 0.017, `hard` by 0.003 ± 0.025. Both hidden cells are under 0.03 places: **it hardly relies on the opponent's board**, and seeing a wrong one is perhaps slightly worse in `hard`. It is even less here than AutoTavern's 0.14.
2. **Train on several difficulty levels mixed** (`--hard` half 1.0, 30% 0.6, 20% 0.35, one level per table), in place of `hard06`. Adopt only if after 160 rounds `hard` is 0.06 better and `fair` no worse than 0.03. **Finished, not adopted**: against `td9`, `fair` is worse by 0.006 ± 0.012, `unseen` better by 0.002 ± 0.009, `hard` better by 0.025 ± 0.019, `start` worse by 0.001 ± 0.015. No harm, and no visible benefit either.
3. Coherent opponents: with opponents switching sets every turn, memorizing their boards is useless anyway, so step 1 only shows that the current network does not look, not that looking would be useless in real games. Alephant6 has built them in [a fork](https://github.com/Alephant6/TavernCompass/tree/claude/project-thread-ulm800) (`--carry`, with a bar of their own by `tcai.lifelike`, passed 2027-01-01): each seat keeps one recorder's whole game, its stats resized to the strength met. Against them `zero-b` round 1920 places 3.06 in `fair`, against ours 2.40, and the order of two networks stays. Whether training against them helps is being tried there (`carry-on`); take it over by a pull request, and do not build it a second time here.

### The test set made anew, then training from scratch (asked for by the user, 2026-12-30)

Conclusion: **the test set is made anew, and `zero-b` uses it from round 0**; but it does not cure short-sightedness; the yardstick agrees with real games, and picking data has been tried too.

- **Split** (`human.held_out`): 307 games split by game, about 70% for training (4917 boards), 30% for exams (2140, of which 254 on turns 12–14). All exam opponents and taken-over positions come only from the held-out part, and the strength of the two sides is calibrated separately (`train`, `held` in `bend.json`): the stats of opponents present rank in the very middle of those actually met (average rank per turn 0.44–0.53). Holding out 10% is too little: the 80% interval of the turn 13 median stats widens to 2017–4383, with 30% it is 2408–3713 (measured with 166 games).
- **Frozen**: training uses `runs/human-zb` (`--human`), games played after training starts do not go in; once 100 new games accumulate they serve as the last gate, examined only once before the overlay's network is replaced.
- **The data is clean**: 98.6% of 67006 decisions replay correctly (earlier, six orderings the engine did not restore correctly were found among 154 new games, and they were replayed after the fix), with no empty boards. There is not much cleaning to do.
- **Networks before `zero-b` have seen most of the held-out part**, so compared with them the new one is at a disadvantage, not an advantage.
- **With another yardstick, earlier conclusions do not flip** (`runs/folds.py`, 2026-12-30): in the from-scratch small experiments `fair` and `hard` use the same set of boards and are not independent, so the 166 games were cut by game into three non-overlapping folds, each serving once as the test set, 4096 games per cell, against `zero` at round 160. `climb` over the three folds is worse by 0.080, 0.084, 0.141 in `fair` and 0.086, 0.143, 0.126 in `hard`; `next` is better in none (−0.014 to −0.116); the disagreement among the three folds does not exceed luck (chi-square 0.8–5.9, 2 degrees of freedom). The bar set beforehand was `climb` worse by 0.05 or more in every fold and `next` better than 0.03 in none: the earlier judgments stand, and `zero-b`'s recipe need not be re-examined. `again` and `zero` differ only in the random seed and also differ by 0.038–0.073 in all three folds of `hard`, so a difference within 0.06 in a small experiment may just be the luck of training once more.
- **Three ways of training on better-picked data, all useless**: more practice on high-quality hard positions (`whole-good`, better by 0.009 ± 0.015), 30% of opponents holding the strongest 10% of boards (N), mixing in stronger opponents (`climb`, worse by 0.13). The only useful thing was keeping opponents from repeating (`--players 2000 --vary 0.15`, `unseen` better by 0.024).

### Models others have published (2026-12-30, read the model cards, code pages and weights, ran nothing)

The user asked to look at others' weights and training ideas. On [Hugging Face](https://huggingface.co), apart from ours there are only two Battlegrounds models with weights, both built on AutoTavern's simulator, neither reporting placement.

| | [hearthstone-bg-ppo](https://huggingface.co/jimmypretend/hearthstone-bg-ppo) (CC BY-NC 4.0) | [hearthstone-bg-agent](https://huggingface.co/asd-HS/hearthstone-bg-agent) (MIT) | Ours from scratch |
| --- | --- | --- | --- |
| Network | 352 wide, 4 layers, 8 million parameters | 96 wide, 3 layers, then flattened into one fully connected layer (92% of the 24 million parameters), LSTM remembers the past | 256 wide 6 layers, 384 wide 8 layers |
| Trained | 1000 rounds; 1st scores 1, 2nd 0.2, 7th and 8th −0.1, −0.2 | 750 rounds | 1440 rounds, 960 rounds; placement |
| Preference | The author states: strongly biased, plays Quilboar often | Not stated | Over 90% plays Mechs |
| Card ID vectors | Length 18.7, **indistinguishable from random initialization** (length distribution and largest singular value both like pure random) | Same as left | Very small start (length 0.03); at round 960, 1966 of 4293 moved more than the start was large |
| Card text | Length 0.84, one twenty-second of the ID | ID and attributes concatenated into a two-layer network | Length 1.5–1.8, tens of times the ID |
| Effective rank of layer matrices (random matrix is 1) | 0.74–0.97 | 0.73–0.87 | 0.98–1.00 |

- **Card vectors have to start very small**: PyTorch's default start has standard deviation 1, and with a small learning rate the ID is still a string of random code after a thousand rounds, drowning out what the card text says. We start from 0.002, and the network trained from scratch relies mainly on reading the text. This agrees with the exam that hides half the IDs: from scratch 1.58, the old lineage 1.71–1.95 (`newpatch` of Top4Bench). The old lineage's ID length is 0.43, about the same as the text's (0.52–0.75).
- **Widening the old network, the added width was never used**: before widening (256) the old lineage's layers were full (0.96–0.97); widened to 384 and trained more than two thousand rounds, the two kinds of matrices that write back to the trunk are still only 0.57–0.59, leaving exactly the added third empty. So large networks are trained from scratch, not widened from small ones.
- **All three play only one way each, with different tribes** (Mechs, Quilboar): leaning to one is a common flaw of this kind of training, not a sign that some tribe is really strongest. That author also had the network play by 45 archetypes (marking each one's cards) and still says the bias is strong; the same result as our "cannot learn by following a guide".
- It needs two hard rules to play well (no cancelling a choice; a limit on selling minions that were on board at the start of the turn), and removing them costs 0.1–0.14 places: it also has the flaw of selling carelessly. Forcing our network not to sell loses (see "Branching off from a dream game"), so we do not copy this.
- Similar projects on GitHub ([BG-Agent](https://github.com/HongyuLeo/BG-Agent), [seaglass](https://github.com/maxnelso/seaglass), [29-card self-play](https://github.com/DanielZhuZhang/Learning-to-Play-Hearthstone-Battlegrounds-Through-Self-Play-Reinforcement-Learning)): BG-Agent states it has no verified strong model, and the other two were not examined against real boards. All are smaller in scale than ours, with no new way of learning to borrow.
- **Starting from heuristics**: for Teamfight Tactics, [TFT-Net](https://github.com/dotoan04/TFT-Net) first imitates scripts (placing 4.46) then uses PPO, placing 3.77 against seven scripts, its strongest script being 4.05; MimicBot (2108.09478) for a football board game beat its script for the first time only by imitating it. Both help where the script is stronger than the network at first. Kickstarting (1803.03835): when the teacher is stronger than the student, it saves ten times the samples and ends higher.

### Compared with AutoTavern (2026-12-29, read the full text and repository)

Same game, engines of common origin, also PPO, network as large as `long-b` (384 wide, 8 layers). Counting 300 million decisions per version over 23 versions, about 7 billion (our main line at round 960 is 500 million). The repository publishes only the engine and question bank, no weights or training code; what that engine update (37.0.2) changed we already have; of what we lack, spot checks show mostly numbers and trinkets changed by later patches.

**Total attack and health at the start of each turn's combat** (average; its numbers are taken from the vector graphics of Fig. 6. Real players of the two versions are close, so comparison is possible; its version has trinkets, ours does not):

| Turn | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | Doublings per turn, turns 9–13 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Real players, its version | 122 | 222 | 463 | 919 | 1751 | 3048 | 4595 | 6121 | 0.83 |
| Real players, our sample | 106 | 183 | 415 | 847 | 1446 | 2782 | 6717 | 11541 | 0.80 (by median; the average is pulled up by a few huge ones) |
| TA-1 (day 4) | 219 | 420 | 849 | 1403 | 2061 | 2893 | 3955 | 5373 | 0.55 |
| TA-11 (day 10) | 180 | 374 | 1081 | 2782 | 5925 | 11078 | 18298 | 27951 | 1.02 |
| TA-23 (final) | 197 | 379 | 1040 | 2837 | 7065 | 15547 | 29448 | 46473 | 1.21 |
| `zero` round 960, `fair` 1024 games | 150 | 249 | 671 | 1130 | 1665 | 2231 | 2720 | 3141 | 0.50 |

- **Our late game is like its first version's, which it later cured**: TA-1 was also bigger than real players early and grew slowly after turn 9. So "PPO cannot reach the late game by itself" does not hold; at least under its conditions it can. Between TA-1 and TA-11 it changed four things: opponents built from high-rated players' statistics, the objective changed to taking 1st (TA-3), opponents taken from recorded games (TA-10), and **several specialized models merged into one** (TA-11, Table 6; how they were specialized and merged the full text does not say), plus one change of environment; the stats of the intermediate versions are not published, so which one cured it cannot be told. `zero` still takes 62% firsts in `fair` with such a late game: most games are won before opponents grow big.
- **Boards get less coherent with training while placement improves** (tables without Mechs, `runs/shade.py`, seeds 580, 581, 4096 games each of `fair` and `hard`): games that end without 3 of any tribe are 44%, 42% at `zero` round 160, 48%, 44% at round 320, 67%, 65% at round 960; placement improves by 0.71, 0.99 along the way. A guess: against these opponents, picking individually strong cards from various tribes is enough to win, so it drifts that way; `climb` switches to stronger opponents to test it.
- **Longer training did not improve the late game by itself** (`runs/growthcurve.py`, seed 590, 1024 games per cell; doublings per turn of median stats over turns 9–13, `fair` / `hard`): `zero` round 160 0.40 / 0.38, `again` 0.43 / 0.38, `zero` round 960 0.50 / 0.47; the old lineage's `long-b2` at round 2480, two and a half times larger and trained on two and a half times the games, is still 0.51 / 0.45, with stats per turn a bit over 10% smaller. It rose a little before round 960 and then stopped at 0.5. Mechs 0.55, other tribes 0.46, not far apart, all far from real players' 0.8.
- **Its three big jumps each came right after changing opponents** (Fig. 2 against Table 6; share of firsts on the same set of exams, approximate values read off the figure): days 6–7 from about 3% to 11% (opponents built from real players' statistics, objective changed to taking 1st at the same time); day 9 13% to 24% (opponents from recorded games); day 14 21% to 35% (recalibrated to what real play meets, plus several levels from normal to harder). The versions that only kept training, about 300 million decisions each, hardly moved. Only calibration was compared alone: 150 rounds from the same start, firsts 20.9% → 27.2%, and in the harder exam setting 10.3% → 13.5%. The others are several changes together; its exam opponents and training opponents are built the same way, which also inflates the gain from changing opponents.
- **Its opponents grow stronger along with it**: calibrated from rooms rated 6000 all the way to 14000. Ours always match the strength met in the user's rooms; `climb` tries this.
- It uses λ 0.995 and 1.05 million decisions a round, 4.2 million a round in the from-scratch stage. `far` (λ 0.98, 520 thousand a round) did badly from scratch, which does not contradict it: seeing credit far needs much larger batches. At the same total of decisions they cost no more time, and have not been tried with a far λ.
- **It is also weak at planning across turns**: of 111 heroes, the worst relative to real players are those whose powers need planning across turns (Warden, Alexstrasza, Captain Eudora).
- **Its question bank TavernBench cannot be used to examine us**: of the 72 policy questions 39 have trinkets (all 27 from turn 8 on), leaving 33, too few.
- **Read its results with care**: the abstract's "average placement 1.60, 80% first" is the latest 20 games as estimated by a leaderboard site from rating changes; its own record for the last few versions, 46 games, is average placement 2.37 and 33% first.
