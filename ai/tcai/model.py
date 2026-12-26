"""Policy and value network over the engine's observation, read as a set of entities.

Tokens: the player (global features, hero, hero powers, Deity, the source of a pending choice),
everything else they own (Quests, Rewards, Secrets, trinkets, summed), 7 board minions,
10 hand items, 8 shop items, 16 choice options, 7 opponents (their public summary plus their
last seen board, pooled). Each token slot has its own learned embedding, so board position 3 is
not board position 4. The encoder is a current LLM-style block (RMSNorm, QK-norm attention,
SwiGLU, no biases). The policy is read off the tokens the actions point at (buy shop slot i
from shop token i, play hand item h at position p from hand token h, ...). Heads: policy,
value (a distribution over the eight placements), and an auxiliary one: the damage this
seat takes in this turn's combat (a dense signal next to the one placement at the end).
"""
from __future__ import annotations

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

UTILITY = torch.linspace(1.0, -1.0, 8)  # 1st .. 8th
DAMAGE_BINS = 6  # 0, 1-3, 4-6, 7-10, 11-15, 16+ (ai/arena/src/lib.rs: damage_bin)
N_TOKENS = 2 + 7 + 10 + 8 + 16 + 7


def symlog(x):
    return torch.sign(x) * torch.log1p(x.abs())


