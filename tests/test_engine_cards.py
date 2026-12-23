"""tools/engine_cards.py: the engine's card table brought up to a new patch."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import engine_cards  # noqa: E402

OLD = {"id": "BG_A", "dbf": 10, "kind": "minion", "name": "A", "name_zh": "甲", "tier": 2, "atk": 2, "hp": 3, "armor": 0,
       "cost": 3, "races": ["MURLOC", "DEMON"], "assoc": [], "keywords": [], "golden": "", "normal": "", "pools": ["minion"],
       "text": "Give a minion +2/+3.", "text_zh": "使一个随从获得+2/+3。", "pool_tag": 1, "reachable": True,
       "script_data": [2, 3, 0, 0]}


def card(i, dbf, **more):
    return {"id": i, "dbfId": dbf, "type": "MINION", "set": "BATTLEGROUNDS", "name": i, "techLevel": 2, "attack": 2, "health": 3, **more}


class UpdateTest(unittest.TestCase):
    def run_on(self, *cards):
        en = {c["id"]: c for c in cards}
        return engine_cards.update([dict(OLD)], en, {i: {"name": "甲", "text": "使一个随从获得+2/+3。"} for i in en})

    def test_nothing_changed(self):
        same = card("BG_A", 10, name="A", races=["DEMON", "MURLOC"], isBattlegroundsPoolMinion=True, text="[x]Give a minion\n<b>+2/+3</b>.")
        self.assertEqual(self.run_on(same), ([OLD], [], []))

    def test_a_rebalance_and_a_new_card(self):
        """The numbers the script reads follow the text; the new card comes last, so every other keeps its place."""
        a = card("BG_A", 10, name="A", races=["DEMON", "MURLOC"], attack=4, text="Give a minion +4/+5.")  # and out of the pool
        b = card("BG_B", 11, isBattlegroundsPoolMinion=True, mechanics=["TAUNT", "TRIGGER_VISUAL"], battlegroundsPremiumDbfId=12, text="Taunt")
        duo = card("BG_D", 13, isBattlegroundsPoolMinion=True, isBattlegroundsDuosExclusive=True)
        table, _, hand = self.run_on(a, card("BG_B_G", 12, battlegroundsNormalDbfId=11), b, duo)
        self.assertEqual([r["id"] for r in table], ["BG_A", "BG_B", "BG_B_G", "BG_D"])
        self.assertEqual((table[0]["atk"], table[0]["script_data"], table[0]["pools"]), (4, [4, 5, 0, 0], []))
        self.assertEqual((table[1]["golden"], table[2]["normal"], table[1]["keywords"], table[1]["pools"]), ("BG_B_G", "BG_B", ["TAUNT"], ["minion"]))
        self.assertEqual(table[3]["pools"], [])
        self.assertEqual(len(hand), 4)  # each needs its script looked at


if __name__ == "__main__":
    unittest.main()
