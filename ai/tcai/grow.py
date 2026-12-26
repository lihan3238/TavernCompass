"""A larger network that plays as a trained one does: the start of a training run at another size.

  python3 -m tcai.grow OUT.pt --init OLD.pt [--d 384] [--layers 8] --exact     the old weights inside the new ones (`enlarged`)
  python3 -m tcai.grow OUT.pt --init OLD.pt [--d 384] [--layers 8]             taught by the old network, from nothing

`--exact` plays the same to the last digits, at once. In SpireNet (2612.14299) it stayed ahead of teaching after both had
learnt on. Teaching: the old network plays the lobbies tcai.ppo learns in; the new one learns its move probabilities and its forecasts of the placement and the
damage, each decision seen once. Not the game's own outcome: a game gives a hundred decisions with one
placement, and a fresh network learns to tell the games apart instead (its placement loss fell to 0.4 on the games it
learned from and was 2.8 on new ones, worse than knowing nothing: 2026-12-24). Goes on from OUT.pt when it is there.
"kl" is measured on each round's decisions before learning from them."""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import tcarena
from .lobbies import HUMAN, arenas, bend_of, book_of, real_boards
from .model import Net, net_of, size_of
from .play import Rows, Turns, compiled, finite, player


@torch.no_grad()
def enlarged(sd, L, text, d, layers, twice=False, about=None):
    """The weights `sd` inside a larger network that answers just as theirs does. What writes to the new dimensions, and what the
    new heads and hidden units write, is zero; what reads them is not, so all of it learns from the start. Heads stay as wide as
    they were, there are more of them; the layers added come last."""
    was = size_of(sd)
    d0, dh = was["d"], was["d"] // was["heads"]
    if d < d0 or d % dh or layers < was["layers"]:
        raise SystemExit(f"from {was} to d={d}, {layers} layers: neither may shrink, and d must be a multiple of {dh}")
    net = Net(L, d=d, layers=layers, heads=d // dh, text=text, knows="known.weight" in sd,
              twice=twice or "blocks.0.again" in sd, about=sd.get("about", about))
    hid0, hid = len(sd["blocks.0.up.weight"]) // 2, 8 * d // 3
    thin = (d0 / d) ** 0.5  # the mean square of a vector that is zero in the new dimensions is less by this, squared
    reads = {"fixed", "buy", "board_act", "choose", "play"}
    for name, new in net.state_dict().items():
        old, part = sd.get(name), name.rsplit(".", 1)[0]
        if old is None:  # a layer added, a second time through one, what is written on the cards: nothing comes of it yet
            if part.endswith((".out", ".down")):
                new.zero_()
            continue
        spread = old.std() if old.ndim == 2 else 0.0
        if old.shape == new.shape:
            new.copy_(old)
        elif part == "norm" or part.endswith((".n1", ".n2")):
            new.fill_(old.mean() * thin)
            new[:d0] = old * thin
        elif part.endswith(".qkv"):
            new.normal_(0, spread)
            new.view(3, -1, dh, d)[:, :was["heads"], :, :d0] = old.view(3, was["heads"], dh, d0)
        elif part.endswith(".up"):
            new.normal_(0, spread)
            new.view(2, hid, d)[:, :hid0, :d0] = old.view(2, hid0, d0)
        elif part in reads:
            new.normal_(0, spread)
            new[:, :d0] = old
        elif part in ("mag_h", "value.0", "damage.0", "opp_board.0", "words.0") and old.ndim == 2:
            new.normal_(0, spread)
            new[:d0, :old.shape[1]] = old / thin if part == "mag_h" else old  # its product is divided by the root of d
        elif part == "mag_b":
            new.normal_(0, spread)
            new[d0:] = 0
            new[:d0, :d0] = old
        else:  # it writes: to the new dimensions nothing, and nothing from the new units
            new.zero_()
            new[tuple(slice(n) for n in old.shape)] = old
    return net


