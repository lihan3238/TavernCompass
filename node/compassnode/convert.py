"""Makes a database of the present format from one of the format before (4): node/run.py calls it once, when a node first
runs this program. The old file is only read. Goes when every node has changed over (docs/release.md).

Format 4 knew a guide by the first 12 digits of its id. Its text gives the whole id. A like that says no more than 12 digits
counts nowhere any more, as they can be made to fit two guides: it stays in the log and out of the posts read from it. What
was hidden here stays so, and so does what its author took back; a number hidden whose guide is in no log here cannot be
completed and goes.
"""
from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

from taverncompass.commons.store import FORMAT
from taverncompass.guides import ID, parse

from .db import Db


def convert(old: Path, new: Path) -> dict[str, int]:
    """Write `new` from `old`; returns how many guides it has and how many are hidden, and what was left behind."""
    with contextlib.closing(sqlite3.connect(f"{old.absolute().as_uri()}?mode=ro", uri=True)) as src, contextlib.closing(sqlite3.connect(new)) as db:
        src.backup(db)
        with db:
            db.execute("BEGIN")
            marks = {(g, "") for g, in db.execute("SELECT guide FROM hidden")}
            hide = marks | {*db.execute("SELECT subject, author FROM posts WHERE kind = 'retract' AND length(subject) < ?", (ID,))}
            db.execute("DELETE FROM hidden")
            here = set()
            for n, was, author, body in db.execute("SELECT n, subject, author, body FROM posts WHERE kind = 'guide'").fetchall():
                gid = parse(body)[0].id
                here.add((was, ""))
                db.execute("UPDATE posts SET subject = ? WHERE n = ?", (gid, n))
                if {(was, ""), (was, author)} & hide:
                    db.execute("INSERT OR IGNORE INTO hidden VALUES (?)", (gid,))
            left = db.execute("DELETE FROM posts WHERE kind = 'like' AND length(subject) < ?", (ID,)).rowcount
            db.execute("DELETE FROM posts WHERE kind = 'retract' AND length(subject) < ?", (ID,))
            db.execute("UPDATE logs SET read = 0")
            db.execute(f"PRAGMA user_version = {FORMAT}")
    made = Db(new)
    with made.write():  # what the program before could not read: likes of newer nodes, and a second guide of 12 same digits
        for log, in made.db.execute("SELECT n FROM logs").fetchall():
            made.read_posts(log)
    guides, hidden = (made.db.execute(q).fetchone()[0] for q in ("SELECT COUNT(DISTINCT subject) FROM posts WHERE kind = 'guide'", "SELECT COUNT(*) FROM hidden"))
    made.close()
    return {"guides": guides, "hidden": hidden, "likes left behind": left, "numbers hidden left behind": len(marks - here)}
