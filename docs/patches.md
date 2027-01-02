# Following patches: rules versions

Goal: nobody, neither people nor agents, has to act when Blizzard rebalances or changes the card pool; scripts need writing only when a card's wording changes or a new mechanic appears, and which ones to write, modelled on which, is already listed.

## Four principles

1. **Numbers live in one place only**. Minions' stats, tier, cost, keywords and pool are in `engine/data/cards.json`; the numbers in effects are read by the scripts from the card text (`Me::num`, which number), and so are Avenge, Activate, quest and unlock turn. When a patch changes only numbers, replacing the data is all there is to do.
2. **A script answers only for the sentence it was written for**. If the card text changes in more than numbers, or a number the script does not read changes, the card is marked `stale`, as is a new card with more than keywords on it, and the engine treats it as having no effect: the overlay gives no win odds or advice involving it. Better to say nothing than something wrong.
3. **Every game carries its own rules version**. Old games are replayed under old rules, new games under new ones; samples, boards and exams are kept in folders per version, not mixed.
4. **Code and data are checked separately**. Tests contain specific numbers, so they run pinned to the version current when they were written (`meta.tested`; `tests/__init__.py` puts the overlay's card table back to it as well): if a patch did not touch the code, the tests should not change. New data has its own set of checks: random play, whole-game fuzzing, checking against real games.

## How the version is recognised

A version is named by the client data's build number (now 260747, after balance patch 37.2; the earlier 258741 can also be loaded).

**`BuildNumber` in the log cannot be relied on alone**: balance patches are pushed by the server, and the CN client keeps writing 258741 while the card text shows the numbers of 260263 onwards. So the game itself tells: a normal minion in the shop with no enchantments shows its printed stats (`taverncompass/rules.py`). Of 99 games none failed to match, 96 could rule out the old version, and the other 3 fit both and count as new. When neither version fits, there is a patch not yet followed.

**The overlay and training use the same judgement**: the overlay takes a look when the log is quiet and the shop is complete (about 0.2 ms each time), starting from the newest version; it computes by the version that prints the most of what this game's shops have shown, and on a tie stays where it is, for later games too. So one minion read wrong does not hide the version, and a patch nobody has followed is computed by the version closest to it. On a change `bgsim` switches over and the win odds and advice of the current step are made again. What the version computed by does not print goes to `error.log`. A minion that came with a patch rules out the versions before it. Replaying 40 real logs at the overlay's pace, it looked 11755 times and was never wrong (2026-12-27).

## CN and global servers

The rules are the same; only the time of switching versions differs (checked 2026-12-27):

- Card data is taken from the global server to begin with, and all 120 CN games on this machine match it.
- The official patch notes carry the same number on both (37.2.2 is 24323167); the 196 "old → new" lines were compared one by one, and all new numbers are the same; the CN server is a few hours to a day later, mostly just the time difference.
- The overlay reads the log by card id. With the names in 20 CN logs replaced by others, the position given to the AI and the simulation is identical to the letter.

So engine, network, guides and statistics are one copy shared by both, not split by server; not yet tested on a global-server client.

## Data

| File | Content |
| --- | --- |
| `engine/data/cards.json` | the current version. `meta`: `rules` the version number, `tested` the version the tests are on, `live` the live server's rules (Timewarp, trinkets, Dark Gift), `not_offered` cards the client lists but that never appear. `fixed` on each row: numbers on the card text the script does not read; `stale`: the sentence the script was written from |
| `engine/data/history.json` | the difference between each old version and the one after it, newest first; `null` for a field it did not have, `absent` for a card that came later (nothing offers it), and its own `live` |
| `taverncompass/data/bg_cards.json` | card names for the overlay |
| `taverncompass/data/rules.json` | the printed stats of each version, for recognising versions; `null`: it did not have the minion |

Values, text and pool come from HearthstoneJSON (community-compiled card data); the client tags it does not carry come from hsdata (the raw card definitions published by the same people, one per version): which cards are in the Timewarp, which players they are given to and with what weight are written there (`tw_*` on each row, tag numbers in `patch.py`); so are which heroes cannot get a card (`banned_with`), which tribe it counts as a card of (`assoc`), whether it can carry a Dark Gift (`no_gift`) and whether it is left out when an effect gives or casts a Tavern spell at random or teaches one to a minion (`no_random`). Cards Blizzard has temporarily disabled (the Blizzard forum thread "Bans - What and Where") are not in the tags and are written by hand into `meta.not_offered` of `cards.json`.

All four files are written by `tools/patch.py` and are not edited by hand (`tests/test_patch.py` checks this). The engine loads the version given by the environment variable `HSBG_RULES`: unset is the current one, `tested` is the version of the tests, and a version number can also be written.

## Procedure

```sh
python3 tools/patch.py               # which version the table is, whether there is new data, which version the games are
python3 tools/patch.py auto          # update, check, commit; finally list the cards waiting for a script
```

| What the patch changed | Who does it |
| --- | --- |
| Stats, tier, cost, armor, keywords, entering or leaving the pool, Timewarp cards and conditions, numbers in effects | automatic |
| Cards reworded, new mechanics | listed: the old and new sentences, plus the three implemented cards with the closest wording. After writing the script, `python3 tools/patch.py scripts <id>` |
| Season rules (trinkets, whether the Timewarp is on) | change `meta.live`, one place |
| Card ids | new cards are appended to the table and old ids do not move, so `bgsim` goes on with the network it has: it sees of a new card what it is (stats, Tier, types), not which one. To know it, it has to be trained anew |

- **When to release**: `auto` only commits; once the checks pass, release as in `docs/release.md`, without waiting for the CN server to switch too: on a server that has not switched, the overlay recognises this itself and computes by the old version.
- **The tests move to a new version only with a script**: once a reworded card's script is written anew, it is `stale` in the version before, so the tests of that card fail there. Set `meta.tested` to the newest version then, and correct the numbers the tests hold.
- **The overlay's own table of cards (`bg_cards.json`) is the newest alone**: on a server that has not changed over, refresh odds and Tier badges of the few cards that changed Tier are the new version's for those hours.
- **While a new version is just out and has no games yet**: training and exams have no opponents of the new version to use, so carry on with the old version's network; once enough games have accumulated, remake the samples and retake the baseline.

## What has been tested

Replaying the real balance patch 258741 → 260747: 128 cards (not counting golden ones) changed, 112 were right with the data swap alone, and the rebuilt table is identical to the current one to the letter; 16 were marked `stale`: 15 had indeed been reworded, and 1 was a false alarm on a path the probe did not reach.

A made-up patch on top of today's tables, taken through `auto` in a copy of the repository by `python3 tools/patchdrill.py DIR` (2027-01-02: 45 minions with other stats, 10 on another Tier, 15 with other numbers in their text, 3 reworded, 4 out of the pool, 4 new cards, client tags come and gone). **Do this again after changing anything about versions**: nothing else reaches what only the next patch does. What must hold then: every version loads and plays (`older-rules` in `tools/check.sh`), the versions before come back as they were, the network of before still advises, the tests pass without being touched, and the cards waiting for a script are named.
