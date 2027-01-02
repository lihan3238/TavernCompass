# Starting from the test sets

Asked for by the user, 2027-01-02: can aligning the test sets cure short-sightedness, staying at a low tier and leaning to Mechs; how should test sets be designed and cleaned.

## Conclusions

1. **Aligning the test sets cannot cure short-sightedness, but the old test set indeed could not see it clearly**. The network learns only from placement, and exams do not enter training; and the "like real players" measures of leveling early and holding on to cards got no better placement even when forced ([short-sightedness](short-sight.md)). Using them as exam scores would train for resemblance, not strength.
2. **Three places in the ruler can be changed**, and all were: opponents' tribes match the lobby's (`--kin`); positions already decided are removed; conceded games are no longer dropped whole. The rules are written in `ai/tcai/testset.py`.
3. **Decision questions cannot be a gate**; use them only to find faults: the score follows the network that set the questions and marked the answers (next section).
4. **The real gate is the placement when following the advice in real games**; the exam setting is only a stand-in. The bar for a release version is therefore written as a share of first places and a share of games played into Mechs, see [docs/release.md](../../docs/release.md#when-it-leaves-beta).

## What the decision questions measured

**Question**: without playing whole games, can a test of only "which step is better in this real player's position" rank networks by strength? If so, an exam takes seconds instead of minutes, and questions can be grouped by fault.

**Method**: 9601 steps in `runs/players/half-hard.npz` where the player and `long-b` chose differently; `long-b` plays each of the two choices on to the next turn under the same luck, and its estimate at that time, as a difference in places, is the answer. Promising steps are looked at more (8 to 248 pairs), unpromising ones only 8 pairs. Have 13 networks answer, and see whether the question score matches the big exam placement (mean of `fair` and `hard`, `runs/human-zb`). CPU only, a few minutes.

The answers themselves have error, so they are discounted by how many pairs were looked at. Discounting more heavily or more lightly are both reasonable, yet the results are opposite:

| Network | Big exam | Heavy discount (thousandths of a place) | Light discount (more places per 100 steps than `zero` round 160, ± by game) |
| --- | --- | --- | --- |
| `zero-b` round 1920 | 2.183 | 0.17 | 0.20 ± 0.10 |
| `zero` round 1920 | 2.356 | 0.29 | 0.24 ± 0.09 |
| `zero-b` round 960 | 2.448 | 0.12 | 0.20 ± 0.10 |
| `long-b2` round 2480 | 2.483 | 0.13 | **0.58 ± 0.11** |
| `zero` round 960 | 2.543 | 0.12 | 0.16 ± 0.09 |
| `long-b` round 960 | 2.668 | 0.02 | **0.69 ± 0.12** |
| Five at round 160 | 3.42–3.57 | −0.07 to 0.02 | −0.11 to 0.03 (± 0.07) |

- **The score follows the network that set the questions, not strength**. Every question is "the player's choice, or `long-b`'s choice", and `long-b` also decides the answer. With a light discount, the steps looked at little, which mostly favor it, make up the bulk, and it and its descendants score highest; with a heavy discount, only the few hundred steps where the player is ahead remain, and it scores almost nothing. Which of the well-trained networks ranks higher is decided by how the discount is done.
- **Only trained and untrained can be told apart**. With a heavy discount, the rank correlation over the 13 networks is −0.82, which looks good, but rests on the five at round 160 all being at the bottom.
- **Questions from turns 2–6 separate no networks** (error 0.09–0.19, the differences are all within it); turns 7–10 are the most useful.
- Reducing this bias would take several networks of different origin each playing on, with the best as the answer (DeepMind's GPI, 1606.05312). It costs several times more and would still be only a diagnostic: set questions only after there is a fault that cannot be explained.
- Questions must come in pairs (should level up, should not; should buy the Mech, should not); testing one side only trains another bias.

## Cleaning

Among 578 real games (rules 260747, 2027-01-02):

| What | How many | What to do |
| --- | --- | --- |
| Incomplete trajectory | 33 games | Drop |
| Conceded | 53 of the 545 complete games | Keep the boards, drop the placement and the positions to take over from. Before, the whole game was dropped, throwing away 8% of the boards |
| Nobody playing: two or more turns with 3 or more Gold and nothing done | 6 games (another 6 have only one such turn and are kept) | Drop the whole game. One had got into the old test set |
| Positions already decided | Four networks each play them 12 times; 15% have a standard deviation of placement under 0.5: 6% on turns 1–8, 11% on turns 9–10, 26% on turns 11–12, 72% from turn 13 | Take over only from positions of turns 1–10 |
| Meaningless actions: freeze and unfreeze, refresh and end at once | 192 steps, 830 steps (of 116 thousand) | Not in the exams, no need to care; remove if one day we learn from real players |

- **Taking only the first 10 turns gives the same confidence with a quarter fewer games**: the difference between a strong and a weak network goes from 0.19 places to 0.23. Positions from turn 11 on are 20% of the games and give under 2% of the information.
- **Conceding did not pick opponents**: in conceded games the opponents met early were in fact a bit weaker (mean rank 0.42 against 0.49 on turns 3–5), and their own late boards were weak (0.35 against 0.49 from turn 12). So dropping them is not dropping hard games; the placement cannot be used because it only says when they left.
- Fooling around after the board has crushed everyone has no mark of its own; it all happens in turns already decided, and was removed with that item.

## How others do it

| Who | What they say | Us |
| --- | --- | --- |
| Anthropic, [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) | Twenty to fifty questions from real failures is a good start; testing one side only optimizes to one side; turn saturated questions into regression guards | Issues have a form for "the advice for this step is wrong"; those that can be stated clearly become questions; set questions in pairs |
| Anthropic, how to compute error (2411.00640) | Questions from the same source need errors computed by source, which can differ threefold; compare two models in pairs | Error by game, big exam paired by table |
| OpenAI, [no longer using SWE-bench Verified](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) | Nearly 60% of the sampled questions had flawed grading; long public, they had been seen in training | Publish old ones, decide with new ones; for the one in use publish only the seal |
| DeepMind, ChessBench (2402.04494) | Mark a value for every move in every position and test whether the choice is right; state how much training and exam overlap | The shape of decision questions; but chess has standard answers, we do not |
| tinyBenchmarks (2402.14992) | Remove questions that do not separate strength and test far fewer | Remove decided positions |

## The day the sets changed (2027-01-02)

The 172 whole held-out games were split in two by lobby: the 44 of the old exam and 42 others are public, 86 are in use. How much better one network is than another, in places (`fair`, `hard`, `start`, `taken`; paired by table, standard error 0.02–0.03):

| | Old exam (`runs/human-zb`) | Public set | Set in use |
| --- | --- | --- | --- |
| `zero-b` over `zero`, round 1920 | 0.14, 0.21, 0.06, 0.07 | not examined | 0.10, 0.19, 0.10, 0.09 |
| `zero` over `long-b2` | 0.13, 0.13, 0.01, 0.05 | 0.13, 0.14, −0.01, 0.08 | 0.11, 0.04, 0.00, 0.06 |
| `long-b2` over `long-b` | 0.14, 0.23, 0.09, 0.11 | 0.13, 0.17, 0.11, 0.14 | not examined |

- **The order is the same in all three sets**, and most differences agree within their errors. What was decided by the old exam stands.
- **How hard a set is depends on its games far more than on the network**: `zero` comes 2.0 in `fair` of the public set and 2.6 in the one in use, though both were calibrated the same way. So a place without the name of its set says nothing, and a bar is written as a difference.
- **Having trained against a tenth of a set's seats shows no gain so far**: `zero` had met 70 of the public set's 650 seats, `zero-b` none, and `zero-b` is 0.07 (`standard`) and 0.21 (`elite`) better than it there, 0.10 to 0.14 (`fair`) and 0.19 (`hard`) in the set in use, where neither had met any. Before saying that a network never saw a set, count: the players of its training folder (`boards.jsonl`, those not `held`) against the set's `.players.json`.
- One set of 86 games can move a difference by about 0.1 in `hard` (`zero` over `long-b2`: 0.14 and 0.04). A decision that hangs on less than that needs both sets, or new seeds and real games.

## Not proven

- Removing decided positions was measured with four networks of the old family; stronger networks may be able to come back after turn 11. Measure again with every new set.
