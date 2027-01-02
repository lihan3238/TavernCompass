"""Tracker regression tests on a real (anonymized) China-server Power.log with two finished games.

Expected values were checked against HDT, which reads results and lobby tribes from game memory:
game 1 Maiev finished 8th, game 2 Chef Nomi finished 1st with demon/pirate/mech/beast/quilboar.
"""
import contextlib
import copy
import io
import time
import unittest
from unittest import mock

from taverncompass import events as ev, pool
from taverncompass.game import DRAG_SELL, HUM, Tracker, _merged, _minion_input, _play_minions
from taverncompass.logparse import Entity, Game, PowerLog
from taverncompass.panels import between, ingame

from .helpers import (AKAZAMZARAK, AKAZAMZARAK_FOLDER, CONCEDE, CONCEDE_FOLDER, HAND_SCOUT, HAND_SCOUT_FOLDER,
                      LAST_LEAVES, LAST_LEAVES_FOLDER,
                      RECONNECT, RECONNECT_FOLDER, SHARED_ROUND, SHARED_ROUND_FOLDER, TAVISH, TAVISH_FOLDER,
                      FIXTURE, FOLDER, fixture_bytes, replay, summarize)


class TrackerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tracker, cls.events = replay()
        cls.g1, cls.g2 = [e.game for e in cls.events if isinstance(e, ev.GameStarted)]

    def of(self, cls, game=None):
        return [e for e in self.events if isinstance(e, cls) and (game is None or e.game is game)]

    def test_hero_offer_and_pick(self):
        self.assertEqual([c for c, _ in self.g1.hero_offer.options],
                         ["BG20_HERO_100", "TB_BaconShop_HERO_59", "TB_BaconShop_HERO_62", "BG22_HERO_200"])
        self.assertEqual((self.g1.hero_card, self.g1.hero_name), ("TB_BaconShop_HERO_62", "玛维·影歌"))
        self.assertEqual((self.g2.hero_card, self.g2.hero_name), ("BG21_HERO_020", "厨师曲奇"))
        self.assertEqual(len(self.of(ev.HeroOffered, self.g1)), 1)
        self.assertEqual(self.g1.hero_offer.logged_at, "11:15:04")

    def test_locked_heroes(self):
        # no season pass: two of the four offered heroes are locked
        self.assertEqual(self.g1.hero_offer.locked, {"BG20_HERO_100", "BG22_HERO_200"})
        self.assertEqual(len(self.g2.hero_offer.locked), 2)
        self.assertNotIn(self.g2.hero_card, self.g2.hero_offer.locked)

    def test_lobby_races(self):
        # HDT reads these from memory; here every one is confirmed by a single-subset card
        self.assertEqual(self.g1.lobby_races, ["BEAST", "DRAGON", "MECHANICAL", "QUILBOAR", "UNDEAD"])
        self.assertEqual(self.g2.lobby_races, ["BEAST", "DEMON", "MECHANICAL", "PIRATE", "QUILBOAR"])
        self.assertEqual(self.g1.confirmed_races, set(self.g1.lobby_races))
        self.assertEqual(self.g2.confirmed_races, set(self.g2.lobby_races))  # a Demon+Naga card adds no Naga

    def test_a_tribe_on_dual_minions_only_is_not_guessed(self):
        t = Tracker()
        t.game = ev.BgGame(hero_card="H")
        t.parser.game = Game()
        for n, tribe in enumerate(("NAGA", "UNDEAD"), 1):  # Ominous Seer: a Naga first, a Demon second; no lobby has Naga
            t.on_entity(t.parser.game, Entity(n, "X", tags={"CARDTYPE": "MINION", "TECH_LEVEL": "2", "CARDRACE": tribe}))
        self.assertEqual(t.game.lobby_races, ["UNDEAD"])

    def test_a_card_of_another_lobby_is_no_sixth_tribe(self):
        t = Tracker()
        t.game = ev.BgGame(hero_card="H", confirmed_races={"ABERRATION", "ELEMENTAL", "MECHANICAL", "MURLOC"})
        t.parser.game = Game()
        for n, tribe in enumerate(("UNDEAD", "PIRATE"), 1):  # a Pirate of my warband last game
            t.on_entity(t.parser.game, Entity(n, "X", tags={"BACON_SUBSET_" + tribe: "1"}))
        self.assertEqual(t.game.lobby_races, ["ABERRATION", "ELEMENTAL", "MECHANICAL", "MURLOC", "UNDEAD"])

    def test_tribes_known_during_hero_pick(self):
        # an offered Mech hero is only in the pool when Mechs are: known before any shop
        first = [e for e in self.of(ev.RacesChanged, self.g1)][0]
        self.assertEqual((first.state[0], first.state[4]), (0, ("MECHANICAL",)))
        self.assertEqual(self.g1.final_board[1].card_id, "BG34_Giant_041")

    def test_loss_placement_comes_from_death_copy(self):
        # The place at death is written to a SETASIDE copy of the hero (8); after STATE=COMPLETE the
        # original hero entity gets a stale 7 that collides with another player's 7. HDT shows 8th.
        self.assertTrue(self.g1.completed)
        self.assertEqual((self.g1.placement, self.g1.turn), (8, 8))

    def test_win_placement(self):
        # PLAYSTATE=WON comes just before the place=1 tag change.
        self.assertTrue(self.g2.completed)
        self.assertEqual(self.g2.placement, 1)

    def test_game_end_events(self):
        self.assertEqual([(e.game.hero_card, e.game.placement) for e in self.of(ev.GameEnded)],
                         [("TB_BaconShop_HERO_62", 8), ("BG21_HERO_020", 1)])

    def test_seed_and_times(self):
        self.assertEqual((self.g1.game_seed, self.g2.game_seed), ("1474019145", "1503672337"))
        self.assertEqual((self.g1.game_type, self.g1.build), ("GT_BATTLEGROUNDS", "258741"))
        self.assertLess(self.g1.started_at, self.g1.ended_at)
        self.assertLess(self.g1.ended_at, self.g2.started_at)

    def test_tier_progression(self):
        self.assertEqual([e.state[:2] for e in self.of(ev.TierChanged, self.g1)],
                         [(2, 2), (4, 3), (5, 4), (6, 5), (8, 6)])

    def test_timewarp_offer(self):
        tw = [o for o in self.g1.offers + self.g2.offers if o.source_card == "BG34_BlackMarket"]
        self.assertEqual(len(tw[0].options), 5)
        self.assertEqual(tw[0].picked[0][0], "BG34_Giant_041")

    def test_deity_and_board_tribes(self):
        self.assertEqual(self.g1.deity_dbf, 132510)  # N'Zoth; not in play: no Aberrations in either lobby
        self.assertIsNone(self.g1.anomaly_dbf)
        self.assertNotIn("神明", ingame.left_block(self.g1).text())
        self.assertEqual(self.g2.comp, "MECHANICAL")
        self.assertEqual(self.g1.comp, "MIXED")

    def test_opponents(self):
        opp = self.g1.opponents
        self.assertEqual(len(opp), 7)  # everyone but us
        self.assertEqual((opp[4].hero_name, opp[4].tier, opp[4].board_turn), ("狂风之翼", 6, 8))
        self.assertEqual(len(opp[4].board), 7)
        self.assertEqual(opp[6].hero_name, "伊瑟拉")
        ours = {m.card_id for m in self.g1.final_board}
        for o in opp.values():  # combat boards are theirs only
            self.assertFalse({m.card_id for m in o.board} & ours - {"BG24_715"}, o.hero_name)
        self.assertEqual(self.g1.tier_turns, {2: 2, 3: 4, 4: 5, 5: 6, 6: 8})

    def test_lobby_health_triples_deaths(self):
        # Each seat has one persistent leaderboard hero (SETASIDE, not ours): health is
        # HEALTH + ARMOR - DAMAGE there; the per-combat copies are removed after each fight.
        o1, o2 = self.g1.opponents, self.g2.opponents
        self.assertEqual((o1[3].hero_name, o1[3].triples), ("伊特努丝", 1))
        self.assertEqual((o1[6].hero_name, o1[6].health, o1[6].dead_turn), ("伊瑟拉", -4, 8))  # died with us
        self.assertEqual(sum(o.dead_turn is None for o in o1.values()), 6)
        self.assertEqual((o2[5].triples, o2[2].triples), (2, 1))
        # we won: all seven died, and a later death means a better place
        self.assertTrue(all(o.dead_turn for o in o2.values()))
        by_place = sorted(o2.values(), key=lambda o: o.place)
        self.assertEqual([o.dead_turn for o in by_place], [13, 11, 11, 10, 10, 9, 7])
        self.assertEqual([o.place for o in by_place], [2, 3, 4, 5, 6, 7, 8])

    def test_lobby_changes_once_per_batch(self):
        # the leaderboard places flap while the client re-sorts it: one event per input batch
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        t = Tracker()
        t.set_log_path("Hearthstone_2026_12_14_11_13_03")
        n = [sum(isinstance(e, ev.LobbyChanged) for e in t.feed_lines(lines[i:i + 2000]))
             for i in range(0, len(lines), 2000)]
        self.assertLessEqual(max(n), 1)
        self.assertGreater(sum(n), 20)

    def test_combat_inputs(self):
        # Every combat's two warbands are recorded as combat starts, with the outcome when it ends:
        # the data a combat simulator is measured against.
        cs = list(self.g2.combats.values())
        self.assertEqual("".join(c["result"] for c in cs), "TLLLLWWLWWWWW")
        self.assertTrue(all(c["first"] in (0, 1) for c in cs))
        c = self.g2.combats[9]
        me, them = c["sides"]
        self.assertEqual((me["hero"], me["tier"], me["health"], c["cap"]), ("BG21_HERO_020", 6, 1, 15))
        self.assertEqual(len(me["minions"]), 7)
        golden = me["minions"][2]
        self.assertEqual((golden["card"], golden["atk"], golden["hp"], golden["golden"]), ("BG37_180_G", 11, 7, True))
        self.assertEqual(golden["kw"], {"DIVINE_SHIELD": 1})  # not the CANT_ATTACK of combat setup
        self.assertIn("BG20_GEMe", golden["ench"])
        self.assertEqual((them["hero"], them["tier"], len(them["minions"])), ("TB_BaconShop_HERO_42_SKIN_B", 4, 7))

    def test_turn_records(self):
        # results from BACON_WON_LAST_COMBAT and DAMAGE_DEALT_TO_HERO_LAST_TURN on our player entity;
        # the damage taken matches our hero's armor and health each round
        r1 = list(self.g1.turns.values())
        self.assertEqual([(r.opponent, r.result, r.taken) for r in r1][:3], [(4, "L", 2), (1, "L", 3), (2, "L", 5)])
        self.assertEqual([r.health for r in r1], [46, 43, 38, 29, 23, 15, 2, -10])
        self.assertEqual(sum(r.rerolls for r in r1), 8)
        r2 = list(self.g2.turns.values())
        self.assertEqual("".join(r.result for r in r2), "TLLLLWWLWWWWW")
        self.assertEqual([r.dealt for r in r2 if r.result == "W"], [10, 10, 15, 15, 31, 21, 27])
        self.assertEqual((sum(r.rerolls for r in r2), sum(r.freezes for r in r2)), (19, 1))
        self.assertEqual(r2[0].opponent, 6)  # the first opponent comes in the CREATE_GAME player block

    def test_choice_categories(self):
        self.assertEqual([o.category for o in self.g1.offers], ["timewarp", "timewarp"])
        cats = {(o.source_card, o.category) for o in self.g2.offers}
        self.assertEqual(cats, {("BG34_BlackMarket", "timewarp"), ("TB_BaconShop_Triples_01", "triple"),
                                ("BG21_HERO_020p", "hero_power"), ("BG29_503", "discover"), ("BG28_521", "discover")})
        self.assertEqual(self.g1.hero_offer.category, "hero")

    def test_line_by_line_equals_batch(self):
        t = Tracker()
        t.set_log_path("Hearthstone_2026_12_14_11_13_03")
        events = []
        for line in fixture_bytes().decode("utf-8").splitlines(keepends=True):
            events += t.feed(line)
        events += t.close()
        self.assertEqual(summarize(events), summarize(self.events))


