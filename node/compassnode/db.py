"""Storage of a community node: the commons (taverncompass.commons.store), which every overlay
also keeps, plus what only a node does: publish for web visitors, and keep the owner's key.

Nothing here names a person. A web visitor's key lives in their browser's cookie; the node signs
with it when they publish or like, and does not store it.
"""
from __future__ import annotations

from taverncompass.commons import items as it
from taverncompass.commons.store import SEATS, ItemStore
from taverncompass.guides import parse as parse_guide
from taverncompass.guides import split as split_guides

from . import insight

Rejected = it.Rejected


class Db(ItemStore):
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
        if status != "new":
            raise Rejected("没能保存：这把钥匙今天发得太多了，或者被本节点屏蔽了")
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
        return self.add(it.make(ident, "like", {"guide": cid}))[1] == "new"

    # --- what only the pages show ------------------------------------------------------------------
    def hero_places(self, builds: list[str]) -> dict[str, list[int]]:
        """Per base hero, its games by final place 1..8 (the games hero_stats counts)."""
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

    def card_places(self) -> dict[str, list[int]]:
        """Per pool card, the final boards it was on by place 1..8 (the boards card_usage counts)."""
        def make():
            out: dict[str, list[int]] = {}
            for names, place in self._boards(self.builds_for_stats()):
                for n in names:
                    out.setdefault(n, [0] * 8)[place - 1] += 1
            return out
        return self._cached("card_places", make)

    def line_details(self) -> dict[str, dict]:
        """insight.line_details over the guides the ratings use (one comp per text)."""
        def make():
            comps = []
            for g in self.guides():
                c = parse_guide(self.guide_text(g["id"]))[0]
                c.id = g["id"]
                comps.append(c)
            return insight.line_details(self.records(), comps)
        return self._cached("line_details", make)
