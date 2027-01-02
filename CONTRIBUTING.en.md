# Contributing

[中文](CONTRIBUTING.md)

| You want to | Start here |
| --- | --- |
| Report a fault, or a wrong piece of advice | Open an [issue](https://github.com/lihan3238/TavernCompass/issues/new/choose); there is a form |
| Write a guide, or improve one | "Publish a guide" on the [community site](https://bg.lihan3238.com); the format is in [docs/guide-format.md](docs/guide-format.md) (Chinese) |
| Run a community site | [node/README.md](node/README.md) (Chinese) |
| Train the AI with us | [below](#training-the-ai-together) |
| Change code | [below](#changing-code) |

Publish only guides you wrote. When you improve somebody's, name it with `基于：ITS_NUMBER` and make sure its licence allows it. There is no need to rate your own guide: real games alone rank, rate and retire guides.

## Training the AI together

You need nobody's permission. One consumer graphics card and a few hours are a help, and a result that failed is worth as much: it is recorded all the same, under your name.

**What is public**, all on [Hugging Face](https://huggingface.co/TavernCompass):

| What | For |
| --- | --- |
| [Networks](https://huggingface.co/TavernCompass): our Lodestar and the community's | training further, or as an opponent or teacher |
| [Short trials that did not pass](https://huggingface.co/TavernCompass/Lodestar-2-Trials) | ideas we put down after a few hours of training. Nobody knows what they would become with more |
| [The test set](https://huggingface.co/datasets/TavernCompass/Top4Bench) | cleaned real games, with every network's place at every table: examine yours on them and the results compare directly |
| [Leaderboard](https://huggingface.co/spaces/TavernCompass/Top4Bench) | tag your model `top4bench` and it appears there |

**Four steps**:

1. **Choose.** Take a small experiment from the queue in the [experiment log](ai/EXPERIMENTS.md#being-tried), or a short trial to train further. Ideas of your own are welcome; search the log first. Open a [training experiment issue](https://github.com/lihan3238/TavernCompass/issues/new?template=3-experiment.yml) saying what one thing you change, what result would count, and what would end it. If somebody is at it already, say so there.
2. **Train.** How to build and train is in [ai/README.md](ai/README.md#how-to-run). Keep everything else the same, and train two or three unchanged controls with other seeds: the seed alone can make a difference of 0.06 places.
3. **Examine**, on the public test set: `python3 -m tcai.exam CONTROL.pt YOURS.pt --human TEST_SET_FOLDER --out scores.npz`.
4. **Post the result in the issue**: where you started and its version, the commit of the code, the whole command, how many seeds, the errors, what you did not check, and `scores.npz`. Help from an AI is fine, say so in a sentence; the numbers must come from real runs, and read the conclusion yourself before you post it.

**What happens then**:

| You send | We |
| --- | --- |
| A result, good or bad | check it and add it to the experiment log with the issue and your name |
| A change that passed | examine it again with other seeds on a test set that is not public; if it holds, it goes into the recipe of the next long run |
| A change for speed only | merge it once it is shown to change nothing ([how](ai/README.md#what-a-change-must-keep)) |
| A network you trained | examine it on a test set that is not public; if it beats ours, we learn from it or switch to it |

**Your network is welcome in our [Hugging Face organization](https://huggingface.co/TavernCompass)**, or keep it under your own name: the leaderboard lists it either way. To bring it in, say your user name in [Train with us](https://github.com/lihan3238/TavernCompass/issues/5) and the maintainer invites you. Name it as you like, in the form name-generation-parameters, like our `Lodestar-2-7M`; trained longer within a generation it becomes 2.1. With `author` in its `config.json` the leaderboard shows your name. You can still change its card once it is in, but only an administrator of the organization can move it out again.

A big change need not be cut into small ones, nor work with today's code: examine it with your own code and send the place at every table. What is trained from our networks is under AGPL-3.0 too.

## Changing code

Read [AGENTS.md](AGENTS.md) first: the hard limits (read only, nothing injected, privacy) and which document covers what. AI coding assistants read it by themselves. For a new feature look at [docs/roadmap.md](docs/roadmap.md).

- **Before you commit** run `tools/check.sh`, which looks at what you changed and runs what that needs; GitHub runs it again on the pull request. With only Python 3.12 installed, pass at least `python3 -m unittest discover -s tests -t .`.
- **The interface** can be seen without the game: `tools/preview.py FOLDER` draws every overlay window as a picture.
- **Logs** must go through `tools/make_fixture.py`, which removes who played, before they enter the repository.
- One thing per pull request. By sending it you agree to publish your code under AGPL-3.0.