class LifecycleTest(unittest.TestCase):
    """Edge cases built by cutting the real log."""

    @classmethod
    def setUpClass(cls):
        cls.lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        starts = [i for i, l in enumerate(cls.lines) if "CREATE_GAME" in l]
        cls.g2_start = starts[1]

    def test_log_ends_mid_game(self):
        # game 1 cut at turn 5; game 2 follows: game 1 ends unfinished, nothing recorded for it
        cut = next(i for i, l in enumerate(self.lines) if "tag=TURN value=9" in l)
        _, events = replay(self.lines[:cut] + self.lines[self.g2_start:])
        ends = [e.game for e in events if isinstance(e, ev.GameEnded)]
        self.assertEqual([(g.hero_card, g.completed) for g in ends],
                         [("TB_BaconShop_HERO_62", False), ("BG21_HERO_020", True)])

    def test_reconnect_same_seed_keeps_game(self):
        # the client reconnects: a second CREATE_GAME with the same seed re-sends the game state
        cut = next(i for i, l in enumerate(self.lines) if "tag=TURN value=9" in l)
        header = self.lines[:self.lines.index(next(l for l in self.lines if "PlayerName=" in l)) + 2]
        _, events = replay(self.lines[:cut] + header + self.lines[cut:self.g2_start])
        starts = [e for e in events if isinstance(e, ev.GameStarted)]
        ends = [e.game for e in events if isinstance(e, ev.GameEnded)]
        self.assertEqual(len(starts), 1)
        self.assertEqual([(g.hero_card, g.placement, g.completed) for g in ends], [("TB_BaconShop_HERO_62", 8, True)])


