"""Fetch the decision traces every reachable node holds (taverncompass.trace, uploaded by the
overlays) into ~/.local/share/taverncompass/traces/, one {"lobby", "trace"} file per player and
game, the newest trace format of each: what tcai.human reads besides kept logs.

  python -m tcai.pull NODE_URL [NODE_URL ...]

The nodes they know of (peer exchange) are asked too, at public addresses only. A node keeps
all traces or only the recent ones (its /api/v2/node says which: "traces"), so ask one that keeps
them all. nodes.sqlite beside the folder remembers what was fetched, so a run only fetches what
is new.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from taverncompass.commons import sync  # noqa: E402
from taverncompass.commons.store import ItemStore  # noqa: E402
from tcai.human import DATA  # noqa: E402


def main():
    out, nodes = DATA / "traces", sys.argv[1:]
    out.mkdir(parents=True, exist_ok=True)
    store = ItemStore(DATA / "nodes.sqlite")
    for url in nodes:
        sync.learn_peers(store, sync.Peer(url))
    for url in dict.fromkeys(nodes + [p["url"] for p in store.peers()]):
        try:
            print(url, dict(sync.sync_with(store, sync.Peer(url, guarded=url not in nodes), ("trace",))))
        except Exception as e:  # an unreachable node: the others still count
            print(url, f"{type(e).__name__}: {e}")
    newest = {}
    for item in store.all_items(("trace",)):
        b, key = item["b"], (item["h"]["author"], item["b"]["lobby"])
        if key not in newest or b["trace"]["v"] > newest[key]["v"]:
            newest[key] = b["trace"]
    names = set()
    for (author, lobby), t in newest.items():
        p = out / f"{lobby}-{author[:16]}.json"
        names.add(p.name)
        text = json.dumps({"lobby": lobby, "trace": t}, separators=(",", ":"))
        if not p.exists() or p.read_text() != text:
            p.write_text(text)
    for p in out.glob("*.json"):
        if p.name not in names:
            p.unlink()
    print(f"{len(names)} traces in {out}")


if __name__ == "__main__":
    main()
