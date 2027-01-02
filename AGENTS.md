# TavernCompass（酒馆罗盘）: guidance for development

An overlay for Hearthstone Battlegrounds, made for the Chinese servers (NetEase), in Chinese and English. It reads only the log and does what HDT and Firestone do for Battlegrounds, adds play advice from a network we train ourselves, and shares statistics and guides through decentralized community nodes.

This file holds only rules that apply everywhere and that the code does not show. Every session loads it whole, so keep it under 12 KB; a rule for one part of the code goes into that part's document.

## Map

One set of rules and one log parser, shared by everything:

- `engine/` (rules) → `sim/` (`bgsim`: odds, play advice) → overlay; `engine/` + `sim/src` → `ai/arena` (training) and `tools/complab` (working out guides).
- `commons/`, `share.py` and `ratings.py` in `taverncompass/` (log, game state, overlay) are also what the community node `node/compassnode` is built on, and `ai/tcai` reads real games with them. A change there changes both.

| To change | Read first |
| --- | --- |
| The overlay `taverncompass/`: code, interface, advice, local data | `docs/overlay.md` |
| Log parsing, game state, reading memory, the input of a simulation | `docs/log-rules.md` (what has been verified) |
| The rules engine `engine/`, `sim/` | `engine/README.md` |
| An official patch; versions of the rules, and which one an old game is replayed by | `docs/patches.md` |
| Training, `ai/` | `ai/README.md`. **Before proposing an idea, read the index in `ai/EXPERIMENTS.md`** and search `ai/experiments/`: what was tried, is being tried and waits to be tried is there. **Before training anything**, take its four gates in "Before training". What passes the bar, when a test set is replaced, what is published: `ai/process.md` |
| What nodes store, their API, uploaded fields | `docs/protocol.md`; the trade-offs in `docs/decentralization.md`; running a node and its pages in `node/README.md` |
| Guides: format; sources, checks, what stays; ratings | `docs/guide-format.md`; `docs/guide-research.md`; `docs/comp-rating.md` |
| Pushing, releasing, deploying, publishing networks and test sets (one command each); the gates of the full release; automatic updates, starting with Hearthstone, the Mac package | `docs/release.md` |
| Deploying to Windows, testing there, checking a game afterwards | `tools/remote/README.md`; the maintainer's own machines in `AGENTS.local.md`, which is not in the repository |
| Other projects we learnt from, data sources; new features | `docs/sources.md`; `docs/roadmap.md` (planned and declined) |

## Writing code and documents

- **Two kinds of documents** (listed in `docs/README.md`):
  - For people: README, manual, changelog, CONTRIBUTING, guide format, running a node, and what the web pages link to (`docs/protocol.md`, `docs/decentralization.md`, `docs/comp-rating.md`). In Chinese, in short sentences, about what the reader has to do, not how it works inside.
  - For agents: everything else, this file included. In English, one subject a file, rules with their reasons, short enough for one Read.
- Code, comments and commit messages are in English; replies to the user in Chinese.
- Whatever players see exists in both languages, and the tests report what is missing: strings of the program and the node are written `t("中文")` with the English in `taverncompass/english.py`, those of the web pages in `node/web/src/lib/en.ts`; `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md` and `docs/manual.md` change together with their English twins (`.en.md`); a guide of our own gets its translation in `taverncompass/data/guides_en.txt`. A change players will notice goes into the changelog.
- **No backward compatibility**: change old data, settings, interfaces and network files outright. Write no migration, no compatibility code and no default "in case of old data". When a database's `SCHEMA` changes, convert the existing ones with a one-off script that stays out of the repository. Two exceptions: automatic updates (`docs/release.md`), and older traces on community nodes, which training reads as today's format (`ai/tcai/oldtraces.py`, nowhere else; `docs/protocol.md`, "决策轨迹").
- **Write the rules and conclusions that hold now**; how they came about stays in Git, for comments too. Say a thing in one place and link to it. What was tried and failed is a conclusion as well: write it down where it belongs, so that nobody tries it again.
- **Claims of faster or more accurate need numbers**: the same input before and after. Where no order of magnitude is to be had, say so.

