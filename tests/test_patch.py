"""tools/patch.py: the card tables follow a patch, and the scripts it leaves behind are marked."""
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import patch  # noqa: E402

from taverncompass import rules  # noqa: E402


def row(i, dbf, text, **more):
    return {"id": i, "dbf": dbf, "kind": "minion", "name": i, "name_zh": i, "tier": 2, "atk": 2, "hp": 3, "armor": 0, "cost": 3,
            "races": ["MURLOC", "DEMON"], "assoc": [], "keywords": [], "golden": "", "normal": "", "pools": ["minion"],
            "text": text, "text_zh": text, "pool_tag": 1, "reachable": True, **more}


def card(i, dbf, text="", **more):
    return {"id": i, "dbfId": dbf, "type": "MINION", "set": "BATTLEGROUNDS", "name": i, "techLevel": 2, "attack": 2, "health": 3,
            "races": ["DEMON", "MURLOC"], "isBattlegroundsPoolMinion": True, "text": text, **more}


def after(rows, *cards):
    """(the new version, the old one) as id -> row, settled, when the client's cards are `cards`."""
    en = {c["id"]: c for c in cards}
    old = {r["id"]: r for r in rows}
    new = {r["id"]: r for r in patch.update(rows, en, en, ["BG_NEVER"])}
    versions = [patch.Version("2", new, {}), patch.Version("1", {i: dict(r) for i, r in old.items()}, {})]
    patch.settle(versions)
    once = [{i: dict(r) for i, r in v.rows.items()} for v in versions]
    patch.settle(versions)
    assert once == [v.rows for v in versions], "settled twice, it says something else"
    return new, versions[1].rows


class UpdateTest(unittest.TestCase):
    def test_nothing_changed(self):
        rows = [row("BG_A", 10, "Give a minion +2/+3.")]
        new, _ = after(rows, card("BG_A", 10, "[x]Give a minion\n<b>+2/+3</b>."))
        self.assertEqual(list(new.values()), rows)

    def test_numbers_are_followed_and_words_are_not(self):
        rows = [row("BG_A", 10, "Give a minion +2/+3."), row("BG_B", 11, "Give a minion +2/+3.", fixed=[1]),
                row("BG_C", 12, "Give a friendly minion +2/+3."), row("BG_D", 13, "Taunt Give a minion +2/+3.", keywords=["TAUNT"])]
        new, old = after(rows, card("BG_A", 10, "Give a minion +4/+5.", attack=4), card("BG_B", 11, "Give a minion +2/+4."),
                         card("BG_C", 12, "Give a minion +2/+3."), card("BG_D", 13, "Give a minion +2/+3."))
        self.assertEqual((new["BG_A"]["atk"], new["BG_A"]["text"], new["BG_A"].get("stale")), (4, "Give a minion +4/+5.", None))
        self.assertEqual(new["BG_B"]["stale"], "Give a minion +2/+3.")  # the second number is the script's own
        self.assertEqual(new["BG_C"]["stale"], "Give a friendly minion +2/+3.")
        self.assertEqual((new["BG_D"]["keywords"], new["BG_D"].get("stale")), ([], None))  # a keyword is data
        self.assertFalse(any("stale" in r for r in old.values()))

    def test_a_script_already_behind_stays_so_until_the_words_come_back(self):
        rows = [row("BG_A", 10, "Give a Beast +2/+3.", stale="Give a minion +2/+3.")]
        self.assertEqual(after(rows, card("BG_A", 10, "Give a Beast +4/+3."))[0]["BG_A"]["stale"], "Give a minion +2/+3.")
        self.assertNotIn("stale", after(rows, card("BG_A", 10, "Give a minion +4/+3."))[0]["BG_A"])

    def test_golden_numbers_out_of_step(self):
        """Scripts double the normal number: a golden card that is no longer the same multiple needs a look."""
        rows = [row("BG_A", 10, "Gain +2 Attack.", golden="BG_A_G"), row("BG_A_G", 20, "Gain +4 Attack.", normal="BG_A", pools=[])]
        ids = {"battlegroundsPremiumDbfId": 20}, {"battlegroundsNormalDbfId": 10, "isBattlegroundsPoolMinion": False}
        new, _ = after(rows, card("BG_A", 10, "Gain +3 Attack.", **ids[0]), card("BG_A_G", 20, "Gain +6 Attack.", **ids[1]))
        self.assertNotIn("stale", new["BG_A_G"])
        new, _ = after(rows, card("BG_A", 10, "Gain +3 Attack.", **ids[0]), card("BG_A_G", 20, "Gain +5 Attack.", **ids[1]))
        self.assertIn("stale", new["BG_A_G"])
        new, old = after(rows, card("BG_A", 10, "Gain Taunt and Reborn.", **ids[0]), card("BG_A_G", 20, "Gain +4 Attack.", **ids[1]))
        self.assertEqual((["stale" in r for r in new.values()], ["stale" in r for r in old.values()]), ([True, True], [False, False]))

    def test_new_and_gone_cards(self):
        """New cards come last, so every other keeps its number; what the client no longer has leaves the pools."""
        rows = [row("BG_A", 10, "")]
        b = card("BG_B", 11, "Taunt", mechanics=["TAUNT", "TRIGGER_VISUAL"], battlegroundsPremiumDbfId=12)
        new, _ = after(rows, card("BG_B_G", 12, battlegroundsNormalDbfId=11, isBattlegroundsPoolMinion=False), b,
                       card("BG_D", 13, "Gain +1 Attack.", isBattlegroundsDuosExclusive=True), card("BG_NEVER", 14))
        self.assertEqual(list(new), ["BG_A", "BG_B", "BG_B_G", "BG_D", "BG_NEVER"])
        self.assertEqual([r["pools"] for r in new.values()], [[], ["minion"], [], [], []])
        self.assertEqual({i: r["stale"] for i, r in new.items() if "stale" in r}, {"BG_D": ""})  # no script was written for it
        self.assertEqual((new["BG_B"]["golden"], new["BG_B_G"]["normal"], new["BG_B"]["keywords"]), ("BG_B_G", "BG_B", ["TAUNT"]))


