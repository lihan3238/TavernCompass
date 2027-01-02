# How good the networks are, and how fast training is

Change this page after every new exam. The numbers of each experiment are under [experiments/](EXPERIMENTS.md).

## Scores

Arena `bac18d4`, 2027-01-02, seeds 32–35, 8192 games a cell, standard error 0.014–0.024. Two test sets of 86 games each. None of these networks trained on a game of **the one in use, which decides**; the public one ([Top4Bench 2027-01-02](https://huggingface.co/datasets/TavernCompass/Top4Bench)) is for comparing with others, and `zero`, `long-b`, `long-b2` and `long-s`, older than the split by lobby, had trained against up to 70 of its 650 seats (`zero-b` and `big` against none). A place in one set does not compare with a place in the other: the same network is 0.6 places worse in the one in use. Only differences between networks at the same tables mean something.

**The set in use** (`~/.local/share/taverncompass/tests/260747/2027-01-02`):

| Network | `fair` | `hard` | `start` | `taken` |
| --- | --- | --- | --- | --- |
| `big` round 1920 (512 wide, 12 layers) | 2.477 | 4.090 | 5.507 | 2.705 |
| **`zero-b` round 1920** (384 wide, 8 layers), published as Lodestar-2-18M | **2.532** | **4.165** | **5.467** | **2.705** |
| `zero` round 1920 (256 wide, 6 layers), published as Lodestar-2-7M | 2.627 | 4.352 | 5.570 | 2.795 |
| `long-b2` round 2480 (best of the old family), published as Lodestar-1.1-18M | 2.734 | 4.394 | 5.570 | 2.849 |

**The public set**:

| Network | `fair` | `hard` | `start` | `taken` | Top4Bench | Elo |
| --- | --- | --- | --- | --- | --- | --- |
| `zero-b` round 2880 | | | | | 77.1 | 1730 |
| Apotheosis-1-7M | | | | | 77.3 | 1678 |
| `zero-b` round 2104 | | | | | 76.4 | 1706 |
| Lodestar-2-18M (`zero-b` round 1920) | 1.911 | 3.233 | 4.959 | 2.075 | 74.7 | 1680 |
| Lodestar-2-7M | 1.990 | 3.378 | 5.057 | 2.144 | 72.8 | 1648 |
| Lodestar-1.1-18M | 2.118 | 3.522 | 5.047 | 2.225 | 71.1 | 1636 |
| Lodestar-1-18M (`long-b` round 960) | 2.249 | 3.689 | 5.158 | 2.363 | 68.7 | 1611 |
| Lodestar-1-7M (`long-s` round 960) | 2.268 | 3.693 | 5.198 | 2.354 | 68.8 | 1605 |

`zero`, `long-b2`, `long-b` and `long-s` play with the scaffold they were trained with (`lobbies.SCAFFOLD`), `zero-b` and `big` without. The places at every table are in `runs/testday/`. The Elo is of one ladder in which all of the table met, standard error 6, the scripted bot at 1000.

**A community network, and `zero-b` after the engine was mended** (2027-01-02). [Apotheosis-1-7M](https://huggingface.co/TavernCompass/Apotheosis-1-7M) v1.0 by callmecaicai: 256 wide, 6 layers, 3520 rounds. The set in use without the four of its lobbies that network had trained on, seeds 32–35 and 432–435, 16384 games a cell, standard error 0.012–0.017; in brackets the share of first places:

| Network | `fair` | `hard` | `start` | `taken` |
| --- | --- | --- | --- | --- |
| **`zero-b` round 2104** (the last 120 rounds on the mended engine) | **2.368** (38.7%) | **3.978** (12.1%) | **5.360** (4.7%) | **2.618** (33.2%) |
| Apotheosis-1-7M with the scaffold, as it was trained | 2.348 (43.2%) | 3.942 (16.5%) | 5.441 (5.1%) | 2.634 (36.7%) |
| Apotheosis-1-7M without it | 2.398 (40.7%) | 4.038 (14.6%) | 5.443 (5.2%) | 2.684 (35.2%) |
| `zero-b` round 1920 (never trained on the mended engine) | 2.539 (34.6%) | 4.219 (10.1%) | 5.409 (4.0%) | 2.736 (30.7%) |
| Lodestar-2-7M (the same) | 2.674 (29.2%) | 4.408 (7.1%) | 5.506 (3.4%) | 2.833 (26.9%) |

- **Apotheosis-1-7M is the strongest network published**, and passes the bar against `zero-b` round 1920: 0.161 ± 0.013 better over `fair` and `hard` without the scaffold, 0.234 ± 0.013 with it, `start` 0.03 worse. On the public set it has 77.3 points of Top4Bench (its author measured 77.1), `zero-b` round 1920 74.7.
- **It does not pass against `zero-b` round 2104**: without the scaffold 0.045 ± 0.012 worse over `fair` and `hard`; with it 0.028 ± 0.012 better, but 0.080 ± 0.015 worse in `start`. So most of its lead over round 1920 is the mended engine's: 184 rounds more, 120 of them on it, made `zero-b` better by 0.17, 0.24, 0.05 and 0.12.
- **It comes first more often and among the first four less often** than round 2104 (`fair` 87.9% against 89.6%), and ends as Mechs in 79% of the lobbies that have them, against 88%. Its reward leans to first place; whether that is why, no control says.
- Its author chose its round by the held-out three tenths of the lobbies, which this set is part of, so its places flatter it a little. It has two fifths of the parameters of `zero-b`.

**`zero-b` in the arena that tells the opponents' triples and lost health** (2027-01-02, [why](experiments/tactics.md#training-led-astray-by-engine-bugs)). The same set with each board's `triples` added, seeds 32–35 and 432–435, 16384 games a cell, standard error 0.012–0.017; in brackets the share of first places. Places here do not compare with the tables above, whose arena shows both numbers as 0:

| Network | `fair` | `hard` | `start` | `taken` |
| --- | --- | --- | --- | --- |
| **`zero-b` round 2880** (the last 448 rounds in this arena) | **2.202** (44.5%) | **3.630** (18.9%) | **5.363** (4.5%) | **2.500** (36.5%) |
| `zero-b` round 2432 (before it) | 2.271 (40.2%) | 3.718 (15.1%) | 5.398 (3.8%) | 2.563 (33.1%) |
| `zero-b` round 2104 (in the overlay now) | 2.364 (37.3%) | 3.839 (13.2%) | 5.408 (3.6%) | 2.589 (31.8%) |
| Round 2880 in the arena of before, to compare with the table above | 2.329 (41.3%) | 3.843 (14.6%) | 5.349 (4.9%) | 2.615 (35.2%) |

- **Round 2880 passes**: over `fair` and `hard` 0.186 better than round 2104 (bar 0.05), 0.088 in the arena of before. First places grow most: 7 and 6 points.
- **How much of it the two numbers gave, no control says**: the 328 rounds before they were told brought 0.107, the 448 after 0.079, of these more first places (4.3 and 3.8 points against 2.9 and 1.9).
- **Mechs as before**: 90% of the lobbies that have them end as Mechs (round 2104: 94% in this arena).

Of the two sets above:

- **`zero-b` at round 1920** is the best that is fast enough to be worth it: better than `long-b2` by 0.20, 0.23, 0.10 and 0.14 (in the table's order), than `zero` by 0.10, 0.19, 0.10 and 0.09, standard error 0.02–0.03. It has been released with the overlay since 2027-01-02 (the user's decision, without waiting for a new line to beat it); `tools/followed.py` will tell how good it is.
- **`big` is better in `fair` and `hard`** by 0.055 ± 0.022 and 0.075 ± 0.028, no better in `start` (−0.039 ± 0.020) and `taken`, for 2.3 times the time a round.
- **All of them play only one way**: with Mechs in the lobby 92–97% of boards end as Mechs, 88% for `zero-b`; at turn 14 they are on tier 4.3–4.8 on average.
- **Much steadier with cards it has not seen** (measured before the test set was made anew): with the numbers of 20% of the cards hidden in every game (`--strange 0.2`), `fair`, `hard` and `start` are worse than without by 0.055, 0.126 and 0.074 places for `long-b`, 0.185, 0.369 and 0.155 for `td9`, 0.215, 0.373 and 0.148 for win5.
- Real players average place 4.4 in real games, and the same boards put into `fair` get 5.3, so the exam is not too easy. What place the network itself would reach in real games is not known.
- **Real games** (to 2026-12-29): 20 games that followed the advice average 2.45 ± 0.36, top 4 in 90%, first in 30%; 160 games played without it 4.11 ± 0.20. This is only a correlation, and more games are needed. `fair` agrees with it; over 80% of the places lost are lost after turn 12 ([following the advice in real games](experiments/real-games.md)).
- **`long-b` in real positions** (the same 120 games, 2784 decisions drawn, 2026-12-27): no errors. Its estimates of the placement lie further apart: 0.59 on average in games that ended first and −0.27 in those that ended eighth (win5: 0.54 and 0.00; 1 means first). With three of one tribe (not Mechs) on the board it buys Mechs as often as the tavern has them (26% against 25%) and does not force a pivot; before it has committed, 67% of what it buys are Mechs (27% in the tavern; real players 22%). In the 79 positions where real players levelled up, it mostly buys or refreshes first.

## Speed

A round of 520 thousand decisions takes about 33 seconds (5070 Ti, 20 cores, 14 threads): 21 of playing, 11 of learning. Playing is bound by the processor, learning by the graphics card. No order of magnitude is to be had.

- **Playing**: about 250 µs on one core a decision, mostly trying out whom to give a buff (one decision in eight, about 1 ms each; the overlay tries more often and heeds it more, see `Tactics::LIVE`; training uses `lobbies.TACTICS`). The rest: observation 16, arranging the board 16, other bonuses 11, the engine 21 µs. The number of fights tried is already the least that does not choose wrong more often (`ORDER` in `tactics.rs`); teaching it to the network, or trying only a part, did not help ([experiments/tactics.md](experiments/tactics.md)). The network works in batches and groups of games take turns (`play.Turns`); the graphics card is half used.
- **Learning**: about 24,000 rows a second. The network computes only positions with something in them (median 23), in half precision. Compiling with variable shapes crashes now and then, so every shape is compiled on its own.
- **Memory**: 0.39 GB for every 100 thousand decisions (positions are kept compressed and unpacked when used); a process with 256 wide and 6 layers peaks at about 5.9 GB.
- **Recording games** (`tcai.aim`, a fixed network): 4.7 seconds for a batch of 130 thousand decisions on machine B. Two things are slow. Saving: 1.3 GB a batch as it is, on a disk that writes 130 MB a second; 86% is zeros, compressed it is 41 MB and reads back the same to the byte. And the number of tables at once: 21 thousand decisions a second with 288, 34 thousand with 1152, 40 thousand with 2304; going from 14 to 20 threads or from 2 to 4 groups was no faster. A round of training already has the equivalent of 1152 tables; more would be only 15% faster and have more games played by the last round's weights, so it stays.
- **Not done**: learning while playing would make a round about 1.6 times as fast, but play with the last round's weights.
