"""Traces as older overlays wrote them, read as today's format (taverncompass/trace.py).

The nodes keep a trace as it was sent, for 180 days (docs/protocol.md, "决策轨迹"), and an overlay that has not been updated yet
still sends the format of its day; most of the real games there are can be read only through here. `upgrade` is for whoever
reads traces (tcai.games, tcai.pull); the overlay only writes them.

When trace.VERSION goes up, UPGRADES gets the steps that make what the version before wrote alike; what they cannot make up
for they name in "lacks". A version no node holds any more goes, with its steps, and commons/items.py TRACE_FROM with it.
"""
from taverncompass.game import DEVOUR, DOUBLE, KNOCKOFF, KNOCKOFF_TIMES, ONCE, RAGE
from taverncompass.trace import VERSION, kept, late, magnets, marked, packed, results

LASTS = {"BGS_Treasures_022", "BGS_Treasures_023", "BGS_Treasures_029", "BGS_Treasures_033"}  # Darkmoon Prizes for the whole game
WINNER, EVIDENCE = "BG34_Treasure_606", "BG24_Reward_363"  # Timewarped Big Winner!, Ethereal Evidence
KEY = "BG31_881"  # Time Management, and what stood in version 22 for one that is due


def with_ours(c: dict, **changed) -> dict:
    """A combat with something else on our side."""
    ours, theirs = c["sides"]
    return {**c, "sides": [{**ours, **changed}, theirs]}


def _time_management(t: dict) -> dict:
    """What a Time Management put off to the next turn gives: settled as it was cast, by the card in hand or, where
    another card cast it, the Tavern spells' bonus then (32 games, all as the minions' own marks had it after)."""
    if not any(KEY in d["s"].get("me", {}).get("player", {}) for d in t["decisions"]):
        return t

    def told(player):
        new = {k: v for k, v in player.items() if k != KEY}
        return {**new, **{k: v for k, v in zip(("TIME_ATK", "TIME_HP"), due) if v}} if KEY in player else new

    due, usual, steps, combats = (0, 0), (0, 0), [], {c["t"]: c for c in t["combats"]}
    for s, d in zip(kept(t), t["decisions"]):
        player, a = s["me"]["player"], d["a"]
        due = (due if any(due) else usual) if KEY in player else (0, 0)
        s = {**s, "me": {**s["me"], "player": told(player)}}
        card = s["hand"][a["i"]] if a["k"] == "play" else {}
        atk, hp = usual = tuple(2 + player.get(f"TAVERN_SPELL_{x}_INCREASE", 0) for x in ("ATTACK", "HEALTH"))
        if card.get("card") == KEY and a.get("sub") == 1:
            due = (due[0] + card["data"], due[1] + card["data"] - atk + hp)
        steps.append((s, a))
        if a["k"] == "end" and (c := combats.get(s["turn"])):
            combats[s["turn"]] = with_ours(c, player=told(c["sides"][0]["player"]))
    return {**t, "decisions": packed(steps), "combats": list(combats.values())}


def _from_actions(t: dict) -> dict:
    """What only the actions tell: whether the turn's first card was bought already, for a Double Headliner; how
    many Refreshes a Knockoff Wisdomball still makes helpful; what a minion had whose sale opened a choice. And
    the Hero Power that was there once (`game.ONCE`). What was no decision goes."""
    steps, turn, bought, helpful, sold, once = [], None, False, 0, None, set()
    for s, d in zip(kept(t), t["decisions"]):
        a, hand = d["a"], s["hand"]
        turn, bought = s["turn"], bought and s["turn"] == turn
        me = s["me"]
        once |= ONCE & set(me["powers"])
        for card in sorted(once - set(me["powers"])):
            k = sorted([*me["powers"], card]).index(card)
            me = {**me, "powers": [*me["powers"][:k], card, *me["powers"][k:]]}
            s = {**s, "power_uses": {**s["power_uses"], card: 0}, "power_games": [*s["power_games"][:k], 0, *s["power_games"][k:]],
                 "power_off": [i + (i >= k) for i in s["power_off"]]}
        if bought and DOUBLE in me["extras"]:
            me = {**me, "extra_data": {**me["extra_data"], DOUBLE: [1]}}
        if helpful:
            me = {**me, "player": {**me["player"], KNOCKOFF: helpful}}
        s = {**s, "me": me}
        by = s.get("choice", {}).get("by", {})
        if sold and (by.get("k") == "sell" or by.get("card") == DEVOUR):
            s["choice"] = {**s["choice"], "by": {**by, "sold": sold}}
        if a["k"] == "choose" and "i" not in a:
            continue  # a click on what was not offered
        steps.append((s, a))
        bought = bought or a["k"] == "buy"
        gone = a["i"] if a["k"] == "sell" else a["target"]["i"] if a.get("card") == DEVOUR and a.get("target") else None
        if gone is not None and gone < len(me["minions"]):
            sold = [me["minions"][gone][x] for x in ("atk", "hp")]
        if a["k"] == "refresh":
            helpful = max(helpful - 1, 0)
        elif a["k"] == "play" and hand[a["i"]]["card"] == KNOCKOFF:
            helpful += KNOCKOFF_TIMES
    return {**t, "decisions": packed(steps)}


def _hands(t: dict) -> dict:
    """The spells our hand held in each fight, which were not recorded: those of the turn's last state, in their places
    among the minions. What came as the turn ended is not known."""
    last, combats = {s["turn"]: s["hand"] for s in kept(t)}, []
    for c in t["combats"]:
        minions, hand = list(c["sides"][0].get("hand", [])), []
        for card in last.get(c["t"], []):
            if card.get("spell"):
                hand.append(card)
            elif minions and minions[0]["card"] == card["card"]:
                hand.append(minions.pop(0))
        combats.append(with_ours(c, hand=hand + minions) if hand else c)
    return {**t, "combats": combats}


