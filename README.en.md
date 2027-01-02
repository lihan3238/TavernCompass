<div align="center">

<img src="node/web/static/favicon.svg" width="96" alt="">

# TavernCompass

**An open source overlay for Hearthstone Battlegrounds: lethal warnings, combat odds, opponents' boards, comp guides,<br>and a play advisor that learnt against real players' boards.**

[![Release](https://img.shields.io/github/v/release/lihan3238/TavernCompass?display_name=tag&color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/lihan3238/TavernCompass/total?color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases)
[![License](https://img.shields.io/github/license/lihan3238/TavernCompass)](LICENSE)

[中文](README.md) · [Download](https://github.com/lihan3238/TavernCompass/releases/latest) · [Manual](docs/manual.en.md) · [Community site](https://bg.lihan3238.com) · [Models and test sets](https://huggingface.co/TavernCompass) · [Contributing](CONTRIBUTING.en.md)

</div>

![The overlay on turn 9](docs/images/overlay-en.png)

<sub>A sketch drawn by `tools/preview.py` from a test game: the dark panels are the overlay, the coloured frames parts of the game. The overlay only uses the empty strips beside the game and the top centre.</sub>

## What it does

- **Lethal warnings.** Red when your next opponent could kill you, green when you could kill them.
- **Combat odds.** 10,000 simulated fights with the two real boards: win, tie, loss and the range of damage. Shown after the fight has played out, so no spoilers.
- **Opponents' boards.** The next opponent's last board is always there; point at a portrait on the leaderboard for anyone else's.
- **Comp guides.** Players write them; real games alone rank, rate and retire them. Sorted for this lobby and your cards. Pick one and it lists the core cards you still need and marks them in the shop.
- **Play advice** (beta). Buy, sell, play, level, refresh or freeze: what to do next.
- **Between games.** A summary, a turn-by-turn review and your results this session.

Windows, and Macs with Apple silicon. Chinese and global servers, English and Chinese, 1080p to 4K. Free, open source, no ads.

## Install

**Windows.** You need neither Python nor administrator rights.

1. Get `TavernCompass-<version>.zip` (about 50 MB) from the [community site](https://bg.lihan3238.com) or the [releases](https://github.com/lihan3238/TavernCompass/releases/latest).
2. Unzip it somewhere you can write to, such as `D:\`, not in `Program Files`.
3. Double-click `酒馆罗盘.exe` in it: that is "TavernCompass" in Chinese.

You do this once. From then on it opens and closes with Hearthstone, updates itself, and goes back by itself if an update fails.

**Mac.** See the [manual](docs/manual.en.md#mac): the first time, you click "Open Anyway" in System Settings.

Settings, uninstalling, a missing log or an unreachable site are in the [manual](docs/manual.en.md) too.

## Safety and privacy

- **Read-only.** It reads the log the game writes and, on Windows, one thing from memory: the lobby's five tribes, which the game shows anyway. It writes nothing into the game, injects nothing and leaves the connection alone.
- **The risk is yours to judge.** The Chinese client's terms forbid programs that read game data at all, log readers included; other regions have terms of their own. We know of no announced ban for tools such as HDT or Firestone. Reading memory can be turned off in the right-click menu.
- **Your games are uploaded anonymously by default** to the community site, for hero stats and guide ratings and to train and examine the play AI; a cleaned part of them is published as test sets. A record holds no nickname, account or exact time, and nothing that links your games to each other. [How to stop it, and what is sent](docs/manual.en.md#uploads-and-privacy).

## The play AI

**Lodestar**, a neural network that learnt from nothing in a rules engine, against itself and seats that follow real players' boards, for its final place alone. The rules are checked against 728 real games: of over 140,000 actions, [6 come out otherwise](tools/enginecheck.py).

It is a beta, and we know its faults: **it is too fond of Mechs, and levels later than people do**. How it is trained, what was tried and what failed is all in [`ai/`](ai/README.md). Our earlier networks, the community's, the trials that failed and the test sets are on [Hugging Face](https://huggingface.co/TavernCompass): train them further, or put your own AI on the [Top4Bench leaderboard](https://huggingface.co/spaces/TavernCompass/Top4Bench).

## Community

Players write the guides, and their games make the ratings and stats, on the [community site](https://bg.lihan3238.com). There is no central server: anyone can [run a site](node/README.md), sites sync with each other, and every overlay keeps all the guides, so nothing is lost when one closes.

Guides, sites, code and training runs are all welcome: start with [CONTRIBUTING](CONTRIBUTING.en.md). With a bug report, attach `error.log` but never `Power.log`, which has your BattleTag in it.

## Known limits

- Duos has no win odds and no play advice; the rest works.
- Anomalies, and games where everyone gets trinkets or quests, are neither in the odds nor in the network's training. None are in the game now.
- Nobody has confirmed it on the global servers yet. The client is the same build, so it should work.

## License

Code and networks are [AGPL-3.0](LICENSE); the test sets are CC0. From others: reading memory after [UnitySpy](https://github.com/Zero-to-Heroes/unity-spy-.net4.5) (MIT), the combat engine from [a fork](https://github.com/Gallo13th/HSBRSIM) of [AutoTavern](https://github.com/MCG-NJU/AutoTavern) (MIT, see `engine/LICENSE`), card data and pictures from [HearthstoneJSON](https://hearthstonejson.com/), © Blizzard Entertainment. Other people's guides belong to their authors.

Not affiliated with Blizzard Entertainment or NetEase.
