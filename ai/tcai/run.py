"""A training run is one folder, and its name is its own for good: the settings (args.json), the networks (net.pt,
pool/), the log (log.jsonl) and what was printed (out.txt).

With --init a new run begins, and is refused where something is already; without, the run that is there goes on with
the settings it has, but for those on the command line. A run is trained by one process at a time."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import sys
from pathlib import Path

HELD = []  # the lock of the run this process trains, until it ends


def begin(ap, argv=None):
    """The settings of the run the command line `argv` names; its folder is ready then, with a net.pt to go on from.
    `ap` knows `run`, `--init` (a checkpoint, or a run, whose pool comes along) and `--ref`."""
    args = ap.parse_args(argv)
    run, settings = Path(args.run), Path(args.run) / "args.json"
    if args.init:
        start = Path(args.init)
        net = start / "net.pt" if start.is_dir() else start
        if not args.ref:
            ap.error("a new run needs --ref")
        if not net.is_file():
            ap.error(f"--init: there is no {net}")
        try:
            run.mkdir(parents=True)
        except FileExistsError:
            ap.error(f"{run} is there already: take another name, or leave --init out to go on with it")
        hold(ap, run)
        (run / "pool").mkdir()
        for f in start.glob("pool/*.pt"):
            shutil.copy(f, run / "pool")
        shutil.copy(net, run / "net.pt")
    else:
        if not settings.is_file():
            ap.error(f"{run} is no run to go on with: a new one needs --init")
        hold(ap, run)
        ap.set_defaults(**json.loads(settings.read_text()))
        args = ap.parse_args(argv)
    settings.write_text(json.dumps(vars(args), indent=1) + "\n")
    return args


def hold(ap, run):
    lock = open(run / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        ap.error(f"{run} is being trained by another process")
    HELD.append(lock)


def print_to(run):
    """What is printed from here on, errors too, goes to the run's out.txt, unless someone watches at a terminal."""
    if not sys.stdout.isatty():
        out = os.open(Path(run) / "out.txt", os.O_WRONLY | os.O_CREAT | os.O_APPEND)
        for fd in (1, 2):
            os.dup2(out, fd)
