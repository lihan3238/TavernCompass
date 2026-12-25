"""The database of format 0 (items as rows of zlib JSON) written anew in format 3: run by run.py when a
release brings the new format (`python -m compassnode convert OLD NEW`). The next change of format replaces
this file (docs/release.md)."""
import collections
import json
import sqlite3
import zlib
from pathlib import Path

from taverncompass.commons import items as it

from .db import Db

FROM = 0


def convert(old_path: str, new_path: str) -> dict:
    """Returns what was refused, by kind and reason: traces of a form no longer taken, and older copies."""
    old = sqlite3.connect(f"{Path(old_path).resolve().as_uri()}?mode=ro", uri=True)
    if (had := old.execute("PRAGMA user_version").fetchone()[0]) != FROM:
        raise ValueError(f"{old_path}: format {had}, not {FROM}")
    new, refused = Db(new_path), collections.Counter()
    for key, value in old.execute("SELECT key, value FROM meta"):
        new.meta(key, lambda value=value: value)
    for url, auto in old.execute("SELECT url, auto FROM peers"):
        new.add_peer(url, bool(auto))
    for (author,) in old.execute("SELECT author FROM blocked"):
        new.block(author)
    for kind, data, origin in old.execute("SELECT kind, data, origin FROM items ORDER BY rowid"):
        try:
            new.add(json.loads(zlib.decompress(data) if isinstance(data, bytes) else data), origin)
        except it.Rejected as e:
            refused[f"{kind}: {e}"] += 1
    with new.lock:
        new.db.executemany("INSERT OR IGNORE INTO refused VALUES (?,?,?,?,?)", [
            (it.number(iid[-16:]), kind, day, it.number(author[:16]), reason)
            for iid, kind, day, author, reason in old.execute(
                "SELECT id, kind, day, author, reason FROM refused "
                "WHERE reason LIKE 'hidden:%' OR reason IN ('blocked', 'retracted')")])
        if old.execute("SELECT 1 FROM sqlite_master WHERE name = 'version_checks'").fetchone():
            new.db.executemany("INSERT OR REPLACE INTO version_checks VALUES (?,?,?)",
                               old.execute("SELECT day, version, n FROM version_checks").fetchall())
        new.db.commit()
        new.db.execute("VACUUM")
    old.close()
    new.close()
    return dict(refused)
