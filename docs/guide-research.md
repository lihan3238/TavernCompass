# Where guides come from, how they are checked, which stay

For whoever maintains the repository's `guides/`. File format: [guide-format.md](guide-format.md); rating from real games: [comp-rating.md](comp-rating.md). Run commands from the repository root, after `cd tools/complab && cargo build --release`; to run on another Windows machine, add `COMPLAB_HOST=<its ssh name>`.

**Retire old ones promptly.** As soon as a new version comes out that is clearly stronger in playouts and has the same mechanism, the old version gives way, without waiting for enough real-game samples; without a new version, a guide is retired only when it is weak both in playouts and with real players; once there are numbers from real games, overturn the verdict by them. Placement with only the network or the rule bot does not retire one.

**Strength in playouts is not the strength real players get**: over the 15 guides for which there are 3 or more real players' boards with most of the core assembled, the rank correlation between the two is only 0.05 (2026-12-27). Those at only 8%–32% in playouts that real players assembled and won 60% to 90% with are 法术野兽 (spell Beasts), 电表亡灵 (an Undead comp) and 吞噬恶魔 (devouring Demons): either the "expert" cannot play them, or real players go for them in favourable positions. So a playout saying strong can be trusted (dealt into hand it does beat real players' top two), and for weak, look at real players.

## Sources

Two files in the repository: `匿名.txt` is one player's own, and the content kept is not changed; `推演.txt` is made by playouts with `tools/complab.py`, those adapted from an original say `基于` (Based on), and the numbers from playouts and real players are in the comments before each one. A retired one is deleted whole from its file (the original of “中立光牙” (neutral Lightfang) is kept, and gives way through the new version's `基于`), with its id and reason written into `_作废.txt` (the retired list): community nodes and players still hold the same guide, and the overlay skips it by id. Only CC0 is accepted.

The strongest are 中立光牙 (98%) and 挂机龙君 (the A. F. Kay / dragon lord comp, 97%), both players' originals.

Bilibili columns block automated fetching; do not work around it: have the player save the images on this machine, read them, verify the card names in the card table by attack and health, star level and card description, then generate a guide file, for their own use only.

`python -m tcai.mine` lists how many times each guide has been assembled in real boards, and the boards of real top three grouped by main tribe, with the guide each group is most like. Write a new guide only for a group no guide covers.

These sources have been tried and are unreliable:

- **Armchair design from card text alone**: 4 comps, not one of which appeared even once in real boards.
- **The network's winning boards**: in a lobby of networks only, nobody levels up, and the winners are tier 1–3 cards that never appear late in real games. Having the network play along with a guide measures whether it can play it, not whether the comp is strong: it cannot assemble players' comps, and even with the bonus weight raised to 16 only 1–8% of final boards assemble half the core.
- **Placement of the rule bot** (tool deleted): it plays comps that rely on an activation loop badly (亡灵挤爆, Blade Collector Pirates, attacking Boars). It once merged 法术野兽 and 雷暴元素 (Tempest Elementals) into other guides, yet in real games everyone who assembled these two finished in the top three.

## Checking

```sh
python3 tools/complab.py check 攻略名          # without a name, checks all in use (--guides dir); retired ones only by name or id
python3 tools/complab.py check --quick 攻略名  # ranking only, without removing single cards
```

