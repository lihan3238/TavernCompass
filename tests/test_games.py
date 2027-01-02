"""ai/tcai/games.py: which of a game's traces stands for it."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ai"))
from taverncompass import trace  # noqa: E402
from taverncompass.commons import items as it  # noqa: E402
from taverncompass.game import DOUBLE, KNOCKOFF, RAGE  # noqa: E402
from tcai import games, oldtraces  # noqa: E402


def small(**more):
    return {"v": trace.VERSION, "hero": "H", "tribes": list("ABCDE"), "place": 3, "conceded": False, "lacks": [], "decisions": [],
            "turns": [[1, "W", 0], [2, "L", 3]], "combats": [{"t": t, "seat": 1, "result": r, "sides": [{"minions": []}] * 2} for t, r in ((1, "W"), (2, "L"))], **more}


class TracesTest(unittest.TestCase):
    def test_a_step_for_every_format_that_is_kept(self):
        """Every version the nodes take has its way to today's; a log read before the last one that is not made up for is read again."""
        self.assertEqual(sorted(oldtraces.UPGRADES), list(range(it.TRACE_FROM + 1, trace.VERSION + 1)))
        self.assertTrue(it.TRACE_FROM <= trace.REREAD <= trace.VERSION)

    def test_what_a_trace_lacks(self):
        old = small(v=22)
        del old["lacks"]
        self.assertEqual(oldtraces.upgrade(old), small())
        self.assertEqual(oldtraces.upgrade({**old, "lacks": ["deaths"], "tribes": ["A"]})["lacks"], ["deaths", "tribes"])
        self.assertEqual(oldtraces.upgrade({**old, "turns": [[1, "W", 0], [3, "L", 3]]})["lacks"], ["fights", "turns"])
        self.assertEqual(oldtraces.upgrade({**old, "combats": old["combats"][:1]})["lacks"], ["fights"])
        self.assertEqual(oldtraces.upgrade({**old, "combats": old["combats"][:1], "conceded": True})["lacks"], [])  # left before the last fight
        self.assertEqual(oldtraces.upgrade({**old, "turns": [[1, "", 0], [2, "L", 3]]})["lacks"], ["fights"])  # who won?
        self.assertIsNone(oldtraces.upgrade({**old, "turns": [[2, "L", 3]]}))  # followed from its middle on
        self.assertIsNone(oldtraces.upgrade(small(v=trace.VERSION + 1)))  # a newer overlay's

    def test_a_result_the_log_lost_is_told_by_what_was_lost(self):
        """After a reconnect a fight was told as a tie: who lost life? A little the opponent may have paid since."""
        def state(turn, mine, theirs):
            return {"turn": turn, "gold": 0, "result": "T" if turn > 1 else "", "damage": 0, "hand": [], "shop": [], "power_uses": {}, "power_games": [],
                    "power_off": [], "me": {"health": 30, "armor": mine, "minions": [], "player": {}, "extras": [], "extra_data": {}, "powers": []},
                    "opponents": [{"seat": 1, "health": 30, "armor": theirs, "dead": False, "place": 1, "board_turn": None}]}

        def told(mine, theirs, ghost=False, v=22):
            ss = [state(1, 10, 10), state(2, mine, theirs)]
            sides = [{"health": 30, "armor": 10, "minions": []}] * 2
            t = oldtraces.upgrade(small(v=v, turns=[[1, "T", 0], [2, "L", 3]], decisions=[{"s": trace.delta(a, b), "a": {"k": "end"}} for a, b in zip([{}, *ss], ss)],
                                    combats=[{"t": k, "seat": 1, "ghost": ghost, "result": r, "taken": 0, "sides": sides} for k, r in ((1, "T"), (2, "L"))]))
            return t["turns"][0], t["combats"][0]["result"], trace.states(t)[1]["damage"], t["lacks"]

        self.assertEqual(told(10, 3), ([1, "W", 0], "W", 7, []))
        self.assertEqual(told(6, 10), ([1, "L", 4], "L", -4, []))
        self.assertEqual(told(10, 10), ([1, "T", 0], "T", 0, []))
        self.assertEqual(told(10, 7), ([1, "", 0], "", 0, ["fights"]))
        self.assertEqual(told(10, 10, ghost=True), ([1, "", 0], "", 0, ["fights"]))
        # With the tags there (format 23 on), only our own loss says they came too late.
        self.assertEqual(told(6, 10, v=23), ([1, "L", 4], "L", -4, []))
        self.assertEqual(told(10, 3, v=23), ([1, "T", 0], "T", 0, []))
        self.assertEqual(told(10, 10, ghost=True, v=23), ([1, "T", 0], "T", 0, []))

    def test_an_upgrade_fills_in_what_the_actions_tell(self):
        def state(turn, minions=(), hand=(), **more):
            me = {"minions": list(minions), "player": {}, "extras": [], "extra_data": {}, "powers": [], **more.pop("me", {})}
            return {"turn": turn, "gold": 0, "me": me, "hand": list(hand), "shop": [], "opponents": [], "power_uses": {}, "power_games": [], "power_off": [], **more}

        def whole(*steps, **more):
            prev, ds = {}, []
            for s, a in steps:
                ds.append({"s": trace.delta(prev, s), "a": a})
                prev = s
            return oldtraces.upgrade(small(v=22, decisions=ds, **more))

        def upgraded(*steps, **more):
            return trace.states(whole(*steps, **more))

        play = {"k": "play", "i": 0}
        # Double Headliner: the turn's first card is bought. Knockoff Wisdomball: two Refreshes more
        two = {"extras": [DOUBLE]}
        got = upgraded((state(1, me=two), {"k": "buy", "i": 0}), (state(1, me=two), {"k": "end"}), (state(2, me=two), {"k": "end"}))
        self.assertEqual([s["me"]["extra_data"] for s in got], [{}, {DOUBLE: [1]}, {}])
        got = upgraded((state(1, hand=[{"card": KNOCKOFF, "spell": True}]), play), *[(state(1), {"k": "refresh"})] * 3)
        self.assertEqual([s["me"]["player"].get(KNOCKOFF) for s in got], [None, 2, 1, None])
        # The Hero Power that acts once stays, in its place
        powers = {"powers": ["AAA", "BG32_HERO_002p"]}
        got = upgraded((state(8, me=powers, power_uses={"AAA": 1, "BG32_HERO_002p": 0}, power_games=[1, 0]), {"k": "refresh"}),
                       (state(8, me={"powers": ["AAA"]}, power_uses={"AAA": 1}, power_games=[1]), {"k": "end"}))
        self.assertEqual(got[1], got[0])
        # It stands once, after the others. Who conceded with Armor left is out
        twice = {"powers": ["BG32_HERO_002p", "BG32_HERO_002p", "ZZZ"]}
        left = [{"seat": k, "health": health, "armor": 7, "dead": False, "place": place, "board_turn": None}
                for k, (health, place) in enumerate(((0, 6), (17, 7), (1, 5)))]
        got, = upgraded((state(6, me=twice, power_games=[0, 0, 3], power_off=[2], opponents=left), {"k": "end"}))
        self.assertEqual((got["me"]["powers"], got["power_games"], got["power_off"]), (["ZZZ", "BG32_HERO_002p"], [3, 0], [0]))
        self.assertEqual([o["dead"] for o in got["opponents"]], [True, True, False])
        # A Lullabot's count goes on after the log lost it, and a Beatboxer's are named
        def magnet(n, **more):
            return {"card": "BG33_809", "atk": 9, "hp": 9, "ench": ["BG26_146e2"], "ench_data": [2 * n], "ench_data2": [2 * n], **more}
        bot = {"card": "BG26_146", "atk": 2, "hp": 2}
        box = {"card": "BG26_149", "atk": 5, "hp": 10, "ench": ["BG26_149e"], "ench_data": [2], "ench_data2": [2], "ench_n": [1]}
        got = upgraded((state(3, [magnet(2, ench_n=[2])]), {"k": "end"}), (state(4, [magnet(2)], [bot]), play),
                       (state(4, [magnet(3, ench_n=[1]), box]), {"k": "end"}))
        self.assertEqual([s["me"]["minions"][0]["ench_n"] for s in got], [[2], [2], [3]])
        self.assertEqual(got[2]["me"]["minions"][1]["echo"], ["BG26_146"])
        # After a tie, the last fight that was none counts
        got = upgraded((state(3, result="T"), {"k": "end"}), (state(4, result="T"), {"k": "end"}), (state(5, result="W"), {"k": "end"}),
                       turns=[[1, "L", 3], [2, "T", 0], [3, "T", 0], [4, "W", 0]])
        self.assertEqual([s.get("beaten") for s in got], [True, True, None])
        # A second question is told what the first was answered with
        ask, pick = {"source": "BG23_016", "options": [{"card": "A"}, {"card": "B"}]}, {"k": "choose", "i": 1}
        got = upgraded((state(3, choice=ask), pick), (state(3, choice={**ask, "nth": 1}), pick), (state(3), {"k": "end"}))
        self.assertEqual([s.get("choice", {}).get("picked") for s in got], [None, "B", None])
        # A Darkmoon Prize lasts; a Timewarped Big Winner! counts to its next question
        prize, winner = [{"card": "BGS_Treasures_022", "spell": True}], [{"card": oldtraces.WINNER, "spell": True}]
        got = upgraded((state(4, hand=prize), play), (state(4, hand=winner), play), *((state(n), {"k": "end"}) for n in (4, 5, 6)))
        self.assertEqual([s["me"]["player"].get("BGS_Treasures_022") for s in got], [None, 1, 1, 1, 1])
        self.assertEqual([s["me"]["player"].get("WINNER_TURNS") for s in got], [None, None, 3, 2, 1])
        # A click on what is too dear at the Timewarp is no decision; a purchase the log lost shows in the Gold
        end = (state(3, gold=1), {"k": "end"})
        self.assertEqual(whole((state(3, gold=5), {"k": "choose", "card": "A"}), (state(3, gold=5), {"k": "refresh"}), end)["lacks"], ["plays"])
        got = whole((state(3, gold=3), {"k": "choose", "card": "A"}), (state(3, gold=3), {"k": "refresh"}), end)
        self.assertEqual((len(got["decisions"]), got["lacks"]), (2, []))
        # Y'Shaarj's power was used: from then on, and in the fight
        rage = {"powers": [RAGE], "power_data": {}, "minions": []}
        got = whole((state(1, me=rage), {"k": "power", "card": RAGE}), (state(1, me=rage), {"k": "end"}), (state(2, me=rage), {"k": "end"}),
                    combats=[{"t": t, "seat": 2, "result": "W", "sides": [rage, rage]} for t in (1, 2)])
        self.assertEqual([s["me"]["power_data"] for s in trace.states(got)], [{}, {RAGE: [1, 0, 0, 0]}, {}])
        self.assertEqual([[x["power_data"] for x in c["sides"]] for c in got["combats"]], [[{RAGE: [1, 0, 0, 0]}, {}], [{}, {}]])
        # A fight's hand has the spells the turn ended with
        coin = {"card": "BG28_810", "spell": True, "data": 0}
        old = small(v=22, decisions=[{"s": state(4, hand=[coin, bot, coin]), "a": {"k": "end"}}],
                    combats=[{"t": 4, "seat": 2, "ghost": False, "result": "W", "sides": [{"minions": [], "player": {}, "hand": [dict(bot, atk=3), box]}, {"minions": []}]}])
        self.assertEqual(oldtraces.upgrade(old)["combats"][0]["sides"][0]["hand"], [coin, dict(bot, atk=3), coin, box])

    def test_the_whole_one_stands_for_the_game(self):
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.object(games, "rules_of", lambda s: "1"), \
                unittest.mock.patch.object(games, "ProcessPoolExecutor", unittest.mock.MagicMock()) as pool:
            pool.return_value.__enter__.return_value.map = lambda f, x, chunksize: map(f, x)
            files = []
            for name, t in (("a", small(lacks=["deaths"])), ("b", small(place=4)), ("c", small(lacks=["quests"]))):
                files.append(Path(d) / f"{name}.json")
                files[-1].write_text(json.dumps({"lobby": "0" * 16, "trace": t}))
            (g,), (h,) = games.load(files), games.load(files[:1])
            self.assertEqual((g.trace["place"], g.whole, h.whole), (4, True, False))


if __name__ == "__main__":
    unittest.main()
