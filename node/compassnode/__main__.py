"""The node owner's shell commands (COMPASSNODE_DB names the database):

  python -m compassnode list                     guides: comp id, key, author, name
  python -m compassnode hide ID | show ID        take a guide off this node, or let it come back
  python -m compassnode block KEY | unblock KEY  refuse everything a key signed (spam), or stop
  python -m compassnode import AUTHOR FILE       publish a guide file of your own, one guide per comp,
                                                 signed with this node's owner key (the file says
                                                 under what license: 许可：)
  python -m compassnode peers                    nodes this one copies from
  python -m compassnode pull URL                 copy what that node has (and keep following it)
  python -m compassnode forget URL               stop following it and drop what came only from it
  python -m compassnode versions                 overlay versions that asked for updates in the last 14
                                                 days: day, version, times (checks, not players)
  python -m compassnode export FILE              write every item to a bundle
  python -m compassnode load FILE                add the items of a bundle
  python -m compassnode convert OLD NEW          the database of the format before, written anew (run.py does it)
"""
import os
import sys
from pathlib import Path

from taverncompass.commons.sync import export_bundle, import_bundle, sync_with

from .convert import convert
from .db import Db


def main(argv):
    if argv[:1] == ["convert"] and len(argv) == 3:
        print("refused:", convert(*argv[1:]))
        return 0
    db = Db(os.environ.get("COMPASSNODE_DB", "compassnode.sqlite"))
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "list" and not args:
        for g in db.guides():
            print(g["id"], g["key"][:16], g["author"], g["name"], sep="\t")
    elif cmd in ("hide", "show") and len(args) == 1:
        print(f"{db.hide_guide(args[0], cmd == 'hide')} copies")
    elif cmd in ("block", "unblock") and len(args) == 1:
        print(f"{db.block(args[0], cmd == 'block')} items")
    elif cmd == "import" and len(args) == 2:
        with open(args[1], encoding="utf-8-sig") as f:
            for name, result in db.import_guides(args[0], f.read()):
                print(name, result, sep="\t")
    elif cmd == "peers" and not args:
        for p in db.peers():
            print(p["url"], p["checked"] or "-", p["error"] or "ok", sep="\t")
    elif cmd == "versions" and not args:
        for row in db.version_checks(14):
            print(*row, sep="\t")
    elif cmd == "pull" and len(args) == 1:
        print(dict(sync_with(db, args[0])))
    elif cmd == "forget" and len(args) == 1:
        print(f"dropped {db.forget_peer(args[0])} items")
    elif cmd == "export" and len(args) == 1:
        print(f"wrote {export_bundle(db, Path(args[0]))} items")
    elif cmd == "load" and len(args) == 1:
        print(dict(import_bundle(db, Path(args[0]))))
    else:
        print(__doc__)
        return 2
    print(db.totals())
    return 0


sys.exit(main(sys.argv[1:]))
