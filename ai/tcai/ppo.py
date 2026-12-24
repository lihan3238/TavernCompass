"""Trains the recruit network by policy gradients (PPO): it plays by sampling its policy, one forward pass a
decision, and learns from the placements.

  python -m tcai.ppo RUN_DIR --init CHECKPOINT --ref CHECKPOINT --human DIR

No search: the published agents of this kind of game learn from far more decisions without one: AutoTavern
(Battlegrounds, arXiv 2610.33845: PPO, a million decisions an iteration, all seven opponents following boards
calibrated to real players), Generals.io (2606.23348), Slay the Spire 2 (2611.31076) and Stratego (2511.07312, a
search only when it plays). Taken from them:
 - an iteration plays --decisions decisions with fixed weights and learns once from them;
 - only the --keep share with the largest advantages is trained on (Stratego, Generals.io: as good an iteration for
   a fraction of the time). The value heads learn from as many random ones: of the surprising decisions alone they
   would learn that every position turns out unlike it looks;
 - the policy is held near an average of its own past weights (--magnet, EMAgnet 2606.23995), which is also the
   network evaluated and saved; the entropy bonus stays tiny;
 - the learning rate follows the KL each iteration moved the policy (--target-kl).

Lobbies: --games of the network alone (a quarter of them with an earlier network on seats 4-7), and --real-games
with the last --real-seats seats following real players' boards (lobbies.met). Every network's seat plays by the
guides and bonuses the overlay plays by, which are a fixed part of its policy. The exams (tcai.exam) use other draws
of the boards and other seeds; `ref_place` is the network on seats 0-3 against --ref on 4-7 (4.5: as strong).
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .exam import KINDS, Exams, as_players, summary
from .lobbies import LIVE_RULES, TACTICS, arenas, bend_of
from .model import UTILITY, expected_utility, net_of
from .play import SPENT, Rows, Turns, compiled, finish, finite, player, tick, tokens_for

EVAL_SEED = 31
TIER_TURNS = [8, 10]  # the tavern tiers a log line reports
ADDED = ("goal", "worth", "copies", "gift")  # the inputs sim/src/comp.rs observe adds


def advantages(game, seat, value, place, lam):
    """How much better than foretold each decision turned out, looking `lam` far (GAE without a discount): at 0
    only as far as the seat's next decision, V(next) - V(now), the last one's being its placement."""
    order = np.lexsort((np.arange(len(value)), seat, game))
    key = game[order].astype(np.int64) * 8 + seat[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    ends = np.r_[starts[1:], len(key)] - 1
    if (place[order] != np.repeat(place[order][ends], ends - starts + 1)).any():
        raise ValueError("one seat of one game with two places: games of different arenas share a number")
    v = value[order]
    after = np.r_[v[1:], 0.0].astype(np.float32)
    after[ends] = UTILITY.cpu().numpy()[place[order][ends].astype(np.int64) - 1]
    delta = after - v
    out = delta.copy()
    if lam:
        length = ends - starts
        for back in range(1, int(length.max()) + 1):  # back from each seat's end, all seats at once
            i = ends[length >= back] - back
            out[i] = delta[i] + lam * out[i + 1]
    adv = np.empty_like(out)
    adv[order] = out
    return adv


class Batch:
    """An iteration's decisions, on the host, and the way of some of them to the card."""

    COLUMNS = {"floats": torch.float16, "cards": torch.int16, "mask": torch.bool, "action": torch.uint8, "logp": torch.float32,
               "bias": torch.float16, "adv": torch.float32, "ret": torch.float32, "place": torch.uint8, "damage": torch.uint8}

    def __init__(self, rows, net, lam):
        self.n = rows.n
        self.of = {k: rows[k] for k in self.COLUMNS if k != "adv"}
        self.value = rows["value"]
        self.tokens = np.empty(self.n, np.uint8)
        for i in range(0, self.n, 65536):
            self.tokens[i:i + 65536] = net.present(rows["cards"][i:i + 65536]).sum(1)
        adv = advantages(rows["game"].astype(np.int64) << 8 | rows["arena"], rows["seat"], self.value, rows["place"], lam)
        self.of["adv"] = (adv - adv.mean()) / (adv.std() + 1e-6)

    def by_tokens(self, idx):
        """`idx`, the decisions with fewer tokens first: rows that go through the network together
        should have about as many."""
        return idx[np.argsort(self.tokens[idx], kind="stable")]