class TimewarpTest(unittest.TestCase):
    def test_what_the_tags_say(self):
        tag = '<Tag enumID="{}" name="{}" type="Int" value="{}"/>'.format
        entity = lambda i, *tags: f'<Entity CardID="{i}" ID="1">{"".join(tag(*t) for t in tags)}</Entity>'  # noqa: E731
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.xml"
            p.write_text("<CardDefs>" + entity("BG_OUT", (4466, "4466", 1), (1594, "BACON_SUBSET_BEAST", 1))
                         + entity("BG_ANY", (4408, "4408", 1), (1, "BACON_SUBSET_ELEMENTALS", 1), (2, "BACON_SUBSET_MECH", 1), (4462, "4462", 1), (4479, "4479", 100))
                         + entity("BG_HERO", (380, "HERO_POWER", 5), (1, "BACON_SUBSET_BEAST", 1), (2703, "2703", 126))
                         + entity("BG_FREE", (4408, "4408", 1), (4463, "4463", 1), (4479, "4479", 50), (4539, "4539", 1), (5003, "5003", 1)) + "</CardDefs>")
            got = patch.tagged(p)
        self.assertEqual(got.pop("BG_HERO"), {"assoc": ["BEAST"], "banned_with": ["ABERRATION"]})
        self.assertEqual(got, {"BG_ANY": {"tw_offered": True, "tw_types": ["ELEMENTAL", "MECHANICAL"], "tw_any": True},
                               "BG_FREE": {"tw_offered": True, "tw_free": True, "tw_weight": 50, "tw_min_minions": 4, "tw_mixed": True}})
        new, _ = after([row("BG_ANY", 10, "", pools=[], tw_offered=True, tw_free=True)], card("BG_ANY", 10, isBattlegroundsPoolMinion=False, said=got["BG_ANY"]))
        self.assertEqual((new["BG_ANY"]["pools"], new["BG_ANY"]["tw_any"], "tw_free" in new["BG_ANY"]), (["timewarp"], True, False))


