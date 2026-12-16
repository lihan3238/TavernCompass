"""Self-play training: the arena plays, the network learns from the search's improved policy, the
final placements and the damage each turn's combat dealt (expert iteration with a Gumbel root
search over the real simulator).

  python -m tcai.train RUN_DIR [--games 256] [--k 8] ...

One process on one GPU, acting and learning in turn. A quarter of the games seat an earlier
version of the network in seats 4-7 (a league in the spirit of AlphaStar's, so self-play does
not only learn to beat itself); their decisions are not trained on. Every --eval-every updates
the network plays seat 0 without search against seven of the engine's scripted bots; its mean
placement (4.5 = as good as the bot) goes to RUN_DIR/log.jsonl with the losses and throughput.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .model import Net, expected_utility

LIVE_RULES = json.dumps({"timewarp_enabled": True, "lesser_trinket_turn": 0, "greater_trinket_turn": 999,
                         "dark_gift_unlock_turn": 999})
BUCKETS = (256, 1024, 4096)  # inference batch sizes (padded): few shapes, so CUDA graphs fit


class Buffer:
    """The last `size` decisions, in host memory as the arena hands them over."""

    def __init__(self, L, size):
        self.size, self.n, self.i = size, 0, 0
        self.floats = np.zeros((size, L["OBS_FLOATS"]), np.float16)
        self.cards = np.zeros((size, L["OBS_CARDS"]), np.int16)
        self.masks = np.zeros((size, L["N_ACTIONS"]), np.bool_)
        self.policy = np.zeros((size, L["N_ACTIONS"]), np.float16)
        self.place = np.zeros(size, np.int64)
        self.damage = np.zeros(size, np.int64)

    def add(self, s):
        n = s["n"]
        if n == 0:
            return
        rows = (self.i + np.arange(n)) % self.size
        self.floats[rows] = np.frombuffer(s["floats"], np.float16).reshape(n, -1)
        self.cards[rows] = np.frombuffer(s["cards"], np.uint16).reshape(n, -1).astype(np.int16)
        self.masks[rows] = np.frombuffer(s["masks"], np.uint8).reshape(n, -1).astype(bool)
        self.policy[rows] = np.frombuffer(s["policy"], np.float16).reshape(n, -1)
        self.place[rows] = np.frombuffer(s["placement"], np.uint8).astype(np.int64) - 1
        self.damage[rows] = np.frombuffer(s["damage"], np.uint8)
        self.i = (self.i + n) % self.size
        self.n = min(self.size, self.n + n)

    def batch(self, b, dev):
        idx = np.random.randint(0, self.n, b)
        t = lambda a, dt: torch.from_numpy(a[idx]).to(dev, non_blocking=True).to(dt)  # noqa: E731
        return (t(self.floats, torch.float32), t(self.cards, torch.long), t(self.masks, torch.bool),
                t(self.policy, torch.float32), t(self.place, torch.long), t(self.damage, torch.long))


def to_dev(d, L, dev):
    n = d["n"]
    f = torch.from_numpy(np.frombuffer(d["floats"], np.float32).reshape(n, L["OBS_FLOATS"])).to(dev)
    c = torch.from_numpy(np.frombuffer(d["cards"], np.int32).reshape(n, L["OBS_CARDS"])).to(dev).long()
    return f, c


@torch.inference_mode()
def infer(net, f, c):
    """Policy logits and expected utilities, in padded chunks of the bucket sizes."""
    n = f.shape[0]
    logits = torch.empty(n, 245, device=f.device)
    values = torch.empty(n, device=f.device)
    i = 0
    while i < n:
        m = min(n - i, BUCKETS[-1])
        b = next(x for x in BUCKETS if x >= m)
        fp, cp = f[i:i + m], c[i:i + m]
        if b > m:
            fp = torch.cat([fp, fp.new_zeros(b - m, fp.shape[1])])
            cp = torch.cat([cp, cp.new_zeros(b - m, cp.shape[1])])
        with torch.autocast("cuda", torch.bfloat16):
            lg, v, _ = net(fp, cp)
        logits[i:i + m] = lg[:m].float()
        values[i:i + m] = expected_utility(v[:m])
        i += m
    return logits, values


def infer_split(nets, f, c, which):
    """Rows where `which` is True go to nets[1] (the league opponent), the rest to nets[0]."""
    if nets[1] is None or not which.any():
        return infer(nets[0], f, c)
    lg = torch.empty(f.shape[0], 245, device=f.device)
    v = torch.empty(f.shape[0], device=f.device)
    for k, sel in ((0, ~which), (1, which)):
        if sel.any():
            lg[sel], v[sel] = infer(nets[k], f[sel], c[sel])
    return lg, v


SPENT: dict[str, float] = {}  # seconds per part of the loop, reported with each evaluation


def tick(part, t0):
    t = time.perf_counter()
    SPENT[part] = SPENT.get(part, 0.0) + t - t0
    return t


def act(arena, nets, L, dev, league_games=0):
    """One round of the arena; returns the number of decisions made."""
    t = time.perf_counter()
    r = arena.roots()
    t = tick("roots", t)
    n = r["n"]
    if n == 0:
        arena.commit()
        return 0
    f, c = to_dev(r, L, dev)
    game = torch.from_numpy(np.frombuffer(r["game"], np.uint32).astype(np.int64)).to(dev)
    seat = torch.from_numpy(np.frombuffer(r["seat"], np.uint8).astype(np.int64)).to(dev)
    league = (game < league_games) & (seat >= 4)
    logits, rv = infer_split(nets, f, c, league)
    mask = torch.from_numpy(np.frombuffer(r["masks"], np.uint8).reshape(n, -1)).to(dev).bool()
    logits = logits.masked_fill(~mask, -1e9)
    lb, vb = logits.cpu().numpy().tobytes(), rv.cpu().numpy().astype(np.float32).tobytes()
    t = tick("net", t)
    e = arena.expand(lb, vb)
    t = tick("copies", t)
    while e["n"]:  # rounds of sequential halving
        cf, cc = to_dev(e, L, dev)
        root = torch.from_numpy(np.frombuffer(e["root"], np.uint32).astype(np.int64)).to(dev)
        _, cv = infer_split(nets, cf, cc, league[root])
        vb = cv.cpu().numpy().astype(np.float32).tobytes()
        t = tick("net", t)
        e = arena.refine(vb)
        t = tick("copies", t)
    arena.commit((~league).to(torch.uint8).cpu().numpy().tobytes())
    tick("commit", t)
    return n


def evaluate(net, L, dev, games, seed):
    """Seat 0 is the network (no search), seats 1-7 the engine's bot: mean placement and top-4
    rate of seat 0."""
    a = tcarena.Arena(games, seed, LIVE_RULES, bots=list(range(1, 8)), phases=[], explore=False, record=0.0)
    places = []
    while len(places) < games:
        act(a, (net, None), L, dev)
        places += [p[0] for p in a.take_placements()]
    places = np.array(places[:games])
    return float(places.mean()), float((places <= 4).mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--games", type=int, default=256)
    ap.add_argument("--phases", default="16x1,8x2,4x4",
                    help="sequential halving: candidates kept x copies per random action, per round")
    ap.add_argument("--c-q", type=float, default=8.0)
    ap.add_argument("--d", type=int, default=256)
    ap.add_argument("--layers", type=int, default=6)
    ap.add_argument("--buffer", type=int, default=1_500_000)
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--aux", type=float, default=0.5, help="weight of the damage loss")
    ap.add_argument("--replay", type=float, default=4.0, help="times each decision is trained on")
    ap.add_argument("--league", type=float, default=0.25, help="share of games with an earlier network in seats 4-7")
    ap.add_argument("--eval-every", type=int, default=2000)
    ap.add_argument("--eval-games", type=int, default=256)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--text", help="card text embeddings (cardtext.py), .npy")
    ap.add_argument("--pool", type=int, default=20, help="past networks kept as league opponents")
    ap.add_argument("--threads", type=int, default=0, help="arena threads (0: all cores)")
    ap.add_argument("--gpu-mem", type=float, help="cap on this process's share of GPU memory (a GPU that also runs a game)")
    args = ap.parse_args()

    run = Path(args.run)
    run.mkdir(parents=True, exist_ok=True)
    (run / "pool").mkdir(exist_ok=True)
    dev = "cuda"
    if args.gpu_mem:
        torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    torch.backends.cuda.matmul.allow_tf32 = True
    L = tcarena.layout()
    net = Net(L, d=args.d, layers=args.layers, text=np.load(args.text) if args.text else None).to(dev)
    ckpt = run / "net.pt"
    step = 0
    if ckpt.exists():
        state = torch.load(ckpt, map_location=dev)
        net.load_state_dict(state["net"])
        step = state["step"]
    train_fn = torch.compile(net)
    play_fn = torch.compile(net, mode="reduce-overhead")
    old = copy.deepcopy(net).eval()
    old_fn = torch.compile(old, mode="reduce-overhead")
    pool = sorted((run / "pool").glob("*.pt"))

    def pick_opponent():
        if pool:
            old.load_state_dict(torch.load(random.choice(pool), map_location=dev))
        return old_fn if pool else None

    muon = [p for n, p in net.named_parameters() if p.ndim == 2 and n.startswith("blocks.")]
    rest = [p for n, p in net.named_parameters() if not (p.ndim == 2 and n.startswith("blocks."))]
    opts = [torch.optim.Muon(muon, lr=args.lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW(rest, lr=args.lr, weight_decay=0.01)]
    phases = [tuple(int(x) for x in p.split("x")) for p in args.phases.split(",")]
    arena = tcarena.Arena(args.games, args.seed + step, LIVE_RULES, phases=phases, c_q=args.c_q, threads=args.threads)
    league_games = int(args.games * args.league)
    buf = Buffer(L, args.buffer)
    log = open(run / "log.jsonl", "a")
    opponent = pick_opponent()
    decisions = trained = 0
    t0 = time.time()
    acc = {"pl": 0.0, "vl": 0.0, "dl": 0.0, "n": 0}
    print(json.dumps({"start": step, "params": sum(p.numel() for p in net.parameters()), "pool": len(pool)}), flush=True)
    while True:
        net.eval()
        decisions += act(arena, (play_fn, opponent), L, dev, league_games if opponent else 0)
        t = time.perf_counter()
        buf.add(arena.take_samples())
        t = tick("buffer", t)
        if buf.n < 50_000:
            continue
        net.train()
        while trained < decisions * args.replay:  # keep the replay ratio
            f, c, m, pol, place, dmg = buf.batch(args.batch, dev)
            with torch.autocast("cuda", torch.bfloat16):
                logits, v, d = train_fn(f, c)
            pl = -(pol * F.log_softmax(logits.float().masked_fill(~m, -1e9), -1)).sum(-1).mean()
            vl = F.cross_entropy(v.float(), place)
            dl = F.cross_entropy(d.float(), dmg)
            for o in opts:
                o.zero_grad(set_to_none=True)
            (pl + vl + args.aux * dl).backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            for o in opts:
                o.step()
            trained += args.batch
            step += 1
            if step % 50 == 0:
                acc["pl"] += pl.item()
                acc["vl"] += vl.item()
                acc["dl"] += dl.item()
                acc["n"] += 1
            if step % args.eval_every == 0:
                t = tick("train", t)
                net.eval()
                place_mean, top4 = evaluate(play_fn, L, dev, args.eval_games, 10_000 + step)
                t = tick("eval", t)
                dt = time.time() - t0
                rec = {"step": step, "time": round(dt), "decisions": decisions, "dec_per_s": round(decisions / dt),
                       **{k: round(acc[k] / max(acc["n"], 1), 4) for k in ("pl", "vl", "dl")},
                       "vs_bots_place": place_mean, "vs_bots_top4": top4, "stuck": arena.stuck,
                       "lr": opts[1].param_groups[0]["lr"], "c_q": args.c_q,
                       "spent": {k: round(v / sum(SPENT.values()), 3) for k, v in SPENT.items()}}
                SPENT.clear()
                print(json.dumps(rec), flush=True)
                log.write(json.dumps(rec) + "\n")
                log.flush()
                acc = {"pl": 0.0, "vl": 0.0, "dl": 0.0, "n": 0}
                state = {"net": net.state_dict(), "step": step, "args": vars(args)}
                torch.save(state, ckpt)
                torch.save(net.state_dict(), run / "pool" / f"{step:08d}.pt")
                if (run / "adopt.json").exists():  # population-based training (tcai.pbt): a better run's weights
                    hp = json.loads((run / "adopt.json").read_text())
                    net.load_state_dict(torch.load(run / "adopt.pt", map_location=dev))
                    for o in opts:
                        for g in o.param_groups:
                            g["lr"] = hp["lr"]
                    arena.c_q = args.c_q = hp["c_q"]
                    (run / "adopt.json").unlink()
                    log.write(json.dumps({"step": step, "adopted": hp}) + "\n")
                    log.flush()
                pool = sorted((run / "pool").glob("*.pt"))
                for old_ckpt in pool[:-args.pool]:
                    old_ckpt.unlink()
                pool = pool[-args.pool:]
                opponent = pick_opponent()
                net.train()
        tick("train", t)


if __name__ == "__main__":
    main()
