"""What is written on the cards, for the network to know one it has never met, as in a new patch.

  python -m tcai.cardtext MODEL_DIR OUT.npy          the text embeddings (Net.text)
  python -m tcai.cardtext --about TEXT.npy OUT.npy   those made plain, and each card's facts (Net.about)

MODEL_DIR is a sentence-embedding model in Hugging Face format with safetensors weights
(multilingual-e5-small); rows follow tcarena.cards(), row 0 ("no card") is zero.
"""
import json
import sys
import zlib
from pathlib import Path

import numpy as np

import tcarena

CARDS = Path(__file__).resolve().parents[2] / "engine/data/cards.json"
BUCKETS = 2048


def facts():
    """[cards, BUCKETS]: tribes, keywords, kind, tier and the pairs of characters of its text, each at a place of its own that no
    other card's coming or going moves (a hash, with a sign, so that two at one place do not add up)."""
    deck = {c["id"]: c for c in json.loads(CARDS.read_text(encoding="utf-8"))["cards"]}
    ids = [i for i, _, _ in tcarena.cards()]
    out = np.zeros((len(ids), BUCKETS), np.float32)
    for row, i in zip(out, ids):
        if i:
            c, t = deck[i], deck[i]["text_zh"]
            whole = [*c["races"], *("for " + r for r in c["assoc"]), *("has " + k for k in c["keywords"]), c["kind"], f"tier {c['tier']}"]
            for words, w in ((whole, 1.0), ({t[j:j + 2] for j in range(len(t) - 1)}, 0.35)):
                for x in words:
                    h = zlib.crc32(x.encode())
                    row[h % BUCKETS] += w if h >> 31 else -w
    return out


def plain(x):
    """Without what all cards have in common (nine tenths of a sentence embedding), and of length 1 on average; row 0 stays 0."""
    y = x - x[1:].mean(0)
    y[0] = 0
    return y / np.sqrt((y[1:] ** 2).sum(1).mean())


def main():
    if sys.argv[1] == "--about":
        about = np.concatenate([plain(np.load(sys.argv[2]).astype(np.float32)), plain(facts())], 1)
        np.save(sys.argv[3], about.astype(np.float16))
        print(sys.argv[3], about.shape)
        return
    import torch
    from transformers import AutoModel, AutoTokenizer
    model_dir, out = sys.argv[1], sys.argv[2]
    tok = AutoTokenizer.from_pretrained(model_dir)
    model = AutoModel.from_pretrained(model_dir, use_safetensors=True).eval().to("cuda" if torch.cuda.is_available() else "cpu")
    cards = tcarena.cards()
    texts = [f"passage: {name}：{text}" for _, name, text in cards[1:]]
    rows = []
    with torch.inference_mode():
        for i in range(0, len(texts), 256):
            b = tok(texts[i:i + 256], padding=True, truncation=True, max_length=128, return_tensors="pt").to(model.device)
            h = model(**b).last_hidden_state
            m = b["attention_mask"].unsqueeze(-1).to(h.dtype)
            e = (h * m).sum(1) / m.sum(1)
            rows.append(torch.nn.functional.normalize(e, dim=-1).float().cpu().numpy())
    emb = np.concatenate([np.zeros((1, rows[0].shape[1]), np.float32), *rows])
    np.save(out, emb.astype(np.float16))
    print(out, emb.shape)


if __name__ == "__main__":
    main()
