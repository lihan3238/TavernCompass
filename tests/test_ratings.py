"""Comp ratings learned from games (taverncompass.ratings, docs/comp-rating.md)."""
import json
import random
import tempfile
import unittest
from pathlib import Path

from taverncompass import cards, ratings, share
from taverncompass.guides import GuideBook, parse
from taverncompass.panels import ingame

POOL = [(cid, name) for cid, name, kind, *_ in cards.pool() if kind == "MINION"]
A, B, FILL = POOL[:4], POOL[4:8], POOL[20:27]  # two comps' core cards, and cards no comp uses
GUIDES = f"""作者：测试
流派：晚成
核心：{"、".join(n for _, n in A)}
评级：T1

流派：早成
核心：{"、".join(n for _, n in B)}
"""
DEAD = {8: 7, 7: 8, 6: 9, 5: 10, 4: 11, 3: 12, 2: 13}  # turn each place goes out


def ids(cards_, k):
    return [cid for cid, _ in cards_[:k]]


def lobby(n, places, boards, day="2026-12-14", build="260263"):
    """A record of lobby n: seat 0 uploads it; `places[s]` is seat s's place, `boards[s]` its boards
    by turn."""
    seat = [{"hero": f"H{s}", "place": places[s], "tier": 3, "triples": 0, "dead_turn": DEAD.get(places[s]),
             "boards": {str(t): b for t, b in boards[s].items()}} for s in range(1, 8)]
    final = boards[0][max(boards[0])] if boards[0] else []
    return {"v": 1, "mode": "solo", "lobby": f"{n:016x}", "hero": "H0", "place": places[0], "day": day,
            "build": build, "turns": DEAD.get(places[0], 14), "final_board": [[c, 1, 1] for c in final],
            "my_boards": {str(t): b for t, b in boards[0].items()}, "lobby_heroes": seat}


def comps():
    out = parse(GUIDES, "测试.txt")
    return {c.name: c for c in out}


