# Changelog

[中文](CHANGELOG.md). Only what you would notice. A version is the moment it was packed, in UTC. All of them are betas so far; [this is what the full release has to pass](docs/release.md#when-it-leaves-beta). Earlier versions are on the [releases page](https://github.com/lihan3238/TavernCompass/releases).

## 20270102.1543: Guides tell the best card from the one that stands in for it

A guide can now say who stands on the final board, and who holds each place until the best card for it comes. Without that card the overlay suggests the stand-in; with it, no longer.

### New

- A guide can have a line "Final board": `×2` for two of a card, and `>` between the best card for a place and its stand-ins, like "Ashen Corruptor > Soul Rewinder". A "Final board: …" in the tips is read too. [How to write it](docs/guide-format.md#成型阵容和过渡) (in Chinese).
- With a guide picked, the card to use "For now" is under the one you still need, and is marked "Early" in the shop. Once the better one is there it is no longer suggested, and yours is listed under "Done with". "1/2" means the final board wants two.
- Timewarped cards are never something to look for: they come by luck. If you do get one, its place is taken and the overlay stops asking for the other card.
- The community site shows the final board on a guide's page, and checks it while you write one.

### Improved

- A stand-in counts as being on a comp: guides recognise yours earlier, and more games count for their ratings.
- The community site says each thing once: on the final board gold means core, and a guide nobody has played has no empty charts.

### Fixed

- Searching the community site's guides by a support or early card found nothing.
- The home page and the About page of the community site gave different numbers of games: one counted solo games, the other also Duos and games sent twice. Every page gives the solo games now, and a game counts once however many players send it.
- When a game is sent again, the community site compares the copies and keeps the second only if it says something new.
- After a balance patch, while your server has not changed over yet, the overlay computes by the old rules without losing win odds and advice; and a patch that adds cards no longer stops play advice.

## 20270102.1415: On a Mac a click no longer hides the overlay; card statistics count every fight

If you play on a Mac, take this one: a click on the overlay made all of it vanish. On Windows you will notice that a click on a title folds its window, and that the damage range of a fight is complete.

### Fixed

- On a Mac a click on the overlay (choosing a guide, turning a page) made all of it vanish until you changed desktops and came back. Now the click does what it should, and Hearthstone stays in front.
- A click on a window's title folds and unfolds it: it did nothing, only the right-click menu's "Fold" worked.
- While the lobby's tribes are not all known (the first turns on a Mac), the suggested comps start with guides of the tribes seen so far, and say how many are known. The first ones were often of tribes that are not in the game.
- The damage range of a fight is complete: it left out 1% at either end, so now and then it said "15 if you win" and 14 came. It leaves out 0.1% at either end now.
- An update that waits is put in place even if you start Hearthstone again at once: it used to take 20 seconds without it. This counts from the next update on.
- The community site counted only final boards, so a card played on the way and sold was missed: cards of the low tiers looked unused, with bad places. A card now counts if it was on the board in any fight, and so do its average place, its top 4 and what it often stands together with.

### New

- The card statistics include the Timewarp's minions.

## 20270102.1252: Guides ranked by real games alone, stronger play advice

Players write the guides, and everybody's real games alone rank, rate and retire them: what authors think of their own no longer counts. The play advice comes from a network trained for longer, and the odds are more exact. And if you open Hearthstone only every few days, the overlay you get is the newest one.

### New

- A guide may have a line "Timewarp: ...": those options light up when they are offered. A guide's page on the community site lists its early cards apart.

### Gone

- Ratings authors gave their own guides: T0 to T4 come from real games only, and there is none while the games are too few.
- The program brings no guides of its own: all come from the community site, with the overlay's first sync. Those it used to bring are there too, and stay or go by real games like everybody's.
- The "Trinkets" line in guides: there are no trinkets in games now.

### Improved

- The play advice is stronger. The network is about 30 MB and comes with the update. The same exams for both, 16,384 games each, give or take 0.02:

  | Exam (mean place, lower is better) | Before | Now |
  | --- | ---: | ---: |
  | Opponents as strong as those real players meet | 2.54 | **2.37** |
  | Stronger opponents | 4.22 | **3.98** |
  | Going on from real boards of turns 5–10 | 5.41 | **5.36** |
  | Going on from whole real positions of turns 1–10 | 2.74 | **2.62** |

  The exams are new and harder: do not compare these numbers with those of earlier releases. They are from the simulator; how many places real players gain is still being measured.
- When to level up, refresh, buy, sell and keep a card is now for the network alone to decide; the program no longer leans to either side. Places in simulated games stay the same.
- When a game ends, its record and its decision trace are uploaded together at once; before, closing Hearthstone right after a game kept the trace back until the next start.

### Fixed

- A minion whose Mission is done, such as an Obsessive Artisan, is no longer taken for one that has not begun, and what a Timewarped Sergeant or The Nine Frogs have grown by counts.
- Checked again with 728 real games, which put some ten more rules right: a golden Last One Standing chooses its minions anew each time it triggers, for one, and a Scarlet Survivor has its Divine Shield in the Tavern once it has 6 Attack.
- What Tumultuous Growth casts on a Surging Sanctifier or a Gatekeeper Amalgam sets them off too.
- A random Tavern spell is never Robust Evolution, a Bounty, an Elemental Invocation or one of 23 others; the program thought it could be.
- The number on a spell in your hand or in the Tavern no longer confuses the play advice: two positions in three have such a spell, and about 4% of their first choices are put right.
- When a card can be aimed at a minion on your board or at a card in the Tavern or in your hand, the advice no longer leans towards your own board (about 1 choice in 200 was wrong for it).
- Where the lobby's tribes cannot be read and are told from the cards seen, Naga, which no lobby has this season, no longer turns up among them.
- Updates: a version that is downloaded but not yet in use no longer keeps newer ones away.
- After a reconnect, or when the overlay is opened in the middle of a game, advice and panels are back within seconds rather than on the next turn.
- Something in the log that cannot be read is skipped on its own; the panels and the advice of that game go on.
- Mac: with Hearthstone in full screen, the overlay no longer vanishes from it after another program, such as a remote desktop, leaves full screen.
- With a mistake in `config.json` the overlay says so, stays offline and leaves the file alone; before, it went online with the default settings and then wrote over it.
- Updates: a power cut or a file in use while the files change places no longer keeps the overlay from starting; when a version cannot be put in place there is one automatic restart, not one after another.
- Guide ratings and the community's statistics go by the version most people play; a wrong or made-up version number in a few records no longer changes them.
- Community site: the list shows even if a guide names a card twice; a half-written guide is not lost, and if the connection fails while publishing you can press the button again; taking a guide back needs both clicks on the same guide.
- A guide's id has 40 digits instead of 12: one could make another guide with the same id and take over its likes, which is no longer possible. Old links and the 12 digits in “Based on” still work. The likes given so far are gone: please like the guides you enjoy once more.

### Not solved yet

- It still prefers Mechs: where the lobby has them, almost nine games in ten end as Mechs.

## 20270101.1621: Stronger play advice

The play advice comes from a new network, trained from scratch on a billion decisions in the simulator. It is better than the last one in all four exams. It is about 30 MB and downloads by itself after the update.

| Exam (mean place, lower is better) | Before | Now |
| --- | ---: | ---: |
| Opponents as strong as people usually meet | 2.05 | **1.65** |
| Stronger opponents | 3.29 | **2.72** |
| Going on from a real player's board of turns 5–10 | 4.93 | **4.78** |
| Going on from a real player's whole position of turns 1–10 | 2.17 | **1.94** |

8192 games each, give or take 0.02. These are results in the simulator; how many places a person gains by following the advice is still being measured.

### Improved

- It seldom wastes Them Apples any more once the Gold is spent.

### Not solved yet

- It still prefers Mechs: with Mechs in the lobby, almost nine games in ten end as Mechs. It also goes up a tier later than strong players do.

## 20270101.1532: Advice where it was missing

In a few situations the overlay had no advice to give. Now it has.

### Fixed

- The play advice no longer disappears when Cariel improves Conviction, when Galewing picks a flight, or with Rafaam's Coin in hand ([#4](https://github.com/lihan3238/TavernCompass/issues/4), thanks to callmecaicai).
- Opponents who concede count as out.
- A rare crash when the minion a Magnetic one had joined became Golden.

### Improved

- The network behind the advice now sees everything the rules go by.

## 20270101.1339: More exact odds

The engine played 578 real games again, step by step. Of 114,000 actions, 12 came out otherwise than in the game.

### Fixed

- Odds: a ghost's trinkets, Blood Gems and global bonuses count.
- What a Refresh, a Discover and a Timewarp can offer is as likely as in the game.
- The Battlecruiser's Upgrades, and the order of what happens at the start of a turn.

### Improved

- Recorded games say what they lack, and older ones are upgraded by themselves.

## 20270101.0509: Fits every screen

With Hearthstone in a window, on a screen that is not 16:9, or on one of several screens, the overlay is where it should be.

![An example of turn 9](docs/images/overlay-en.png)

### Improved

- Windowed games, 16:10, 4:3 and ultrawide screens. In a small window the text stays readable; with several screens the overlay stays with Hearthstone.
- Point at a portrait on the leaderboard, and that player's board shows on its left, clear of the game's own card.

### Fixed

- Long English titles no longer cover the leaderboard.
