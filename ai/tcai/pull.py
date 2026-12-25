"""Bring the real games on this machine up to date: the kept logs, and the traces of the community nodes, as
files in ~/.local/share/taverncompass/traces/ (tcai.games reads them).

  python -m tcai.pull [NODE_URL ...]

The nodes they know of (peer exchange) are asked too, at public addresses only. A node keeps
all traces or only the recent ones (its /api/v3/node says which: "traces"), so ask one that keeps
them all. nodes.sqlite beside the folder remembers what was fetched, so a run only fetches what
is new.
"""
import sys

from . import games
from taverncompass.commons import items as it
from taverncompass.commons import sync
from taverncompass.commons.store import ItemStore


def main():
    out, nodes = games.TRACES, sys.argv[1:]
    print(f"{games.collect()} logs read")
    store = ItemStore(games.DATA / "nodes.sqlite")
    for url in nodes:
        sync.learn_peers(store, sync.Peer(url))
    for url in dict.fromkeys(nodes + [p["url"] for p in store.peers()] if nodes else []):
        try:
            print(url, dict(sync.sync_with(store, sync.Peer(url, guarded=url not in nodes), ("trace",))))
        except Exception as e:  # an unreachable node: the others still count
            print(url, f"{type(e).__name__}: {e}")
    names = set()
    for item in map(it.unpack, store.packed(("trace",))):
        lobby, name = item["b"]["lobby"], f"{item['b']['lobby']}-{item['h']['author'][:16]}.json"
        games.put(out / name, lobby, games.restated(item["b"]["trace"]))
        names.add(name)
    for p in out.glob("*.json"):
        if p.name not in names and not p.name.endswith("-log.json"):
            p.unlink()
    print(f"{len(names)} traces of the nodes in {out}")
    games.load()


if __name__ == "__main__":
    main()
