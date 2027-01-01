"""A larger network that plays as a trained one does: the start of a training run at another size.

  python3 -m tcai.grow OUT.pt --init OLD.pt [--d 384] [--layers 8]

The old weights lie inside the new ones (`enlarged`), so that it plays the same to the last digits. In SpireNet (2612.14299)
that stayed ahead of a large network taught by the small one, after both had learnt on."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import torch

import tcarena
from .model import Net, net_of, size_of


@torch.no_grad()
def enlarged(sd, L, text, d, layers, about=None):
    """The weights `sd` inside a larger network that answers just as theirs does. What writes to the new dimensions, and what the
    new heads and hidden units write, is zero; what reads them is not, so all of it learns from the start. Heads stay as wide as
    they were, there are more of them; the layers added come last."""
    was = size_of(sd)
    d0, dh = was["d"], was["d"] // was["heads"]
    if d < d0 or d % dh or layers < was["layers"]:
        raise SystemExit(f"from {was} to d={d}, {layers} layers: neither may shrink, and d must be a multiple of {dh}")
    net = Net(L, d=d, layers=layers, heads=d // dh, text=text, about=sd.get("about", about))
    hid0, hid = len(sd["blocks.0.up.weight"]) // 2, 8 * d // 3
    thin = (d0 / d) ** 0.5  # the mean square of a vector that is zero in the new dimensions is less by this, squared
    reads = {"fixed", "buy", "board_act", "choose", "play"}
    for name, new in net.state_dict().items():
        old, part = sd.get(name), name.rsplit(".", 1)[0]
        if old is None:  # a layer added, what is written on the cards: nothing comes of it yet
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
    f = torch.randn(rows, L["OBS_FLOATS"], generator=rng) * 3
    c = torch.randint(1, L["N_CARDS"], (rows, L["OBS_CARDS"]), generator=rng) * (torch.rand(rows, L["OBS_CARDS"], generator=rng) < 0.6)
    with torch.no_grad():
        return max(float((a - b).abs().max()) for a, b in zip(old.eval()(f, c), net.eval()(f, c)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--init", required=True)
    ap.add_argument("--text", default="runs/cardtext.npy")
    ap.add_argument("--d", type=int, default=384)
    ap.add_argument("--layers", type=int, default=8)
    ap.add_argument("--about", help="what is written on the cards (tcai.cardtext --about), if the old network has none")
    args = ap.parse_args()
    L, text = tcarena.layout(), np.load(args.text)
    state = torch.load(args.init, map_location="cpu", weights_only=True)
    sd = state.get("raw", state["net"])
    net = enlarged(sd, L, text, args.d, args.layers, np.load(args.about) if args.about else None)
    off = check(net_of(sd, L, text), net, L)
    if not off < 1e-2:
        raise SystemExit(f"it answers otherwise than the old network: by up to {off:.3g}")
    if Path(args.out).exists():
        raise SystemExit(f"{args.out} is there already")
    torch.save({"net": net.state_dict(), "args": vars(args)}, args.out)
    print(f"{args.out}: {sum(p.numel() for p in net.parameters()) / 1e6:.2f}M parameters, answers differ by at most {off:.2g}")


if __name__ == "__main__":
    main()
