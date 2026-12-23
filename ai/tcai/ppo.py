"""Policy-gradient training from a checkpoint of tcai.train: the network plays by sampling its
policy, one forward pass a decision, and PPO learns from the placements.

  python -m tcai.ppo RUN_DIR --init CHECKPOINT --human DIR --ref CHECKPOINT ...

Why beside tcai.train: its search spends about a hundred forward passes on a decision, 55 decisions
a second, for a target that hardly leaves the policy. The published agents of this kind of game
learn from far more decisions without a search: AutoTavern (Battlegrounds, arXiv 2610.33845: PPO, a
million decisions an iteration, all seven opponents following boards calibrated to real players),
Generals.io (2606.23348), Slay the Spire 2 (2611.31076) and Stratego (2511.07312, a search only when
it plays). Taken from them:
 - an iteration plays --decisions decisions with fixed weights and learns once from them;
 - only the --keep share with the largest advantages is trained on (Stratego, Generals.io: as good
   an iteration for a fraction of the time). The value heads learn from as many random ones: of the
   surprising decisions alone they would learn that every position turns out unlike it looks;
 - the policy is held near an average of its own past weights (--magnet, EMAgnet 2606.23995), which
   is also the network evaluated and saved; the entropy bonus stays tiny;
 - the learning rate follows the KL each iteration moved the policy (--target-kl).

Lobbies: --games of the network alone (a quarter of them with an earlier network on seats 4-7), and
--real-games with the last --real-seats seats following real players' boards (tcarena set_real_seats). The exam
(exam_place) is the network alone among seven held-out real players, whom no training lobby follows;
the hard one (hard_place) gives them late boards of twice the stats, the grown one (grown_place) also
carries their games on past their last board.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .model import Net, expected_utility
from .train import EVAL_SEED, F16_MAX, LIVE_RULES, REAL_MIN, SPENT, TIER_TURN, Human, act, evaluate, evaluate_ref


def real_boards(path):
    """boards.jsonl's lines: of the lobbies trained on, of the held-out ones, all, and the boards from
    turn 10 on that no training seat follows (tcai.train's vs_real_late)."""
    rows = [json.loads(x) for x in (Path(path) / "boards.jsonl").read_text().splitlines() if x.strip()]
    of = Counter(r["who"] for r in rows if not r["held"])
    text = lambda keep: "\n".join(json.dumps(r) for r in rows if keep(r))  # noqa: E731
    return (text(lambda r: not r["held"]), text(lambda r: r["held"]), text(lambda r: True),
            text(lambda r: r["turn"] >= 10 and (r["held"] or of[r["who"]] < REAL_MIN)))


def carried_on(lines, pool, upto=18, copies=3, seed=1):
    """The players of `lines` a seat can follow, their games carried on past their last board: each later
    turn a real board of that turn from `pool`, about as strong among that turn's as their last one was
    among its turn's (the arena keeps the health then). Left at the last board, the opponents of turn 14
    had 700 total stats where real ones have 3800, and tavern tiers were never needed (2026-12-23)."""
    power = lambda r: sum(m["atk"] + m["hp"] for m in r["side"].get("minions", []))  # noqa: E731
    boards, of, out, rng = {}, {}, [], random.Random(seed)
    for r in map(json.loads, pool.splitlines()):
        boards.setdefault(r["turn"], []).append(r)
    late = [r for t, rs in boards.items() if t >= 14 for r in rs]
    for t in range(1, upto + 1):  # few games last longer: those turns share their boards
        boards[t] = sorted(boards.get(t, []) if len(boards.get(t, [])) >= 8 else late, key=power)
    for r in map(json.loads, lines.splitlines()):
        of.setdefault(r["who"], []).append(r)
    for who, rs in sorted(of.items()):
        if len(rs) < REAL_MIN:
            continue
        last = max(rs, key=lambda r: r["turn"])
        there = boards[min(last["turn"], upto)]
        rank = sum(power(r) < power(last) for r in there) / max(1, len(there))
        for c in range(copies):
            out += [dict(r, who=f"{who}#{c}") for r in rs]
            u = rank
            for t in range(last["turn"] + 1, upto + 1):
                u = min(1.0, max(0.0, u + rng.uniform(-0.15, 0.15)))
                b = boards[t][round(u * (len(boards[t]) - 1))]
                out.append(dict(b, turn=t, who=f"{who}#{c}", side=dict(b["side"], health=None)))
    return "\n".join(map(json.dumps, out))


def harder(lines, scales):
    """Real players' boards with stronger late ones: each player once per scale, their minions' and
    Deity's stats times that scale from turn 10 on (up to turn 4 as they were, a ramp between)."""
    out = []
    for r in map(json.loads, lines.splitlines()):
        for k in scales:
            x = copy.deepcopy(r)
            by = k ** min(1.0, max(0.0, (r["turn"] - 4) / 6))
            for m in x["side"].get("minions", []):
                m["atk"], m["hp"] = round(m["atk"] * by), max(1, round(m["hp"] * by))
            if x["side"].get("deity"):
                d = x["side"]["deity"]
                x["side"]["deity"] = [d[0], round(d[1] * by), round(d[2] * by)]
            x["who"] = f"{r['who']}x{k}"
            out.append(json.dumps(x))
    return "\n".join(out)


def book_of(folder):
    """(the guides, the pace without one) for Arena.set_book, as the overlay sends them to bgsim."""
    from taverncompass.guides import GuideBook
    from taverncompass.sim import comp_request
    b = GuideBook(Path("/nonexistent"), builtin=Path(folder))
    b.refresh()
    return json.dumps([dict(comp_request(c), tribes=c.tribes) for c in b.comps]), json.dumps(comp_request(None))


def assembling(lines, book, copies=2, seed=1):
    """Real boards of turns 5 to 10 with a guide's core cards in place of their weakest minions, some of the
    core still missing: where a comp is worth finishing. A network that never levels never holds one, so it
    never learns what the last cards bring (Arena.set_starts takes these; the lobby must have the types)."""
    from taverncompass.cards import pool
    tier = {i: t for i, _, kind, t, *_ in pool() if kind == "MINION"}
    guides, rng, out = [[i for i in g["core"] if i in tier] for g in book], random.Random(seed), []
    guides = [g for g in guides if len(g) >= 3]
    for r in map(json.loads, lines.splitlines()):
        ms = r["side"].get("minions", [])
        if not 5 <= r["turn"] <= 10 or len(ms) < 3:
            continue
        for _ in range(copies):
            core = rng.choice(guides)
            top = min(6, r["side"].get("tier", 1) + 1)
            core = [c for c in core if tier[c] <= top]
            n = min(len(core), len(ms), max(1, (r["turn"] - 2) // 2 + rng.randint(-1, 1)))
            if not n:
                continue
            x = copy.deepcopy(r)
            board = x["side"]["minions"]
            weak = sorted(range(len(board)), key=lambda i: board[i]["atk"] + board[i]["hp"])[:n]
            for i, c in zip(weak, rng.sample(core, n)):  # as large as the minion it replaces, or about as printed
                board[i] = {"card": c, "tier": tier[c], "atk": max(tier[c] + 1, board[i]["atk"]), "hp": max(tier[c] + 2, board[i]["hp"])}
            x["side"]["tier"] = max([x["side"].get("tier", 1)] + [m.get("tier") or 1 for m in board])
            out.append(json.dumps(x))
    return "\n".join(out)


def exam(net, L, dev, games, seed, held, name="exam", book=None, starts=""):
    """The network on seat 0 among seven held-out real players: mean placement and top-4 share;
    with a book (book_of) playing by its guides, and its tavern tier on turns 8, 10 and 12; with `starts`
    (boards) going on from a real player's side of the middle game."""
    a = tcarena.Arena(games, seed, LIVE_RULES, phases=[], explore=False, record=0.0)
    a.set_real_seats(held, list(range(1, 8)), REAL_MIN)
    places, marks = [], []
    if starts:
        a.set_starts(starts, 1.0)
    if book:
        a.set_comps(json.dumps([None] * 8), [8, 10, 12])
        a.set_book(*book)
    while len(places) < games:
        act(a, (net, None), L, dev)
        places += [p[0] for p in a.take_placements()]
        marks += a.take_marks()
    p = np.array(places[:games])
    tiers = {f"{name}_tiers": [round(float(np.mean([g[j][0][0] for g in marks if len(g) > j] or [0])), 2) for j in range(3)]} if book else {}
    return {**tiers, f"{name}_place": round(float(p.mean()), 3), f"{name}_se": round(float(p.std() / games ** 0.5), 3),
            f"{name}_top4": round(float((p <= 4).mean()), 3), f"{name}_first": round(float((p == 1).mean()), 3)}


class Batch:
    """An iteration's decisions, on the host."""

    def __init__(self, parts, L):
        cat = lambda k, t, *shape: np.concatenate([np.frombuffer(p[k], t).reshape(p["n"], *shape) for p in parts])  # noqa: E731
        self.floats, self.cards = cat("floats", np.float16, L["OBS_FLOATS"]), cat("cards", np.int16, L["OBS_CARDS"])
        self.masks = cat("masks", np.uint8, L["N_ACTIONS"])
        self.bias = cat("policy", np.float16, L["N_ACTIONS"])  # the comp's, on the logits of the policy that acted
        self.action, self.logp, self.value = cat("action", np.uint8), cat("logp", np.float32), cat("value", np.float32)
        self.ret, self.place, self.damage = cat("ret", np.float16).astype(np.float32), cat("placement", np.uint8), cat("damage", np.uint8)
        self.turn = cat("turn", np.uint16)
        self.n = len(self.action)
        adv = self.ret - self.value
        self.adv = (adv - adv.mean()) / (adv.std() + 1e-6)

    def rows(self, idx, dev):
        t = lambda a, dt: torch.from_numpy(a[idx]).to(dev, non_blocking=True).to(dt)  # noqa: E731
        f = torch.nan_to_num(t(self.floats, torch.float32), nan=0.0, posinf=F16_MAX, neginf=-F16_MAX)
        return (f, t(self.cards, torch.long), t(self.masks, torch.bool), t(self.action, torch.long), t(self.logp, torch.float32),
                t(self.bias, torch.float32), t(self.adv, torch.float32), t(self.ret, torch.float32), t(self.place, torch.long) - 1, t(self.damage, torch.long))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--init", required=True, help="the checkpoint to start from (a run of its own continues from its net.pt)")
    ap.add_argument("--games", type=int, default=192, help="lobbies of the network alone")
    ap.add_argument("--real-games", type=int, default=320, help="lobbies with the last --real-seats seats following real players")
    ap.add_argument("--real-seats", type=int, default=4)
    ap.add_argument("--guides", default="", help="a guides folder: the network's seats play as the overlay does, by the guide "
                                                 "that fits and at a player's pace (set_book); empty: the network alone")
    ap.add_argument("--gifts", type=float, default=0.0, help="share of the network's seats given 1 or 2 tavern tiers for free "
                                                             "on a turn from 3 to 10, to learn the higher tiers (Arena.set_gifts)")
    ap.add_argument("--starts", type=float, default=0.0, help="share of the network's seats that go on from a real player's side of a "
                                                              "turn from 5 to 10, to learn to play the boards of tiers 5 and 6 (Arena.set_starts)")
    ap.add_argument("--assemble", action="store_true", help="half of --starts are real boards with part of a guide's core on them (assembling)")
    ap.add_argument("--added-lr", type=float, default=10.0, help="the learning rate of the inputs comp.rs observe adds, times --lr: "
                                                                 "they start from zero, and at --lr stayed near it (arm H)")
    ap.add_argument("--place-smoothing", type=float, default=0.1,
                    help="label smoothing of the placement targets, as in tcai.train: without it the value head grew ever "
                         "surer of itself (on real games it ranked positions as before, but needed a temperature of 3)")
    ap.add_argument("--scales", default="1", help="the real players' late boards at each of these strengths (harder)")
    ap.add_argument("--carry-on", action="store_true", help="the real players' games go on past their last board (carried_on)")
    ap.add_argument("--league", type=float, default=0.25, help="share of --games with an earlier network on seats 4-7")
    ap.add_argument("--decisions", type=int, default=262_144, help="an iteration's")
    ap.add_argument("--batch", type=int, default=4096)
    ap.add_argument("--micro", type=int, default=1024, help="rows a backward pass takes at once, half for the policy (gradients add up to --batch of each)")
    ap.add_argument("--gpu-mem", type=float, default=0.85,
                    help="cap on this process's share of GPU memory: past it Windows pages to host memory, and training crawls, without an error")
    ap.add_argument("--keep", type=float, default=0.25, help="share of the decisions the policy learns from, by |advantage|")
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--target-kl", type=float, default=0.01, help="KL an iteration should move the policy (0: --lr stays)")
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--lam", type=float, default=0.99)
    ap.add_argument("--entropy", type=float, default=0.002)
    ap.add_argument("--magnet", type=float, default=0.05, help="weight of KL(policy || average network)")
    ap.add_argument("--ema", type=float, default=0.995, help="the average network's decay per update")
    ap.add_argument("--value", type=float, default=0.5, help="weight of the placement and return losses")
    ap.add_argument("--aux", type=float, default=0.1, help="weight of the damage loss")
    ap.add_argument("--order-fights", type=int, default=8, help="fights per board order tried before a turn ends")
    ap.add_argument("--text", required=True)
    ap.add_argument("--human", required=True, help="tcai.human's output directory")
    ap.add_argument("--ref", required=True, help="checkpoint to play head to head, neither side searching (raw_ref_place)")
    ap.add_argument("--eval-every", type=int, default=10, help="iterations")
    ap.add_argument("--save-every", type=int, default=8)
    ap.add_argument("--eval-games", type=int, default=256)
    ap.add_argument("--iterations", type=int, default=0, help="stop after this many (0: never)")
    ap.add_argument("--pool-every", type=int, default=20)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()

    run, dev = Path(args.run), "cuda"
    (run / "pool").mkdir(parents=True, exist_ok=True)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    L, text = tcarena.layout(), np.load(args.text)
    load = lambda p: torch.load(p, map_location=dev, weights_only=False)  # noqa: E731
    new = lambda sd: (lambda n: (n.load_state_dict(sd), n)[1])(Net(L, text=text).to(dev))  # noqa: E731
    ckpt = run / "net.pt"
    state = load(ckpt if ckpt.exists() else args.init)
    it = state.get("iteration", 0)
    ema = new(state["net"]).eval()
    net = new(state.get("raw", state["net"]))
    old, ref = copy.deepcopy(ema).eval(), new(load(args.ref)["net"]).eval()
    fast = lambda n: torch.compile(n, mode="reduce-overhead")  # noqa: E731
    play_fn, ema_fn, old_fn, ref_fn, train_fn = fast(net), fast(ema), fast(old), fast(ref), torch.compile(net)
    magnet_fn = torch.compile(ema)
    if not list((run / "pool").glob("*.pt")):
        torch.save(ema.state_dict(), run / "pool" / "0.pt")
    muon = [p for n, p in net.named_parameters() if p.ndim == 2 and n.startswith("blocks.")]
    added = [p for n, p in net.named_parameters() if n.startswith(("goal", "worth", "copies"))]
    rest = [p for n, p in net.named_parameters() if not (p.ndim == 2 and n.startswith("blocks.")) and not n.startswith(("goal", "worth", "copies"))]
    lr = state.get("lr", args.lr)
    half = args.micro // 2
    opts = [torch.optim.Muon(muon, lr=lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"),
            torch.optim.AdamW([{"params": rest}, {"params": added, "scale": args.added_lr}], lr=lr, weight_decay=0.01)]
    if "opts" in state:
        for o, s in zip(opts, state["opts"]):
            o.load_state_dict(s)

    train_lines, held_lines, all_lines, late_lines = real_boards(args.human)
    human = Human(args.human)
    arenas = {}
    real_seats = list(range(8 - args.real_seats, 8))
    book = book_of(args.guides) if args.guides else None
    scales = [float(x) for x in args.scales.split(",")]
    ladder = harder(carried_on(train_lines, train_lines) if args.carry_on else train_lines, scales)
    grown = harder(carried_on(held_lines, all_lines), [2])
    halves = assembling(train_lines, json.loads(book[0])) if args.assemble else ""
    for k, (name, games) in enumerate((("self", args.games), ("real", args.real_games))):
        if games:
            bots = [] if name == "self" else real_seats
            a = tcarena.Arena(games, args.seed + 1000 * it + k, LIVE_RULES, bots=bots, phases=[], explore=True, on_policy=True,
                              lam=args.lam, order_fights=args.order_fights, threads=args.threads)
            if bots:
                print(json.dumps({"real players": a.set_real_seats(ladder, bots, REAL_MIN)}), flush=True)
            a.set_comps(json.dumps([None] * 8), [TIER_TURN, 10])  # for the tiers of take_marks
            if book:
                a.set_book(*book)
            if args.gifts:
                a.set_gifts(args.gifts)
            if args.starts:
                a.set_starts(train_lines + ("\n" + halves if halves else ""), args.starts)
            arenas[name] = (a, int(games * args.league) if name == "self" else 0)
    log = open(run / "log.jsonl", "a")

    def write(rec):
        print(json.dumps(rec), flush=True)
        log.write(json.dumps(rec) + "\n")
        log.flush()

    def evaluation():
        ema.eval()
        t = time.perf_counter()
        n = args.eval_games
        r, se = evaluate_ref(ema_fn, ref_fn, L, dev, n, EVAL_SEED, (), 0.0)
        out = {"raw_ref_place": round(r, 3), "raw_ref_se": round(se, 3), **exam(ema_fn, L, dev, n * 2, EVAL_SEED, held_lines),
               **exam(ema_fn, L, dev, n * 2, EVAL_SEED, harder(held_lines, [2]), "hard"),
               **exam(ema_fn, L, dev, n * 2, EVAL_SEED, grown, "grown"),
               **exam(ema_fn, L, dev, n * 2, EVAL_SEED, carried_on(held_lines, all_lines), "start", starts=held_lines)}
        if book:  # as the overlay plays it
            out.update(exam(ema_fn, L, dev, n * 2, EVAL_SEED, harder(held_lines, [2]), "guided", book))
            out.update(exam(ema_fn, L, dev, n * 2, EVAL_SEED, carried_on(held_lines, all_lines), "comp", book,
                            assembling(held_lines, json.loads(book[0]), 4)))
        for name, rows in (("vs_real", all_lines), ("vs_real_late", late_lines)):
            place, _, real = evaluate(ema_fn, L, dev, n, EVAL_SEED, rows)
            out.update({name: real.get("vs_real"), name + "_n": real.get("vs_real_n")})
        out["vs_bots_place"] = round(place, 3)
        out.update(human.evaluate(ema, dev))
        return {**out, "eval_s": round(time.perf_counter() - t)}

    def losses(fn, batch):
        """The policy's loss (the first half of the rows), the value heads' (the rest) and their parts."""
        h = len(batch[0]) // 2
        f, c, m, action, logp0, bias, adv, ret, place, dmg = batch
        with torch.autocast("cuda", torch.bfloat16):
            logits, v, d = fn(f, c)
            with torch.no_grad():
                lm = (magnet_fn if fn is train_fn else ema)(f, c)[0]
        lp = F.log_softmax((logits.float() + bias).masked_fill(~m, -1e9), -1)
        lpm = F.log_softmax((lm.float() + bias).masked_fill(~m, -1e9), -1)
        p, logp = lp.exp(), lp.gather(1, action[:, None]).squeeze(1)
        lp, lpm, p, m, logp, logp0, adv = (x[:h] for x in (lp, lpm, p, m, logp, logp0, adv))
        v, d, place, ret, dmg = (x[h:] for x in (v, d, place, ret, dmg))
        ratio = (logp - logp0).exp()
        s = {"pg": -torch.min(ratio * adv, ratio.clamp(1 - args.clip, 1 + args.clip) * adv).mean(),
             "ent": -(p * lp.masked_fill(~m, 0)).sum(-1).mean(),
             "mag": (p * (lp - lpm).masked_fill(~m, 0)).sum(-1).mean(),
             "vl": F.cross_entropy(v.float(), place, label_smoothing=args.place_smoothing), "tl": F.mse_loss(expected_utility(v.float()), ret),
             "dl": F.cross_entropy(d.float(), dmg), "kl": ((ratio - 1) - (logp - logp0)).mean(),
             "clipped": ((ratio - 1).abs() > args.clip).float().mean()}
        return (s["pg"] - args.entropy * s["ent"] + args.magnet * s["mag"],
                args.value * (s["vl"] + s["tl"]) + args.aux * s["dl"], s)

    if it == 0:
        write({"iteration": 0, "args": vars(args), **evaluation()})
    t_start, decisions = time.time(), state.get("decisions", 0)
    opponent = None
    while not args.iterations or it < args.iterations:
        if opponent is None or it % 5 == 0:
            pool = sorted((run / "pool").glob("*.pt"))
            old.load_state_dict(load(random.choice(pool)))
            opponent = old_fn
        SPENT.clear()
        net.eval()
        t0, parts, n = time.perf_counter(), [], 0
        while n < args.decisions:
            for a, league in arenas.values():
                act(a, (play_fn, opponent), L, dev, league)
                s = a.take_samples()
                if s["n"]:
                    parts.append(s)
                    n += s["n"]
        t1 = time.perf_counter()
        b = Batch(parts, L)
        parts.clear()
        order = np.argsort(-np.abs(b.adv))[:max(args.batch, int(b.n * args.keep) // args.batch * args.batch)]
        np.random.shuffle(order)
        anyone = np.random.permutation(b.n)[:len(order)]  # for the value heads
        net.train()
        acc = defaultdict(list)
        share = None
        for o in opts:
            for g in o.param_groups:
                g["lr"] = lr * g.get("scale", 1.0)
        for i in range(0, len(order), args.batch):
            micro = [b.rows(np.concatenate([order[j:j + half], anyone[j:j + half]]), dev) for j in range(i, i + args.batch, half)]
            if share is None:  # whose gradient moves the trunk (not compiled: two backward passes)
                policy, value, _ = losses(net, [x[half - 256:half + 256] for x in micro[0]])
                norms = [torch.stack([x.norm() for x in torch.autograd.grad(y, muon, retain_graph=y is policy)]).norm() for y in (policy, value)]
                share = [round(float(x), 4) for x in norms]
            for o in opts:
                o.zero_grad(set_to_none=True)
            for part in micro:
                policy, value, stats = losses(train_fn, part)
                ((policy + value) / len(micro)).backward()
                for k, x in stats.items():
                    acc[k].append(x.detach())
            gn = torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            for o in opts:
                o.step()
            with torch.no_grad():
                for pe, pn in zip(ema.parameters(), net.parameters()):
                    pe.lerp_(pn, 1 - args.ema)
            acc["gnorm"].append(gn.detach())
        acc = {k: torch.stack(x).float().cpu().numpy() for k, x in acc.items()}
        kl_end = float(acc["kl"][-4 * args.batch // half:].mean())
        t2 = time.perf_counter()
        it += 1
        decisions += b.n
        rec = {"iteration": it, "decisions": decisions, "time": round(time.time() - t_start), "n": b.n,
               "dec_per_s": round(b.n / (t2 - t0)), "play_s": round(t1 - t0, 1), "train_s": round(t2 - t1, 1), "lr": lr,
               **{k: round(float(x.mean()), 4) for k, x in acc.items()}, "kl_first": round(float(acc["kl"][:args.batch // half].mean()), 5), "kl_end": round(kl_end, 5),
               "trunk_grad": share, "explained": round(1 - float(np.var(b.ret - b.value) / np.var(b.ret)), 3),
               "spent": {k: round(x, 1) for k, x in SPENT.items()}}
        for name, (a, _) in arenas.items():
            a.take_finals()
            mine = 4 if name == "self" else 8 - args.real_seats
            pl, marks = a.take_placements(), a.take_marks()
            tiers = [[t for g in marks if len(g) > j for t, _ in g[j][:mine]] for j in (0, 1)]
            rec[name] = {"games": len(pl), "place": round(float(np.mean([list(p[:mine]) for p in pl])), 2) if pl else None,
                         "tier8": round(float(np.mean(tiers[0])), 2) if tiers[0] else None,
                         "tier10": round(float(np.mean(tiers[1])), 2) if tiers[1] else None, "stuck": a.stuck}
        if args.target_kl:
            lr = float(np.clip(lr * np.clip((args.target_kl / max(kl_end, 1e-5)) ** 0.5, 0.8, 1.25), 1e-6, 3e-4))
        if it % args.pool_every == 0:
            torch.save(ema.state_dict(), run / "pool" / f"{it}.pt")
        if it % args.eval_every == 0 or it % args.save_every == 0:  # before the evaluation: a crash there costs nothing
            tmp = run / "net.tmp"
            torch.save({"net": ema.state_dict(), "raw": net.state_dict(), "opts": [o.state_dict() for o in opts], "lr": lr,
                        "step": it, "iteration": it, "decisions": decisions, "args": vars(args)}, tmp)
            tmp.replace(ckpt)
        if it % args.eval_every == 0:
            rec.update(evaluation())
        write(rec)


if __name__ == "__main__":
    main()
