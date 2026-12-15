"""The node owner's shell commands (COMPASSNODE_DB names the database):

  python -m compassnode list                     guides: id, hidden, author, name
  python -m compassnode hide ID | show ID        take a guide off this node, or back
  python -m compassnode import AUTHOR FILE       publish a guide file of your own, one guide per comp,
                                                 without the daily limit (the file says under what
                                                 license: 许可：)
  python -m compassnode peers                    nodes this one copies from
  python -m compassnode pull URL                 copy what that node has (and keep following it)
  python -m compassnode forget URL               stop following it and drop what came only from it
"""
import os
import sys

from .db import Db, fetch


def main(argv):
    db = Db(os.environ.get("COMPASSNODE_DB", "compassnode.sqlite"))
    if argv[:1] == ["list"]:
        for row in db.db.execute("SELECT g.id, i.hidden, g.author, g.name FROM guides g"
                                 " JOIN items i ON i.kind = 'guide' AND i.id = g.id ORDER BY i.seq"):
            print(*row, sep="\t")
    elif len(argv) == 2 and argv[0] in ("hide", "show"):
        db.hide(argv[1], argv[0] == "hide")
    elif len(argv) == 3 and argv[0] == "import":
        with open(argv[2], encoding="utf-8-sig") as f:
            for name, result in db.import_guides(argv[1], f.read()):
                print(name, result, sep="\t")
    elif argv[:1] == ["peers"]:
        for p in db.peers():
            print(p["url"], p["cursor"], p["checked"] or "-", p["error"] or "ok", sep="\t")
    elif len(argv) == 2 and argv[0] == "pull":
        print(db.pull(argv[1], fetch))
    elif len(argv) == 2 and argv[0] == "forget":
        print(f"dropped {db.forget_peer(argv[1])} items")
    else:
        print(__doc__)
        return 2
    print(db.totals())
    return 0


sys.exit(main(sys.argv[1:]))
