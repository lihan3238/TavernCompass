"""Export a trained network for the overlay's advisor (bgsim.exe evaluates it on the CPU, sim/src/net.rs).

  python -m tcai.export CHECKPOINT OUT.safetensors [--f32]      a checkpoint train.py wrote (net.pt or pool/*.pt)
  python -m tcai.export --init OUT.safetensors --bgsim BGSIM    an untrained network (for testing the pipeline)
  python -m tcai.export --check OUT.safetensors --bgsim BGSIM [CHECKPOINT]

The file is safetensors: the state dict's tensors under their names, f16 unless --f32 (the network
trains under bf16 autocast; f16 keeps more of each weight than that), with the card text prior
folded into the card table (card.weight + text_proj(text), what `emb` adds up) and without the
damage head (training only). Metadata: d, layers, heads, step, c_q. --check runs bgsim on random
observations and compares its outputs with PyTorch's on the same weights (and, given the
checkpoint, how far the exported weights are from it). `--bgsim` is the built helper
(sim/target/release/bgsim); its --layout gives the observation sizes. Exported to
ai/advisor.safetensors, tools/release.py and tools/remote/deploy.sh put it beside bgsim.exe, where
the overlay turns the advice on when it finds it.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import torch

from .model import Net, expected_utility

DTYPES = {torch.float16: "F16", torch.float32: "F32"}


def layout(bgsim: str) -> dict:
    return json.loads(subprocess.run([bgsim, "--layout"], check=True, capture_output=True, text=True).stdout)


def load_checkpoint(path: str) -> tuple[dict, dict]:
    """(state dict, train.py's args or {})."""
    state = torch.load(path, map_location="cpu", weights_only=False)
    if "net" in state:
        return state["net"], {**state.get("args", {}), "step": state.get("step", 0)}
    return state, {}


def fold(sd: dict) -> dict:
    """The tensors bgsim reads: the card table with the text prior added, no text buffer, no damage head."""
    sd = {k.removeprefix("_orig_mod."): v.float() for k, v in sd.items()}  # torch.compile prefixes
    card = sd.pop("card.weight")
    text, proj = sd.pop("text", None), sd.pop("text_proj.weight", None)
    if text is not None and proj is not None and text.shape[1] == proj.shape[1]:
        card = card + text.double().matmul(proj.double().T).float()
    sd["card.weight"] = card
    return {k: v for k, v in sd.items() if not k.startswith("damage.")}


def write(path: Path, tensors: dict, meta: dict, dtype=torch.float16):
    header, blobs, off = {}, [], 0
    for name in sorted(tensors):
        t = tensors[name].to(dtype).contiguous()
        b = t.numpy().tobytes()
        header[name] = {"dtype": DTYPES[dtype], "shape": list(t.shape), "data_offsets": [off, off + len(b)]}
        blobs.append(b)
        off += len(b)
    header["__metadata__"] = {k: str(v) for k, v in meta.items()}
    h = json.dumps(header, separators=(",", ":")).encode()
    h += b" " * (-len(h) % 8)
    with open(path, "wb") as f:
        f.write(len(h).to_bytes(8, "little"))
        f.write(h)
        for b in blobs:
            f.write(b)


def read(path: Path) -> tuple[dict, dict]:
    data = path.read_bytes()
    n = int.from_bytes(data[:8], "little")
    header = json.loads(data[8:8 + n])
    meta = header.pop("__metadata__", {})
    dt = {"F16": np.float16, "F32": np.float32}
    out = {}
    for name, t in header.items():
        a, b = t["data_offsets"]
        out[name] = torch.from_numpy(np.frombuffer(data[8 + n + a:8 + n + b], dt[t["dtype"]]).astype(np.float32)
                                     .reshape(t["shape"]).copy())
    return out, meta


def export(sd: dict, args: dict, out: Path, f32: bool = False):
    d = sd["card.weight"].shape[1]
    layers = 1 + max(int(k.split(".")[1]) for k in sd if k.startswith("blocks."))
    meta = {"format": "tcnet-1", "d": d, "layers": layers, "heads": args.get("heads", 8), "step": args.get("step", 0),
            "c_q": args.get("c_q", 8.0)}  # the search weighs Q as the training target did
    write(out, fold(sd), meta, torch.float32 if f32 else torch.float16)
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB, d={d}, {layers} layers, step {meta['step']}")


def reference(path: Path, L: dict) -> Net:
    """A PyTorch network holding exactly the exported weights (the card table already folded)."""
    w, meta = read(path)
    net = Net(L, d=int(meta["d"]), layers=int(meta["layers"]), heads=int(meta["heads"]))
    sd = net.state_dict()
    sd.update(w)
    sd["text_proj.weight"].zero_()
    net.load_state_dict(sd)
    return net.eval()


def random_obs(L: dict, n: int, seed: int = 0):
    """Observations that light up every part of the network: counts and stats, empty slots and cards."""
    g = np.random.default_rng(seed)
    floats = (g.standard_normal((n, L["OBS_FLOATS"])) * 3).astype(np.float32)
    floats[g.random(floats.shape) < 0.3] = 0
    cards = g.integers(1, L["N_CARDS"], (n, L["OBS_CARDS"])).astype(np.int64)
    cards[g.random(cards.shape) < 0.4] = 0
    return torch.from_numpy(floats), torch.from_numpy(cards)


def bgsim_infer(bgsim: str, path: Path, floats, cards) -> list:
    req = json.dumps({"net": str(path), "infer": [{"floats": f.tolist(), "cards": c.tolist()}
                                                   for f, c in zip(floats, cards)]})
    out = subprocess.run([bgsim], input=req + "\n", check=True, capture_output=True, text=True).stdout
    ans = json.loads(out)
    if isinstance(ans, dict) and "error" in ans:
        raise RuntimeError(ans["error"])
    return ans


@torch.inference_mode()
def check(path: Path, bgsim: str, checkpoint: str | None = None, n: int = 64):
    L = layout(bgsim)
    net = reference(path, L)
    f, c = random_obs(L, n)
    logits, v, _ = net(f, c)
    rust = bgsim_infer(bgsim, path, f, c)
    rl = torch.tensor([r["logits"] for r in rust])
    rv = torch.tensor([r["value"] for r in rust])
    pv = expected_utility(v)
    dl, dv = (rl - logits).abs().max().item(), (rv - pv).abs().max().item()
    same = (rl.argmax(1) == logits.argmax(1)).float().mean().item()
    print(f"bgsim vs PyTorch, same weights, {n} observations: logits max |diff| {dl:.2e}"
          f" (logits up to {logits.abs().max().item():.1f}), value max |diff| {dv:.2e}, argmax agrees {same:.0%}")
    if checkpoint:
        sd, args = load_checkpoint(checkpoint)
        orig = Net(L, d=int(args.get("d", 256)), layers=int(args.get("layers", 6)),
                   text=sd["text"].numpy() if "text" in sd and sd["text"].shape[1] > 1 else None)
        orig.load_state_dict({k.removeprefix("_orig_mod."): x for k, x in sd.items()})
        ol, ov, _ = orig.eval()(f, c)
        print(f"exported vs checkpoint (f16 rounding, folded card prior): logits max |diff|"
              f" {(ol - logits).abs().max().item():.2e}, value max |diff| {(expected_utility(ov) - pv).abs().max().item():.2e}")
    return dl, dv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint", nargs="?")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--f32", action="store_true", help="keep f32 weights (twice the size)")
    ap.add_argument("--init", metavar="OUT", help="export an untrained network")
    ap.add_argument("--check", metavar="FILE", help="compare bgsim's outputs with PyTorch's")
    ap.add_argument("--bgsim", default=str(Path(__file__).resolve().parents[2] / "sim/target/release/bgsim"))
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    if args.init:
        torch.manual_seed(args.seed)
        export(Net(layout(args.bgsim)).state_dict(), {}, Path(args.init), args.f32)
    elif args.check:
        dl, dv = check(Path(args.check), args.bgsim, args.checkpoint)
        return 0 if dl < 1e-3 and dv < 1e-4 else 1
    elif args.checkpoint and args.out:
        sd, meta = load_checkpoint(args.checkpoint)
        export(sd, meta, Path(args.out), args.f32)
    else:
        ap.error("give CHECKPOINT OUT, --init OUT or --check FILE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
