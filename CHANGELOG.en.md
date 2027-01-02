# Changelog

[中文](CHANGELOG.md). Only what you would notice. A version is the moment it was packed, in UTC. All of them are betas so far; [this is what the full release has to pass](docs/release.md#when-it-leaves-beta). Earlier versions are on the [releases page](https://github.com/lihan3238/TavernCompass/releases).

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

## 20261230.1541: Heroes in skins

### Fixed

- Some skins of Vol'jin, Saurfang, Blackthorn, Sylvanas and E.T.C. were not taken for their hero, which put statistics in the wrong place.
- Aranna and Azshara stay one hero each after they transform.
- Your own record counts by hero, no longer by skin.

## 20261230.0134: Finds Hearthstone anywhere

### Fixed

- With Hearthstone installed in an unusual place, the overlay did not find its log. It now asks the running game or Battle.net's own entry, and no longer looks in three fixed folders only.

## 20261230.0003: 154 more games checked

Another 154 real games are checked, and the rules behind the advice and the odds are more exact for it.

### Fixed

- The order of what follows from one spell; what waits for the Discover of a Battlecry; the keywords a Magnetic minion brings.
- A community node that packs its games no longer makes other requests wait (1.9 s → 0.01 s).

## 20261229.1857: Advice and guides, apart

The play advice now plays for the best place and nothing else. It no longer follows a guide; guides are for you to read and choose.

### Improved

- With no guide picked, the overlay lists those this lobby allows.
- A guide is rated from 50 games on, and says how many it still needs until then.
- The community site is simpler.
- Faster: the log is read in two thirds of the time, a first sync takes a quarter of it, and waiting for Hearthstone uses next to no processor.

### Fixed

- Spells and quests that wait for the next fight count in the odds.
- A card left over from the last game no longer adds a sixth tribe to this one.

## 20261228.1920: Duos put right

This release tests what the last one called untested, and fixes Duos.

### Duos

- Checked turn by turn against real Duos games. Fixed: your teammate and you were listed as opponents; your teammate's hero and minions were taken for yours while they fought; only one of the next two opponents had their board kept and shown; places now count four teams, with the top two as good ones; damage taken was too high.
- Duos still has no win odds or play advice. Its relay fights do not work like solo ones.

### Mac

- The overlay follows Hearthstone in a window: moving it, resizing it, switching away and back, going to full screen and back.
- Automatic updates work on a real Mac.

### A truer simulation

- A Timewarped Scroll that has already changed goes on changing. A locked card opens after the turns it has left. Of cards given together where you may play one, playing it discards the others. The simulation and the advice both follow this.

### Also

- When Hearthstone upgrades Unity, detecting the lobby's tribes no longer waits for an update from us: the overlay finds the new places to read by itself.
- In English, a long opponent row covered part of the leaderboard. It is shorter now.
- Community sites answer "not here yet" instead of an error while they are still fetching a new release.

## 20261228.1836: Now on the Mac

TavernCompass now runs on the Mac, with everything the Windows version has: lethal warnings, combat odds, opponents' boards, guide hints and play advice. It opens and closes with Hearthstone and updates itself.

### New: the Mac app

- For Apple silicon and macOS 12 or later. Download `-mac.zip`, unzip it, move TavernCompass to Applications and open it. macOS stops it the first time: click Open Anyway in System Settings, Privacy & Security. You only do this once. Steps are in the [README](https://github.com/lihan3238/TavernCompass/blob/main/README.en.md#mac).
- It does not read the game's memory and asks for no permission. Tribes are told from the cards seen, so the first turns may miss some.
- Tested full screen on an M1 MacBook Air with the Chinese client. The game in a window and the global client are untested; please open an issue if something is off.
- If Hearthstone does not start right after you installed Battle.net, or the overlay finds no log: quit both completely and open Battle.net from Applications.

### Community site

- The download button fits your system, with a link for the other one beside it.

Nothing changes in what the Windows version does.

## 20261227.2105: Ready for a larger community

This version prepares for a larger community. Dozens of community nodes and overlays were rehearsed on one computer: joining, leaving, going back to backups, with wrong clocks and damaged data, some of them giving wrong data on purpose. What that brought to light is fixed.

### Fixed

- When the line broke in the middle of a copy and the other node then went back to a backup, a few games already accepted could be lost. What is here now stays until the whole part has arrived.
- One damaged spot on a node's disk stopped everybody from copying that node, and its own statistics for good. Now only that spot is left out; the node finds it by itself and fetches it again from another node.
- After a node went back to a backup and wrote on in a second history, anyone who passed on its new head but not the items could leave overlays and nodes with the first history stuck, without its new games. The older signed heads that prove what is here are now kept and shown to that node, so it learns that there are two histories and goes on in a new log.
- Once a node had found 64 others, a new node was never copied. One that announces its address now takes the place of another.
- An overlay whose database was damaged by a power cut would not start any more. It now recovers: the damaged file of your games is kept aside and every readable game moves into a new one; community data is downloaded again, and games not yet sent are queued again.

### Improved

- Connections to a node are kept, and several parts are fetched at once. First sync from the public node: 4.9 s → 2.0 s for an overlay, 15 s → 4 s for a new node; the longer the line, the larger the gain (about 8 times at a round trip of 200 ms).
- A node takes in a game and answers an overlay 3–4 times faster.

## 20261227.1949: Older logs are read again

### Fixed

- Logs of games played before the afternoon of 25 December are in an older format, and updated overlays no longer read them. They are read again and turned into up-to-date decision traces (uploaded only if uploading is on), and they count towards the 300 MB limit again: the oldest go first.

### Privacy

- Community nodes no longer take game records with fields the protocol does not list. The logs are public, and one more field can be enough to tell a player apart. Older overlays sent the rating rounded down to a thousand; current ones do not, and nodes now refuse it.

## 20261227.1931: The mirror moves

### Community sites


- The mirror of the overlay's releases is now at `/release/`, an address no API version changes. The table of the open API no longer has a lone `v2` in it.
- Installed overlays are not affected: the old address still answers, and they update themselves as usual.
- Community sites change to this version by themselves within the hour. Until then, new overlays update from GitHub.

## 20261227.1138: The rules agree, action by action

In 152 games of ours and the community's, 18118 actions, the board the engine works out is now the real one every time.

### Fixed

- A Lockbox opens as your turn ends, so what comes out sets off Peggy Sturdybone before the fight.
- A triple is made as soon as the third copy is in your hand, before the next Discover.
- A Hero Power you Discover is a card Discovered: Hooktusk, Master Marauder answers it.
- When a sale opens a Discover, "after you sell a minion" comes after the pick; so does the Tavern's refill with Timewarped New Recruit.
- Easterly Winds has the spell bonus of the moment it was cast, and keeps it.
- Reef Explorer still finds a type beside an Amalgam.
- With an Ashen Corruptor on the board your last Health can pay for a card.
- Growing Oozes discarded together, and two Echoing Roars in one action, have the right numbers.
- Magnetic Mechs that were buffed before you attached them are counted as they came, so none of their Deathrattles or end-of-turn effects is missed.
- A Friend of a Friend just sold and the Attack a Humming Bird gave in the last fight are no longer part of the board.

After the update the overlay reads its kept logs again and uploads their game records once more.

## 20261227.1031: More exact rules

36 games shared by the community were checked against the rules; the play advice uses what was corrected.

### Fixed

- Cariel's Conviction counts the improvements already chosen.
- Timewarped Zerus offers its two forms by itself, when played and at the start of every turn after.
- Nether Pendant and Weighted Gauntlets are read with what they give now.
- Infinite Toki's Refresh has its usual number of minions, two of them a Tier higher.
- Hooktusk, Master Marauder also buffs itself.
- A Golden Patron Gatherer starts its Mission anew; Dancin' Deryl's hat comes before the Battlecry; Friend of a Friend works.

## 20261227.0833: The first beta with play advice

### New

- Advice in the shop phase: what to do next. With no comp picked it weighs everything; pick a guide and it follows it. The network (about 35 MB) arrives by itself a few minutes after the update.
- Everything is in Chinese and English: the overlay, the guides, the community site.
- Guides are sorted and coloured by what this lobby can bring together.
- Community sites keep signed logs: the sites that copy one cannot change it, and a site that rewrites its own is found out; your PC no longer spends half a second of proof of work per game.
- The overlay speaks the language of your Hearthstone, or the one you pick in its menu.
- Fixes from a deep round of testing.
