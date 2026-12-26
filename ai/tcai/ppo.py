"""Trains the recruit network by policy gradients (PPO): it plays by sampling its policy, one forward pass a
decision, and learns from the placements.

  python -m tcai.ppo RUN --init CHECKPOINT_OR_RUN --ref CHECKPOINT [settings]    begins a run in a new folder
  python -m tcai.ppo RUN [settings to change]                                    goes on with it (tcai.run)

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
with seven seats following real players' boards (lobbies.met). Every network's seat plays by the
guides and bonuses the overlay plays by, which are a fixed part of its policy. The exams (tcai.exam) use other draws
of the boards and other seeds; `ref_place` is the network on seats 0-3 against --ref on 4-7 (4.5: as strong).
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
from .exam import KINDS, LED, Exams, as_players, summary
from .lobbies import HUMAN, LIVE_RULES, TACTICS, arenas, bend_of
from .model import UTILITY, critic_of, expected_utility, net_of
from .play import SPENT, Rows, Turns, compiled, finish, finite, player, tick, tokens_for
from .run import begin, print_to

EVAL_SEED = 31
TIER_TURNS = [8, 10]  # the tavern tiers a log line reports
ADDED = ("words", "heed", "goal", "worth", "copies", "gift", "more", "grown", "tally", "seen", "theirs")  # the inputs sim/src/comp.rs observe adds, and --heed's head, what is written on the cards


class Batch:
    """An iteration's decisions, on the host, and the way of some of them to the card."""

    COLUMNS = {"floats": torch.float16, "cards": torch.int16, "mask": torch.bool, "action": torch.uint8, "logp": torch.float32,
               "bias": torch.float16, "adv": torch.float32, "ret": torch.float32, "heed": torch.float32, "place": torch.uint8, "damage": torch.uint8, "stray": torch.bool, "tried": torch.bool}

    def __init__(self, rows, net):
        self.n = rows.n
        self.of = {k: rows[k] for k in self.COLUMNS}
        self.of.update({k: self.of[k].astype(bool) for k in ("stray", "tried")})
        self.value = rows["value"]
        self.tokens = np.empty(self.n, np.uint8)
        for i in range(0, self.n, 65536):
            self.tokens[i:i + 65536] = net.present(rows["cards"][i:i + 65536]).sum(1)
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
            yield (finite(x["floats"]), x["cards"].long(), x["mask"], x["action"].long(), x["logp"], x["bias"].float(), x["adv"], x["ret"], x["heed"],
                   x["place"].long() - 1, x["damage"].long(), x["stray"], x["tried"])


def explained(b):
    """The share of the variance of how the games ended that the values foretold."""
    end = UTILITY.numpy()[b.of["place"].astype(np.int64) - 1]
    return round(1 - float(np.mean((end - b.value) ** 2) / np.var(end)), 3)


class Heads(torch.nn.Module):
    """A network's values, damage and heed read off a trunk that they do not move."""

    def __init__(self, net):
        super().__init__()
        self.net = net

    def forward(self, floats, cards, tokens):
        with torch.no_grad():
            g = self.net.read(floats, cards, tokens)[:, 0]
        return self.net.value(g), self.net.damage(g), self.net.heeded(g)


