"""Shared fixture loading for the tests."""
import gzip
from pathlib import Path

from taverncompass import events as ev
from taverncompass.game import Tracker

FIXTURE = Path(__file__).parent / "fixtures" / "bg_two_games.Power.log.gz"
FOLDER = "Hearthstone_2026_12_14_11_13_03"


RECONNECT = Path(__file__).parent / "fixtures" / "bg_reconnect.Power.log.gz"
RECONNECT_FOLDER = "Hearthstone_2026_12_14_15_01_35"

# The last opponent left in the shop phase of turn 15; the game still played the fight against its
# old board, which we lost (PLAYSTATE=LOST) while placed first. HDT: 1st, 4500 -> 4602.
LAST_LEAVES = Path(__file__).parent / "fixtures" / "bg_last_leaves.Power.log.gz"
LAST_LEAVES_FOLDER = "Hearthstone_2026_12_14_20_06_53"


def fixture_bytes(path=FIXTURE) -> bytes:
    with gzip.open(path, "rb") as f:
        return f.read()


def replay(lines=None, path=FIXTURE, folder=FOLDER):
    """Feed the whole fixture as one batch; return (tracker, events)."""
    t = Tracker()
    t.set_log_path(folder)
    if lines is None:
        lines = fixture_bytes(path).decode("utf-8").splitlines(keepends=True)
    events = t.feed_lines(lines) + t.close()
    return t, events


def summarize(events):
    """Comparable form of an event list: kind and state snapshot. Repeated reports of the same
    offer collapse to the last: a choice listing cut by a read boundary is reported once per batch.
    Lobby and shop-phase board changes are left out: they are reported once per batch."""
    out = []
    for e in events:
        if isinstance(e, (ev.LobbyChanged, ev.BoardChanged)):
            continue
        item = (type(e).__name__,) + e.state
        if isinstance(e, ev.OfferEvent) and out and out[-1][0] == item[0] and out[-1][6] == item[6]:
            out.pop()
        out.append(item)
    return out

# We left from the menu in the shop phase of turn 3 (15:17:14): our player entity gets tag 3479 and
# our hero place 8, and the client leaves the game: no PLAYSTATE=LOST, no STATE=COMPLETE. The next
# game's CREATE_GAME follows. No HDT record (it was not running).
CONCEDE = Path(__file__).parent / "fixtures" / "bg_concede.Power.log.gz"
CONCEDE_FOLDER = "Hearthstone_2026_12_15_14_52_29"

# The turn-4 fight (TURN 8): the opponent has no minion on its board and a golden Flighty Scout put
# in its hand for the combat; at Start of Combat the scout summons a copy of itself. We lost (3).
HAND_SCOUT = Path(__file__).parent / "fixtures" / "bg_hand_scout.Power.log.gz"
HAND_SCOUT_FOLDER = "Hearthstone_2026_12_15_14_52_29"

# Up to the first fight (TURN 2): the opponent Tavish's Lock and Load holds a minion we never see
# (TAG_SCRIPT_DATA_ENT_1 names an entity not in our log); at Start of Combat it summons a 3/3 copy
# of it that attacks our only minion, a 2/3, and kills it. We lost (3).
TAVISH = Path(__file__).parent / "fixtures" / "bg_tavish_loaded.Power.log.gz"
TAVISH_FOLDER = "Hearthstone_2026_12_16_11_35_11"

# Up to the first fight (TURN 2): our Battlecruiser (Jim Raynor), 6/2 with a Yamato Cannon bought
# (its enchantment's TAG_SCRIPT_DATA_NUM_1 is 3), against a 2/1. The Cannon kills the 2/1 at Start of
# Combat: we won without a trade.
BATTLECRUISER = Path(__file__).parent / "fixtures" / "bg_battlecruiser.Power.log.gz"
BATTLECRUISER_FOLDER = "Hearthstone_2026_12_16_11_35_11"

# Up to the first fight: our 2/3 against Akazamzarak's 2/3 and the Secret it put in play, Pack
# Tactics (TB_Bacon_Secrets_15), placed in the opponent's Secret zone as the boards are set up. It
# summoned a 3/3 copy when we attacked: we lost.
AKAZAMZARAK = Path(__file__).parent / "fixtures" / "bg_akazamzarak_secret.Power.log.gz"
AKAZAMZARAK_FOLDER = "Hearthstone_2026_12_16_14_37_39"

# Two games. In the second, two of the last three players die in the same round (turn 12): at our
# PLAYSTATE=LOST we hold a provisional 2nd, and right after it the game moves us to 3rd and the
# other one to 2nd. HDT: 5th, then 3rd.
SHARED_ROUND = Path(__file__).parent / "fixtures" / "bg_shared_round.Power.log.gz"
SHARED_ROUND_FOLDER = "Hearthstone_2026_12_14_23_05_21"

# Two real Duos games of a global client (tests/test_duos.py says where from): 17 turns and 1st, 9 turns and 4th.
DUOS_WON = Path(__file__).parent / "fixtures" / "bg_duos_won.Power.log.gz"
DUOS_LOST = Path(__file__).parent / "fixtures" / "bg_duos_lost.Power.log.gz"

# Our own guides as they are on the community's nodes, for what has to fit any real guide and for their English
# (taverncompass/data/guides_en.txt). Never edited: another text is another guide.
GUIDES = Path(__file__).parent / "fixtures" / "guides"