class RatingTest(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual([ratings.tier(d) for d in (-0.7, -0.5, -0.3, 0, 0.3, 0.5)], ["T0", "T0", "T1", "T2", "T3", "T4"])
        self.assertEqual(ratings.text(None, "T1"), "T1")  # no data: the author's
        self.assertEqual(ratings.text({"tier": None, "games": 4}, "T1"), "T1")
        self.assertEqual(ratings.text({"tier": "T2", "firm": False, "games": 22}, "T1"), "T2? 22局")
        self.assertEqual(ratings.text({"tier": "T0", "firm": True, "games": 64}, ""), "T0 64局")

    def test_survivors_are_not_a_good_comp(self):
        """A comp only the last three players reach (turn 12) has completed boards that place
        well; it is rated against the players alive at turn 12, so it is average. A comp taken at
        turn 6 by players who then place well is rated well."""
        rng = random.Random(7)
        records = []
        for n in range(120):
            places = rng.sample(range(1, 9), 8)
            boards = [{t: ids(FILL, 5) for t in (6, 8, 10, 12) if places[s] == 1 or DEAD[places[s]] >= t}
                      for s in range(8)]
            late = rng.choice([s for s in range(8) if places[s] <= 3])
            boards[late][12] = ids(A, 4) + ids(FILL, 3)
            want = rng.choice([1, 2, 3, 4]) if rng.random() < 0.8 else rng.randint(5, 8)
            early = places.index(want)
            if early != late:
                for t in boards[early]:
                    boards[early][t] = ids(B, 3) + ids(FILL, 4)
            records.append(lobby(n, places, boards))
        c = comps()
        rated = ratings.rate(records, c.values())
        late, early = rated[c["晚成"].id], rated[c["早成"].id]
        self.assertEqual(late.tier, "T2")
        self.assertLess(late.final_avg, 2.5)  # what "成型对局的平均名次" would have rated it on
        self.assertEqual(early.tier, "T0")
        self.assertTrue(early.firm)
        self.assertGreater(early.games, 80)

    def test_few_games_say_little(self):
        boards = [{6: ids(B, 3)}] + [{6: ids(FILL, 3)}] * 7
        rated = ratings.rate([lobby(1, list(range(1, 9)), boards)], comps().values())
        r = rated[comps()["早成"].id]
        self.assertEqual(r.games, 1)
        self.assertIsNone(r.tier)
        self.assertGreater(r.delta, -0.1)  # a first place, shrunk by 40 average pseudo-games

    def test_implausible_and_conflicting_lobbies(self):
        boards = [{6: ids(B, 3)}] + [{6: ids(FILL, 3)}] * 7
        twice = lobby(1, [1, 1, 3, 4, 5, 6, 7, 8], boards)
        self.assertEqual(ratings.seats_of(twice), [])  # two players on place 1
        left = lobby(1, [8, 2, 3, 4, 5, 6, 7, 8], boards)  # we left at once; the 8 of a living player is stale
        for o in left["lobby_heroes"]:
            o["dead_turn"] = None
        self.assertEqual(len(ratings.seats_of(left)), 8)
        crowded = lobby(1, list(range(1, 9)), [{6: ids(POOL, 8)}] + boards[1:])
        self.assertEqual(ratings.seats_of(crowded), [])  # 8 minions on the final board
        a = lobby(2, list(range(1, 9)), boards)
        b = lobby(2, list(range(1, 9)), boards)
        b["lobby_heroes"][0].update(hero="H0", place=1, dead_turn=None)  # the same lobby from seat 1
        b["hero"], b["place"] = "H1", 2
        self.assertEqual(len(ratings.merge([a, b])), 8)
        b["lobby_heroes"][1]["place"], b["lobby_heroes"][2]["place"] = 4, 3  # disagrees on H2 and H3
        self.assertEqual(ratings.merge([a, b]), [])

    def test_weights(self):
        s = [ratings.Seat("x", "H", 1, None, True, build, day) for build, day in
             (("4", "2026-12-14"), ("4", "2026-11-30"), ("3", "2026-12-14"), ("2", "2026-12-14"), ("1", "2026-12-14"))]
        s.append(ratings.Seat("x", "H", 1, None, False, "4", "2026-12-14"))
        # ages count from the newest day; builds behind among those seen; 3 behind is out; unsettled half
        self.assertEqual(ratings.weights(s), [1.0, 0.5, 0.5, 0.25, 0.0, 0.5])

    def test_lines_and_idf(self):
        base = parse(GUIDES, "测试.txt")[0]
        rev = parse(GUIDES.split("\n\n")[0].replace("评级：T1", f"基于：{base.id}"), "改.txt")[0]
        rev.core = rev.core[:3] + [B[0][1]]
        lines = ratings.Lines([base, rev] + parse(GUIDES, "测试.txt")[1:])
        self.assertEqual(lines.root[rev.id], base.id)  # a revision is its parent's line
        self.assertLess(lines.idf[B[0][1]], lines.idf[A[0][1]])  # shared by both lines: says less
        self.assertIsNone(lines.best(frozenset(n for _, n in A[:1] + B[1:2])))  # one card of each


class OverlayTest(unittest.TestCase):
    def test_boards_uploaded(self):
        combats = [{"turn": 6, "seat": 3, "sides": [{"minions": [{"card": "a"}]}, {"minions": [{"card": "b"}]}]},
                   {"turn": 8, "seat": 5, "ghost": True,
                    "sides": [{"minions": [{"card": "c"}]}, {"minions": [{"card": "d"}]}]}]
        self.assertEqual(share.boards_of(combats), ({"6": ["a"], "8": ["c"]}, {3: {"6": ["b"]}}))

    def test_panel_shows_the_learned_tier(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "测试.txt").write_text(GUIDES, encoding="utf-8")
            path = Path(d) / "comp_ratings.json"
            book = GuideBook(Path(d), ratings_path=path)
            book.refresh()
            late = next(c for c in book.comps if c.name == "晚成")
            self.assertIsNone(late.learned)
            from taverncompass import events as ev
            g = ev.BgGame()
            g.owned = [A[0][1]]
            self.assertIn("晚成  1/4  T1", ingame.guide_block(g, book.matches([], g.owned)).text())  # the author's
            path.write_text(json.dumps({late.id: {"tier": "T3", "firm": False, "games": 21, "delta": 0.3}}),
                            encoding="utf-8")
            self.assertTrue(book.refresh())  # the ratings file changed
            late = next(c for c in book.comps if c.name == "晚成")
            self.assertIn("晚成  1/4  T3? 21局", ingame.guide_block(g, book.matches([], g.owned)).text())
