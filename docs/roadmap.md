# Planned and declined

## Planned, by value

1. **The play advice**: it levels up later than people do, and how far it gets in the late game is not known. Progress and plans are in [ai/EXPERIMENTS.md](../ai/EXPERIMENTS.md).
2. **Edge cases that must happen first**: spectating; rerolling a hero (`BACON_NUM_MULLIGAN_REFRESH_USED` is on in the client, and nobody used it in 76 logged games). Make a fixture of the first one, then check the parsing.
3. **Duos**: the place to hover on the leaderboard should be the team's place × 2 − `BACON_DUO_PLAYER_FIGHTS_FIRST_NEXT_COMBAT`; where the portraits are drawn needs a screenshot of a Duos game; odds need an engine that can fight in relay.
4. **Checks against a screenshot**: Bob's buttons and where the Gold is; the small marks on hero choices and where a hovered card appears (cards in the tavern are checked); whether the game always shows the anomaly's text (if so, stop showing it).
5. **Variants within a guide**: one guide that describes several ways to come together, counted apart by the nodes.
6. **Next steps of decentralization**: see [decentralization.md](decentralization.md), "以后".

## Declined

- Weighting games that somebody else in the same lobby vouches for: a forger can supply the witnesses too. Reasons in [decentralization.md](decentralization.md).
- Finding which portrait is hovered: the cursor's position is enough.
- Deities, trinkets and "left" on the hover card: the deity is the same for the whole lobby and its size is already in the odds; the game's own hover shows trinkets; the log does not say that an opponent conceded or dropped out (tag 3479 appears only on ourselves).
- Reading memory on the Mac (needs an administrator's permission); Macs with Intel chips.
- **Comps found in the games automatically** (the user, 2027-01-02: the community writes the guides). Cards that stand together on boards more often than their tribe explains were grouped into comps with cards, turn and rating. On 3505 late boards of 962 real games they covered 40% of later boards (guides 30%), but only 32 of 49 stood together on later days by more than tribe and tiers explain. In a simulated community with a known answer about half matched no true comp, and nearly all of those got T0 to T2: good cards of one tribe and stage look like a comp. Counting a board's mean tier into what chance explains brought those that match none from 32–38% to 9–12%, for a fifth less real coverage.
- Rating points: no player cares, and they do not pick out hard games ([ai/experiments/real-games.md](../ai/experiments/real-games.md)). Names of opponents; the board of a teammate in Duos.
- Skipping animations by "reconnecting": that interferes with the connection.
- Guessing what the engine cannot reproduce: the anomaly's rules, the size of an opponent's deity.
