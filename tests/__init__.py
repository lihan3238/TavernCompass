"""The tests hold the numbers of the version of the rules they were written for: bgsim plays by it here
(engine/src/cards.rs `db`), and the overlay's card table is as it was then."""
import json
import os
import tempfile
from pathlib import Path

from taverncompass import cards

os.environ.setdefault("HSBG_RULES", "tested")


def _names_then(data: Path = Path(__file__).parent.parent / "engine/data") -> str | None:
    """The overlay's card table with what each patch since has changed put back; None: there was none."""
    meta = json.loads((data / "cards.json").read_text(encoding="utf-8").split(',"cards":[', 1)[0] + "}")["meta"]
    if meta["rules"] == meta["tested"]:
        return None
    table = json.loads(cards.PATH.read_text(encoding="utf-8"))
    for older in json.loads((data / "history.json").read_text(encoding="utf-8")):
        for i, had in older["cards"].items():
            if (row := table.get(i)) is None:
                continue
            row |= {k: had[x] for k, x in (("tier", "tier"), ("races", "races"), ("name", "name_zh"), ("en", "name")) if x in had}
            if "pools" in had:
                row.pop("pool", None)
                row |= {"pool": 1} if {"minion", "spell"} & set(had["pools"]) else {}
        if older["rules"] == meta["tested"]:
            break
    return json.dumps(table)


if (_then := _names_then()) is not None:
    _dir = tempfile.TemporaryDirectory()
    cards.PATH = Path(_dir.name) / "bg_cards.json"
    cards.PATH.write_text(_then, encoding="utf-8")