def optimizers(net, lr, added=ADDED, scale=1.0):
    """`added`: the layers that start from nothing, and learn `scale` times as fast."""
    named = list(net.named_parameters())
    hidden = [p for n, p in named if p.ndim == 2 and n.startswith("blocks.")]
    fresh = lambda n: n.startswith(added) or n.endswith(".again")  # noqa: E731
    new = [p for n, p in named if fresh(n)]
    rest = [p for n, p in named if not (p.ndim == 2 and n.startswith("blocks.")) and not fresh(n)]
    return [torch.optim.Muon(hidden, lr=lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW([{"params": rest}, {"params": new, "lr": lr * scale, "scale": scale}], lr=lr, weight_decay=0.01, fused=True)]


def rung(x):
    """--hard's "0.6:0.3": (strength, share); without a share, all of them."""
    strength, _, share = x.partition(":")
    return float(strength), float(share or 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help="the run's folder")
    ap.add_argument("--init", help="begin a new run from this checkpoint, or from this run, whose earlier networks come along")
    ap.add_argument("--ref", help="the checkpoint to play head to head (ref_place)")
    ap.add_argument("--human", default=str(HUMAN), help="tcai.human's output for one version of the rules")
    ap.add_argument("--guides", default="../guides", help="the guides the network's seats can play by")
    ap.add_argument("--guided", type=float, default=0.0, help="share of the network's seats that play by a guide picked at the start, as "
                    "when the player picks one; the others by none")
    ap.add_argument("--midway", type=float, default=0.5, help="share of those that pick it on turn 4 to 9 instead")
    ap.add_argument("--suited", type=float, default=0.0, help="of the seats that go on from a real player's board (--starts), the share that does so "
                    "by the guide its board is the most of")
    ap.add_argument("--heed", type=float, default=0.0, help="what keeping to its guide all the way counts for such a seat, beside a placement worth 1 "
                    "to -1 (Arena.set_heed)")
    ap.add_argument("--kept", type=float, default=0.0, help="--heed is only where that weight begins: it rises while such seats keep to their guides less "
                    "than this on average (0 to 1), and falls while they do more, by a tenth of how far off they are; 0: it stays")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--strange", type=float, default=0.0, help="share of the cards whose number the networks do not see, others in every game: they are "
                    "to play them by what is written on them, as they must those of a new patch (Arena.set_strange)")
    ap.add_argument("--games", type=int, default=72, help="lobbies of the network alone")
    ap.add_argument("--real-games", type=int, default=576, help="lobbies with seven seats following real players")
    ap.add_argument("--players", type=int, default=2000, help="how many players the real seats are drawn from, all made of the same boards: "
                                                                "few of them can be learnt by heart")
    ap.add_argument("--vary", type=float, default=0.15, help="and how much the stats of their boards vary, as a share")
    ap.add_argument("--hard", type=rung, nargs="+", default=[(1.0, 1.0)], metavar="STRENGTH:SHARE",
                    help="how strong the real players of a lobby are and the share of such lobbies: 1 as the ones real games meet, below it stronger (lobbies.met)")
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
    ap.add_argument("--doubt", action="store_true", help="--keep by |advantage| x (1 - the chance the action had)")
    ap.add_argument("--sure", type=float, default=1.0, help="of --keep, the policy skips actions that had more than this chance: at 0.99 about half, "
                                                            "which hardly move it, and the learning takes half as long")
    ap.add_argument("--stray", type=float, default=0.0, help="share of the decisions at which another kind of action than the policy's is tried (Arena.set_stray)")
    ap.add_argument("--batch", type=int, default=4096)
    ap.add_argument("--micro", type=int, default=1024, help="rows a backward pass takes at once, half for the policy (gradients add up to --batch of each)")
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--added-lr", type=float, default=10.0, help="the learning rate of the inputs comp.rs observe adds, times --lr: "
                                                                 "they start from zero, and at --lr stayed near it")
    ap.add_argument("--target-kl", type=float, default=0.003, help="KL an iteration should move the policy (0: --lr stays)")
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--lam", type=float, nargs=2, default=(0.9, 0.9), metavar=("INSIDE", "ACROSS"),
                    help="how far advantages look: a later decision's surprise counts this times for every decision between of the same turn, and of a next one")
    ap.add_argument("--value-lam", type=float, nargs=2, default=(0.9, 0.9), metavar=("INSIDE", "ACROSS"), help="the same for the value's targets")
    ap.add_argument("--critic", action="store_true", help="measure what is learnt against a critic that knows the opponents' coming boards, a network of its own (model.critic_of)")
    ap.add_argument("--critic-lr", type=float, default=1e-4)
    ap.add_argument("--critic-first", type=int, default=8, help="iterations a new critic learns alone")
    ap.add_argument("--tactics", type=json.loads, default={}, help="other weights for lobbies.TACTICS, as JSON")
    ap.add_argument("--teach", type=float, default=0.0, help="weight of what the engine finds out about a buff's targets (tactics.rs) as a lesson for the network")
    ap.add_argument("--tried", type=float, default=1.0, help="share of the buffs whose targets are still tried out from round --tried-from on: trying takes most of the time")
    ap.add_argument("--tried-from", type=int, default=0)
    ap.add_argument("--entropy", type=float, default=0.002)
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
    state = load(ckpt)
    if args.heed:
        for sd in (state[k] for k in ("net", "raw") if k in state and "heed.0.weight" not in state[k]):  # a head that says 0 until it has learnt
            d = sd["card.weight"].shape[1]
            sd.update({"heed.0.weight": sd["damage.0.weight"].clone(), "heed.0.bias": sd["damage.0.bias"].clone(),
                       "heed.2.weight": torch.zeros(1, d, device="cuda"), "heed.2.bias": torch.zeros(1, device="cuda")})
    it = state.get("iteration", 0)
    if args.iterations and it >= args.iterations:
        raise SystemExit(f"{run} is at round {it}: nothing to do up to --iterations {args.iterations}")
    print_to(run)
    ema, net = new(state["net"]).eval(), new(state.get("raw", state["net"]))
    old, ref = copy.deepcopy(ema).eval(), new(load(args.ref)["net"]).eval()
    critic = None
    if args.critic:
        critic = (new(state["critic"]) if "critic" in state else critic_of(state["net"], L, text).cuda()).eval()
    play_fn, ema_fn, old_fn, ref_fn = player(net, critic), *map(player, (ema, old, ref))
    train_fn, magnet_fn = compiled(net), compiled(ema)
    critic_fn, heads_fn = (compiled(critic), compiled(Heads(net))) if critic else (None, None)
    if not list((run / "pool").glob("*.pt")):
        torch.save(ema.state_dict(), run / "pool" / "0.pt")
    lr = state.get("lr", args.lr)
    opts, critic_opts = optimizers(net, lr, ADDED, args.added_lr), optimizers(critic, args.critic_lr, ("known",), 10.0) if critic else []
    for of, saved in ((opts, "opts"), (critic_opts, "critic_opts")):
        for o, s in zip(of, state.get(saved, [])):
            o.load_state_dict(s)

    UTILITY.copy_(UTILITY * (1 - args.win) + args.win * torch.tensor([1.0] + [-1.0] * 7))  # expected_utility's too
    exams = Exams(args.human, args.guides)
    kinds = arenas(exams.train, bend_of(args.human), exams.book, args.games, args.real_games, args.groups, args.gifts,
                   args.starts, args.starts_top, args.starts_turns, args.lam, args.value_lam, args.seed + 1000 * it, args.threads, args.players, args.vary, args.hard, args.guided, args.midway, args.suited)
    for a in chain(*kinds.values()):
        a.set_marks(TIER_TURNS)
        a.set_utility(UTILITY.tolist())
        a.set_stray(args.stray)
        a.set_strange(args.strange)
    league = int(args.games // args.groups * args.league)
    groups = [[(a, league if name == "self" else 0) for name in kinds for a in kinds[name][j:j + 1]] for j in range(args.groups)]
    heed_weight = state.get("heed", args.heed)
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
            out.update(summary(*([y] for y in x[EVAL_SEED]), f"{kind}_", json.loads(exams.book[0]) if kind in LED else None))
        a = tcarena.Arena(n // 2, EVAL_SEED, LIVE_RULES, once=True, threads=args.threads)
        a.set_book(*exams.book, 0.0, 0.0)
        a.set_tactics(**TACTICS)
        (places, *_), = finish([(a, n // 2)], ema, (ema_fn, ref_fn), L)
        mine = places[:, :4].mean(1)
        return {**out, "ref_place": round(float(mine.mean()), 3), "ref_se": round(float(mine.std() / len(mine) ** 0.5), 3),
                **as_players(ema, args.human), "eval_s": round(time.perf_counter() - t)}

    def losses(batch, tokens, policy=True):
        """The policy's loss (the first half of the rows), the value heads' (the rest) and their parts. With a critic
        the values are its own business, and the network's are read off without moving what the policy stands on."""
        h = len(batch[0]) // 2
        f, c, m, action, logp0, bias, adv, ret, heed, place, dmg, stray, tried = batch
        foretold = lambda name, v, d: {  # noqa: E731
            f"{name}vl": F.cross_entropy(v.float(), place[h:], label_smoothing=args.place_smoothing),
            f"{name}tl": F.mse_loss(expected_utility(v.float()), ret[h:]), f"{name}dl": F.cross_entropy(d.float(), dmg[h:])}
        weigh = lambda s, name: args.value[0] * s[f"{name}vl"] + args.value[1] * s[f"{name}tl"] + args.aux * s[f"{name}dl"]  # noqa: E731
        loss, s = 0.0, {}
        with torch.autocast("cuda", torch.bfloat16):
            if critic:
                _, v, d, _ = critic_fn(f[h:], c[h:], tokens)
                s.update(foretold("c", v, d))
                loss = loss + weigh(s, "c")
                if not policy:
                    return loss, s
                logits, (v, d, k) = train_fn(f[:h], c[:h], tokens)[0], heads_fn(f[h:], c[h:], tokens)
            else:
                logits, v, d, k = train_fn(f, c, tokens)
                if args.teach:  # what the engine found out about a buff's targets, for the network to know by itself
                    want, say = (F.log_softmax(x[h:].float().masked_fill(~m[h:], -1e9), -1) for x in (bias, logits))
                    s["teach"] = ((want.exp() * (want - say)).sum(-1) * tried[h:]).sum() / tried[h:].sum().clamp(min=1)
                    loss = loss + args.teach * s["teach"]
                with torch.no_grad():  # how far the policy moved, over decisions like any other
                    r = F.log_softmax((logits[h:].float() + bias[h:]).masked_fill(~m[h:], -1e9), -1).gather(1, action[h:, None]).squeeze(1) - logp0[h:]
                    s["moved"] = ((r.exp() - 1 - r) * ~(stray | tried & bool(args.teach))[h:]).mean()
                logits, v, d, k = logits[:h], v[h:], d[h:], k[h:]
            if args.heed:  # only the seats that play by a guide
                led = heed[h:].isfinite()
                s["heedl"] = ((k.float() - heed[h:].nan_to_num()).square() * led).sum() / led.sum().clamp(min=1)
                loss = loss + args.value[1] * s["heedl"]
            with torch.no_grad():
                lm = magnet_fn(f[:h], c[:h], tokens)[0]
        bias, m, action, logp0, adv = (x[:h] for x in (bias, m, action, logp0, adv))
        lp, lpm = (F.log_softmax((x.float() + bias).masked_fill(~m, -1e9), -1) for x in (logits, lm))
        p, logp = lp.exp(), lp.gather(1, action[:, None]).squeeze(1)
        ratio = (logp - logp0).exp()
        s.update({"pg": -torch.min(ratio * adv, ratio.clamp(1 - args.clip, 1 + args.clip) * adv).mean(),
                  "ent": -(p * lp.masked_fill(~m, 0)).sum(-1).mean(), "mag": (p * (lp - lpm).masked_fill(~m, 0)).sum(-1).mean(),
                  **foretold("", v, d), "kl": ((ratio - 1) - (logp - logp0)).mean(), "clipped": ((ratio - 1).abs() > args.clip).float().mean()})
        return loss + s["pg"] - args.entropy * s["ent"] + args.magnet * s["mag"] + weigh(s, ""), s

    def learn(b, policy=True):
        """One pass over the decisions chosen; the mean of every part of the loss at each step. `policy`: or only the critic learns."""
        doubt = 1 - np.exp(b.of["logp"]) if args.doubt else 1  # what is sure to be done hardly moves the policy
        order = np.argsort(-np.abs(b.of["adv"]) * doubt)[:int(b.n * args.keep)]
        order = order[b.of["logp"][order] <= math.log(args.sure)]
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
            loss, stats = losses(batch, tokens_for(b.tokens[idx].max()), policy)
            (loss / each).backward()
            for name, x in stats.items():
                acc[name].append(x.detach())
            if (k + 1) % each == 0:
                if policy:
                    acc["gnorm"].append(torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0).detach())
                if critic:
                    torch.nn.utils.clip_grad_norm_(critic.parameters(), 1.0)
                for o in [*(opts if policy else ()), *critic_opts]:
                    o.step()
                    o.zero_grad(set_to_none=True)
                if policy:
                    with torch.no_grad():
                        torch._foreach_lerp_(list(ema.parameters()), list(net.parameters()), 1 - args.ema)
        net.eval()
        acc = {k: torch.stack(x).float().cpu().numpy() for k, x in acc.items()}
        return acc, float(acc["kl" if critic else "moved"][-4 * each:].mean()) if policy else 0.0

    if it == 0 and not log.tell():  # not again when a run starts over before its first save
        write({"iteration": 0, "args": vars(args), **evaluation()})
        torch.cuda.empty_cache()  # what one phase cached is no use to the next, and --gpu-mem may be tight
    t_start, decisions, opponent, lessons = time.time(), state.get("decisions", 0), None, 0
    net.eval()
    while not args.iterations or it < args.iterations:
        if opponent is None or it % 5 == 0:
            old.load_state_dict(load(random.choice(sorted((run / "pool").glob("*.pt")))))
            opponent = old_fn
        turns.settle()
        for a in chain(*kinds.values()):
            a.set_tried(args.tried if it >= args.tried_from else 1.0)
            a.set_heed(heed_weight)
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
        if critic and lessons < args.critic_first and "critic" not in state:  # the policy is not to follow one that knows nothing yet
            lessons += 1
            acc, _ = learn(b, policy=False)
            print(json.dumps({"critic": lessons, **{k: round(float(x.mean()), 4) for k, x in acc.items()}, "explained": explained(b)}), flush=True)
            torch.cuda.empty_cache()
            continue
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
        if args.heed:
            kept = float(np.mean([x for a in chain(*kinds.values()) for x in a.take_kept()] or [args.kept]))
            rec.update({"kept": round(kept, 3), "heed": round(heed_weight, 3)})
            if args.kept:
                heed_weight = float(np.clip(heed_weight * np.exp(0.1 * (1 - kept / args.kept)), 0.5, 10))
        for name, of in kinds.items():
            mine = 4 if name == "self" else 1
            pl, marks = zip(*[x[1:3] for a in of for x in a.take_games()] or [((), ())])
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
            told = {"critic": critic.state_dict(), "critic_opts": [o.state_dict() for o in critic_opts]} if critic else {}
            torch.save({"net": ema.state_dict(), "raw": net.state_dict(), "opts": [o.state_dict() for o in opts], **told, "lr": lr, "heed": heed_weight,
                        "iteration": it, "decisions": decisions, "args": vars(args)}, tmp)
            tmp.replace(ckpt)
        if it % args.eval_every == 0:
            b = None  # the exams need the room that the samples take
            rows.release()
            rec.update(evaluation())
            torch.cuda.empty_cache()
        write(rec)


if __name__ == "__main__":
    main()
