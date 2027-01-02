# Experiment log

What has been tried, under what conditions, with what result, and when it is worth trying again. This page is the index and what is going on now; the details are in `ai/experiments/`, by topic.

**Before proposing a new idea**: read the conclusion in the table's row, then search the details (`grep -rn <keyword> ai/EXPERIMENTS.md ai/experiments/`; most of the text is English). How to train and how to examine: [README.md](README.md).

| Topic | Current conclusion |
| --- | --- |
| [Plays only one way](experiments/one-style.md) | With Mechs in the lobby it ends up on Mechs 87–98% of the time. Forcing it to buy, rewarding it for following guides and removing the Mechs all do not help; longer training slowly reduces it |
| [Short-sightedness: leveling up, the late game, saving for later](experiments/short-sight.md) | Its tier is more than one below real players', and it does not hold cards either. Forcing it to level up or hold cards does not improve its placement: it cannot use what it saves |
| [Compared with real games](experiments/real-games.md) | Games that followed the advice average place 2.45. Taking over from real players' positions, there is no kind of position where it does worse than the player; on average the players' steps are no better than its own |
| [No telling good from bad within a turn, and luck](experiments/within-a-turn.md) | The value difference between two consecutive steps of one turn is almost all error; at the end of a turn it can be trusted. A game's luck is worth 1.4 places, one step's quality only 0.1 |
| [Opponents, training tables and the exam setting](experiments/opponents.md) | Opponents are calibrated to the strength really met, and half the tables play against itself; exams use only the held-out 30% of lobbies. Other people's published models and AutoTavern are here too |
| [Starting from the test sets](experiments/test-sets.md) | Does not cure short-sightedness, but makes the ruler sharper: a quarter fewer games for the same confidence. The decision questions' score follows the network that labelled the answers, so they only serve to find faults |
| [Card pool density, and opponents of the lobby's tribes](experiments/kin.md) | `--kin` is adopted, in both training and the exam setting; the lean to Mechs is caused by the opponents' tribes. Tables with fewer tribes are not trained |
| [Learn the cards first, then play](experiments/cards-first.md) | It can be taught what each card does, but does not play better: shelved |
| [Learning method, rewards, inputs, imitation, search](experiments/learning.md) | PPO, small steps, λ 0.9, half the reward for 1st place. Imitating real players is no use; search in training is removed |
| [The network's size and structure](experiments/size.md) | Big pays off only with long enough training; doubling training time is worth more than any small change |
| [The program's bonuses to the network, and engine bugs](experiments/tactics.md) | Facts that can be computed exactly belong to the program, trade-offs to the network; the network exploits holes in the engine |
| [Easy mistakes in measuring](experiments/measuring.md) | To compare networks take at least 8192 games and train again with another seed; read before designing a test |
| [Pretraining plus post-training](experiments/pretraining.md) | A few thousand games are not enough to learn from real players first; prepare the data now, the threshold is written there |
| [Thought of but not tried](experiments/ideas.md) | Unseen cards, borrowings from other fields, what six fields say about short-sightedness, odds and ends |
| [Finished, names of runs, references](experiments/finished.md) | The bar and result of each training run as written at the time; what the old run names are |

## How to read and write this

- There are four **verdicts**. **Adopted**: current practice. **No effect**: no benefit under the stated conditions. **To retry**: the reasoning holds, no benefit shown yet. **Void**: the trial was flawed, its result does not count.
- A smaller place is better; the number after ± is the standard error. The exam setting changed three times (12-24 opponents calibrated; 12-25 engine rules changed and the real-player samples remade), so **only numbers within the same entry can be compared**.
- Write only what stands outside the standard error. In each entry, say clearly the starting point, the only thing changed, how long it trained, what it is compared with, and the games per cell.
- For training options that have been removed, find the code with `git log -S'--option-name' -- ai/tcai`.

**One failure does not make an idea useless** (asked for by the user: do not lightly give up an idea that is right logically and mathematically). Before judging "no effect", rule out:

1. A bug. These really happened: converting a checkpoint copied the optimizer's step count wrongly, so the first round's step was 9 times too large; game ids of grouped games collided, voiding dozens of rounds; when taking over real players' positions, half the games were actually played from the start; on taking over, if the original seat was in a Timewarp, that turn never began: the network could not see the tavern's cards yet could buy them, and the Gold was not given either (about 0.35% of decisions; fixed from `runs/lib-visit` on; earlier training and exams all carry it, so comparisons among them are unaffected).
2. What was tried was not that idea. Counting growth as a bonus being useless does not mean seeing growth is useless.
3. The luck of one training run. The value network that sees the hidden cards was trained twice: `fair` was worse once and better once.
4. The starting point had already committed (suspected, not confirmed). win5's entropy (how much randomness the policy has left) fell from 0.48 at round 417 to 0.31 at round 819; continuing from there for 64–128 rounds may not show a new skill.
5. The exam's opponents were seen in training. So 30% of games are held out and exams use only those (“The test set made anew”); training before `zero-b` had seen 90% of them.

When retrying, state which condition changed and what result would mean it does not hold; otherwise any failure can be blamed on overfitting.

## Before training

Asked for by the user: experiment aggressively and do not let process block big changes ([process](process.md#big-changes)), but research and analyse in depth first; do not try what has been firmly refuted or is plainly impossible in principle; look for the newest, most professional practice. Every idea to be trained passes four gates first, or is not trained:

1. **Not refuted here.** To retry one, state which condition has changed.
2. **The original has been read.** First see how OpenAI, Anthropic and Google DeepMind do it (asked for by the user: keep close to the thinking of these three), then find papers and similar AIs of the past year, and last older work that is still the best; copy numbers from the original, not from memory or an abstract; look for counter-evidence too, and write down what it does not prove (stochastic games, PPO, discrete actions, how many seeds).
3. **Aimed at a bottleneck.** Say which measured fault it cures. There are now three: the direction of one round's update is almost all noise (`tcai.aim`); the value estimate cannot tell apart two consecutive steps of one turn; only about 250 million decisions have been trained in total.
4. **Run the cheapest kill test first**: an offline fit, `tcai.aim --values`, matches between fixed networks, within some tens of minutes. Write down beforehand what result means giving up.

**No rushing for results, no rushing to ship** (asked for by the user); wait patiently for it to learn:

- Conclude only after the number of rounds fixed beforehand, at least 160 from scratch; being fast or slow in the first few dozen rounds does not count (td0 led in the first 16 rounds and it reversed by round 32). Stop early only for a fault: numbers blowing up, entropy collapsing, the program crashing.
- If the reasoning is right and 160 rounds show no benefit, record it as "to retry" and try again with longer training; what only shows after dozens of hours (a big network, training from scratch) gets dozens of hours, and a short comparison does not refute it.
- Do not start training before the research and offline tests are done; a GPU standing idle is not filled with a half-thought experiment.
- Do not lower the bar to get into the overlay sooner: retiring, publishing and releasing all follow the [process](process.md#publishing-and-release).

## Now

How the three lines work and what counts as passing the bar: see the [process](process.md#three-lines). For progress see each run's `log.jsonl`.

| Line | Which one | Next gate |
| --- | --- | --- |
| **Main line** | `zero-b`: 384 wide, 8 layers, 18.2 million parameters, round 2104 is in the overlay, round 2880 is the strongest of those examined | On this machine (`runs/zero-b-next`, from 2027-01-02 06:28) it goes on from round 1984 with the engine and the 586 whole games of 2027-01-02, `--kin` and none of the program's trade-offs, step size as before (0.003, 0.002); round 2104 is already 0.21 better than round 1920 (`fair` 0.17, `hard` 0.24, [why](experiments/finished.md#finished)); from round 2432 (`runs/zero-b-told`) in the arena of `93ba91f`, which tells the [opponents' triples and lost health](experiments/tactics.md#training-led-astray-by-engine-bugs); **round 2880 passed**: `fair` and `hard` average 0.19 better than round 2104 ([numbers](results.md)); so it is trained further, with nothing changed, to round 3520 (about 8 hours). There the same exam against round 2880, and the bar again 0.05 over `fair` and `hard`: below it this recipe has given what it has, and the next step is a new one |
| **New line** | None: `big` (43.7 million parameters) stopped at round 1920, 0.031 better than `zero-b` at the same round for 2.3 times the time ([size](experiments/size.md)) | **Starts when the main line has been examined at round 3520, whatever comes out** (agreed with the user, 2027-01-02): rules, inputs and opponents have changed since `zero-b` began, and small changes do not add up to a reason (one of ten passed). The recipe below alone would not touch the lean to Mechs or the short sight, which are set within the first 160 rounds, so it has to open differently. First choice, if [`far-near`](#being-tried) passes: λ 0.98 and twice the `--decisions` at first, back to 0.9 once the way of playing has formed |
| **Small experiments** | Two 5060 Ti, see the two lists below | The controls of this engine |

`zero` (256 wide, 6 layers) stopped at round 1920: it is the reference for how far a small network gets. The old family tree (from `l1` through to `long-b2`) and the abandoned routes are published with weights, parameters and records on [Hugging Face](https://huggingface.co/TavernCompass); if the community makes something stronger on top of them, learn it or switch lines.

**Recipe for the next long run**: the defaults of `ppo.py`, plus what passed the bar:

- **`--kin`** (real-player seats take only boards of this table's tribes, see “[A denser pool](experiments/kin.md#a-denser-pool-and-opponents-of-the-lobbys-tribes-2027-01-01)”): passed with both seeds; the exam setting switched to `--kin` with it and the baselines were examined again. None of the nine from-scratch trials (`far`, `next`, `cards`, `slow`, `own`, `plan`, `seer`, `loop`, `worlds`) passed.
- **None of the program's trade-offs** (when to level up, refresh, buy, sell, save): `zero-b` at round 1920 plays as well without them ([numbers](experiments/tactics.md#into-the-program-or-left-to-learning-asked-for-by-the-user-2027-01-02)). A run from nothing starts with them as a scaffold, `--wean 320 960`.
- **Size: 384 wide, 8 layers.** 2.4 times the parameters were 0.074 better at round 960 and 0.031 at round 1920, and a round takes 2.3 times as long.
- Switch to the latest at the start of training: rules, real games (redo `tcai.human` and `tcai.calibrate`, examine the baselines again with them).

**Queue of small experiments** (the from-scratch kind needs controls first):

1. **New controls, trained 320 rounds, and whether a run from nothing needs the scaffold** (B, queued 2027-01-02, about 3.5 hours each): `plain-1..3` (`--size 256 6 --kin`, seeds 1–3) and `wean-1..3` (the same with `--wean 96 256`: the program's trade-offs at full weight to round 96, none from 256 on), all examined without them. Six runs because the old five controls, seeds only apart, had a standard deviation of 0.062. **Bar** (written beforehand): unless the three with the scaffold average 0.05 or more better on `fair` and `hard`, `SCAFFOLD` and `--wean` are removed from the code and `plain` are the controls; otherwise `wean` are. Two more seeds of the side that stays make five.
2. **Double `--decisions`**: the scaling law says samples per round should grow with compute (see `big`). Compare at the same total decisions, not the same number of rounds.
3. **Double `--gifts`**: give away more tavern tiers. The earlier obstacle was "after moving up it cannot grow big", and then it could not see growth.

**Everything trained up to 2027-01-01 carries these engine bugs** (found by checking against 578 real games, fixed that day). So old scores compare only with old scores; for a line on the new engine, controls and baselines are all examined again. The `tcai.human` samples must be remade too.

- **Random Tavern spells** could be 33 of the pool's 78 that the game never gives at random (found 2027-01-02).
- **Combat**: ghosts (stand-ins for eliminated players) had no trinkets, Blood Gems or global bonuses; Illidan's Wingmen struck only once, and who goes first was also wrong; summons waiting for a free slot were in the wrong order; after a tie, "lost the last fight" was computed wrongly.
- **Tavern**: the order of the effects at the start of a turn; Timewarp offers (officially banned cards were still offered, and for several cards the hero, buddy and lobby tribes were not checked for whether they should appear); the Discover pools of Reef Explorer, Mycologist, Morchie, Wallow, Tomb Turning and others; Battlecruiser upgrades already equipped were still offered; which heroes cannot be in which tables.
- **Opponents with no triples and no lost fight**: two inputs that are never 0 for all of them in real games always were in the arena (fixed 2027-01-02, after everything trained so far; [what it does to the advice](experiments/tactics.md#training-led-astray-by-engine-bugs)).
- **Real positions read otherwise than the arena has them** (fixed 2027-01-02, list in [tactics](experiments/tactics.md#training-led-astray-by-engine-bugs)): this distorted the advice and the `taken` exam, and training itself only by three cards' rules (Hardlight, Scarlet Survivor, Putricide's Creation). No conclusion between two networks changes with it: both sat the same exam. **Examined again with everything mended, on two new test sets, the generations keep their order** (`zero-b`, `zero`, `long-b2`, `long-b`; [results](results.md)), so what was kept and dropped on the old scores stands.
- **Inputs**: there were dozens of things the engine acted on but the network could not see: the amounts of Time Management, Darkmoon Faire Prizes and enchantments that last the whole game (Beetles, Eternal Knight...), counters kept by hero powers and trinkets themselves, how many more turns a hand card has to wait, stats a minion loses at the end of the turn. All added that day (`GROWN_F`, `TALLY_F`), network files got columns of 0 in place, play unchanged; `tools/seencheck.py` watches this from now on and reports anything missing.

A number to remember: none of the ten small changes compared from scratch passed the bar, while `zero-b` trained unchanged from round 960 to round 1920 got 0.26 places better.

## Being tried

**The network and the guides are completely separate** (decided by the user, 2026-12-30): the network trains only for strength, there is no chosen guide in its inputs, and neither training, exams nor the overlay has "follow the guide". Following one cannot be learned (see “Plays only one way”) and cannot be forced: if the core cannot be rolled or opponents take it from the shared pool, one should pivot; and the bonus that forced following cost `zero` 1.27 places. In the overlay guides are only for people to read; someone proposed connecting the chosen comp back into the play advice ([Issue #3](https://github.com/lihan3238/TavernCompass/issues/3), 2027-01-01), which for this reason is not done either: the lean to Mechs is to be changed through training. What should be taught is judgement: seeing this table's tribes, the cards in hand, how many are missing and how many remain, deciding itself where to go and when to give up.
- **The split changed no game**: with the same seeds, about 45,000 decisions each (own-table with card holding, real-player tables doubled), the old samples with the guide columns removed are byte-identical to the new ones, and the endings are the same; `long-b2` round 2480 and `zero` round 960, with the weights of those columns removed, differ in score by at most 3e-5 (scores are about 22) over 400 real positions, and all first choices are the same. So old scores still compare, and the baseline networks need no new exam.
- `guided`, `midway`, `suited`, `heed`, `kept`, `practise`, `growth` below are trials and exams from before the split; the code is there up to commit `c9999cf`. The other training options not adopted (`--worlds`, `--own`, `--morrow`, `--later`, `--does`, `--school`, `--holds`, `--twins`, `--even`, `--whole`, `--without`, `--critic`, `--stray`, `--doubt`, `--twice`, `--added-lr`) are removed too; the code is there up to commit `2182917`.

| Run | What it tries | Compared with |
| --- | --- | --- |
| **`far-near`** (2027-01-02, about 2 hours to round 320; `runs/farnear/`) | **Are short-sightedness and the lean to Mechs one fault, set in the first rounds?** With λ 0.9 per decision a run from nothing ends as Mechs in a quarter of the lobbies that have them at round 48, 87% at round 160, 95% at round 320 (`zero-b`) and hardly moves afterwards: Divine Shield pays in the very next fight. [`far`](experiments/finished.md#finished) (λ 0.98) was at 12% or less at round 160, but 0.80 places behind. It goes on from there by the recipe `zero` had at these rounds (λ 0.9 for advantage and value, no `--twins`, no `--even`, `--target-kl 0.015 --entropy 0.01`), with the code, arena and samples of then (`23b8b07`, `lib-hold`): does the other way of playing stay once it learns at the usual speed, and does it catch up? One seed | `zero` round 320, the same tables: `fair` and `hard`, 8192 games each, seeds 32–35. **Bar** (written before the start; Mechs: share of the lobbies that have them, both exams together; place: mean of both). ① Mechs 80% or more: the low share was only slow learning, this road ends. ② Mechs under 60% and at most 0.25 behind: on to round 960 by `zero`'s stages, and the next new line opens far-sighted; taken back if it is then 0.05 or more behind `zero` round 960. ③ Anything else: on to round 480, and the same bar there against `zero` round 480; ③ again: it ends. A smaller share of Mechs is no gain by itself: without Mechs in a lobby that has them every network so far places worse. Also looked at, outside the bar: place and games without a main tribe where there are no Mechs |

Finished runs are in “[Finished](experiments/finished.md#finished)”.

**Opponents who keep their cards all game** are being tried in a fork ([step 3 there](experiments/opponents.md#the-opponents-have-no-type-2026-12-26)): look at how it stands before the next long run.

**Another network's positions have nothing to teach** (2027-01-02): from turn 9 `zero-b` round 2104 goes on from Apotheosis-1-7M's as well as Apotheosis itself, and the other way round it is a little better ([table](experiments/short-sight.md#neither-carries-on-better-from-the-others-positions)).
