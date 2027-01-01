"""Trains the recruit network by policy gradients (PPO): it plays by sampling its policy, one forward pass a
decision, and learns from the placements.

  python -m tcai.ppo RUN --size 256 6 [settings]               begins a run in a new folder with a network that knows nothing
  python -m tcai.ppo RUN --init CHECKPOINT_OR_RUN [settings]   from one that is trained
  python -m tcai.ppo RUN [settings to change]                  goes on with it (tcai.run)

The defaults are the recipe: what a long training from nothing is done with, and what a trial changes one thing of.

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
with seven seats following real players' boards (lobbies.met). Every network's seat plays with the bonuses the overlay
plays with (lobbies.TACTICS), which are a fixed part of its policy. The exams (tcai.exam) use other draws
of the boards and other seeds.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import chain
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .exam import KINDS, Exams, as_players, summary
from .lobbies import HUMAN, TACTICS, arenas, bend_of, real_boards, scaffold, test_set
from .model import UTILITY, Net, expected_utility, net_of
from .play import SPENT, Rows, Turns, compiled, finite, player, tick, tokens_for
from .run import begin, print_to

EVAL_SEED = 31
TIER_TURNS = [8, 10]  # the tavern tiers a log line reports
SIZE_TURNS = [8, 10, 12, 14]  # and the boards, in doublings
ADDED = ("words", "tavern", "copies", "gift", "more", "grown", "tally", "seen", "theirs")  # the inputs that came after the engine's own (sim/src/view.rs), and what is written on the cards


class Batch:
    """An iteration's decisions, on the host, and the way of some of them to the card."""

    COLUMNS = {"floats": torch.float16, "cards": torch.int16, "mask": torch.bool, "action": torch.uint8, "logp": torch.float32,
               "bias": torch.float16, "adv": torch.float32, "ret": torch.float32,
               "place": torch.uint8, "damage": torch.uint8}

    def __init__(self, rows, net):
        self.n, self.rows = rows.n, rows
        self.of = {k: rows[k] for k in self.COLUMNS if k not in rows.SEEN}
        self.value = rows["value"]
        self.tokens = np.empty(self.n, np.uint8)
        for i in range(0, self.n, 65536):
            self.tokens[i:i + 65536] = net.present(rows.seen(np.arange(i, min(i + 65536, self.n)), "cards")[0]).sum(1)
        adv = rows["adv"]  # how much better than foretold it turned out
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
        b.rows.gather(idx, {k: slot[0][k].numpy() for k in b.rows.SEEN})
        for k, x in b.of.items():
            np.take(x, idx, 0, slot[0][k].numpy(), "clip")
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


def explained(b):
    """The share of the variance of how the games ended that the values foretold."""
    end = UTILITY.numpy()[b.of["place"].astype(np.int64) - 1]
    return round(1 - float(np.mean((end - b.value) ** 2) / np.var(end)), 3)


