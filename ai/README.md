# Training the play network

One network for the recruit phase, trained for all heroes and tribes at once: it looks at a position, scores every action and foretells the placement. Hero and tribes are part of its input. Guides are not: it does not know which one the player chose and does not follow it (`docs/overlay.md`). The overlay's `bgsim` gives its play advice with it (`sim/src/advise.rs`). The tools here are not released with the overlay.

| To know | Read |
| --- | --- |
| How to build, train and examine | this page |
| What was tried, is being tried, comes next (**before proposing anything**) | [EXPERIMENTS.md](EXPERIMENTS.md) |
| What passes the bar; when the main line or the test set is replaced; what is published | [process.md](process.md) |
| How good each network is now; how fast training is | [results.md](results.md) |
| How to train with us from outside (Chinese) | [CONTRIBUTING.md](../CONTRIBUTING.md#一起练-ai) |

## Files

| File | What it does |
| --- | --- |
| `arena/` | The arena: a Python extension in Rust that plays many 8-player games at once. Its rules are `engine/`; observations, growth, the tavern's odds and the bonuses are `side.rs`, `grown.rs`, `view.rs` and `tactics.rs` of `sim/src/` themselves, so it agrees with the overlay |
| `tcai/model.py` | The network: up to 50 entities (oneself, board, hand, tavern, options, opponents) through a Transformer encoder; an action's score is read from the entity it points at, the value is a distribution over the 8 places. 256 wide and 6 layers: 6.47M parameters |
| `tcai/ppo.py` | Training by PPO: play a round by sampling the policy, learn from the placements once, throw the data away |
| `tcai/play.py`, `lobbies.py`, `exam.py` | Arena and network taking turns; how opponents and training tables are made; the exam |
| `tcai/games.py`, `pull.py`, `oldtraces.py` | The way to all real games here: logs and traces from community nodes, each parsed once, brought to the current format, without doubles, with the version of the rules and whether it is whole ([docs/patches.md](../docs/patches.md)); fetching traces from nodes |
| `tcai/human.py`, `testset.py`, `calibrate.py` | Real games into samples and boards (`boards.jsonl`); making a test set; setting opponents to the strength really met |
| `tcai/grow.py`, `cardtext.py`, `export.py` | Another size of network (old weights put into a larger one, playing the same); what the cards say; export for `bgsim` |
| `tcai/run.py`, `same.py` | One name belongs to one run; proof that a speed-up changed no game |
| `tcai/hub.py` | A run as a folder to publish, and a published one back into a checkpoint |
| `tcai/top4.py` | Top4Bench, the public score: six tracks and a ladder |
| `tcai/aim.py` | Measures without training: can the value network tell two steps of one turn apart (`--values`, very exact); how exact the update's direction is for each λ and each way to choose samples (needs much data, and has not told them apart yet) |
| `tcai/truth.py` | A table of true values: for doubtful decisions, the two best actions played to the end over a hundred times each with the same random numbers, to see how many places lie between them and whether the network's estimate knows it |
| `tcai/mine.py`, `audit.py` | For guides |

## How to run

1. **Prepare.** Build `sim/`, then in the repository's root run `PYTHONPATH=.:ai python3 -m tcai.pull [NODE]`. First check the engine against the whole games just fetched (`tools/enginecheck.py`, `offercheck.py`, `randomcheck.py`, `seencheck.py`, each followed by the trace files) and clear up every new mismatch before training. Then run `-m tcai.human` and, before anything trains on its samples, `-m tcai.aligned NET` (what the network sees in real games against the arena, below): games nobody was playing are left out, conceded ones give only their boards, and every other game is replayed by its own version of the rules, into `~/.local/share/taverncompass/human/<rules>/`; training and exams read only the version the arena plays. `cd ai/arena && cargo build --release` and put `target/release/libtcarena.so` into a folder as `tcarena.abi3.so`; the folder is `LIB` below. `tcai.cardtext` makes `runs/cardtext.npy` and `runs/cardabout.npy` from the card texts.
2. **Train**, in `ai/`:

   ```sh
   PYTHONPATH=LIB:.:.. python3 -m tcai.ppo runs/NAME --size 256 6 --iterations 160 --seed 2   # from scratch; refused if the folder exists
   PYTHONPATH=LIB:.:.. python3 -m tcai.ppo runs/NAME --init START.pt                          # a new run from a trained network
   PYTHONPATH=LIB:.:.. python3 -m tcai.ppo runs/NAME                                          # go on, by its args.json
   ```

   **The defaults are the current recipe**, including steps and randomness that shrink with the rounds (`--target-kl`, `--entropy`, written "from round:value"). What is adopted becomes a default, so a small experiment is one parameter more. On our own computer always start with `runs/start.sh LIB NAME [PARAMETERS]`. `--init` also takes another run's folder and brings its pool of past networks along.
3. **Watch it**: `real.place` in `runs/NAME/log.jsonl` is the placement in training, with a standard error of 0.01 over a few rounds; compare it only between the same kind of tables. A sudden jump of `pg`, `kl_end` or `explained` means something broke. The exams built into training have 512 games each and a standard error of 0.04: they only show a clear decline.
4. **The exam**: `python3 -m tcai.exam CONTROL.pt NEW.pt`, 8192 games a part in 4 batches of seeds, standard error 0.012; the first network is the baseline. Every table is played once, and under one seed every network plays the same tables; `better` is the difference paired by table, which for the same certainty takes a third fewer games in `fair` and 80% fewer in `start`. `leaning` gives, of the tables that have a tribe, the share that ended as mainly that tribe, for the highest three: near 1 means it plays only one way. `--strange 0.2` hides the numbers of 20% of the cards: the less it loses, the better it will play a new patch's cards.

   It uses the newest test set (`~/.local/share/taverncompass/tests/<rules>/<day>/`, or else the 30% of lobbies held out of the samples); `--human FOLDER` takes another, such as the published one. To make one: `python3 -m tcai.testset FOLDER --without OLDER...`, then `python3 -m tcai.calibrate NETWORK --human FOLDER`. When it is time to: [process.md](process.md#test-sets).

   | Part | Opponents |
   | --- | --- |
   | `fair` | All seven as strong as those really met. **This one decides** |
   | `hard` | As `fair`, but stronger than those really met (`exam.HARD`): only 20% first places. `fair` is nearly full marks, so look for differences here |
   | `start` | Goes on from a real player's board of turns 5–10. About 15% of them are as good as dead at the start, their place fixed, which makes differences 15% smaller |
   | `taken` | Goes on from a real player's whole position at the start of one of turns 1–10, with the same hand, tavern and Gold; opponents as in `fair` |

## What a change must keep

- **After a change to the engine's rules, the pool or `tactics.rs`, or a patch**, old scores no longer compare: examine the baseline again. Right after a patch, before there are games, the sample folder is empty: do not train yet. **After a change to the numbers of actions or cards**: train anew.
- **Adding inputs**:
  - **Whatever the engine goes by, the network must see.** `python3 tools/seencheck.py` changes one thing after another in real positions and reports where the engine's state changes and the input does not. What is left out on purpose is in its `UNSEEN`, with the reason. When the engine counts something new for a player (`PlayerStats`), `tally` in `grown.rs` does not compile until it is decided whether to show it.
  - Add only what the overlay can read in real games too (`set_side` in `side.rs`). An input with values in training that is always 0 in real games teaches it wrong.
  - **Real positions and the arena must fill it in alike**: `python3 -m tcai.aligned NET` (from `ai/`, two to three minutes on the processor) counts card by card, and for the opponents, the player and the Tavern, in how many games each number is there, and lists those only one side has. Look up every one: a fault in reading or in a script, or only how the network plays. Nothing else finds these: with all checks of the rules passing, every Tavern spell of a real position carried a number that was 0 in the arena, and no opponent in the arena had triples. Only whole traces are samples ([protocol.md](../docs/protocol.md), "决策轨迹").
  - New layers begin at 0 (`model.py`): an old network gets layers of zeros, plays as before and can be trained on. They learn 10 times as fast as the rest (`ppo.ADDED`). When an optimizer is converted along, the new layers' step count starts at 0 too.
- **After a change to the inputs, the published networks no longer load.** Convert the last generation's with the same zeros, check that it answers as before, and publish it under the next tag; on the card of anything left as it was (the short trials), name the commit of the public repository that runs it.
- **A change for speed only** must be shown to change nothing, twice: with the same seed and one fixed way of playing, the samples of the old and the new build agree to the byte (`python3 -m tcai.same`); and learning once from the same samples differs no more than the old version does between two seeds of shuffling (the same seed gives exactly the same result, so it is no yardstick), with the exam's scores unchanged under the same seeds.
