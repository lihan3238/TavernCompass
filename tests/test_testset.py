"""ai/tcai/testset.py: what gets into a test set, and what it says of the players."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ai"))
from taverncompass import trace  # noqa: E402
from tcai import games, human, testset  # noqa: E402


def game(lobby, turns=12, idle=(), **more):
    """A game in which the player buys on every turn but the `idle` ones, and meets one opponent's board on each."""
    states = [{"turn": t, "gold": 3, "hand": [], "me": {"minions": []}, "opponents": [{"seat": 1, "board_turn": 0, "triples": t // 4}]} for t in range(1, turns + 1)]
    decisions = [{"s": trace.delta(a, b), "a": {"k": "end"} if b["turn"] in idle else {"k": "buy", "i": 0}} for a, b in zip([{}, *states], states)]
    side = lambda hero: {"hero": hero, "minions": [{"card": "M", "atk": 1, "hp": 1}]}  # noqa: E731
    combats = [{"t": t, "seat": 1, "ghost": False, "place": 5, "sides": [side("H"), side("O")]} for t in range(1, turns + 1)]
    return games.Game(lobby, "r", {"hero": "H", "place": 3, "conceded": False, "lacks": [], "tribes": [], "decisions": decisions, "combats": combats, **more}, Path("x"))


class TestSet(unittest.TestCase):
    def made(self, *found):
        files, names = testset.make(list(found), "r", 1)
        rows = lambda f: [json.loads(x) for x in files[f].splitlines()]  # noqa: E731
        return rows("boards.jsonl"), rows("positions.jsonl"), json.loads(files["about.json"]), names

    def test_who_was_away_is_left_out(self):
        self.assertFalse(human.left_alone(game("a", idle=[4]).trace))
        self.assertTrue(human.left_alone(game("a", idle=[4, 5]).trace))
        auto = game("a").trace
        for d in auto["decisions"][:2]:
            d["a"] = {"k": "choose", "i": 0, "auto": True}
        self.assertTrue(human.left_alone(auto))
        boards, positions, about, _ = self.made(game("a", idle=[4, 5]), game("b", lacks=["turns"]), game("c"))
        self.assertEqual((about["games"], about["left out"]), (1, {"lacking": 1, "left alone": 1}))
        self.assertEqual(len(boards), 24)

    def test_who_conceded_gives_boards_without_a_place_and_no_position(self):
        boards, positions, *_ = self.made(game("a", conceded=True))
        self.assertEqual({(b["side"]["hero"], b["place"]) for b in boards}, {("H", None), ("O", 5)})
        self.assertEqual(positions, [])

    def test_a_board_says_how_many_triples_its_player_had_made(self):
        states = [{"turn": t, "gold": 3, "hand": [{"card": human.REWARD}] * n, "me": {"minions": []}, "opponents": [{"seat": 1, "board_turn": 0, "triples": t // 4}]}
                  for t, n in ((1, 0), (2, 1), (2, 0), (3, 1), (4, 1), (4, 2), (5, 0))]
        steps = [{"s": trace.delta(a, b), "a": {"k": "end"}} for a, b in zip([{}, *states], states)]
        # As each turn began: one on turn 2, another on turn 3, and the third came during turn 4.
        self.assertEqual(human.triples({"decisions": steps}), {1: {None: 0, 1: 0}, 2: {None: 1, 1: 0}, 3: {None: 2, 1: 0}, 4: {None: 2, 1: 1}, 5: {None: 3, 1: 1}})
        boards, *_ = self.made(game("a"))
        self.assertEqual([b["triples"] for b in boards if b["side"]["hero"] == "O"], [t // 4 for t in range(1, 13)])

    def test_positions_end_where_games_are_decided(self):
        _, positions, *_ = self.made(game("a"))
        self.assertEqual([p["turn"] for p in positions], list(range(1, testset.LAST + 1)))

    def test_no_name_leads_back(self):
        boards, positions, _, names = self.made(game("0123456789abcdef"), game("fedcba9876543210"))
        self.assertEqual(len(names), 4)
        self.assertEqual({b["who"] for b in boards}, set(names.values()))
        text = json.dumps([boards, positions])
        for secret in (*names, "0123456789abcdef", "fedcba9876543210"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