def optimizers(net, lr, scale=10.0):
    """ADDED start from zero, and at `lr` they stayed near it: they learn `scale` times as fast."""
    named = list(net.named_parameters())
    hidden = [p for n, p in named if p.ndim == 2 and n.startswith("blocks.")]
    fresh = lambda n: n.startswith(ADDED)  # noqa: E731
    new = [p for n, p in named if fresh(n)]
    rest = [p for n, p in named if not (p.ndim == 2 and n.startswith("blocks.")) and not fresh(n)]
    return [torch.optim.Muon(hidden, lr=lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW([{"params": rest}, {"params": new, "lr": lr * scale, "scale": scale}], lr=lr, weight_decay=0.01, fused=True)]


def rung(x):
    """--hard's "0.6:0.3": (strength, share); without a share, all of them."""
    strength, _, share = x.partition(":")
    return float(strength), float(share or 1)


def many(x):
    """--tribes' "2:0.25": (tribes, share); without a share, all of them."""
    n, _, share = x.partition(":")
    return int(n), float(share or 1)


def step(x):
    """--target-kl's "320:0.006": (from this round on, value); a value alone: from the first."""
    at, _, value = x.rpartition(":")
    return int(at or 0), float(value)


def now(plan, it):
    """The value of a plan of `step`s after `it` rounds."""
    return [v for at, v in sorted(map(tuple, plan)) if at <= it][-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help="the run's folder")
    ap.add_argument("--init", help="begin a new run from this checkpoint, or from this run, whose earlier networks come along")
    ap.add_argument("--size", type=int, nargs=2, metavar=("WIDTH", "LAYERS"), help="begin a new run with a network of this size that knows nothing")
    ap.add_argument("--human", default=str(HUMAN), help="tcai.human's output for one version of the rules")
    ap.add_argument("--test", default=str(test_set()), help="the test set of the exams on the way (tcai.testset)")
    ap.add_argument("--text", default="runs/cardtext.npy", help="what is written on the cards (tcai.cardtext)")
    ap.add_argument("--about", default="runs/cardabout.npy", help="and that made plain, with their facts (tcai.cardtext --about), for --size")
    ap.add_argument("--strange", type=float, default=0.2, help="share of the cards whose number the networks do not see, others in every game: they are "
                    "to play them by what is written on them, as they must those of a new patch (Arena.set_strange)")
    ap.add_argument("--games", type=int, default=72, help="lobbies of the network alone")
    ap.add_argument("--real-games", type=int, default=576, help="lobbies with seven seats following real players")
    ap.add_argument("--players", type=int, default=2000, help="how many players the real seats are drawn from, all made of the same boards: "
                                                                "few of them can be learnt by heart")
    ap.add_argument("--vary", type=float, default=0.15, help="and how much the stats of their boards vary, as a share")
    ap.add_argument("--hard", type=rung, nargs="+", default=[(1.0, 1.0)], metavar="STRENGTH:SHARE",
                    help="how strong the real players of a lobby are and the share of such lobbies: 1 as the ones real games meet, below it stronger (lobbies.met)")
    ap.add_argument("--tribes", type=many, nargs="+", default=[(5, 1.0)], metavar="TRIBES:SHARE",
                    help="how many tribes a lobby has and the share of such lobbies: with fewer than the live game's 5 the pool is denser, and sets of cards come together sooner")
    ap.add_argument("--kin", action="store_true", help="the real seats hold boards of the lobby's own tribes only, as strong as ever (Arena.set_real_seats)")
    ap.add_argument("--league", type=float, default=0.25, help="share of --games with an earlier network on seats 4-7")
    ap.add_argument("--gifts", type=float, default=0.2, help="share of the network's seats given 1 or 2 tavern tiers for free "
                                                             "on a turn from 3 to 10, to learn the higher tiers (Arena.set_gifts)")
    ap.add_argument("--starts", type=float, default=0.5, help="share of the network's seats that go on from a real player's side of a "
                                                              "turn (--starts-turns), to learn to play the boards of tiers 5 and 6 (Arena.set_starts)")
    ap.add_argument("--starts-turns", type=int, nargs=2, default=(5, 10), metavar=("FIRST", "LAST"), help="the turns those boards are of")
    ap.add_argument("--starts-top", type=float, default=0.5, help="of the real boards to take over, the strongest share of each turn's")
    ap.add_argument("--win", type=float, default=0.5, help="share of the reward that only first place earns, the rest by placement: a strong early "
                                                           "board comes second or third most games, and what would win them costs places while it is learned")
    ap.add_argument("--decisions", type=int, default=524_288, help="an iteration's")
    ap.add_argument("--keep", type=float, default=0.25, help="share of the decisions the policy learns from, by |advantage|")
    ap.add_argument("--batch", type=int, default=4096)
    ap.add_argument("--micro", type=int, default=1024, help="rows a backward pass takes at once, half for the policy (gradients add up to --batch of each)")
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--target-kl", type=step, nargs="+", default=[(0, 0.015), (320, 0.006), (1440, 0.003)], metavar="ROUND:KL",
                    help="KL an iteration should move the policy, after so many rounds (0: --lr stays)")
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--lam", type=float, nargs=2, default=(0.9, 0.9), metavar=("INSIDE", "ACROSS"),
                    help="how far advantages look: a later decision's surprise counts this times for every decision between of the same turn, and of a next one")
    ap.add_argument("--value-lam", type=float, nargs=2, default=(0.9, 0.9), metavar=("INSIDE", "ACROSS"), help="the same for the value's targets")
    ap.add_argument("--tactics", type=json.loads, default={}, help="other weights for lobbies.TACTICS, as JSON")
    ap.add_argument("--wean", type=int, nargs=2, metavar=("FIRST", "LAST"), help="for a training from nothing: the program helps it with when to go up, "
                    "refresh, buy, play and save (lobbies.SCAFFOLD), all the way up to round FIRST and no more from round LAST")
    ap.add_argument("--entropy", type=step, nargs="+", default=[(0, 0.01), (320, 0.005), (480, 0.003), (1440, 0.002)], metavar="ROUND:WEIGHT",
                    help="weight of the entropy bonus, after so many rounds")
    ap.add_argument("--magnet", type=float, default=0.02, help="weight of KL(policy || average network)")
    ap.add_argument("--ema", type=float, default=0.995, help="the average network's decay per update")
    ap.add_argument("--value", type=float, nargs=2, default=(0.1, 5.0), metavar=("PLACE", "RETURN"), help="weights of the value's two losses: against the "
                                                                                          "placement, and against the return (--value-lam)")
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
    args = begin(ap)
    TACTICS.update(args.tactics)

    run = Path(args.run)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, text = tcarena.layout(), np.load(args.text)
    load = lambda p: torch.load(p, map_location="cuda", weights_only=False)  # noqa: E731
    new = lambda sd: net_of(sd, L, text).cuda()  # noqa: E731
    ckpt = run / "net.pt"
    if not ckpt.is_file():
        torch.manual_seed(args.seed)
        d, layers = args.size
        torch.save({"net": Net(L, d=d, layers=layers, heads=d // 32, text=text, about=np.load(args.about)).state_dict()}, ckpt)
    state = load(ckpt)
    it = state.get("iteration", 0)
    if args.iterations and it >= args.iterations:
        raise SystemExit(f"{run} is at round {it}: nothing to do up to --iterations {args.iterations}")
    print_to(run)
    ema, net = new(state["net"]).eval(), new(state.get("raw", state["net"]))
    old = copy.deepcopy(ema).eval()
    play_fn, ema_fn, old_fn = map(player, (net, ema, old))
    train_fn, magnet_fn = compiled(net), compiled(ema)
    if not list((run / "pool").glob("*.pt")):
        torch.save(ema.state_dict(), run / "pool" / "0.pt")
    lr = state.get("lr", args.lr)
    opts = optimizers(net, lr)
    for o, s in zip(opts, state.get("opts", [])):
        o.load_state_dict(s)

    UTILITY.copy_(UTILITY * (1 - args.win) + args.win * torch.tensor([1.0] + [-1.0] * 7))  # expected_utility's too
    exams = Exams(args.test)
    kinds = arenas(real_boards(args.human)[0], bend_of(args.human, "train"), args.games, args.real_games, args.groups, args.gifts,
                   args.starts, args.starts_top, args.starts_turns, args.lam, args.value_lam, args.seed + 1000 * it, args.threads, args.players, args.vary, args.hard,
                   args.tribes, args.kin)
    for a in chain(*kinds.values()):
        a.set_marks(TIER_TURNS)
        a.set_utility(UTILITY.tolist())
        a.set_strange(args.strange)
    groups = [[(a, int(a.lobbies * args.league) if name.startswith("self") else 0) for name in kinds for a in kinds[name][j:j + 1]] for j in range(args.groups)]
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
            out.update(summary(*([y] for y in x[EVAL_SEED]), f"{kind}_"))
        return {**out, **as_players(ema, args.human), "eval_s": round(time.perf_counter() - t)}

    def losses(batch, tokens):
        """The policy's loss (the first half of the rows), the value heads' (the rest) and their parts."""
        h = len(batch[0]) // 2
        f, c, m, action, logp0, bias, adv, ret, place, dmg = batch
        with torch.autocast("cuda", torch.bfloat16):
            logits, v, d = train_fn(f, c, tokens)
            with torch.no_grad():  # how far the policy moved, over decisions like any other
                r = F.log_softmax((logits[h:].float() + bias[h:]).masked_fill(~m[h:], -1e9), -1).gather(1, action[h:, None]).squeeze(1) - logp0[h:]
                moved = (r.exp() - 1 - r).mean()
                lm = magnet_fn(f[:h], c[:h], tokens)[0]
            logits, v, d = logits[:h], v[h:].float(), d[h:].float()
        bias, m, action, logp0, adv = (x[:h] for x in (bias, m, action, logp0, adv))
        lp, lpm = (F.log_softmax((x.float() + bias).masked_fill(~m, -1e9), -1) for x in (logits, lm))
        p, logp = lp.exp(), lp.gather(1, action[:, None]).squeeze(1)
        ratio = (logp - logp0).exp()
        s = {"moved": moved, "pg": -torch.min(ratio * adv, ratio.clamp(1 - args.clip, 1 + args.clip) * adv).mean(),
             "ent": -(p * lp.masked_fill(~m, 0)).sum(-1).mean(), "mag": (p * (lp - lpm).masked_fill(~m, 0)).sum(-1).mean(),
             "vl": F.cross_entropy(v, place[h:], label_smoothing=args.place_smoothing), "tl": F.mse_loss(expected_utility(v), ret[h:]),
             "dl": F.cross_entropy(d, dmg[h:]), "clipped": ((ratio - 1).abs() > args.clip).float().mean()}
        return s["pg"] - now(args.entropy, it) * s["ent"] + args.magnet * s["mag"] + args.value[0] * s["vl"] + args.value[1] * s["tl"] + args.aux * s["dl"], s

    def learn(b):
        """One pass over the decisions chosen; the mean of every part of the loss at each step."""
        order = np.argsort(-np.abs(b.of["adv"]))[:int(b.n * args.keep)]
        order = order[:max(args.batch, len(order) // args.batch * args.batch)]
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
        return acc, float(acc["moved"][-4 * each:].mean())

    if it == 0 and not log.tell():  # not again when a run starts over before its first save
        write({"iteration": 0, "args": vars(args), **evaluation()})
        torch.cuda.empty_cache()  # what one phase cached is no use to the next, and --gpu-mem may be tight
    t_start, decisions, opponent = time.time(), state.get("decisions", 0), None
    net.eval()
    while not args.iterations or it < args.iterations:
        if args.wean:
            TACTICS.update(scaffold(*args.wean, it))  # the exams' too
            for a in chain(*kinds.values()):
                a.set_tactics(**TACTICS)
        if opponent is None or it % 5 == 0:
            old.load_state_dict(load(random.choice(sorted((run / "pool").glob("*.pt")))))
            opponent = old_fn
        turns.settle()
        SPENT.clear()
        rows.clear()
        t0 = time.perf_counter()
        while rows.n < args.decisions:
            turns.step((play_fn, opponent), rows)
        turns.settle()  # the samples are in
        t1 = time.perf_counter()
        torch.cuda.empty_cache()
        b = Batch(rows, net)
        tick("batch", t1)
        acc, kl_end = learn(b)
        t2 = time.perf_counter()
        torch.cuda.empty_cache()
        it += 1
        decisions += b.n
        rec = {"iteration": it, "decisions": decisions, "time": round(time.time() - t_start), "n": b.n,
               "dec_per_s": round(b.n / (t2 - t0)), "play_s": round(t1 - t0, 1), "train_s": round(t2 - t1, 1), "lr": lr,
               **{k: round(float(x.mean()), 4) for k, x in acc.items()}, "kl_end": round(kl_end, 5),
               "explained": explained(b),
               "spent": {k: round(x, 1) for k, x in SPENT.items()}}
        at = [rows["size"][rows["turn"] == t - 1] for t in SIZE_TURNS]
        rec["size"] = {t: round(float(np.nanmean(x) / math.log(2)), 2) for t, x in zip(SIZE_TURNS, at) if np.isfinite(x).any()}
        for name, of in kinds.items():
            mine = 4 if name.startswith("self") else 1
            pl, marks = zip(*[x[1:3] for a in of for x in a.take_games()] or [((), ())])
            tiers = [[t for g in marks if len(g) > j for t, *_ in g[j][:mine]] for j in range(len(TIER_TURNS))]
            rec[name] = {"games": len(pl), "place": round(float(np.mean([list(p[:mine]) for p in pl])), 2) if pl else None,
                         **{f"tier{t}": round(float(np.mean(x)), 2) if x else None for t, x in zip(TIER_TURNS, tiers)},
                         "stuck": sum(a.stuck for a in of)}
        if kl := now(args.target_kl, it):
            lr = float(np.clip(lr * np.clip((kl / max(kl_end, 1e-5)) ** 0.5, 0.8, 1.25), 1e-6, 3e-4))
        if it % args.pool_every == 0:
            torch.save(ema.state_dict(), run / "pool" / f"{it}.pt")
        if it % args.eval_every == 0 or it % args.save_every == 0:  # before the evaluation: a crash there costs nothing
            tmp = run / "net.tmp"
            torch.save({"net": ema.state_dict(), "raw": net.state_dict(), "opts": [o.state_dict() for o in opts], "lr": lr,
                        "iteration": it, "decisions": decisions, "args": vars(args)}, tmp)
            tmp.replace(ckpt)
        if it % args.eval_every == 0:
            b = None  # the exams need the room that the samples take
            rows.clear()
            rec.update(evaluation())
            torch.cuda.empty_cache()
        write(rec)


if __name__ == "__main__":
    main()