class RealReconnectTest(unittest.TestCase):
    """A real game (2026-12-14, checked against HDT: 7th, same final board) in which the client
    reconnected at turn 6: a second CREATE_GAME with the same seed re-sends the whole state."""

    @classmethod
    def setUpClass(cls):
        _, cls.events = replay(path=RECONNECT, folder=RECONNECT_FOLDER)
        cls.g = cls.events[0].game

    def test_one_game_with_its_result(self):
        self.assertEqual(sum(isinstance(e, ev.GameStarted) for e in self.events), 1)
        self.assertEqual([(e.game.hero_card, e.game.placement, e.game.completed) for e in self.events
                          if isinstance(e, ev.GameEnded)], [("BG21_HERO_010", 7, True)])
        self.assertEqual(len(self.g.reconnected_at), 1)
        self.assertEqual(self.g.reconnected_at[0] - self.g.started_at, 6 * 60 + 43)  # 15:04:38 -> 15:11:21

    def test_the_player_may_be_listed_by_another_name(self):
        """As in a game of 2026-12-15: the lines went on naming the player as before, and the Gold was read as 0."""
        lines = fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)
        back = [i for i, x in enumerate(lines) if "GameState" in x and "CREATE_GAME" in x][1]
        name = next(i for i in range(back, len(lines)) if "PlayerID=3, PlayerName=" in lines[i])
        lines[name] = lines[name].split("PlayerName=")[0] + "PlayerName=UNKNOWN HUMAN PLAYER\n"
        _, events = replay(lines, folder=RECONNECT_FOLDER)
        self.assertEqual(summarize(events), summarize(self.events))

        def golds(lines):
            t, out = Tracker(), []
            t.set_log_path(RECONNECT_FOLDER)
            t.feed_lines(lines[:back + 6000])
            for i in range(back + 6000, len(lines), 400):
                t.feed_lines(lines[i:i + 400])
                out.append((t.recruit_snapshot({}) or {}).get("gold"))
            return out
        named = golds(fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True))
        self.assertGreater(len({g for g in named if g}), 2)
        self.assertEqual(golds(lines), named)

    def test_an_overlay_started_with_the_new_client_knows_the_game(self):
        """The client had crashed, and the overlay had closed with it: its log begins with the reconnect."""
        lines = fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)
        back = [i for i, x in enumerate(lines) if "GameState" in x and "CREATE_GAME" in x][1]
        fight = next(i for i in range(back, len(lines)) if "GameEntity tag=TURN value=12" in lines[i])
        t, whole = Tracker(), Tracker()
        for x in (t, whole):
            x.set_log_path(RECONNECT_FOLDER)
        whole.feed_lines(lines[:back])
        for a, b in ((back, fight), (fight, len(lines))):
            found = t.feed_lines(lines[a:b])
            whole.feed_lines(lines[a:b])
            g, w = t.game, whole.game
            self.assertEqual((g.turn, g.hero_card, g.tier, g.next_opponent), (w.turn, w.hero_card, w.tier, w.next_opponent))
            self.assertEqual({k: (o.hero_card, o.place, o.health, o.tier, o.triples, o.dead_turn is None) for k, o in g.opponents.items()},
                             {k: (o.hero_card, o.place, o.health, o.tier, o.triples, o.dead_turn is None) for k, o in w.opponents.items()})
            if b == fight:
                self.assertEqual([type(e).__name__ for e in found].count("TurnChanged"), 1)
                self.assertEqual((t.turn_tag, t.screen_turn), (11, 11))  # the first fight waits for its animation too
                self.assertEqual(len(t.recruit_snapshot({})["shop"]), len(whole.recruit_snapshot({})["shop"]))
        self.assertEqual((g.placement, g.completed, [r.result for r in g.turns.values()][-2:]), (7, True, ["W", "L"]))

    def test_the_first_game_of_a_client_opened_before_midnight(self):
        t = Tracker()
        t.set_log_path("Hearthstone_2026_12_26_23_50_00")
        t.feed_lines([x.replace("D 15:", "D 00:", 1) for x in
                      fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)[:3000]])
        self.assertEqual(time.strftime("%Y-%m-%d %H", time.localtime(t.game.started_at)), "2026-12-27 00")

    def test_a_line_that_fails_costs_only_itself(self):
        lines = fixture_bytes(RECONNECT).decode("utf-8").splitlines(keepends=True)
        real, n = Tracker._ours_changed, [0]

        def fails(self, game, e):
            n[0] += 1
            if n[0] % 1000 == 0:
                raise TypeError("None > 9")
            return real(self, game, e)
        with mock.patch.object(Tracker, "_ours_changed", fails):
            with self.assertRaises(TypeError):
                replay(lines, folder=RECONNECT_FOLDER)
            t, said = Tracker(), io.StringIO()
            t.lenient = True
            t.set_log_path(RECONNECT_FOLDER)
            with contextlib.redirect_stderr(said):
                t.feed_lines(lines)
        self.assertGreater(n[0], 5000)
        self.assertEqual(said.getvalue().count("TypeError: None > 9"), 1)  # told once
        self.assertEqual((t.game.placement, t.game.completed), (7, True))

    def test_state_across_the_reconnect(self):
        self.assertEqual([f"{m.card_id}:{m.atk}/{m.health}" for m in self.g.final_board],
                         ["BG37_012:10/12", "BG37_009:2/2", "BG37_009:2/2", "BG35_432:4/3", "BG34_638t:6/4",
                          "BG37_Giant_895:7/7", "BG37_001:3/3"])  # HDT's FinalBoard
        self.assertEqual(self.g.tier_turns, {2: 2, 3: 4, 4: 5, 5: 7, 6: 8})
        self.assertEqual(len(self.g.offers), 3)  # choices from before the reconnect are kept

    def test_turn_records(self):
        recs = list(self.g.turns.values())
        self.assertEqual([r.result for r in recs], ["L", "L", "L", "L", "", "L", "W", "L"])  # T5: while disconnected
        self.assertEqual([r.taken for r in recs], [2, 2, 5, 7, 0, 10, 0, 15])
        self.assertEqual([r.health for r in recs], [46, 44, 39, 32, None, 15, 15, 0])
        self.assertEqual((recs[6].opponent, recs[6].dealt), (1, 0))  # a dead seat's board takes no damage
        ghost = between.review(self.g).rows[6]
        self.assertEqual((ghost[2].text, ghost[2].style), ("伊特努丝", "dim"))

    def test_ghost_fight_keeps_the_dead_seats_hero(self):
        # seat 1 died on turn 5; on turn 7 we fought its last board, shown as Kel'Thuzad
        o = self.g.opponents[1]
        self.assertEqual((o.hero_card, o.hero_name, o.dead_turn, o.board_turn), ("BG37_HERO_301", "伊特努丝", 5, 7))
        self.assertFalse(any("KelThuzad" in o.hero_card for o in self.g.opponents.values()))