def _lasting(t: dict) -> dict:
    """What lasts after its card is gone and was not recorded: Darkmoon Prizes, a Timewarped Big Winner! (with the
    turns until it asks again), the Ethereal Evidence another Reward stands for."""
    steps, combats, told, cast = [], {c["t"]: c for c in t["combats"]}, {}, 0
    for s, d in zip(kept(t), t["decisions"]):
        a, source = d["a"], s.get("choice", {}).get("source")
        if WINNER in told:  # a visit to the Timewarp comes before it counts down; none while it asks
            visit = s["turn"] > cast and s.get("choice", {}).get("kind") == "timewarp"
            told["WINNER_TURNS"] = 0 if source == WINNER + "pe" else 3 - (s["turn"] - visit - cast) % 3
        now = {k: v for k, v in told.items() if v and not (source == WINNER and k.startswith(("WINNER", source)))}
        s = {**s, "me": {**s["me"], "player": {**s["me"]["player"], **now}}}
        steps.append((s, a))
        card = s["hand"][a["i"]]["card"] if a["k"] == "play" else ""
        if card in LASTS or card == WINNER:
            told[card] = told.get(card, 0) + 1
            cast = s["turn"]
        if source == EVIDENCE + "e":
            told[EVIDENCE] = 1
        if a["k"] == "end" and now and (c := combats.get(s["turn"])):
            combats[s["turn"]] = with_ours(c, player={**c["sides"][0]["player"], **now})
    return {**t, "decisions": packed(steps), "combats": list(combats.values())}


def _ties(t: dict) -> dict:
    """After a tie, whether the last fight that was none was lost."""
    steps, lost, before = [], {}, False
    for turn, result, *_ in t["turns"]:
        before = lost[turn] = result == "L" or result != "W" and before
    for s, d in zip(kept(t), t["decisions"]):
        if s.get("result") == "T" and lost.get(s["turn"] - 1):
            s = {**s, "beaten": True}
        steps.append((s, d["a"]))
    return {**t, "decisions": packed(steps)}


def _armed(t: dict) -> dict:
    """Y'Shaarj's power was used: what it does comes in the fight. Of an opponent's nobody knows."""
    steps, combats, used = [], {c["t"]: c for c in t["combats"]}, 0
    for s, d in zip(kept(t), t["decisions"]):
        me, a = s["me"], d["a"]
        if used == s["turn"]:
            s = {**s, "me": {**me, "power_data": {**me["power_data"], RAGE: [1, 0, 0, 0]}}}
        steps.append((s, a))
        if a["k"] == "power" and a["card"] == RAGE:
            used = s["turn"]
        if a["k"] == "end" and used == s["turn"] and (c := combats.get(used)):
            combats[used] = with_ours(c, power_data={**c["sides"][0]["power_data"], RAGE: [1, 0, 0, 0]})
    return {**t, "decisions": packed(steps), "combats": list(combats.values())}


def _picks(t: dict) -> dict:
    """What the same card's question before was answered with, by the decision before."""
    steps, before = [], None
    for s, d in zip(kept(t), t["decisions"]):
        choice = s.get("choice") or {}
        if choice.get("nth") and before:
            s = {**s, "choice": {**choice, "picked": before}}
        a = d["a"]
        steps.append((s, a))
        before = choice["options"][a["i"]]["card"] if a["k"] == "choose" and choice and a.get("i") is not None else None
    return {**t, "decisions": packed(steps)}


def _order(t: dict) -> dict:
    """An opponent without Health is out, one who conceded with Armor left too, and one behind another who is. The Hero
    Power that acts once stands last, and once."""
    def powers(had):
        once = ONCE & set(had)
        return [i for i, x in enumerate(had) if x not in once] + [had.index(x) for x in sorted(once)]

    steps = []
    for s, d in zip(kept(t), t["decisions"]):
        had = s["me"]["powers"]
        if (now := powers(had)) != list(range(len(had))):
            s = {**s, "me": {**s["me"], "powers": [had[i] for i in now]}, "power_games": [s["power_games"][i] for i in now],
                 "power_off": [k for k, i in enumerate(now) if i in s["power_off"]]}
        out = lambda o: o["dead"] or o["health"] is not None and o["health"] <= 0  # noqa: E731
        gone = min((o["place"] for o in s["opponents"] if out(o) and o["place"]), default=9)
        s = {**s, "opponents": [{**o, "dead": out(o) or o["place"] > gone} for o in s["opponents"]]}
        steps.append((s, d["a"]))
    sides = lambda c: [{**x, "powers": [x["powers"][i] for i in powers(x["powers"])]} if x.get("powers") else x for x in c["sides"]]  # noqa: E731
    return {**t, "decisions": packed(steps), "combats": [{**c, "sides": sides(c)} for c in t["combats"]]}


# version -> the steps that make of a trace of the version before one of it, in order; a step gives None for one of no use
UPGRADES = {23: [_time_management, _from_actions, magnets, _hands, _picks, results, _ties, _lasting, _armed, marked], 24: [_order, late, marked]}


def upgrade(t: dict) -> dict | None:
    """A trace of any version the nodes keep as VERSION writes it; None: of no use, or of a newer program."""
    if t["v"] > VERSION:
        return None
    for v in range(t["v"] + 1, VERSION + 1):
        for step in UPGRADES[v]:
            t = step(t)
            if t is None:
                return None
    return {**t, "v": VERSION}
