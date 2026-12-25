"""ai/tcai/games.py: which version of the rules a recorded game was played by."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ai"))
from tcai import games  # noqa: E402


def state(*shop):
    return {"shop": [{"card": c, "atk": a, "hp": h, **more} for c, a, h, more in shop] + [{"card": "BG28_810"}]}


class RulesOfTest(unittest.TestCase):
    def test_the_tavern_tells_the_version(self):
        self.assertEqual(games.rules_of([state(("BG20_101", 2, 5, {}))]), "260747")  # Roadboar
        self.assertEqual(games.rules_of([state(("BG20_101", 2, 4, {}))]), "258741")
        self.assertEqual(games.rules_of([state(("BG25_011", 1, 4, {}))]), games.current())  # the same in both: the newest

    def test_only_untouched_minions_count(self):
        touched = state(("BG20_101", 3, 9, {"ench": ["BG_ShopBuff"]}), ("BG20_101", 4, 10, {"golden": True}), ("BG20_101", 2, 5, {}))
        self.assertEqual(games.rules_of([touched]), "260747")

    def test_a_patch_nobody_has_followed(self):
        self.assertIsNone(games.rules_of([state(("BG20_101", 2, 7, {}))]))
        self.assertEqual(games.odd([state(("BG20_101", 2, 7, {}))], "260747"), [("BG20_101", 2, 7)])


if __name__ == "__main__":
    unittest.main()
