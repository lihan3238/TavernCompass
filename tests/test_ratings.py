"""Comp ratings learned from games (taverncompass.ratings, docs/comp-rating.md)."""
import json
import random
import tempfile
import unittest
from pathlib import Path

from taverncompass import cards, ratings, share
from taverncompass.guides import Comp, GuideBook, parse

POOL = [(cid, name) for cid, name, kind, *_ in cards.pool() if kind == "MINION"]
A, B, FILL = POOL[:4], POOL[4:8], POOL[20:27]  # two comps' core cards, and cards the first two do not use
GUIDES = f"""作者：测试
流派：晚成
核心：{"、".join(n for _, n in A)}
要点：拿到就留

流派：早成
核心：{"、".join(n for _, n in B)}
"""
MIDDLE = f"""
流派：中庸
核心：{"、".join(n for _, n in FILL[:4])}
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
            "my_boards": {str(t): b for t, b in boards[0].items()}, "lobby_heroes": seat, "hero_options": [], "hero_locked": []}


def comps():
    out = parse(GUIDES, "测试.txt")
    return {c.name: c for c in out}


class RatingTest(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual([ratings.tier(d) for d in (-0.7, -0.5, -0.3, 0, 0.3, 0.5)], ["T0", "T0", "T1", "T2", "T3", "T4"])
        self.assertEqual([ratings.text(x) for x in (None, {"tier": None, "games": 4}, {"tier": "T0", "games": 64})], ["", "", "T0"])

    def test_survivors_are_not_a_good_comp(self):
        """A comp only the last three players reach (turn 12) has completed boards that place
        well; it is rated against the players who follow a guide at turn 12, so it is average. A
        comp taken at turn 6 by players who then place well is rated well."""
        rng = random.Random(7)
        records = []
        for n in range(120):
            places = rng.sample(range(1, 9), 8)
            boards = [{t: ids(FILL, 5) for t in (6, 8, 10, 12) if places[s] == 1 or DEAD[places[s]] >= t}
                      for s in range(8)]  # the others follow 中庸
            late = rng.choice([s for s in range(8) if places[s] <= 3])
            boards[late][12] = ids(A, 4) + ids(FILL, 3)
            want = rng.choice([1, 2, 3, 4]) if rng.random() < 0.8 else rng.randint(5, 8)
            early = places.index(want)
            if early != late:
                for t in boards[early]:
                    boards[early][t] = ids(B, 3) + [cid for cid, _ in FILL[4:]]
            records.append(lobby(n, places, boards))
        c = {x.name: x for x in parse(GUIDES + MIDDLE, "测试.txt")}
        rated = ratings.rate(records, c.values())
        late, early = rated[c["晚成"].id], rated[c["早成"].id]
        self.assertEqual(late.tier, "T2")
        self.assertEqual(early.tier, "T0")
        self.assertGreaterEqual(early.n_eff, ratings.MIN_GAMES)
        self.assertGreater(early.games, 80)

    def test_few_games_say_little(self):
        boards = [{6: ids(B, 3)}] + [{6: ids(FILL, 3)}] * 7
        rated = ratings.rate([lobby(1, list(range(1, 9)), boards)], comps().values())
        r = rated[comps()["早成"].id]
        self.assertEqual(r.games, 1)
        self.assertIsNone(r.tier)
        self.assertGreater(r.delta, -0.1)  # a first place, shrunk by 40 average pseudo-games

    def test_a_card_that_holds_a_place_counts(self):
        """Whoever has the card that holds a place until the better one comes plays the comp; the two of one place are one of its cards."""
        text = "流派：早成\n核心：{}、{}、{}、{}>{}\n".format(*(name for _, name in B), FILL[0][1])
        c, = parse(text)
        def games(board):
            return ratings.rate([lobby(1, list(range(1, 9)), [{6: board}] + [{6: ids(A, 3)}] * 7)], [c])[c.id].games
        self.assertEqual([games(ids(B, 3)), games(ids(B, 2) + [FILL[0][0]]), games(ids(B, 1) + [B[3][0], FILL[0][0]]), games(ids(B, 2))], [1, 1, 0, 0])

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
        self.assertEqual(ratings.merge([a, b]), ratings.merge([a]))  # the first stands

    def test_weights(self):
        def seat(build, day, n=0, settled=True):
            return ratings.Seat(f"{build} {day} {n}", "H", 1, None, settled, build, day)
        s = [seat("4", "2026-12-14"), seat("4", "2026-11-30"), seat("3", "2026-12-14"), seat("2", "2026-12-14"), seat("1", "2026-12-14"),
             seat("4", "2026-12-14", 1, settled=False), seat("999999999", "2026-12-14")]
        days = [seat(b, d, n) for b, d in (("1", "2026-12-01"), ("2", "2026-12-04"), ("3", "2026-12-08"), ("4", "2026-12-11")) for n in range(9, 69)]
        # ages count from the newest day; builds behind among those the players went over to; 3 behind is out; unsettled half;
        # a number somebody made up is a game like any other of its day
        self.assertEqual(ratings.weights(s + days)[:7], [1.0, 0.5, 0.5, 0.25, 0.0, 0.5, 1.0])

    def test_the_players_say_which_build_is_current(self):
        def games(build, day, n):
            return [(f"{build}/{day}/{i}", build, day) for i in range(n)]
        quiet = [g for d in range(10, 20) for g in games("200", f"2026-12-{d}", 9)]
        made_up = [g for b in range(20) for g in games(str(999999999 - b), f"2026-12-{10 + b % 10}", 1)]
        self.assertEqual(ratings.builds(quiet + made_up), [200])
        busy = quiet + games("200", "2026-12-20", 1000) + games("999999999", "2026-12-20", 400)
        self.assertEqual(ratings.builds(busy), [200])
        patch = busy + games("210", "2026-12-21", 300) + games("200", "2026-12-21", 200)  # most went over within the day
        self.assertEqual(ratings.builds(patch), [210, 200])
        self.assertEqual([ratings.behind(b, [210, 200]) for b in ("999999999", "210", "205", "200", "150")], [0, 0, 1, 1, 2])
        self.assertEqual(ratings.builds(games("7", "2026-12-01", 3)), [7])  # a few games are all there is
        self.assertEqual(ratings.builds([]), [])

    def test_copies_share_the_games(self):
        """A board counts for every guide it fits best: a copy (same core, other words) or a variant
        that fits as well gets the same player, so it takes no games from the original. A board
        fits the guide it holds the most core cards of."""
        base = parse(GUIDES, "测试.txt")[0]
        copy = parse(GUIDES.split("\n\n")[0].replace("要点：拿到就留", "要点：照抄"), "抄.txt")[0]
        variant = parse(GUIDES.split("\n\n")[0].replace(A[3][1], B[0][1]).replace("晚成", "变体"), "变.txt")[0]
        self.assertEqual(len({base.id, copy.id, variant.id}), 3)
        boards = [{6: ids(A, 3)}] + [{6: ids(FILL, 3)}] * 7  # first place on the three cards all of them share
        rated = ratings.rate([lobby(n, list(range(1, 9)), boards) for n in range(30)], [base, copy, variant])
        self.assertEqual({rated[x.id].games for x in (base, copy, variant)}, {30})
        self.assertEqual(rated[base.id].delta, rated[copy.id].delta)
        g = ratings.Guides([base, variant])
        self.assertEqual(g.fit(frozenset(n for _, n in A)), [(g.shape[base.id], 4)])  # all 4: the original only
        self.assertEqual(g.fit(frozenset([A[0][1]])), [])  # one card is no comp


def comp(cid, core, parent="", day="2026-12-01", likes=0):
    """A guide as the ratings see it."""
    return Comp(name=cid, id=cid, core=list(core), parent=parent, day=day, likes=likes)


def rating(g, cid, delta=0.0, sd=0.3, games=100):
    return ratings.Rating(g.root[cid], games=games, delta=delta, sd=sd, gone=g.gone[cid])


class StatusTest(unittest.TestCase):
    """Which guides are offered (docs/comp-rating.md): statuses are judged on the ratings alone,
    with the order of the guides deciding only what the data cannot."""
    CORE = [n for _, n in A]
    NEAR = CORE[:3] + [B[0][1]]  # three of the four: a version of it
    OTHER = [n for _, n in B]
    POOL_NAMES = {n for _, n in POOL}

    def judge(self, comps, values, newest="2026-12-17", data=100000):
        g = ratings.Guides(comps, self.POOL_NAMES)
        out = {c.id: rating(g, c.id, **values.get(c.id, {})) for c in comps}
        ratings.statuses(g, out, ratings._day(newest), data)
        return {cid: (r.status, r.reason, r.by) for cid, r in out.items()}

    def test_copies_and_revisions(self):
        orig, copy = comp("a1", self.CORE, day="2026-12-01"), comp("b1", self.NEAR, day="2026-12-05")
        other = comp("c1", self.OTHER)
        same = {"a1": {"delta": -0.3}, "b1": {"delta": -0.3}, "c1": {"delta": 0.1}}
        self.assertEqual(self.judge([orig, copy, other], same),
                         {"a1": ("active", "", ""), "b1": ("retired", "better", "a1"), "c1": ("active", "", "")})
        better = {"a1": {"delta": -0.3, "sd": 0.1}, "b1": {"delta": -0.9, "sd": 0.1}}  # surely better: it takes over
        self.assertEqual(self.judge([orig, copy], better), {"a1": ("retired", "better", "b1"), "b1": ("active", "", "")})
        # a revision ("基于") takes its parent's place on no evidence, even when only the parent was liked
        rev = comp("d1", self.OTHER, parent="a1", day="2026-12-09")
        orig.likes = 5
        self.assertEqual(self.judge([orig, rev], {}), {"a1": ("retired", "better", "d1"), "d1": ("active", "", "")})
        worse = {"d1": {"delta": 0.25, "sd": 0.1}, "a1": {"delta": -0.4, "sd": 0.1}}  # unless the games say it is worse
        self.assertEqual(self.judge([orig, rev], worse), {"a1": ("active", "", ""), "d1": ("retired", "better", "a1")})
        # the player's own (no day) come first: a community copy does not take their place
        mine = comp("e1", self.NEAR, day="")
        self.assertEqual(self.judge([orig, mine], same | {"e1": {"delta": -0.3}})["a1"], ("retired", "better", "e1"))

    def test_weak_idle_gone(self):
        weak, near = comp("a1", self.CORE), comp("b1", self.NEAR, day="2026-12-05")
        out = self.judge([weak, near], {"a1": {"delta": 0.6, "sd": 0.1}, "b1": {"delta": 0.1, "sd": 0.3, "games": 9}})
        self.assertEqual(out, {"a1": ("retired", "weak", ""), "b1": ("retired", "weak", "")})  # its versions with it
        fixed = {"a1": {"delta": 0.6, "sd": 0.1}, "b1": {"delta": -0.3, "sd": 0.1}}  # a version surely better stays
        self.assertEqual(self.judge([weak, near], fixed)["b1"], ("active", "", ""))
        self.assertEqual(self.judge([weak], {"a1": {"delta": 0.3, "sd": 0.3}})["a1"], ("active", "", ""))  # not sure
        quiet = {"a1": {"games": 0}}
        self.assertEqual(self.judge([weak], quiet)["a1"], ("retired", "idle", ""))  # nobody, out of plenty
        self.assertEqual(self.judge([weak], quiet, data=1000)["a1"], ("active", "", ""))  # too little data to tell
        self.assertEqual(self.judge([weak], quiet, newest="2026-12-10")["a1"], ("active", "", ""))  # too new
        self.assertEqual(self.judge([comp("a1", self.CORE, day="")], quiet)["a1"], ("active", "", ""))  # the player's
        gone = comp("a1", self.CORE)
        gone.lost = ["退环境的卡"]
        self.assertEqual(self.judge([gone, near], {})["a1"], ("retired", "gone", ""))
        self.assertEqual(self.judge([gone, near], {})["b1"], ("active", "", ""))  # a new season's version takes over

    def test_same_data_same_statuses(self):
        rng = random.Random(3)
        comps_ = [comp(f"{i:012x}", rng.sample(self.CORE + self.OTHER, 3), day=f"2026-12-{rng.randint(1, 9):02d}")
                  for i in range(30)]
        values = {c.id: {"delta": rng.choice([-0.4, 0.0, 0.4]), "sd": rng.choice([0.05, 0.3])} for c in comps_}
        first = self.judge(comps_, values)
        rng.shuffle(comps_)
        self.assertEqual(self.judge(comps_, values), first)


class OverlayTest(unittest.TestCase):
    def test_boards_uploaded(self):
        combats = [{"turn": 6, "seat": 3, "ghost": False, "sides": [{"minions": [{"card": "a"}]}, {"minions": [{"card": "b"}]}]},
                   {"turn": 8, "seat": 5, "ghost": True,
                    "sides": [{"minions": [{"card": "c"}]}, {"minions": [{"card": "d"}]}]}]
        self.assertEqual(share.boards_of(combats), ({"6": ["a"], "8": ["c"]}, {3: {"6": ["b"]}}))

    def test_panel_shows_the_learned_tier(self):
        from .test_guides import block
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
            self.assertIn("晚成  1/4  换", block(g, book.matches([], g.owned)).text())
            path.write_text(json.dumps({late.id: {"status": "active", "tier": None, "games": 21, "delta": 0.3}}),
                            encoding="utf-8")
            self.assertTrue(book.refresh())  # the ratings file changed
            self.assertIn("晚成  1/4  换", block(g, book.matches([], g.owned)).text())  # too few games
            path.write_text(json.dumps({late.id: {"status": "active", "tier": "T3", "games": 121, "delta": 0.3}}),
                            encoding="utf-8")
            self.assertTrue(book.refresh())
            self.assertIn("晚成  1/4  T3", block(g, book.matches([], g.owned)).text())

    def test_retired_guides(self):
        """A retired community guide is not offered; the player's own are, after the others, with why."""
        from .test_guides import block
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "社区").mkdir()
            (Path(d) / "测试.txt").write_text(GUIDES, encoding="utf-8")
            community = GUIDES.replace("晚成", "社区晚成").replace("早成", "社区早成")
            (Path(d) / "社区" / "x.txt").write_text(community, encoding="utf-8")
            path = Path(d) / "comp_ratings.json"
            book = GuideBook(Path(d), ratings_path=path)
            book.refresh()
            ids_ = {c.name: c.id for c in book.everything}
            self.assertEqual(sorted(c.name for c in book.comps), ["早成", "晚成", "社区早成", "社区晚成"])
            weak = {"status": "retired", "reason": "weak", "tier": "T4", "games": 80, "delta": 0.7}
            path.write_text(json.dumps({ids_["晚成"]: weak, ids_["社区晚成"]: weak,
                                        ids_["社区早成"]: {"status": "active", "tier": None, "games": 3}}),
                            encoding="utf-8")
            book.refresh()
            self.assertEqual(sorted(c.name for c in book.comps), ["早成", "晚成", "社区早成"])
            from taverncompass import events as ev
            g = ev.BgGame()
            g.owned = [A[0][1], B[0][1]]
            self.assertEqual([m.comp.name for m in book.matches([], g.owned)], ["早成", "社区早成", "晚成"])
            self.assertIn("晚成  1/4  偏弱", block(g, book.matches([], g.owned), listing=True).text())


if __name__ == "__main__":
    unittest.main()
