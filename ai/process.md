# How training is decided: what passes, when to replace, when to publish

Commands are in [README.md](README.md); how far each run is and what waits, in [EXPERIMENTS.md](EXPERIMENTS.md#now).

## Three lines

Stay close to how OpenAI, Anthropic and Google DeepMind work (asked for by the user): before settling on a plan, look up what their public papers and reports do. Only three kinds of things are in training at a time:

```text
small experiments (one change) ──pass the bar──▶ recipe of the next long run ─┐
big changes (a whole set) ──kill test─────────────────────────────────────────┴▶ new line (from scratch) ──beats the main line──▶ becomes it
                            released with the overlay ──▶ tried by the community; the generation it beat is published that day, with its test set
```

- **Main line**: the strongest now, trained from scratch, until a new line beats it. Its recipe does not change on the way, except when a patch changes the rules.
- **New line**: the next long run from scratch, with every proven change, the newest rules and the newest real games.
- **Small experiments**: always running on the other machines; their results are saved up for the next new line.

Why always from scratch: OpenAI Five was trained for ten months while it was being changed; retrained from scratch by the final recipe for about 20% of the compute, it beat the first one in over 98% of games and was still rising, while the one trained on and on had stopped lower (1912.06680). KataGo's third long run passed the second, of 19 days, within 12–14 days. We saw the same: `zero`, from scratch, caught up with the old family in less than half the decisions.

**Which run is which now, what is in the recipe and what waits** is under "Now" in [EXPERIMENTS.md](EXPERIMENTS.md#now).

## Small experiments

- **From scratch** (the default): 256 wide, 6 layers, 320 rounds from scratch, one parameter more. The controls are five runs of the same recipe with other seeds, made anew when rules, inputs or samples change. Train one seed, then `python3 -m tcai.exam CONTROL1 … CONTROL5 TRIED --controls 5 --kinds fair hard` and look at `together`:
  - Better by less than 0.03: drop it.
  - Better by 0.03 or more: train another seed and examine both. If the two average 0.07 or more (two standard errors), with `start` and `taken` no worse than 0.05: **into the recipe**.
  - If the two average 0.03–0.07: a third seed. If the three average 0.06 or more, into the recipe; if not, a near miss. Several near misses may be tried together as one.
  - How fine the yardstick is: with only the seed changed, the standard deviation at round 160 is 0.042 places (seven runs, old rules) or 0.062 (`control-1..5`), which is why runs go to round 320; set these bars again once the new controls give their own. The spread comes from training, not from the exam: a run that fell behind did so from round 33 on, by its placement over hundreds of thousands of training games as well, so longer exams do not help, only more seeds. With these bars a true gain of 0.08 passes about 70% of the time and a useless change about 2%; a true gain under 0.05 mostly goes unseen.
- **Late stage**: for what means something only once a network is good (rewards, smaller steps). Go on from the main line's latest checkpoint with its pool of past networks for 160 rounds; the control goes on unchanged for as long.
- What 320 rounds cannot show (size, looking further ahead, anything that must be learnt for long first) is a big change.

## Big changes

**The process rules how things are compared, not how they are trained.** Another structure, other inputs, another way to learn, search, learning something else first: none has to be cut into small experiments that pass one by one.

1. Do a kill test of some tens of minutes, with the result that would end it written down beforehand.
2. Write it on a branch of its own; it may be incompatible throughout. Every run keeps the code of the commit it started from (`runs/code/`), so several versions can train side by side.
3. Train from scratch to round 320 and compare with the main line and the controls at the same round. If it is 0.10 or more behind, look for a fault first; if there is a reason for a slow start, a looser bar may be written down beforehand. Otherwise let it run on as the new line.
4. Take it apart after it has won: train once without each part to learn which one did it.
5. **Keep at least a third of the graphics cards' time for big changes**, so that waiting small experiments do not crowd them out.

One thing alone makes networks comparable: the place at every table of the exam. `tcai.exam --out SCORES.npz` saves it, and elsewhere `SCORES.npz` can stand in for a network. So a network today's code cannot run is examined with its own code and still compared table by table; where rules, samples, seeds or tables differ, the exam refuses.

## The new line

- **When to start one**: the last new line has its result, and the recipe has something new, or a big change is to be tried, or rules or samples have changed.
- **Before it**: try everything new in the recipe together against the controls, as a small experiment. If together it is no better than the best part alone, take one out and try again.
- **When to stop**, written under "Being tried" beforehand: 0.05 or more behind the main line at round 160 or 320, pause and look; at round 960, stop unless it is 0.05 better than the main line at that round, or better than the main line was for the same graphics card time.
- **It beats the main line** when `fair` and `hard` average 0.03 better or more, `start` and `taken` are no worse than 0.05, and this holds under unused seeds.

## Test sets

Opponents and positions of the exams come from a **test set** (`tcai.testset`; the newest is the default): real games of the 30% of lobbies held out, cleaned, frozen, never seen in training. What gets in is at the top of `ai/tcai/testset.py`; why, in [experiments/test-sets.md](experiments/test-sets.md).

- **When to replace it**: the rules changed; or a new line is about to start and 80 held-out games have come together that no set has used. On that day examine the main line, the controls and the published networks on the new set; old scores are no longer compared.
- **The one replaced is published that day** (`tools/ship.py data`) and decides nothing from then on. The one in use is not published, only its seal (`testset.seal`), on the dataset's card: afterwards anybody can check that we did not change it on the way.
- **Why sets rotate**: the more often one is used, the more we choose what suits that one. Anybody can fetch the nodes' traces, so holding games out rests on honesty; only games newer than a training's samples are certain to be unseen.
- **Only the exam decides.** Questions about single decisions (which step is better in a real position) only help to find faults: their score follows the network that gave the answers.
- When somebody reports a bad piece of advice, make the position a question first, then think about the remedy. Questions come in pairs, half where the step is right and half where it is wrong; otherwise training only swaps one bias for another.

## Publishing and release

**Publish the last generation, not this one** (the user's decision). The day a new line, or a network of the community, beats the main line, in this order:

1. **Publish the old main line** on [Hugging Face](https://huggingface.co/TavernCompass), under the licence of the code, AGPL-3.0:
   - Score it with `python3 -m tcai.top4 NAME=NETWORK ... --human PUBLISHED_TEST_SET` and pack it with `python3 -m tcai.hub give CHECKPOINT FOLDER --run runs/NAME --set name=NAME version=VERSION line=NAME parent=START round=ROUND --top4 NAME --board runs/top4/DAY/board.json`, which leaves out paths and other settings of this computer only. The card is English in `README.md` and Chinese in `README_zh.md`, and shows this network's own scores only: everybody's are on the leaderboard, so a new network changes no old card.
   - `tools/ship.py net FOLDER REPO VERSION`, with `--dry-run` first. Then do what the card says from a fresh clone: download, `tcai.hub take`, one small exam.
   - Names also stand where no commit of ours reaches, so go through them after publishing or renaming anything: the collections on Hugging Face (one a generation, such as `Lodestar-2`; one for each line a member trains, such as `Apotheosis`; `Top4Bench`), the organization's card (look at the page itself: a file `index.html` beside it hides it), GitHub's description of the repository, and the open issues.
2. **Publish the test set it was judged by**: `tools/ship.py data FOLDER Top4Bench DAY`, with the place of every published network at every table (`results/`), so that others can compare table by table.
3. **Publish the short trials that did not pass** in that generation's `-Trials`, one folder each, named for what was tried (`turn-discount`, not `near`), controls included. Give what is needed to train on, not the weights alone (optimizer and pool of past networks), and say how long each was trained, how far it fell short and what to look at first if it is trained further.
4. **Put the strongest into the overlay**, if it is fast enough (a piece of advice within 400 ms). `tcai.export` writes `ai/advisor.safetensors`, `--check` compares `bgsim` with PyTorch; commit, then [make a release](../docs/release.md#making-a-release). It ships without waiting to be beaten. To see earlier whether it is any good, `TC_NET=EXPORTED_FILE tools/remote/deploy.sh --restart` puts it into our own overlay only.
5. **See how the community does with it**: `tcai.pull` fetches the traces uploaded everywhere, `tools/followed.py NETWORK` gives the placement of real games that followed it. It checks each game against this very network, so games played with another one are told apart. **This is what says whether a network is useful**; where it and the exam disagree, believe it.
6. **Tidy up**: delete the old main line's pool, take parameters that were not adopted out of the code, and write the conclusions into experiments/.

**Networks of the community are welcome in our organization** (the user's decision: first build the community up). Who asks is invited by the user, by name, as `contributor`: there is no interface for it. Who is in the organization is of the team, not beside it (the user's decision): the leaderboard, the organization's card and the collections give such a network as TavernCompass's, "by" the `author` of its `config.json`; only one that lies elsewhere is the community's, scored by its author. Its card, license and name stay its author's. Say before they move one in that they cannot move it out again by themselves; its card and files they can still change.

**Use what Hugging Face has instead of building it**: versions and history are tags and commits (a tag never moves, `main` is the newest); what was trained from what goes into `base_model` (left out for one from scratch); feedback and contributions go to the model page's discussions. The leaderboard asks the Hub for every model tagged `top4bench` when it is opened and reads the scores in its `config.json`, so a community model appears by itself; it shows those of the newest published test set only. Its own [leaderboards for benchmarks](https://huggingface.co/docs/hub/main/en/eval-results) require an application and do not say whether an exam in a simulator, without questions, is accepted: not used for now.

**Names**: `Lodestar-<generation>-<parameters>` (北辰, the star one steers by; the user's choice), such as `Lodestar-2-7M`: a name, a generation and a size, as the large labs do it. Another generation begins when inputs or rules are no longer compatible, or a line starts from nothing. Trained longer within a generation it is a network of its own, `Lodestar-2.1-18M`. Those of one generation that did not pass are its `-Trials`. A tag is the day the files were made and says nothing about strength. The community's have a name of their own in the same form. Our own name for a run goes into `line` in `config.json`.

**A network somebody else trained** is examined like ours, on the public set and on the one in use; its scores on the one in use are told, the set is not. Its file is not trusted: `tcai` reads every network with `weights_only=True`, which runs nothing that is in it, and no code that comes along is run before it has been read.