class TableTest(unittest.TestCase):
    def test_the_tables_are_as_the_tool_writes_them(self):
        """By hand nothing is written but through tools/patch.py: every `stale` is what the texts say."""
        meta, versions = patch.load()
        was = [{i: dict(r) for i, r in v.rows.items()} for v in versions]
        patch.settle(versions)
        self.assertEqual(was, [v.rows for v in versions])
        self.assertIn(meta["tested"], [v.rules for v in versions])
        self.assertEqual(json.loads(patch.PRINTS.read_text(encoding="utf-8")), patch.prints(versions))

    def test_an_earlier_version_is_what_the_client_had(self):
        """37.2 before its balance patch: Thundering Abomination gave +2/+2."""
        rows = next(v.rows for v in patch.load()[1] if v.rules == "258741")
        self.assertTrue(rows["BG30_124"]["text"].startswith("Whenever you summon an Undead, gain +2/+2 permanently."))
        self.assertEqual((rows["BG32_172"]["tier"], rows["BG20_101"]["hp"]), (4, 4))
        self.assertIn("stale", rows["BG33_817"])  # +4 Attack then, +4/+2 now
        self.assertEqual(json.loads(patch.HISTORY.read_text(encoding="utf-8"))[-1]["rules"], "258741")

    def test_the_versions_before_a_patch_come_back_as_they_were(self):
        """Two patches after the real ones, with a new card, a field gone and one come, and another season's rules."""
        meta, versions = patch.load()
        real = [v.rules for v in versions]
        was, files = [({i: dict(r) for i, r in v.rows.items()}, dict(v.live)) for v in versions], ("TABLE", "HISTORY", "PRINTS")
        with tempfile.TemporaryDirectory() as d, unittest.mock.patch.multiple(patch, **{f: Path(d) / f for f in files}):
            for build, more in (("999998", row("BG_NEW", 999998, "Taunt", tw_offered=True)), ("999999", row("BG_LAST", 999999, ""))):
                new = {i: dict(r) for i, r in versions[0].rows.items()} | {more["id"]: more}
                new["BG20_101"] |= {"atk": new["BG20_101"]["atk"] + 1, "no_gift": True}
                new["BG25_011"].pop("reachable", None)
                versions.insert(0, patch.Version(build, new, versions[0].live | {"timewarp_enabled": build == "999998"}))
                patch.save(meta, versions)
                meta, versions = patch.load()
            self.assertEqual([v.rules for v in versions], ["999999", "999998", *real])
            self.assertEqual([v.live["timewarp_enabled"] for v in versions][:3], [False, True, was[0][1]["timewarp_enabled"]])
            for (rows, live), v in zip(was, versions[2:]):
                self.assertEqual(({i: r for i, r in v.rows.items() if i not in ("BG_NEW", "BG_LAST")}, v.live), (rows, live))
                self.assertEqual((v.rows["BG_NEW"]["pools"], "tw_offered" in v.rows["BG_NEW"]), ([], False))
            said, _ = patch.report(versions[0].rows, versions[1].rows)
            self.assertEqual(sorted(x.split()[0] for x in said), ["BG20_101", "new:"])
            with unittest.mock.patch.object(rules, "DATA", Path(d) / "PRINTS"):
                rules.prints.cache_clear()
                try:
                    atk = versions[0].rows["BG20_101"]["atk"]
                    self.assertEqual([rules.fits([x]) for x in (("BG_LAST", 2, 3), ("BG_NEW", 2, 3), ("BG20_101", atk, 5))],
                                     [["999999"], ["999999", "999998"], ["999999"]])
                finally:
                    rules.prints.cache_clear()


if __name__ == "__main__":
    unittest.main()