def check(old, net, L, rows=64):
    """The largest difference of two networks' answers to made-up positions."""
    rng = torch.Generator().manual_seed(0)
    f = torch.randn(rows, L["NET_FLOATS"], generator=rng) * 3
    c = torch.randint(1, L["N_CARDS"], (rows, L["OBS_CARDS"]), generator=rng) * (torch.rand(rows, L["OBS_CARDS"], generator=rng) < 0.6)
    with torch.no_grad():
        return max(float((a - b).abs().max()) for a, b in zip(old.eval()(f, c), net.eval()(f, c)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--init", required=True)
    ap.add_argument("--human", default=str(HUMAN))
    ap.add_argument("--guides", default="../guides")
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--d", type=int, default=384)
    ap.add_argument("--layers", type=int, default=8)
    ap.add_argument("--twice", action="store_true", help="with --exact: every layer is gone through twice (model.Block)")
    ap.add_argument("--about", help="with --exact: what is written on the cards (tcai.cardtext --about), if the old network has none")
    ap.add_argument("--exact", action="store_true", help="put the old weights into the new network instead of teaching it")
    ap.add_argument("--decisions", type=float, default=12e6)
    ap.add_argument("--round", type=int, default=131_072)
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--micro", type=int, default=512, help="rows a backward pass takes at once")
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--gpu-mem", type=float, default=0.8)
    ap.add_argument("--threads", type=int, default=0)
    args = ap.parse_args()
    if args.exact:
        L, text = tcarena.layout(), np.load(args.text)
        state = torch.load(args.init, map_location="cpu", weights_only=False)
        sd = state.get("raw", state["net"])
        net = enlarged(sd, L, text, args.d, args.layers, args.twice, np.load(args.about) if args.about else None)
        off = check(net_of(sd, L, text), net, L)
        if not off < 1e-2:
            raise SystemExit(f"it answers otherwise than the old network: by up to {off:.3g}")
        if Path(args.out).exists():
            raise SystemExit(f"{args.out} is there already")
        torch.save({"net": net.state_dict(), "args": vars(args)}, args.out)
        print(f"{args.out}: {sum(p.numel() for p in net.parameters()) / 1e6:.2f}M parameters, answers differ by at most {off:.2g}")
        return
    torch.cuda.set_per_process_memory_fraction(args.gpu_mem)
    torch.backends.cuda.matmul.allow_tf32 = True
    L, text, out = tcarena.layout(), np.load(args.text), Path(args.out)
    load = lambda p: torch.load(p, map_location="cuda", weights_only=False)  # noqa: E731
    state = load(out) if out.exists() else {}
    net = (net_of(state["net"], L, text) if state else Net(L, d=args.d, layers=args.layers, text=text)).cuda()
    old = net_of(load(args.init)["net"], L, text).cuda().eval()
    muon = [p for n, p in net.named_parameters() if p.ndim == 2 and n.startswith("blocks.")]
    rest = [p for n, p in net.named_parameters() if not (p.ndim == 2 and n.startswith("blocks."))]
    opts = [torch.optim.Muon(muon, lr=args.lr, weight_decay=0.01, adjust_lr_fn="match_rms_adamw"), torch.optim.AdamW(rest, lr=args.lr, weight_decay=0.01)]
    for o, s in zip(opts, state.get("grow", {}).get("opts", [])):
        o.load_state_dict(s)
    seen = state.get("grow", {}).get("decisions", 0)
    play, learn, teach = player(old), compiled(net), compiled(old)
    kinds = arenas(real_boards(args.human)[0], bend_of(args.human), book_of(args.guides), seed=77 + seen, threads=args.threads)
    turns, rows = Turns([[(a, 0) for a in x] for x in zip(*kinds.values())], net, L), Rows(args.round + args.round // 4, L)
    kl = lambda want, got: (want.exp() * (want - got)).sum(-1).mean()  # noqa: E731
    while seen < args.decisions:
        t = time.time()
        rows.clear()
        while rows.n < args.round:
            turns.step((play, None), rows)
        turns.settle()
        for a in kinds["self"] + kinds["real"]:
            a.take_games()
        torch.cuda.empty_cache()
        played, sums, order = time.time() - t, [], np.random.permutation(rows.n)
        for i in range(0, rows.n - args.batch + 1, args.batch):
            at = min(1.0, (seen + i) / args.decisions)
            for o in opts:
                o.zero_grad(set_to_none=True)
                for g in o.param_groups:
                    g["lr"] = args.lr * min(1.0, (i / args.batch + 1) / 32 if seen == 0 else 1.0) * (0.05 + 0.95 * 0.5 * (1 + math.cos(math.pi * at)))
            for j in range(i, i + args.batch, args.micro):
                f, c, m = (torch.from_numpy(rows[k][order[j:j + args.micro]]).cuda() for k in ("floats", "cards", "mask"))
                f, c = finite(f), c.long()
                with torch.autocast("cuda", torch.bfloat16):
                    with torch.no_grad():
                        want = teach(f, c)
                    got = learn(f, c)
                w, g = ([F.log_softmax(x.float().masked_fill(~m, -1e4) if k == 0 else x.float(), -1) for k, x in enumerate(y[:3])] for y in (want, got))
                loss = [kl(x, y) for x, y in zip(w, g)]
                ((loss[0] + loss[1] + 0.1 * loss[2]) * args.micro / args.batch).backward()
                sums.append(torch.stack([*(x.detach() for x in loss), (w[0].argmax(-1) == g[0].argmax(-1)).float().mean()]))
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            for o in opts:
                o.step()
        seen += rows.n
        m = torch.stack(sums).mean(0).tolist()
        print(json.dumps({"decisions": seen, "kl": round(m[0], 4), "kl_place": round(m[1], 4), "kl_damage": round(m[2], 4), "same_first": round(m[3], 4),
                          "play_s": round(played), "learn_s": round(time.time() - t - played)}), flush=True)
        tmp = out.with_suffix(".tmp")
        # "grow": its own, tcai.ppo starts afresh.
        torch.save({"net": net.state_dict(), "args": vars(args),
                    "grow": {"opts": [o.state_dict() for o in opts], "decisions": seen}}, tmp)
        tmp.replace(out)


if __name__ == "__main__":
    main()
