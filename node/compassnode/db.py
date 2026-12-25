"""Storage of a community node: the commons (taverncompass.commons.store), which every overlay
also keeps, plus what only a node does: publish for web visitors, and keep the owner's key.

Nothing here names a person. A web visitor's key lives in their browser's cookie; the node signs
with it when they publish or like, and does not store it. Of the overlays that ask for a newer
release it keeps only how many times a day each version asked.

Traces (decision traces for training, the bulk of the data) follow the node's policy: keep them
like games (180 days), relay them (keep RELAY_DAYS, long enough for the nodes that keep them to
copy them), or drop them (neither take nor fetch them). That only decides what this copy holds,
as moderation does; what is valid stays the same everywhere.
"""
from __future__ import annotations

from datetime import date, timedelta

from taverncompass.commons import items as it
from taverncompass.commons.store import GAME_DAYS, SEATS, ItemStore
from taverncompass.guides import parse as parse_guide
from taverncompass.guides import split as split_guides


Rejected = it.Rejected
TRACES = ("keep", "relay", "drop")
RELAY_DAYS = 14
DAY_VERSIONS = 200  # versions counted a day at most: anyone can make one up
SCHEMA = """
CREATE TABLE IF NOT EXISTS version_checks (day TEXT NOT NULL, version TEXT NOT NULL, n INTEGER NOT NULL,
    PRIMARY KEY (day, version));
"""


class Db(ItemStore):
    traces = "keep"

    def __init__(self, path):
        super().__init__(path)
        self.db.executescript(SCHEMA)
        self.db.commit()

    def keep_days(self, kind: str) -> int | None:
        if kind == "trace":
            return {"keep": GAME_DAYS, "relay": RELAY_DAYS}.get(self.traces, 0)
        return super().keep_days(kind)

    def prune(self, today: date | None = None) -> int:
        with self.lock:
            self.db.execute("DELETE FROM version_checks WHERE day < ?", (self._cut(GAME_DAYS, today),))
            self.db.commit()
        return super().prune(today)

    def count_check(self, version: str, today: date | None = None) -> None:
        """An overlay of this version asked for the newest release."""
        day = (today or date.today()).isoformat()
        with self.lock:
            if not self.db.execute("UPDATE version_checks SET n = n + 1 WHERE day = ? AND version = ?",
                                   (day, version)).rowcount:
                self.db.execute("INSERT INTO version_checks SELECT ?, ?, 1 WHERE"
                                " (SELECT COUNT(*) FROM version_checks WHERE day = ?) < ?",
                                (day, version, day, DAY_VERSIONS))
            self.db.commit()

    def version_checks(self, days: int, today: date | None = None) -> list[tuple[str, str, int]]:
        """(day, version, checks) of the last `days` days, newest first."""
        since = ((today or date.today()) - timedelta(days=days - 1)).isoformat()
        return self.db.execute("SELECT day, version, n FROM version_checks WHERE day >= ?"
                               " ORDER BY day DESC, version DESC", (since,)).fetchall()

    def owner(self) -> it.Identity:
        """The node owner's key: it signs the guides published from the shell (python -m compassnode import)."""
        return it.Identity.from_hex(self.meta("owner_secret", lambda: it.Identity.new().secret.hex()))

    def publish_guide(self, ident: it.Identity, author: str, text: str, license: str) -> str:
        """Sign and keep a guide; returns its comp id."""
        full = it.with_header(text, author, license)
        c = it.check_guide(full)
        if self.guide_text(c.id) is not None:
            raise Rejected("一模一样的攻略已经有了")
        _, status = self.add(it.make(ident, "guide", {"text": full}))
        self.invalidate()  # the publisher's next page shows it
        if status != "new":
            raise Rejected("没能保存：你今天发得太多了，或者被本站屏蔽了")
        return c.id

    def import_guides(self, author: str, text: str) -> list[tuple[str, str]]:
        """The owner publishes a whole guide file, one guide per comp. Returns (comp name, comp id
        or why it was rejected) per comp."""
        out = []
        for block in split_guides(text):
            comps = parse_guide(block)
            name = comps[0].name if comps else "?"
            try:
                out.append((name, self.publish_guide(self.owner(), author, block, "")))
            except Rejected as e:
                out.append((name, str(e)))
        return out

    def like(self, ident: it.Identity, cid: str) -> bool:
        if self.guide_text(cid) is None:
            raise Rejected("没有这篇攻略")
        if self.liked(cid, ident.public):
            return False
        new = self.add(it.make(ident, "like", {"guide": cid}))[1] == "new"
        self.invalidate()
        return new

    # --- what only the pages show ------------------------------------------------------------------
    def hero_places(self, builds: list[str]) -> dict[str, list[int]]:
        """Per base hero, its games by final place 1..8 (the games hero_stats counts)."""
        def make():
            out: dict[str, list[int]] = {}
            if not builds:
                return out
            q = ",".join("?" * len(builds))
            for hero, place, n in self.db.execute(
                    f"SELECT hero, place, COUNT(*) FROM games WHERE mode = 'solo' AND build IN ({q})"
                    f" AND id IN ({SEATS}) GROUP BY hero, place", builds):
                if 1 <= place <= 8:
                    out.setdefault(hero, [0] * 8)[place - 1] = n
            return out
        return self._cached("hero_places:" + ",".join(builds), make)

    def card_places(self) -> dict[str, list[int]]:
        """Per pool card, the final boards it was on by place 1..8 (the boards card_usage counts)."""
        def make():
            out: dict[str, list[int]] = {}
            for names, place in self._boards(self.builds_for_stats()):
                for n in names:
                    out.setdefault(n, [0] * 8)[place - 1] += 1
            return out
        return self._cached("card_places", make, slow=True)
