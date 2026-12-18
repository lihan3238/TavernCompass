"""Population-based training (Jaderberg et al. 2017) across machines: each run trains on its own
GPU; every so often the worse run takes the better run's weights, with the better run's learning
rate and search weight c_q each multiplied by 0.8 or 1.25 (train.py picks them up at its next
evaluation). Runs are compared by vs_ref_place: both must train with the same --ref.

  python -m tcai.pbt RUN RUN [--every 1800] [--margin 0.15]

A run is a local directory or HOST:DIR, reached with scp (DIR relative to the login's home).
"""
import argparse
import json
import random
import subprocess
import tempfile
import time
from pathlib import Path


def copy(src, dst):
    remote = ":" in src or ":" in dst
    subprocess.run(["scp", "-q", "-o", "BatchMode=yes", src, dst] if remote else ["cp", src, dst], check=True)


def evals(run, tmp):
    """The evaluations since the run last adopted weights."""
    copy(f"{run}/log.jsonl", f"{tmp}/log.jsonl")
    out = []
    for line in Path(f"{tmp}/log.jsonl").read_text().splitlines():
        r = json.loads(line)
        out = [] if "adopted" in r else out + [r]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs=2)
    ap.add_argument("--every", type=int, default=1800)
    ap.add_argument("--margin", type=float, default=0.15, help="gap in mean placement that triggers a copy")
    ap.add_argument("--window", type=int, default=3, help="evaluations averaged")
    args = ap.parse_args()
    while True:
        with tempfile.TemporaryDirectory() as tmp:
            ev = [evals(r, tmp) for r in args.runs]
            if all(len(e) >= args.window for e in ev):
                # Head to head against the same reference (train.py --ref): the bots measure how well the
                # value knows them, not strength.
                score = [sum(r["vs_ref_place"] for r in e[-args.window:]) / args.window for e in ev]
                good, bad = sorted(range(2), key=lambda i: score[i])
                if score[bad] - score[good] >= args.margin:
                    import torch
                    copy(f"{args.runs[good]}/net.pt", f"{tmp}/net.pt")
                    torch.save(torch.load(f"{tmp}/net.pt", map_location="cpu")["net"], f"{tmp}/adopt.pt")
                    last = ev[good][-1]
                    hp = {k: last[k] * random.choice([0.8, 1.25]) for k in ("lr", "c_q")}
                    Path(f"{tmp}/adopt.json").write_text(json.dumps(hp))
                    copy(f"{tmp}/adopt.pt", f"{args.runs[bad]}/adopt.pt")
                    copy(f"{tmp}/adopt.json", f"{args.runs[bad]}/adopt.json")  # last: the signal
                    print(time.strftime("%H:%M:%S"), args.runs[bad], "<-", args.runs[good], [round(x, 2) for x in score], hp, flush=True)
        time.sleep(args.every)


if __name__ == "__main__":
    main()
