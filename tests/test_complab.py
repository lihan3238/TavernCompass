"""The comp lab's own reading and arithmetic (tools/complab.py); the games it plays are the engine's."""
import tempfile
import unittest
from pathlib import Path

from taverncompass.guides import GuideBook
from tools import complab

GUIDE = """流派：试验
种族：亡灵、鱼人
核心：被遗忘者纺织工、血鳍智者、断手被遗忘者
辅助：剧烈生长、致命打击者
要点：剧烈生长别用掉，留作手牌里最左边的酒馆法术
  成型阵容：被遗忘者纺织工、血鳍智者×2，断手被遗忘者放最后
"""


def read(text: str) -> dict:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "x.txt").write_text(text, encoding="utf-8")
        book = GuideBook(Path("/nonexistent"), builtin=Path(d))
        book.refresh()
        return {c.name: c for c in book.comps}


class TestPlan(unittest.TestCase):
    def test_finished_board_from_the_tips(self):
        c = read(GUIDE)["试验"]
        self.assertEqual(complab.final_board(c), ["被遗忘者纺织工", "血鳍智者", "血鳍智者", "断手被遗忘者"])
        self.assertEqual(complab.held_spells(c), ["剧烈生长"])

    def test_without_that_line_the_cards_in_order(self):
        c = read(GUIDE.split("要点")[0])["试验"]
        self.assertEqual(complab.final_board(c), ["被遗忘者纺织工", "血鳍智者", "断手被遗忘者", "致命打击者"])
        self.assertEqual(complab.held_spells(c), [])

    def test_cards_for_the_way_are_not_bought_once_it_is_together(self):
        c = read("流派：甲\n核心：老迈的船长、骄傲的私掠者\n辅助：船难海贼\n过渡：廉价船员\n要点：成型阵容：老迈的船长×2、骄傲的私掠者\n")["甲"]
        self.assertEqual(complab.kept(c), ["老迈的船长", "骄傲的私掠者", "船难海贼"])
        self.assertNotIn("廉价船员", complab.variants(c, None, [])[0]["cards"])
        asis, bare = complab.variants(c, None, [], quick=True)
        self.assertEqual((asis["cards"][-1], set(bare["cards"])), ("船难海贼", {"老迈的船长", "骄傲的私掠者"}))

    def test_every_seed_guide_gives_a_board(self):
        for c in complab.book_of(None).values():
            self.assertTrue(2 <= len(complab.final_board(c)) <= 7, c.name)

    def test_draft_is_read_back(self):
        x = {"board": ["被遗忘者纺织工", "血鳍智者", "血鳍智者"], "hold": ["剧烈生长"], "tribes": ["UNDEAD", "MURLOC"]}
        c = read(complab.draft([x]))["草稿 1"]
        self.assertEqual((complab.final_board(c), complab.held_spells(c), c.tribes, c.unknown),
                         (x["board"], x["hold"], x["tribes"], []))


class TestNumbers(unittest.TestCase):
    def test_strength_leaves_its_own_boards_out(self):
        lines = [{"plan": 0, "turn": t, "games": [0, 1], "vs": {"1": [0.2, 0.4], "2": [1.0, 1.0]}} for t in (12, 14)]
        self.assertEqual(complab.strength(lines, 0, [0, 1], (12, 14)), {0: 0.2, 1: 0.4})
        self.assertEqual(complab.strength(lines, 0, [1, 2], (12, 14)), {0: 0.6, 1: 0.7})
        self.assertEqual(complab.strength(lines, 0, [1], (12, 16)), {})  # a game that missed a turn does not count

    def test_compared_game_by_game(self):
        d, e = complab.versus({0: 0.5, 1: 0.9, 2: 0.1}, {0: 0.4, 1: 0.8})
        self.assertAlmostEqual(d, 0.1)
        self.assertAlmostEqual(e, 0.0)

    def test_refreshes(self):
        one = complab.refreshes(["血鳍智者"])
        self.assertGreater(complab.refreshes(["血鳍智者", "被遗忘者纺织工"]), one)
        self.assertEqual(complab.refreshes(["血鳍智者", "血鳍智者"]), one)
        self.assertGreater(one, 1)


if __name__ == "__main__":
    unittest.main()
