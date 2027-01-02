"""The node owner's shell commands (COMPASSNODE_DB names the database):

  python -m compassnode list                     guides: comp id, key, author, name
  python -m compassnode hide ID | show ID        take a guide off this node, or let it come back (the first 12 digits
                                                 of its id or more)
  python -m compassnode block KEY | unblock KEY  show and pass on nothing a key signed (spam), or do again
  python -m compassnode import AUTHOR FILE       publish a guide file of your own, one guide per comp,
                                                 signed with this node's owner key (the file says
                                                 under what license: 许可：)
  python -m compassnode peers                    nodes this one copies from
  python -m compassnode logs                     logs it carries: key, games, traces, posts, counted in full or
                                                 not ("found": nobody vouches for it), whose, "forked" when its
                                                 node has signed another history of it too
  python -m compassnode pull URL                 copy what that node has, keep following it, and stand
                                                 behind what it takes in: it counts in full from then
  python -m compassnode forget URL|KEY           stop following a node and drop its log
  python -m compassnode renew [KEY...]           go on in a log of its own, for a database copied from another node (two
                                                 nodes must not write one log). It stands behind the log it leaves,
                                                 and those of the KEYs: what this node wrote before
  python -m compassnode versions                 overlay versions that asked for updates in the last 14
                                                 days: day, version, times (checks, not players)
  python -m compassnode export FILE.zip          write all it has as files: a bundle, and unpacked on any web
                                                 server a node that only answers
  python -m compassnode load FILE.zip            add what a bundle has
  python -m compassnode convert OLD NEW          write a database of this version's format (node/run.py)
"""
import os
import sys
from pathlib import Path

from taverncompass.commons.items import TILE
from taverncompass.commons.sync import export_bundle, import_bundle, sync_with

from .convert import convert
from .db import Db


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "convert" and len(args) == 2:
        print(convert(*map(Path, args)))
        return 0
    db = Db(os.environ.get("COMPASSNODE_DB", "compassnode.sqlite"))
    if cmd == "list" and not args:
        for g in db.guides():
            print(g["id"], g["key"], g["author"], g["name"], sep="\t")
    elif cmd in ("hide", "show") and len(args) == 1:
        gid = db.which(args[0])
        if not gid:
            print("no guide's id begins so, or several do")
            return 1
        print(f"{db.hide_guide(gid, cmd == 'hide')} copies of {gid}")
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
        print(f"dropped {db.forget(args[0])} items")
    elif cmd == "renew":
        db.new_log({s: (db.full_tiles(db.key, s) or (0,))[0] for s in TILE} if db.key else {}, args)
        print(db.key)
    elif cmd == "logs" and not args:
        vouched, forks, urls = db.vouched(), db.forks(), {k: p["url"] for p in db.peers() for k in (*p["was"], p["key"])}
        urls |= dict.fromkeys([*db.former(), db.key], "this node")
        for h in db.heads():
            print(h["key"], *(h[s][0] for s in TILE), "counts" if h["key"] in vouched else "found", urls.get(h["key"], "-"),
                  *["forked"] * (h["key"] in forks), sep="\t")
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