(`攻略名` is the guide's name.)

On turn 9, at tier 5, the finished board is dealt into hand, and the "expert", which tries two turns ahead, plays it to turn 16, against 5 reference guides and against the boards of real top two. Look at these:

- **Strength**: its rank among the references; how much remains when it is only assembled on turn 11.
- **How much worse it gets with each card removed** (replaced by the first support card): only those that make it worse go into the core; those whose "difference is within the error" go into support.
- **How much stronger "not buying support cards" is**: the expert spends money on support cards, so listing more makes it weaker (spell Pirates with 5 listed is 15–21 points below 1 listed). If the gap is large, list fewer, and use the higher number when comparing with other guides.
- **Who is still on board on turn 16**: if the engine cards are all gone, state in `要点` (Tips) on which turn to pivot.
- **How many refreshes on average to assemble the core, and how many people in real games nearly assembled it**: strength is "once assembled"; whether it can be assembled only real games can tell.
- **The win rate of real players who assembled most of the core against real players' boards of the same turn**: no "expert" is involved, and with enough people (3 or more) this decides. When the two differ widely, mostly the expert cannot play it, or the engine computes some card wrong (“亡灵挤爆” is 17% in playouts and 64% for real players on turn 14: the permanent stats Catacomb Crasher gives in combat were thrown away after the fight).

**Judge how hard to build and how strong separately**: difficulty by the number of refreshes and "assembled late", strength by the turns after it comes together. A board that only rises late is normally weak in the first few turns, and is not dropped for that.

Positions and spells to keep in hand are read from `要点`, through the phrases “成型阵容：甲、乙×2” (finished board: A, B×2) and “某法术别用掉” (do not use up such-and-such spell), so write these two precisely. When the engine's reading of some card has no evidence from logs, state in the guide's comments which reading is used and what the result is under the other one.

## Exploring and improving

```sh
python3 tools/complab.py explore 草稿.txt 种族...            # find new synergies, about 3 minutes on 18 threads (`COMPLAB_THREADS=18`)
python3 tools/complab.py improve 草稿.txt 攻略名或编号...    # rebuild from a guide's own cards, and compare with the original under the same conditions
```

(`草稿.txt` is a draft file, `种族` tribes, `攻略名或编号` guide names or ids.)

`explore` deals pairs of cards to the rule bot to try, picks those "much stronger together than alone" that are not in an existing guide, fills them out card by card into full boards, and plays them against the references. With “剧烈生长亡灵” (Tumultuous Growth Undead) removed from the known guides, it found the same mechanism by itself, so the method works.

```sh
python3 tools/complab.py evolve 记录.json --minutes 15   # find the strongest board for each tribe and three difficulty levels, 4 threads; run again to carry on searching
python3 tools/complab.py judge 记录.json                 # give the best two of each cell to the "expert", against real boards not used in the search
python3 tools/complab.py swaps 卡名...                   # how much worse a board gets with each card removed, and who can replace it, about half a minute
```

(`记录.json` is the record file, `卡名` card names.)

For a different mechanism: `evolve 记录.json --around 主角牌... --without 用滥的引擎牌...` (lead cards, overused engine cards) finds the strongest board for each lead card, with the banned cards not allowed. 养大酒馆再吞 (grow the Tavern, then devour), 唤魔师双龙 (Evoker twin Dragons) and 裂地飓风元素 (a quake-and-hurricane Elemental comp) were found after banning Desert Duelist, Temple Keeper, Efficient Engineer, Eclectic Musician, Bloodfin Scholar and Tichondrius. Tried, not strong, not taken in: 磁力枪骑士 (a Magnetic comp) 21%, 蛙鸣魔法师野兽 (Ribbiting Magician Beasts) 39%.

`evolve` keeps the best per cell (MAP-Elites, quality-diversity search; 1904.10656 uses it to build Hearthstone decks), so everything does not turn into the same set of Mechs. It starts from the guides and the boards of real top four, the rule bot scores, it tries over two thousand boards a minute, and after 15 minutes it hardly improves. The rule bot's score gets exploited, and counts only once it passes `judge`. `swaps` shows which card is truly core: removing it makes the board worse and nothing fills in.

What comes out is a draft; it is a guide only after going through "Checking" and writing down the core, how to get there and when to pivot. Before writing, see who real players who went this way still have on board: one cannot die in playouts, so a draft that relies on self-damage will not bring cards that rewind the damage (“自伤吞噬” (self-damage devour) loses 10 health every turn, and all 12 real players who built it had cards such as Soul Rewinder on board). One that swaps out the original's signature cards does not count as an improved version.

## How to write one

- Core holds only what cannot be done without; early cards and those sold once it comes together go into `过渡` (Early); for the finished board, state the tier and the turn.
- A change to someone else's guide is written as a new version with `基于` added, and put in `guides/推演.txt` (CC0). Do not change the content of a player's own guide file: the id changes with it.

## Review and retention

1. `python -m tcai.audit` (in `ai/`; `--guides folder` for another set, `--only name` for just some) checks each one: fewer than 2 core cards, or mostly rotated out (`guides.review`), fails; then it counts how many people in real games assembled it and their average place. Other doubts are only pointed out.
2. In the end, look at the rating from real games on the community node.