class Feed:
    """Sends rows of a batch to the card ahead of the learner: gathered by a few threads into pinned memory."""

    def __init__(self, rows, L, ahead=24):
        shape = {"floats": (L["OBS_FLOATS"],), "cards": (L["OBS_CARDS"],), "mask": (L["N_ACTIONS"],), "bias": (L["N_ACTIONS"],)}
        self.slots = [({k: torch.empty(rows, *shape.get(k, ()), dtype=t).pin_memory() for k, t in Batch.COLUMNS.items()}, torch.cuda.Event())
                      for _ in range(ahead)]
        self.pool = ThreadPoolExecutor(6)

    def gather(self, b, idx, slot):
        slot[1].synchronize()  # the card has read what was there
        for k, x in slot[0].items():
            np.take(b.of[k], idx, 0, x.numpy(), "clip")
        return slot

    def __call__(self, b, parts):
        """For each of `parts` (indices into `b`), in order: the rows on the card."""
        coming, slots, parts = [], 0, iter(parts)
        while True:
            while len(coming) < len(self.slots) - 1 and (idx := next(parts, None)) is not None:
                coming.append(self.pool.submit(self.gather, b, idx, self.slots[slots % len(self.slots)]))
                slots += 1
            if not coming:
                return
            t = time.perf_counter()
            here, event = coming.pop(0).result()
            tick("rows", t)
            x = {k: v.to("cuda", non_blocking=True) for k, v in here.items()}
            event.record()
            yield (finite(x["floats"]), x["cards"].long(), x["mask"], x["action"].long(), x["logp"], x["bias"].float(), x["adv"], x["ret"],
                   x["place"].long() - 1, x["damage"].long())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--init", required=True, help="the checkpoint to start from (a run of its own goes on from its net.pt)")
    ap.add_argument("--ref", required=True, help="the checkpoint to play head to head (ref_place)")
    ap.add_argument("--human", default=str(Path.home() / ".local/share/taverncompass/human"), help="tcai.human's output directory")
    ap.add_argument("--guides", default="../guides", help="the guides the network's seats play by, as the overlay does")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--games", type=int, default=72, help="lobbies of the network alone")
    ap.add_argument("--real-games", type=int, default=576, help="lobbies with the last --real-seats seats following real players")
    ap.add_argument("--real-seats", type=int, default=7)
    ap.add_argument("--giants", type=float, default=0.0, help="share of the real players that hold the strongest real boards from turn 8 on (lobbies.giant_players)")
    ap.add_argument("--league", type=float, default=0.25, help="share of --games with an earlier network on seats 4-7")
    ap.add_argument("--gifts", type=float, default=0.2, help="share of the network's seats given 1 or 2 tavern tiers for free "
                                                             "on a turn from 3 to 10, to learn the higher tiers (Arena.set_gifts)")
    ap.add_argument("--starts", type=float, default=0.5, help="share of the network's seats that go on from a real player's side of a "
                                                              "turn from 5 to 10, to learn to play the boards of tiers 5 and 6 (Arena.set_starts)")
    ap.add_argument("--starts-top", type=float, default=0.5, help="of the real boards to take over, the strongest share of each turn's")
    ap.add_argument("--win", type=float, default=0.0, help="share of the reward that only first place earns, the rest by placement: a strong early "
                                                           "board comes second or third most games, and what would win them costs places while it is learned")
    ap.add_argument("--decisions", type=int, default=524_288, help="an iteration's")
    ap.add_argument("--keep", type=float, default=0.25, help="share of the decisions the policy learns from, by |advantage|")
    ap.add_argument("--batch", type=int, default=4096)
    ap.add_argument("--micro", type=int, default=1024, help="rows a backward pass takes at once, half for the policy (gradients add up to --batch of each)")
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--added-lr", type=float, default=10.0, help="the learning rate of the inputs comp.rs observe adds, times --lr: "
                                                                 "they start from zero, and at --lr stayed near it")
    ap.add_argument("--target-kl", type=float, default=0.003, help="KL an iteration should move the policy (0: --lr stays)")
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--lam", type=float, default=0.99, help="how far advantages and the value's targets look: looking only at the next decision (0) "
                                                            "learned faster at first, then went astray with the value's errors")
    ap.add_argument("--entropy", type=float, default=0.002)
    ap.add_argument("--magnet", type=float, default=0.02, help="weight of KL(policy || average network)")
    ap.add_argument("--ema", type=float, default=0.995, help="the average network's decay per update")
    ap.add_argument("--value", type=float, default=0.5, help="weight of the placement and return losses")
    ap.add_argument("--aux", type=float, default=0.1, help="weight of the damage loss")
    ap.add_argument("--place-smoothing", type=float, default=0.1,
                    help="label smoothing of the placement targets: without it the value head grew ever surer of itself (on real "
                         "games it ranked positions as before, but needed a temperature of 3)")
    ap.add_argument("--eval-every", type=int, default=16, help="iterations")
    ap.add_argument("--eval-games", type=int, default=512, help="of each exam")
    ap.add_argument("--save-every", type=int, default=8)
    ap.add_argument("--pool-every", type=int, default=20)
    ap.add_argument("--iterations", type=int, default=0, help="stop after this many (0: never)")
    ap.add_argument("--gpu-mem", type=float, default=0.8,
                    help="cap on this process's share of GPU memory: past it Windows pages to host memory, and training crawls, without an error")
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--groups", type=int, default=2, help="the games are split among so many groups, which take turns (play.Turns)")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    run = Path(args.run)
    (run / "pool").mkdir(parents=True, exist_ok=True)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, text = tcarena.layout(), np.load(args.text)
    load = lambda p: torch.load(p, map_location="cuda", weights_only=False)  # noqa: E731
    new = lambda sd: net_of(sd, L, text).cuda()  # noqa: E731
    ckpt = run / "net.pt"
    state = load(ckpt if ckpt.exists() else args.init)
    it = state.get("iteration", 0)
    ema, net = new(state["net"]).eval(), new(state.get("raw", state["net"]))
    old, ref = copy.deepcopy(ema).eval(), new(load(args.ref)["net"]).eval()
    play_fn, ema_fn, old_fn, ref_fn = map(player, (net, ema, old, ref))
    train_fn, magnet_fn = compiled(net), compiled(ema)
    if not list((run / "pool").glob("*.pt")):
        torch.save(ema.state_dict(), run / "pool" / "0.pt")
    named = list(net.named_parameters())
    muon = [p for n, p in named if p.ndim == 2 and n.startswith("blocks.")]
    added = [p for n, p in named if n.startswith(ADDED)]
    rest = [p for n, p in named if not (p.ndim == 2 and n.startswith("blocks.")) and not n.startswith(ADDED)]
    lr = state.get("lr", args.lr)
    opts = [torch.optim.Muon(muon, lr=lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW([{"params": rest}, {"params": added, "scale": args.added_lr}], lr=lr, weight_decay=0.01, fused=True)]
    for o, s in zip(opts, state.get("opts", [])):
        o.load_state_dict(s)

    UTILITY.copy_(UTILITY * (1 - args.win) + args.win * torch.tensor([1.0] + [-1.0] * 7))  # expected_utility's too
    exams = Exams(args.human, args.guides)
    kinds = arenas(exams.train, bend_of(args.human), exams.book, args.games, args.real_games, args.groups, args.real_seats, args.giants, args.gifts,
                   args.starts, args.starts_top, args.lam, args.seed + 1000 * it, args.threads)
    for a in kinds["self"] + kinds["real"]:
        a.set_marks(TIER_TURNS)
        a.set_utility(UTILITY.tolist())
    league = int(args.games // args.groups * args.league)
    groups = [[(a, league if name == "self" else 0) for name in kinds for a in kinds[name][j:j + 1]] for j in range(args.groups)]
    turns, rows, feed = Turns(groups, net, L), Rows(args.decisions + args.decisions // 16, L), Feed(args.micro, L)
    log = open(run / "log.jsonl", "a")

    def write(rec):
        print(json.dumps(rec), flush=True)
        log.write(json.dumps(rec) + "\n")
        log.flush()

    def evaluation():
        t, n = time.perf_counter(), args.eval_games
        got = exams.sit(ema, ema_fn, L, KINDS, [EVAL_SEED], n, args.threads)
        out = {}
        for kind, x in got.items():
            out.update(summary([x[EVAL_SEED][0]], [x[EVAL_SEED][1]], f"{kind}_"))
        a = tcarena.Arena(n // 2, EVAL_SEED, LIVE_RULES, threads=args.threads)
        a.set_book(*exams.book)
        a.set_tactics(**TACTICS)
        (places, _), = finish([(a, n // 2)], ema, (ema_fn, ref_fn), L, n // 2)
        mine = places[:, :4].mean(1)
        return {**out, "ref_place": round(float(mine.mean()), 3), "ref_se": round(float(mine.std() / len(mine) ** 0.5), 3),
                **as_players(ema, args.human), "eval_s": round(time.perf_counter() - t)}

    def losses(batch, tokens):
        """The policy's loss (the first half of the rows), the value heads' (the rest) and their parts."""
        h = len(batch[0]) // 2
        f, c, m, action, logp0, bias, adv, ret, place, dmg = batch
        with torch.autocast("cuda", torch.bfloat16):
            logits, v, d = train_fn(f, c, tokens)
            with torch.no_grad():
                lm = magnet_fn(f[:h], c[:h], tokens)[0]
        logits, bias, m, action, logp0, adv = (x[:h] for x in (logits, bias, m, action, logp0, adv))
        lp, lpm = (F.log_softmax((x.float() + bias).masked_fill(~m, -1e9), -1) for x in (logits, lm))
        p, logp = lp.exp(), lp.gather(1, action[:, None]).squeeze(1)
        v, d, place, ret, dmg = (x[h:] for x in (v, d, place, ret, dmg))
        ratio = (logp - logp0).exp()
        s = {"pg": -torch.min(ratio * adv, ratio.clamp(1 - args.clip, 1 + args.clip) * adv).mean(),
             "ent": -(p * lp.masked_fill(~m, 0)).sum(-1).mean(),
             "mag": (p * (lp - lpm).masked_fill(~m, 0)).sum(-1).mean(),
             "vl": F.cross_entropy(v.float(), place, label_smoothing=args.place_smoothing), "tl": F.mse_loss(expected_utility(v.float()), ret),
             "dl": F.cross_entropy(d.float(), dmg), "kl": ((ratio - 1) - (logp - logp0)).mean(),
             "clipped": ((ratio - 1).abs() > args.clip).float().mean()}
        return s["pg"] - args.entropy * s["ent"] + args.magnet * s["mag"] + args.value * (s["vl"] + s["tl"]) + args.aux * s["dl"], s

    def learn(b):
        """One pass over the decisions chosen; the mean of every part of the loss at each step."""
        order = np.argsort(-np.abs(b.of["adv"]))[:max(args.batch, int(b.n * args.keep) // args.batch * args.batch)]
        np.random.shuffle(order)
        anyone = np.random.permutation(b.n)[:len(order)]  # for the value heads
        half, parts, acc = args.micro // 2, [], defaultdict(list)
        for i in range(0, len(order), args.batch):
            mine, theirs = b.by_tokens(order[i:i + args.batch]), b.by_tokens(anyone[i:i + args.batch])
            parts += [np.concatenate([mine[j:j + half], theirs[j:j + half]]) for j in range(0, args.batch, half)]
        each = args.batch // half
        net.train()
        for o in opts:
            o.zero_grad(set_to_none=True)
            for g in o.param_groups:
                g["lr"] = lr * g.get("scale", 1.0)
        for k, (idx, batch) in enumerate(zip(parts, feed(b, parts))):
            loss, stats = losses(batch, tokens_for(b.tokens[idx].max()))
            (loss / each).backward()
            for name, x in stats.items():
                acc[name].append(x.detach())
            if (k + 1) % each == 0:
                acc["gnorm"].append(torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0).detach())
                for o in opts:
                    o.step()
                    o.zero_grad(set_to_none=True)
                with torch.no_grad():
                    torch._foreach_lerp_(list(ema.parameters()), list(net.parameters()), 1 - args.ema)
        net.eval()
        acc = {k: torch.stack(x).float().cpu().numpy() for k, x in acc.items()}
        return acc, float(acc["kl"][-4 * each:].mean())

    if it == 0 and not log.tell():  # not again when a run starts over before its first save
        write({"iteration": 0, "args": vars(args), **evaluation()})
        torch.cuda.empty_cache()  # what one phase cached is no use to the next, and --gpu-mem may be tight
    t_start, decisions, opponent = time.time(), state.get("decisions", 0), None
    net.eval()
    while not args.iterations or it < args.iterations:
        if opponent is None or it % 5 == 0:
            old.load_state_dict(load(random.choice(sorted((run / "pool").glob("*.pt")))))
            opponent = old_fn
        SPENT.clear()
        rows.clear()
        t0 = time.perf_counter()
        while rows.n < args.decisions:
            turns.step((play_fn, opponent), rows)
        turns.settle()  # the samples are in
        t1 = time.perf_counter()
        torch.cuda.empty_cache()
        b = Batch(rows, net, args.lam)
        tick("batch", t1)
        acc, kl_end = learn(b)
        t2 = time.perf_counter()
        torch.cuda.empty_cache()
        it += 1
        decisions += b.n
        rec = {"iteration": it, "decisions": decisions, "time": round(time.time() - t_start), "n": b.n,
               "dec_per_s": round(b.n / (t2 - t0)), "play_s": round(t1 - t0, 1), "train_s": round(t2 - t1, 1), "lr": lr,
               **{k: round(float(x.mean()), 4) for k, x in acc.items()}, "kl_end": round(kl_end, 5),
               "explained": round(1 - float(np.var(b.of["ret"] - b.value) / np.var(b.of["ret"])), 3),
               "spent": {k: round(x, 1) for k, x in SPENT.items()}}
        for name, of in kinds.items():
            mine = 4 if name == "self" else 8 - args.real_seats
            pl, marks = [p for a in of for p in a.take_placements()], [m for a in of for m in a.take_marks()]
            tiers = [[t for g in marks if len(g) > j for t, *_ in g[j][:mine]] for j in range(len(TIER_TURNS))]
            rec[name] = {"games": len(pl), "place": round(float(np.mean([list(p[:mine]) for p in pl])), 2) if pl else None,
                         **{f"tier{t}": round(float(np.mean(x)), 2) if x else None for t, x in zip(TIER_TURNS, tiers)},
                         "stuck": sum(a.stuck for a in of)}
        if args.target_kl:
            lr = float(np.clip(lr * np.clip((args.target_kl / max(kl_end, 1e-5)) ** 0.5, 0.8, 1.25), 1e-6, 3e-4))
        if it % args.pool_every == 0:
            torch.save(ema.state_dict(), run / "pool" / f"{it}.pt")
        if it % args.eval_every == 0 or it % args.save_every == 0:  # before the evaluation: a crash there costs nothing
            tmp = run / "net.tmp"
            torch.save({"net": ema.state_dict(), "raw": net.state_dict(), "opts": [o.state_dict() for o in opts], "lr": lr,
                        "iteration": it, "decisions": decisions, "args": vars(args)}, tmp)
            tmp.replace(ckpt)
        if it % args.eval_every == 0:
            rec.update(evaluation())
            torch.cuda.empty_cache()
        write(rec)


if __name__ == "__main__":
    main()
