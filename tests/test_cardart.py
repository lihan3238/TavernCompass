import http.client
import tempfile
import time
import unittest
from pathlib import Path

from taverncompass import cardart

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


class NamesTest(unittest.TestCase):
    def test_card_under_the_mouse(self):
        self.assertEqual(cardart.card_at("⑥古墓捣蛋鬼", 3), "BG30_129")
        self.assertEqual(cardart.card_at("2/3 金獠牙露营者[盾嘲]", 6), "BG33_886")  # golden: marked 金
        self.assertIsNone(cardart.card_at("2/3 金獠牙露营者[盾嘲]", 4))  # on 金
        self.assertEqual(cardart.card_at("血吻督军  鲜血勇士", 1), "BG33_884")  # two names on a line
        self.assertEqual(cardart.card_at("血吻督军  鲜血勇士", 7), "BG23_017")
        self.assertEqual(cardart.card_at("时空扭曲招财小猪", 0), "BG37_Giant_880")
        self.assertIsNone(cardart.card_at("血吻督军", 9))

    def test_words_of_our_windows_are_not_cards(self):
        for word in ("任务", "强化", "伙伴", "海盗", "野兽", "机械", "中立", "法术", "对手", "模拟", "刷新", "流派"):
            self.assertNotIn(word, cardart.names(), word)

    def test_golden_shows_the_plain_card(self):
        self.assertEqual(cardart.plain("BG19_010_G"), "BG19_010")
        self.assertEqual(cardart.plain("BG34_Giant_001"), "BG34_Giant_001")


class CacheTest(unittest.TestCase):
    def test_a_download_cut_off_is_one_picture_lost(self):
        def fetch(url):
            if "CUT" in url:
                raise http.client.IncompleteRead(b"half", 99)
            return PNG
        with tempfile.TemporaryDirectory() as d:
            art = cardart.ArtCache(Path(d), fetch)
            deadline = time.monotonic() + 5
            art.get("CUT", 256)
            while ("CUT", 256) not in art._failed and time.monotonic() < deadline:
                time.sleep(0.01)
            while art.get("BG19_010", 256) is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(art.get("BG19_010", 256))

    def test_fetched_once_and_kept(self):
        asked = []

        def fetch(url):
            asked.append(url)
            if "BAD" in url:
                raise OSError("404")
            return PNG

        with tempfile.TemporaryDirectory() as d:
            art = cardart.ArtCache(Path(d), fetch)
            self.assertIsNone(art.get("BG19_010_G", 256))
            deadline = time.monotonic() + 5
            while art.get("BG19_010_G", 256) is None and time.monotonic() < deadline:
                time.sleep(0.01)
            p = art.get("BG19_010_G", 256)
            self.assertEqual(p, Path(d) / "256" / "BG19_010.png")
            self.assertEqual(p.read_bytes(), PNG)
            self.assertEqual(asked, ["https://art.hearthstonejson.com/v1/bgs/latest/zhCN/256x/BG19_010.png"])
            art.get("BAD", 256)
            while len(asked) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            time.sleep(0.05)
            self.assertIsNone(art.get("BAD", 256))  # failed: not asked again this run
            time.sleep(0.05)
            self.assertEqual(len(asked), 2)
            art.bad("BG19_010_G", 256)  # would not load: gone, not fetched again
            self.assertFalse(p.exists())
            self.assertIsNone(art.get("BG19_010", 256))
            time.sleep(0.05)
            self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