class ConcedeTest(unittest.TestCase):
    """We leave from the menu: the game ends for us at once, on the place the game gives us, though
    no PLAYSTATE=LOST or STATE=COMPLETE follows (the client has left)."""

    def test_the_place_at_leaving(self):
        _, events = replay(path=CONCEDE, folder=CONCEDE_FOLDER)
        ended = [e for e in events if isinstance(e, ev.GameEnded)]
        self.assertEqual(len(ended), 1)
        g = ended[0].game
        self.assertEqual((g.game_seed, g.placement, g.completed, g.conceded, g.interrupted),
                         ("809639597", 8, True, True, False))
        self.assertEqual((max(g.turns), g.hero_card), (3, "BG22_HERO_305"))
        self.assertEqual(time.strftime("%H:%M:%S", time.localtime(g.ended_at)), "15:17:14")  # not at the next game
        nxt = [e.game for e in events if isinstance(e, ev.GameStarted)][-1]
        self.assertEqual((nxt.game_seed, nxt.finished), ("1608891807", False))


class LastOpponentLeavesTest(unittest.TestCase):
    """Two players left; the other one leaves during the shop phase. We are placed first at
    once, then still fight its old board and lose: PLAYSTATE goes LOST, the place stays 1."""

    @classmethod
    def setUpClass(cls):
        _, events = replay(path=LAST_LEAVES, folder=LAST_LEAVES_FOLDER)
        cls.game = [e.game for e in events if isinstance(e, ev.GameEnded)][-1]

    def test_first_place_though_the_last_fight_was_lost(self):
        g = self.game
        self.assertEqual((g.placement, g.completed, g.hero_card), (1, True, "BG25_HERO_103"))
        last = g.turns[15]
        self.assertEqual((last.result, last.taken, last.opponent), ("L", 12, 3))

    def test_the_one_who_left_is_second(self):
        o = self.game.opponents[3]
        self.assertEqual((o.hero_card, o.place, o.dead_turn), ("TB_BaconShop_HERO_58", 2, 15))
        self.assertEqual(sorted(x.place for x in self.game.opponents.values()), [2, 3, 4, 5, 6, 7, 8])

    def test_player_counters_for_the_simulator(self):
        us, them = self.game.combats[10]["sides"]
        self.assertEqual({k: us["player"][k] for k in ("NUM_SPELLS_PLAYED_THIS_GAME", "3088", "4639")},
                         {"NUM_SPELLS_PLAYED_THIS_GAME": 26, "3088": 22, "4639": 17})
        # the opponent's: from this combat's Bacon_TagTransferPlayerE and its player enchantments
        self.assertEqual(them["player"], {"1853": 21, "3088": 11, "3873": 2, "4639": 5, "2878": 1, "AUTOMATONS": 1,
                                          "TAVERN_ATK": 2, "TAVERN_HP": 2})

    def test_hero_power_numbers_for_the_simulator(self):
        """The opponent's Broodmother: its first number is the size of the next Whelp (9/9)."""
        them = [self.game.combats[t]["sides"][1]["power_data"] for t in (5, 12)]
        self.assertEqual(them, [{"BG22_HERO_305p": [1, 0, 0, 0]}, {"BG22_HERO_305p": [9, 0, 8, 0]}])

    def test_no_death_warning_once_first(self):
        lines = fixture_bytes(LAST_LEAVES).decode("utf-8").splitlines(keepends=True)
        fight = next(i for i, line in enumerate(lines) if "tag=TURN value=30" in line)
        t, _ = replay(lines[:fight], folder=LAST_LEAVES_FOLDER)
        g = t.game
        self.assertTrue(g.won_already and not g.finished)
        self.assertIn("第 1 名已定", ingame.left_block(g).text())
        self.assertIsNone(ingame.banner(g))  # 2 health against its old board: it would warn otherwise
        g.opponents[3].dead_turn = None
        self.assertIn("输了可能死", ingame.banner(g).text())
        g.game_type = "GT_BATTLEGROUNDS_DUO"  # one health per team, both boards fight: no 1v1 bound
        self.assertIsNone(ingame.banner(g))


