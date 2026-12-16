"""Card text embeddings, the network's prior for what a card does (so a card first seen in a new
patch starts near the cards whose text reads like it).

  python -m tcai.cardtext MODEL_DIR OUT.npy

MODEL_DIR is a sentence-embedding model in Hugging Face format with safetensors weights
(multilingual-e5-small); rows follow tcarena.cards(), row 0 ("no card") is zero.
"""
import sys

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

import tcarena


def main():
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