## Hard limits

- **Read only the log, local files and the game's memory. Never write memory, inject, or interfere with the client's connection.** The game state comes from `Power.log`.
  - The only thing of Hearthstone's we write is its log settings, and only the keys listed in `docs/log-rules.md` (`logwatch.fix_log_config`).
  - Memory is read on Windows only, by `memory.py` only (the process is opened with `PROCESS_VM_READ` alone), and only for what the game shows on screen but not in the log: the five tribes of the game. Before reading anything else, make sure the game shows it; what it does not show to players (such as `m_raceCounts`) is not read.
- **No unlicensed statistics**: global ones come from the player's own `hero_stats.json` or from community nodes, everything else from games on this computer.
- **No copying of code without a licence or under the GPL**; code of the projects we learn from neither enters the repository nor is run.
- **Privacy**:
  - Never take a screenshot of a player's desktop. To see the overlay, draw it here with `tools/preview.py`; to see the game, ask the player for a picture.
  - Logs contain BattleTags. Mask them in any command that prints log lines (`sed -E 's/[^ =\[]+#[0-9]+/<ME>/g'`), or print only the fields needed through our parser. A fixture goes through `tools/make_fixture.py` before it enters the repository.
  - The overlay reads none of HDT's files. Our checking tools read only its `BgsLastGames.xml`, whose `Player` attribute is an account number: never print it.
  - Only the fields of `share.game_record` and the decision trace are uploaded. Before adding one, ask whether it could tell who somebody is, and change `docs/protocol.md` and `check_record` in `commons/items.py` with it.
- **Other people's guides are for whoever imported them.** To enter a community node or `guides/` in the repository, a guide must be published by its author under a stated licence, and the repository takes only CC0. The text of guides kept in `guides/匿名.txt` is not edited; one that no longer holds is removed whole (`docs/guide-research.md`).

## Checks

**`tools/check.sh`** looks at what has changed and runs what that calls for, side by side, one line each, with the log of what failed. About 15 seconds usually; about 2 minutes when rules, card data or `sim/` changed, which includes rebuilding, random play and a comparison with real games. `tools/check.sh COMMIT` counts from that commit, `--all` runs everything. If `node/.venv` is missing, make it with uv from `node/requirements-dev.txt`.

What it cannot see, and you have to do:

| Changed | Do as well |
| --- | --- |
| Scripts of the engine | `python3 tools/patch.py scripts` first. The three reports on real games (`real-options`, `real-fights`, `real-offers`) never count as failed, so read them: find the cause of every new mismatch before committing. Those looked at and left are listed at the top of each tool (`tools/optioncheck.py`, `enginecheck.py`, `offercheck.py`). `real-options` compares the engine with the game's own list of what can be clicked and aimed at, and has no mismatch now. `real-random` (playing on at random from real positions) and `real-seen` (does the network see what the engine goes by) must pass entirely |
| What the network is given (`sim/src/side.rs`, `grown.rs`, a script's numbers) | `tcai.aligned`: real positions and the arena fill it in alike (`ai/README.md`, "Adding inputs") |
| Speed only | The result stays the same to the byte: for playing, compare two builds with `python3 -m tcai.same`; for learning see `ai/README.md` |
| Parsing or state | Run the same logs through the old and the new code and compare inputs of fights, turn records, places and opponents; after a patch run `tools/unread.py` to see what varies in the log that we do not read |
| The interface | Draw it with `tools/preview.py` and look at it in both languages (`--lang en`); look at web pages at phone width too |
| A new situation (Duos, conceding, a hero reroll, spectating) | Make that game an anonymous fixture with `tools/make_fixture.py`, then add a test |
| The community's ledger, syncing, finding nodes (`commons/`, `node/compassnode/`) | `tools/rehearse.py`, explained in `docs/decentralization.md`, "演练" |
| What runs only on Windows or the Mac (`IS_WIN`, `IS_MAC`, window handles) | Run the same Python logic on Linux once; once it runs on that system, read its `error.log` at once; if it touches windows, switch away from the game and back and look |
