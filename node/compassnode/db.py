"""Storage of a community node: the logs it carries (taverncompass.commons), its own among them, plus what only
a node does: publish for web visitors, and keep the owner's key.

Nothing here names a person. A web visitor's key lives in their browser's cookie; the node signs
with it when they publish or like, and does not store it. Of the overlays that ask for a newer
release it keeps only how many times a day each version asked.

Traces (decision traces for training, the bulk of the data) follow the node's policy: keep them
like games (180 days), relay them (keep RELAY_DAYS, long enough for the nodes that keep them to
copy them), or drop them (neither take nor fetch them). That only decides what this copy holds,
as moderation does; what a log says stays the same everywhere.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
from datetime import date, timedelta

from taverncompass.commons import items as it
from taverncompass.commons.logs import KEEP_DAYS
from taverncompass.commons.store import ItemStore
from taverncompass.guides import ID, named
from taverncompass.guides import parse as parse_guide
from taverncompass.guides import split as split_guides
from taverncompass.i18n import t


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

    def keep_days(self, stream: str) -> int | None:
        if stream == "trace":
            return {"keep": KEEP_DAYS, "relay": RELAY_DAYS}.get(self.traces, 0)
        return super().keep_days(stream)

    def prune(self, today: date | None = None) -> int:
        with self.write():
            self.db.execute("DELETE FROM version_checks WHERE day < ?",
                            (((today or date.today()) - timedelta(days=KEEP_DAYS)).isoformat(),))
        return super().prune(today)

    def count_check(self, version: str, today: date | None = None) -> None:
        """An overlay of this version asked for the newest release."""
        day = (today or date.today()).isoformat()
        with self.write():
            if not self.db.execute("UPDATE version_checks SET n = n + 1 WHERE day = ? AND version = ?",
                                   (day, version)).rowcount:
                self.db.execute("INSERT INTO version_checks SELECT ?, ?, 1 WHERE"
                                " (SELECT COUNT(*) FROM version_checks WHERE day = ?) < ?",
                                (day, version, day, DAY_VERSIONS))

    def alive(self, within: float | None = None) -> bool:
        """Note that this node runs, with its log in order; or whether that was noted `within` so many seconds. Never: nobody
        has seen its log yet."""
        if within is not None:
            last = self.meta("alive")
            return last is None or 0 <= time.time() - float(last) <= within
        with self.write():
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('alive', ?)", (str(time.time()),))
        return True

    def version_checks(self, days: int, today: date | None = None) -> list[tuple[str, str, int]]:
        """(day, version, checks) of the last `days` days, newest first."""
        since = ((today or date.today()) - timedelta(days=days - 1)).isoformat()
        return self.db.execute("SELECT day, version, n FROM version_checks WHERE day >= ?"
                               " ORDER BY day DESC, version DESC", (since,)).fetchall()

    def owner(self) -> it.Identity:
        """The node owner's key: it signs the guides published from the shell (python -m compassnode import)."""
        return it.Identity.from_hex(self.meta("owner_secret", lambda: it.Identity.new().secret.hex()))

    def which(self, ref: str) -> str:
        """The guide the owner means by an id or its beginning (guides.named), shown here or not; a whole id may be one not here yet."""
        ids = [i for i, in self.db.execute("SELECT subject FROM posts WHERE kind = 'guide' UNION SELECT guide FROM hidden ORDER BY 1")]
        return named(ref, ids) or (ref if it.is_hex(ref, ID) else "")

    def publish_guide(self, ident: it.Identity, author: str, text: str, license: str) -> str:
        """Sign and keep a guide; returns its comp id."""
        full = it.with_header(text, author, license)
        c = it.check_guide(full)
        if self.guide_text(c.id) is not None:
            raise Rejected(t("一模一样的攻略已经有了"))
        self.append("post", [it.make_post(ident, "guide", full)])
        self.invalidate("guide")  # the publisher's next page shows it
        if self.guide_text(c.id) is None:
            raise Rejected(t("没能保存：被本站下架或屏蔽了，或者你撤回过这一篇"))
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
            raise Rejected(t("没有这篇攻略"))
        new = self.append("post", [it.make_post(ident, "like", cid)]) == ["new"]
        self.invalidate("like")
        return new

    def take_back(self, ident: it.Identity, cid: str) -> bool:
        """Its author takes a guide back: no node of this protocol shows it or passes it on from then."""
        if not self.db.execute("SELECT 1 FROM posts WHERE kind = 'guide' AND subject = ? AND author = ?", (cid, ident.public)).fetchone():
            raise Rejected(t("这篇攻略不是用这个浏览器发布的"))
        new = self.append("post", [it.make_post(ident, "retract", cid)]) == ["new"]
        self.invalidate("guide")
        return new

    # --- what only the pages show ------------------------------------------------------------------
    def page(self, name: str, make, kinds) -> tuple[bytes, str]:
        """The JSON of a page made from items of `kinds`: gzip-compressed, and its ETag."""
        def build():
            raw = json.dumps(make(), ensure_ascii=False, separators=(",", ":")).encode()
            return gzip.compress(raw, 9, mtime=0), f'"{hashlib.sha256(raw).hexdigest()[:16]}"'
        return self._cached("page:" + name, build, kinds)

    def card_places(self) -> dict[str, list[int]]:
        """Per pool card, the final boards it was on by place 1..8 (the boards card_usage counts)."""
        def make():
            out: dict[str, list[int]] = {}
            for names, place in self.boards():
                for n in names:
                    out.setdefault(n, [0] * 8)[place - 1] += 1
            return out
        return self._cached("card_places", make, ("game",), slow=True)