class SharedRoundTest(unittest.TestCase):
    def test_place_settles_when_two_die_in_one_round(self):
        _, events = replay(path=SHARED_ROUND, folder=SHARED_ROUND_FOLDER)
        games = [e.game for e in events if isinstance(e, ev.GameEnded)]
        self.assertEqual([g.placement for g in games], [5, 3])  # HDT: 5, 3
        for g in games:  # one place each
            self.assertEqual(sorted([g.placement] + [o.place for o in g.opponents.values()]), list(range(1, 9)))

    def test_the_dummy_goes_by_the_opponents_name(self):
        """The combat dummy's tags are written under the name of the opponent it stands for, never
        the name the game listed for it: the Blood Gem bonus (each Gem +4/+5 in that fight) is there."""
        _, events = replay(path=SHARED_ROUND, folder=SHARED_ROUND_FOLDER)
        g = [e.game for e in events if isinstance(e, ev.GameEnded)][1]
        them = g.combats[11]["sides"][1]["player"]
        self.assertEqual((them["BACON_BLOODGEMBUFFATKVALUE"], them["BACON_BLOODGEMBUFFHEALTHVALUE"]), (3, 4))


class SecretTest(unittest.TestCase):
    def test_the_opponents_secret_is_in_the_combat(self):
        _, events = replay(path=AKAZAMZARAK, folder=AKAZAMZARAK_FOLDER)
        start = [e for e in events if isinstance(e, ev.CombatStarted)][0]
        for c in (start.game.combats[1], start.at_start.combats[1]):
            self.assertEqual([s["secrets"] for s in c["sides"]], [[], ["TB_Bacon_Secrets_15"]])
        self.assertEqual(start.game.combats[1]["result"], "L")