class Block(nn.Module):
    """`twice`: gone through a second time before the next one, by the same weights (the layer loop of Loopie, 2607.16051); `again`
    says how much of the second time counts, for each dimension, and begins at none."""

    def __init__(self, d, heads, twice=False):
        super().__init__()
        self.heads = heads
        self.again = nn.Parameter(torch.zeros(d)) if twice else None
        self.n1, self.n2 = nn.RMSNorm(d), nn.RMSNorm(d)
        self.qkv = nn.Linear(d, 3 * d, bias=False)
        self.qn, self.kn = nn.RMSNorm(d // heads), nn.RMSNorm(d // heads)
        self.out = nn.Linear(d, d, bias=False)
        hidden = 8 * d // 3
        self.up = nn.Linear(d, 2 * hidden, bias=False)
        self.down = nn.Linear(hidden, d, bias=False)

    def forward(self, x, keep):
        x = self.once(x, keep)
        return x if self.again is None else x + self.again * (self.once(x, keep) - x)

    def once(self, x, keep):
        B, T, D = x.shape
        q, k, v = self.qkv(self.n1(x)).view(B, T, 3, self.heads, D // self.heads).unbind(2)
        q, k, v = self.qn(q).transpose(1, 2), self.kn(k).transpose(1, 2), v.transpose(1, 2)
        a = F.scaled_dot_product_attention(q, k, v, attn_mask=keep[:, None, None, :])
        x = x + self.out(a.transpose(1, 2).reshape(B, T, D))
        g, u = self.up(self.n2(x)).chunk(2, -1)
        return x + self.down(F.silu(g) * u)


class Net(nn.Module):
    def __init__(self, L: dict, d: int = 256, layers: int = 6, heads: int = 8, text=None, knows: bool = False, heeds: bool = False,
                 twice: bool = False, about=None):
        super().__init__()
        g_in = L["GLOBAL_F"] + L["N_QUESTS"] * L["QUEST_F"] + L["PENDING_KINDS"]
        self.card = nn.Embedding(L["N_CARDS"], d, padding_idx=0)
        # A card's text embedding (cardtext.py), projected, is its prior; the id embedding learns the rest.
        self.register_buffer("text", torch.as_tensor(text, dtype=torch.float32) if text is not None else torch.zeros(L["N_CARDS"], 1))
        self.text_proj = nn.Linear(self.text.shape[1], d, bias=False)
        if text is not None:
            nn.init.normal_(self.card.weight, std=0.002)
        # What cardtext.py `about` knows of each card, through two layers: what a card is worth when its number says nothing.
        self.register_buffer("about", None if about is None else torch.as_tensor(about, dtype=torch.float32))
        self.words = None
        if about is not None:
            self.words = nn.Sequential(nn.Linear(self.about.shape[1], d), nn.SiLU(), nn.Linear(d, d, bias=False))
            nn.init.zeros_(self.words[2].weight)
        self.glob = nn.Linear(g_in, d)
        self.minion = nn.Linear(L["MINION_F"], d)
        self.item = nn.Linear(L["ITEM_F"], d)
        self.opp = nn.Linear(L["OPP_F"], d)
        self.opp_board = nn.Sequential(nn.Linear(L["MINION_F"], d), nn.SiLU(), nn.Linear(d, d))
        # What sim/src/comp.rs observe adds: numbers (of the comp it plays by, and what the tavern's
        # rules make of the position: refresh odds, gold after levelling), the core cards still
        # missing, each card's worth to the comp and the copies owned of it, what is attached to it
        # (Dark Gifts). Zero at first: a network trained without them plays as before.
        self.goal, self.goal_card = nn.Linear(L["GOAL_G"], d), nn.Linear(d, d, bias=False)
        self.gift = nn.Linear(d, d, bias=False)
        self.more = nn.Linear(d, d, bias=False)  # what else is attached to it on the board
        self.worth, self.copies = nn.Parameter(torch.zeros(d)), nn.Parameter(torch.zeros(d))
        for p in (self.goal.weight, self.goal.bias, self.goal_card.weight, self.gift.weight, self.more.weight):
            nn.init.zeros_(p)
        # What has grown (sim/src/grown.rs): the numbers on each own card now and how far they are from the printed
        # ones, those the game keeps for the player, how many turns ago each opponent's board was seen, and how it
        # fares. Zero at first too.
        self.grown, self.tally = nn.Linear(L["GROWN_F"], d, bias=False), nn.Linear(L["TALLY_F"], d, bias=False)
        self.seen = nn.Parameter(torch.zeros(d))
        self.theirs = nn.Linear(L["THEIRS_F"], d, bias=False)
        nn.init.zeros_(self.grown.weight), nn.init.zeros_(self.tally.weight), nn.init.zeros_(self.theirs.weight)
        # A critic's: the boards the opponents are going to have (ai/arena privy). What the policy learns is measured
        # against a network of its own that knows them (tcai.ppo); the one that plays never sees them.
        self.knows, self.known = (L["NET_FLOATS"], nn.Linear(L["PRIVY_F"], d, bias=False)) if knows else (None, None)
        if knows:
            nn.init.zeros_(self.known.weight)
        self.slot = nn.Parameter(torch.randn(N_TOKENS, d) * 0.02)
        self.blocks = nn.ModuleList(Block(d, heads, twice) for _ in range(layers))
        self.norm = nn.RMSNorm(d)
        self.fixed = nn.Linear(d, 8)  # end turn, refresh, freeze, upgrade, 2 hero powers, Dark Gift, cancel
        self.buy = nn.Linear(d, 1)
        self.board_act = nn.Linear(d, 2)  # sell, activate
        self.choose = nn.Linear(d, 1)
        self.play = nn.Linear(d, 8)  # 8 positions
        self.mag_h, self.mag_b = nn.Linear(d, d, bias=False), nn.Linear(d, d, bias=False)
        self.value = nn.Sequential(nn.Linear(d, d), nn.SiLU(), nn.Linear(d, 8))
        self.damage = nn.Sequential(nn.Linear(d, d), nn.SiLU(), nn.Linear(d, DAMAGE_BINS))
        # How far the guide it plays by will be kept to (tcai.ppo --heed): for learning only.
        self.heed = nn.Sequential(nn.Linear(d, d), nn.SiLU(), nn.Linear(d, 1)) if heeds else None

        # Where each segment sits in the flat observation (obs.rs writes them in this order).
        f, c = 0, 0
        self.fs = {}
        for name, n in (("glob", g_in), ("board", 7 * L["MINION_F"]), ("hand", 10 * L["ITEM_F"]),
                        ("shop", 8 * L["ITEM_F"]), ("choice", 16 * L["ITEM_F"]), ("opp", 7 * L["OPP_F"]),
                        ("opp_board", 49 * L["MINION_F"]), ("worth", 7 + 10 + 8 + 16), ("copies", 7 + 10 + 8 + 16), ("goal", L["GOAL_G"]),
                        ("grown", (7 + 10 + 8 + 16) * L["GROWN_F"]), ("tally", L["TALLY_F"]), ("seen", 7), ("theirs", 7 * L["THEIRS_F"])):
            self.fs[name] = (f, f + n)
            f += n
        self.cs = {}
        for name, n in (("player", 1 + L["N_POWERS"] + 2), ("owned", 3 * L["N_QUESTS"] + L["N_SECRETS"]),
                        ("board", 7), ("hand", 10), ("shop", 8), ("choice", 16), ("trinkets", 8), ("opp", 7),
                        ("opp_board", 49), ("goal", L["GOAL_C"]), ("gift", (7 + 10 + 8 + 16) * L["N_GIFT"]), ("more", 7 * L["N_MORE"])):
            self.cs[name] = (c, c + n)
            c += n

    def table(self):
        """Every card as the network sees it, and after them each again by what is written on it alone (Arena.set_strange),
        [2 N_CARDS, d]."""
        t = self.text_proj(self.text)
        t = t if self.words is None else t + self.words(self.about)
        return torch.cat([self.card.weight + t, t])

    def present(self, cards):
        """[B, N_TOKENS]: the tokens that stand for something (torch or numpy). Nobody attends to the
        others, and no legal action points at them."""
        cat, ones = (torch.cat, torch.ones(len(cards), 2, dtype=torch.bool, device=cards.device)) if torch.is_tensor(cards) else (np.concatenate, np.ones((len(cards), 2), bool))
        return cat([ones, cards[:, self.cs["board"][0]:self.cs["choice"][1]] > 0, cards[:, self.cs["opp"][0]:self.cs["opp"][1]] > 0], 1)

    def read(self, floats, cards, tokens=N_TOKENS):
        """The tokens once read, [B, N_TOKENS, d] (zero where nothing is). `tokens`: no row has more of them; the blocks work on that many (22 of the 50 are, on average)."""
        B = floats.shape[0]
        x = symlog(floats)
        seg = lambda n: x[:, self.fs[n][0]:self.fs[n][1]]  # noqa: E731
        cid = lambda n: cards[:, self.cs[n][0]:self.cs[n][1]]  # noqa: E731
        table = self.table()  # once a call: a row looks up over 200 cards
        emb = lambda i: F.embedding(i, table, padding_idx=0)  # noqa: E731
        player = self.glob(seg("glob")) + emb(cid("player")).sum(1)
        missing = (emb(cid("goal")) * (cid("goal") > 0).unsqueeze(-1)).sum(1)
        player = player + self.goal(seg("goal")) + self.goal_card(missing) + self.tally(seg("tally"))
        owned = emb(cid("owned")).sum(1) + emb(cid("trinkets")).sum(1)
        board = self.minion(seg("board").view(B, 7, -1)) + emb(cid("board"))
        hand = self.item(seg("hand").view(B, 10, -1)) + emb(cid("hand"))
        shop = self.item(seg("shop").view(B, 8, -1)) + emb(cid("shop"))
        choice = self.item(seg("choice").view(B, 16, -1)) + emb(cid("choice"))
        ob = self.opp_board(seg("opp_board").view(B, 7, 7, -1)) + emb(cid("opp_board")).view(B, 7, 7, -1)
        ob_present = (cid("opp_board").view(B, 7, 7) > 0).unsqueeze(-1)
        opp = self.opp(seg("opp").view(B, 7, -1)) + emb(cid("opp")) + (ob * ob_present).sum(2) / 7 + seg("seen").unsqueeze(-1) * self.seen
        opp = opp + self.theirs(seg("theirs").view(B, 7, -1))
        if self.known is not None:
            opp = opp + self.known(floats[:, self.knows:].view(B, 7, -1))
        own = torch.cat([board, hand, shop, choice], 1) + seg("worth").unsqueeze(-1) * self.worth + seg("copies").unsqueeze(-1) * self.copies
        own = own + self.grown(seg("grown").view(B, own.shape[1], -1))
        on = cid("gift").view(B, own.shape[1], -1)
        own = own + self.gift((emb(on) * (on > 0).unsqueeze(-1)).sum(2))
        on = cid("more").view(B, 7, -1)
        own = torch.cat([own[:, :7] + self.more((emb(on) * (on > 0).unsqueeze(-1)).sum(2)), own[:, 7:]], 1)
        h = torch.cat([player[:, None], owned[:, None], own, opp], 1) + self.slot
        keep = self.present(cards)
        if tokens < N_TOKENS:
            keep, at = keep.to(torch.uint8).topk(tokens, 1)
            keep, at = keep.bool(), at.unsqueeze(-1).expand(-1, -1, h.shape[-1])
            h = h.gather(1, at)
        for blk in self.blocks:
            h = blk(h, keep)
        h = self.norm(h)
        if tokens < N_TOKENS:
            h = h.new_zeros(B, N_TOKENS, h.shape[-1]).scatter(1, at, h)
        return h

    def forward(self, floats, cards, tokens=N_TOKENS):
        """floats [B, NET_FLOATS or more], cards [B, OBS_CARDS] (long) -> policy logits [B, 245], value logits [B, 8],
        damage logits [B, DAMAGE_BINS], how far a guide will be kept to [B]."""
        return self.answer(self.read(floats, cards, tokens))

    def answer(self, h):
        B = len(h)
        g, bd, hd, sh, ch = h[:, 0], h[:, 2:9], h[:, 9:19], h[:, 19:27], h[:, 27:43]
        ba = self.board_act(bd)
        logits = torch.cat([
            self.fixed(g),
            self.buy(sh).squeeze(-1),
            ba[..., 0], ba[..., 1],
            self.choose(ch).squeeze(-1),
            self.play(hd).flatten(1),
            torch.einsum("bhd,bkd->bhk", self.mag_h(hd), self.mag_b(bd)).flatten(1) / hd.shape[-1] ** 0.5,
            h.new_zeros(B, 49),  # moves: never chosen
        ], 1)
        return logits, self.value(g), self.damage(g), self.heeded(g)

    def heeded(self, g):
        return self.heed(g).squeeze(-1) if self.heed else g.new_zeros(len(g))


def size_of(sd):
    d = sd["card.weight"].shape[1]
    return {"d": d, "layers": 1 + max(int(k.split(".")[1]) for k in sd if k.startswith("blocks.")), "heads": d // len(sd["blocks.0.qn.weight"])}


def net_of(sd, L, text):
    """The network of a checkpoint's weights, of whatever size."""
    net = Net(L, **size_of(sd), text=text, knows="known.weight" in sd, heeds="heed.0.weight" in sd, twice="blocks.0.again" in sd, about=sd.get("about"))
    net.load_state_dict(sd)
    return net


def critic_of(sd, L, text):
    """A critic that values positions as the network of these weights does, until it learns from what it knows."""
    return net_of({**sd, "known.weight": torch.zeros(sd["card.weight"].shape[1], L["PRIVY_F"])}, L, text)


def expected_utility(value_logits):
    return F.softmax(value_logits.float(), -1) @ UTILITY.to(value_logits.device)