class UnseenLoadTest(unittest.TestCase):
    def test_the_copy_completes_the_combat(self):
        """The opponent's loaded minion comes from the copy its power summons at Start of Combat,
        in the combat kept with the game and in the CombatStarted copy the overlay simulates."""
        _, events = replay(path=TAVISH, folder=TAVISH_FOLDER)
        start = [e for e in events if isinstance(e, ev.CombatStarted)]
        self.assertEqual(len(start), 1)
        want = [{"card": "BG31_815", "atk": 3, "hp": 3, "max_hp": 3, "golden": False, "tier": 1, "kw": {},
                 "data": [1, 1, 0, 0], "power": "BG22_HERO_000p_Alt"}]
        for c in (start[0].game.combats[1], start[0].at_start.combats[1]):
            self.assertEqual(([m["card"] for m in c["sides"][1]["minions"]], c["sides"][1]["loaded"]), (["BGS_119"], want))
            self.assertEqual(c["sides"][0]["loaded"], [])
        self.assertEqual(start[0].game.combats[1]["result"], "L")


class MagnetizedTest(unittest.TestCase):
    """A Magnetic minion merged into one of ours (Auto Assembler, as enchantment BG32_172e) is
    still ours: it counts toward a guide's core cards and is out of the pool."""

    def test_merged_magnetic_minion_is_owned(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        merged = next(i for i, l in enumerate(lines) if "CardID=BG32_172e" in l and "GameState" in l)
        t = Tracker()
        t.set_log_path(FOLDER)
        t.feed_lines(lines[:merged + 400])
        pg, pid = t.parser.game, str(t.parser.game.local_player_id)
        loose = [e for e in pg.entities.values() if e.card_id == "BG32_172" and e.tag("CONTROLLER") == pid
                 and e.tag("ZONE") in ("PLAY", "HAND")]
        self.assertEqual(loose, [])  # no Auto Assembler minion of ours left
        self.assertIn("自动装配机", t.game.owned)
        self.assertIn("自动装配机", t.game.merged)
        without = pool.taken(t.game).get("自动装配机", 0)
        t.game.merged = []
        self.assertGreater(pool.taken(t.game)["自动装配机"], without)  # it went back to the pool

    def test_what_a_magnetic_minion_does_itself_is_not_a_copy(self):
        def ench(card, **tags):
            e = Entity(1, card)
            e.tags.update({"CARDTYPE": "ENCHANTMENT", **tags})
            return e
        own = ench("BG26_146e3")  # Annoy-o-Tron-like cards mark their own effect too
        copy = ench("BG26_146e2", MAGNETIC="1", **{"1489": "98582"})
        self.assertEqual((_merged(own), _merged(copy)), ("", "催眠机器人"))
        host = Entity(2, "BG26_146")
        self.assertEqual(_minion_input(host, [own, copy])["ench"], ["BG26_146e2"])
        self.assertNotIn("ench", _minion_input(host, [own]))

    def test_as_many_as_were_seen_to_come(self):
        """Each one magnetized counts, and next turn's copy of the enchantment goes on from there. The numbers alone
        do not say it: the second of the two Auto Assemblers here was 5/5."""
        t = Tracker()
        t.set_log_path(FOLDER)
        t.feed_lines(fixture_bytes().decode("utf-8").splitlines(keepends=True))
        got = {(e.card_id, e.merged, e.tag("TAG_SCRIPT_DATA_NUM_1")) for e in t.parser.game.entities.values()
               if e.merged and e.card_id in ("BG32_172e", "BG26_146e2")}
        self.assertEqual(got, {("BG26_146e2", 1, "2"), ("BG26_146e2", 2, "4"), ("BG26_146e2", 3, "6"),
                               ("BG32_172e", 1, "2"), ("BG32_172e", 2, "7")})


class LeavingTest(unittest.TestCase):
    """What the log still has on the board and the game has not."""

    def test_a_minion_sold_is_off_the_board_at_once(self):
        lines = fixture_bytes().decode("utf-8").splitlines(keepends=True)
        sale = next(i for i, l in enumerate(lines) if "GameState" in l and "BlockType=PLAY" in l and f"cardId={DRAG_SELL}" in l)
        t = Tracker()
        t.set_log_path(FOLDER)
        t.feed_lines(lines[:sale])
        game = t.parser.game
        before = _play_minions(game)
        t.feed_lines(lines[sale:sale + 1])
        self.assertIn(game.sold, [m.id for m in before])
        self.assertIn(game.sold, game.in_play)  # as it stays while a choice its sale opened is unanswered
        self.assertEqual([m.id for m in _play_minions(game)], [m.id for m in before if m.id != game.sold])

    def test_a_humming_birds_attack_ends_with_the_combat(self):
        host, hum = Entity(2, "BG26_805"), Entity(3, HUM)
        host.tags.update({"ATK": "4", "HEALTH": "6"})
        hum.tags.update({"CARDTYPE": "ENCHANTMENT", "TAG_SCRIPT_DATA_NUM_1": "1"})
        m = _minion_input(host, [hum])
        self.assertEqual((m["atk"], m["hp"]), (3, 6))
        self.assertNotIn("ench", m)


class TransformTest(unittest.TestCase):
    """2026-12-23: a spell turned a minion into another and the guide area kept the old one: the log's
    next lines still name the entity by its old card, as the client has not animated the change."""

    def test_a_changed_card_stays_changed(self):
        class Quiet: pass
        p = PowerLog(Quiet())
        head = "D 20:00:00.0000000 GameState.DebugPrintPower() - "
        old = "[entityName=旧 id=50 zone=PLAY zonePos=1 cardId=BG26_146 player=1]"
        for body in ("CREATE_GAME", "    FULL_ENTITY - Creating ID=50 CardID=BG26_146", "        tag=ZONE value=PLAY",
                     f"    CHANGE_ENTITY - Updating Entity={old} CardID=BG32_172", "        tag=ATK value=2",
                     f"    TAG_CHANGE Entity={old} tag=ATK value=9 "):
            p.feed(head + body + "\n")
        e = p.game.entity(50)
        self.assertEqual((e.card_id, e.tag("ATK")), ("BG32_172", "9"))
        self.assertNotEqual(e.name, "旧")


class NothingMissedTest(unittest.TestCase):
    """What is shown is kept up to date from the lines that change it. 2026-12-23: stats, keywords, health
    and a Magnetic enchantment in a later batch waited for the next card bought or sold. Reading everything
    again after any batch must find nothing new."""

    FIELDS = ("owned", "golden", "merged", "shop", "shop_slots", "my_board", "health", "armor", "my_side", "counters")

    def test_reading_all_again_changes_nothing(self):
        checked = 0
        for path, folder in ((CONCEDE, CONCEDE_FOLDER), (HAND_SCOUT, HAND_SCOUT_FOLDER), (FIXTURE, FOLDER)):
            t = Tracker()
            t.set_log_path(folder)
            lines = fixture_bytes(path).decode("utf-8", "replace").splitlines(keepends=True)
            for i in range(0, len(lines), 97):
                t.feed_lines(lines[i:i + 97])
                g, pg = t.game, t.parser.game
                if g is None or g.finished or pg is None or not t._shop_phase(pg) or t.parser._block is not None:
                    continue  # an entity whose lines a batch cut in two is read with the next one
                shown = {k: copy.copy(getattr(g, k)) for k in self.FIELDS}
                t._scan_board(pg)
                g.counters = t._counters(pg)
                self.assertEqual(shown, {k: getattr(g, k) for k in self.FIELDS}, (path.name, i))
                checked += 1
        self.assertGreater(checked, 100)


class ShopRowTest(unittest.TestCase):
    """The shop marks are placed by slot among all the cards of the shop row (layout.shop_slot), so
    every change of that row must reach the session: one that only adds the Tavern spell, which
    comes after the minions, and one that only places the cards, which a refresh does after
    creating them all (2026-12-17: the marks kept a row of the wrong length or order and sat on the
    card to the right)."""

    def test_every_change_of_the_row_is_a_board_change(self):
        spells_alone = reordered = 0
        for path, folder in ((CONCEDE, CONCEDE_FOLDER), (HAND_SCOUT, HAND_SCOUT_FOLDER), (FIXTURE, FOLDER)):
            t = Tracker()
            t.set_log_path(folder)
            for line in fixture_bytes(path).decode("utf-8", "replace").splitlines(keepends=True):
                game, before = t.game, list(t.game.shop_slots) if t.game else []
                events = t.feed_lines([line])  # one line per read: any line can end a read of the live log
                after = list(t.game.shop_slots) if t.game else []
                if after != before and t.game is game:  # a new game starts with an empty row
                    self.assertTrue(any(isinstance(e, ev.BoardChanged) for e in events), (path.name, after))
                    spells_alone += t.game.shop == before[:len(t.game.shop)] and len(after) > len(before)
                    reordered += sorted(after) == sorted(before)
        self.assertGreater(spells_alone, 0)  # both cases are in the fixtures
        self.assertGreater(reordered, 0)



class OtherModeTest(unittest.TestCase):
    """A game of another mode (2026-12-17: Hearthstone's own Duos) hides the overlay until the next
    Battlegrounds game or client launch."""

    def test_until_the_next_battlegrounds_game(self):
        text = fixture_bytes(CONCEDE).decode("utf-8", "replace")
        other = text.replace("GameType=GT_BATTLEGROUNDS", "GameType=GT_HEARTHSTONE_DUOS_RANDOMS")
        t = Tracker()
        t.set_log_path(CONCEDE_FOLDER)
        events = t.feed_lines(other.splitlines(keepends=True))
        self.assertEqual((t.other_mode, t.game, events), ("GT_HEARTHSTONE_DUOS_RANDOMS", None, []))
        t.feed_lines(text.splitlines(keepends=True))
        self.assertIsNone(t.other_mode)
        self.assertIsNotNone(t.game)
        t = Tracker()
        t.set_log_path(CONCEDE_FOLDER)
        t.feed_lines(other.splitlines(keepends=True))
        t.set_log_path(None)  # the client started again
        self.assertIsNone(t.other_mode)


if __name__ == "__main__":
    unittest.main()
