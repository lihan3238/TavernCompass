//! The advisor's network (ai/tcai/model.py) evaluated on the CPU: weights as ai/tcai/export.py writes
//! them (safetensors, f16 or f32; the card table already holds the card text prior), the forward pass
//! written out over one matrix kernel (kernel.rs), several observations on several threads.
//!
//! It computes what PyTorch computes, row for row, with one saving: a token that takes no part in
//! attention (an empty slot) changes no other token, so it is left out unless an action is read
//! off it. Children of a search need only the value: the last block then runs its attention
//! output and MLP for the player token alone.

use std::path::Path;

use hsbg_engine::actions::{A_BUY, A_CHOOSE, A_MAGNETIZE, A_PLAY, A_SELL, N_ACTIONS, N_BOARD, N_CHOICE, N_HAND, N_POWERS, N_SHOP};
use hsbg_engine::obs::{GLOBAL_F, ITEM_F, MINION_F, N_OPP, N_QUESTS, N_SECRETS, OPP_F, PENDING_KINDS, QUEST_F};

use crate::comp::{GOAL_C, GOAL_G, N_GIFT, N_MORE, NET_CARDS, NET_FLOATS};
use crate::grown::{GROWN_F, TALLY_F, THEIRS_F};
use crate::kernel::{AVX2, Panels};

/// Token order: player, owned, board, hand, shop, choice options, opponents.
pub const N_TOKENS: usize = 2 + N_BOARD + N_HAND + N_SHOP + N_CHOICE + N_OPP;
const T_BOARD: usize = 2;
const T_HAND: usize = T_BOARD + N_BOARD;
const T_SHOP: usize = T_HAND + N_HAND;
const T_CHOICE: usize = T_SHOP + N_SHOP;
const T_OPP: usize = T_CHOICE + N_CHOICE;
const G_IN: usize = GLOBAL_F + N_QUESTS * QUEST_F + PENDING_KINDS;

// Segments of the flat observation, in the order obs.rs writes them (model.py: fs, cs).
const F_BOARD: usize = G_IN;
const F_HAND: usize = F_BOARD + N_BOARD * MINION_F;
const F_SHOP: usize = F_HAND + N_HAND * ITEM_F;
const F_CHOICE: usize = F_SHOP + N_SHOP * ITEM_F;
const F_OPP: usize = F_CHOICE + N_CHOICE * ITEM_F;
const F_OPP_BOARD: usize = F_OPP + N_OPP * OPP_F;
// What comp.rs observe adds: each card's worth, copies owned of it, numbers, the missing core cards,
// what is attached to each card.
const F_WORTH: usize = hsbg_engine::obs::OBS_FLOATS;
const F_COPIES: usize = F_WORTH + T_OPP - T_BOARD;
const F_GOAL: usize = F_COPIES + T_OPP - T_BOARD;
// grown.rs: the numbers of each card, the player's, how long ago each opponent's board was seen, and how it fares.
const F_GROWN: usize = F_GOAL + GOAL_G;
const F_TALLY: usize = F_GROWN + (T_OPP - T_BOARD) * GROWN_F;
const F_SEEN: usize = F_TALLY + TALLY_F;
const F_THEIRS: usize = F_SEEN + N_OPP;
const C_GOAL: usize = hsbg_engine::obs::OBS_CARDS;
const C_GIFT: usize = C_GOAL + GOAL_C;
const C_MORE: usize = C_GIFT + (T_OPP - T_BOARD) * N_GIFT;
const C_PLAYER: usize = 1 + N_POWERS + 2;
const C_OWNED: usize = C_PLAYER;
const C_BOARD: usize = C_OWNED + 3 * N_QUESTS + N_SECRETS;
const C_HAND: usize = C_BOARD + N_BOARD;
const C_SHOP: usize = C_HAND + N_HAND;
const C_CHOICE: usize = C_SHOP + N_SHOP;
const C_TRINKETS: usize = C_CHOICE + N_CHOICE;
const C_OPP: usize = C_TRINKETS + 8;
const C_OPP_BOARD: usize = C_OPP + N_OPP;

/// The value head's distribution over placements 1st..8th, as a utility in [-1, 1] (model.py UTILITY).
fn utility(k: usize) -> f32 {
    1.0 - 2.0 * k as f32 / 7.0
}

/// torch.nn.Linear: y = x wᵀ + b.
struct Lin {
    w: Panels,
    b: Option<Vec<f32>>,
    inp: usize,
    out: usize,
}

impl Lin {
    /// y[rows × out] = x[rows × inp] wᵀ + b, or added to y when `add`.
    fn apply(&self, x: &[f32], rows: usize, y: &mut [f32], add: bool) {
        for row in y[..rows * self.out].chunks_exact_mut(self.out) {
            match &self.b {
                Some(b) if add => row.iter_mut().zip(b).for_each(|(v, b)| *v += b),
                Some(b) => row.copy_from_slice(b),
                None if add => {}
                None => row.fill(0.0),
            }
        }
        self.w.add(x, rows, y);
    }

    fn rows(&self, x: &[f32], rows: usize) -> Vec<f32> {
        let mut y = vec![0.0; rows * self.out];
        self.apply(x, rows, &mut y, false);
        y
    }
}

/// torch.nn.RMSNorm with its default eps (the dtype's machine epsilon), row by row.
#[inline(always)]
fn rmsnorm(x: &[f32], w: &[f32], out: &mut [f32]) {
    let d = w.len();
    for (xr, yr) in x.chunks_exact(d).zip(out.chunks_exact_mut(d)) {
        let ms = dot(xr, xr) / d as f32;
        let r = 1.0 / (ms + f32::EPSILON).sqrt();
        for ((y, v), g) in yr.iter_mut().zip(xr).zip(w) {
            *y = v * r * g;
        }
    }
}

#[inline(always)]
fn rmsnorm_inplace(x: &mut [f32], w: &[f32]) {
    let ms = dot(x, x) / w.len() as f32;
    let r = 1.0 / (ms + f32::EPSILON).sqrt();
    for (v, g) in x.iter_mut().zip(w) {
        *v *= r * g;
    }
}

/// A dot product in eight independent sums, which the compiler vectorizes (one running sum it
/// may not reorder).
#[inline(always)]
fn dot(a: &[f32], b: &[f32]) -> f32 {
    let ((xa, ta), (xb, tb)) = (a.as_chunks::<8>(), b.as_chunks::<8>());
    let mut acc = [0.0f32; 8];
    for (x, y) in xa.iter().zip(xb) {
        for ((s, p), q) in acc.iter_mut().zip(x).zip(y) {
            *s += p * q;
        }
    }
    acc.iter().sum::<f32>() + ta.iter().zip(tb).map(|(x, y)| x * y).sum::<f32>()
}

/// e^x, here rather than the C library's expf: the Windows build's (mingw) takes 15 times as long
/// as glibc's, and was most of that build's forward pass. Reduced to e^r·2^k with |r| <= ln2/2
/// (k rounded by adding 1.5·2^23), e^r by its Taylor series to r^6: within about an ulp.
#[inline(always)]
fn exp(x: f32) -> f32 {
    const ROUND: f32 = 12_582_912.0;
    let x = x.clamp(-87.0, 88.0);
    let t = x * std::f32::consts::LOG2_E + ROUND;
    let k = t - ROUND;
    let r = x - k * 0.693_145_75 - k * 1.428_606_8e-6; // ln 2 in two parts
    let p = 1.0 + r * (1.0 + r * (0.5 + r * (1.0 / 6.0 + r * (1.0 / 24.0 + r * (1.0 / 120.0 + r * (1.0 / 720.0))))));
    f32::from_bits(((t.to_bits() as i32 - ROUND.to_bits() as i32 + 127) << 23) as u32) * p
}

#[inline(always)]
fn silu(x: f32) -> f32 {
    x / (1.0 + exp(-x))
}

/// SwiGLU's gate: of each row's two halves, silu(first) times the second.
#[inline(always)]
fn swiglu(up: &[f32], gate: &mut [f32], hidden: usize) {
    for (g, u) in gate.chunks_exact_mut(hidden).zip(up.chunks_exact(2 * hidden)) {
        let (a, b) = u.split_at(hidden);
        g.iter_mut().zip(a.iter().zip(b)).for_each(|(g, (a, b))| *g = silu(*a) * b);
    }
}

fn symlog(x: f32) -> f32 {
    if x == 0.0 { 0.0 } else { x.signum() * x.abs().ln_1p() }
}

/// Threads for one request: half the cores, at most 4 (the game needs the rest).
pub fn threads() -> usize {
    static N: std::sync::LazyLock<usize> =
        std::sync::LazyLock::new(|| std::thread::available_parallelism().map_or(1, |c| (c.get() / 2).clamp(1, 4)));
    *N
}

struct Block {
    n1: Vec<f32>,
    qkv: Lin,
    qn: Vec<f32>,
    kn: Vec<f32>,
    out: Lin,
    n2: Vec<f32>,
    up: Lin,
    down: Lin,
}

pub struct Net {
    d: usize,
    heads: usize,
    card: Vec<f32>,
    n_cards: usize,
    glob: Lin,
    minion: Lin,
    item: Lin,
    opp: Lin,
    goal: Lin,
    goal_card: Lin,
    gift: Lin,
    more: Lin,
    grown: Lin,
    tally: Lin,
    /// Added to an opponent's token for each turn since its board was seen.
    seen: Vec<f32>,
    theirs: Lin,
    /// Added to a card's token for each unit of its worth to the comp played by.
    worth: Vec<f32>,
    /// The same for each normal copy owned of it.
    copies: Vec<f32>,
    ob1: Lin,
    ob2: Lin,
    slot: Vec<f32>,
    blocks: Vec<Block>,
    norm: Vec<f32>,
    fixed: Lin,
    buy: Lin,
    board_act: Lin,
    choose: Lin,
    play: Lin,
    mag_h: Lin,
    mag_b: Lin,
    value1: Lin,
    value2: Lin,
}

/// One observation to evaluate. `legal`: the actions whose logits are wanted (None: every token's).
pub struct Input<'a> {
    pub floats: &'a [f32],
    pub cards: &'a [i32],
    pub legal: Option<&'a [bool]>,
}

pub struct Output {
    /// Policy logits over the action space (only with `policy`; actions read off tokens that were
    /// not computed are 0: they are not legal).
    pub logits: Vec<f32>,
    /// Expected utility of the placement distribution, in [-1, 1].
    pub value: f32,
    /// The placement distribution, 1st..8th.
    pub places: [f32; 8],
}

struct Tensors {
    header: serde_json::Map<String, serde_json::Value>,
    data: Vec<u8>,
    start: usize,
}

impl Tensors {
    fn read(path: &Path) -> Result<Tensors, String> {
        let data = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let n = data.get(..8).map(|b| u64::from_le_bytes(b.try_into().unwrap()) as usize).ok_or("not a safetensors file")?;
        let header: serde_json::Value =
            serde_json::from_slice(data.get(8..8 + n).ok_or("not a safetensors file")?).map_err(|e| e.to_string())?;
        let header = header.as_object().cloned().ok_or("not a safetensors file")?;
        Ok(Tensors { header, data, start: 8 + n })
    }

    fn meta<T: std::str::FromStr>(&self, key: &str) -> Option<T> {
        self.header.get("__metadata__")?.get(key)?.as_str()?.parse().ok()
    }

    fn get(&self, name: &str, shape: &[usize]) -> Result<Vec<f32>, String> {
        let t = self.header.get(name).ok_or_else(|| format!("no tensor {name}"))?;
        let got: Vec<usize> = t["shape"].as_array().into_iter().flatten().filter_map(|v| v.as_u64()).map(|v| v as usize).collect();
        if got != shape {
            return Err(format!("{name} is {got:?}, this engine needs {shape:?}"));
        }
        let off: Vec<usize> = t["data_offsets"].as_array().into_iter().flatten().filter_map(|v| v.as_u64()).map(|v| v as usize).collect();
        let raw = self.data.get(self.start + off[0]..self.start + off[1]).ok_or_else(|| format!("{name}: truncated"))?;
        let n: usize = shape.iter().product();
        let v: Vec<f32> = match t["dtype"].as_str() {
            Some("F32") => raw.chunks_exact(4).map(|c| f32::from_le_bytes(c.try_into().unwrap())).collect(),
            Some("F16") => raw.chunks_exact(2).map(|c| half::f16::from_le_bytes([c[0], c[1]]).to_f32()).collect(),
            other => return Err(format!("{name}: dtype {other:?}")),
        };
        if v.len() != n {
            return Err(format!("{name}: {} values for {shape:?}", v.len()));
        }
        Ok(v)
    }

    fn lin(&self, name: &str, out: usize, inp: usize, bias: bool) -> Result<Lin, String> {
        Ok(Lin {
            w: Panels::new(&self.get(&format!("{name}.weight"), &[out, inp])?, inp, out),
            b: if bias { Some(self.get(&format!("{name}.bias"), &[out])?) } else { None },
            inp,
            out,
        })
    }
}

impl Net {
    /// The weights in `path`; the shapes must fit this engine's observation and card table.
    pub fn load(path: &Path) -> Result<Net, String> {
        let t = Tensors::read(path)?;
        let d: usize = t.meta("d").ok_or("no d in the metadata")?;
        let layers: usize = t.meta("layers").ok_or("no layers in the metadata")?;
        let heads: usize = t.meta("heads").ok_or("no heads in the metadata")?;
        let n_cards = hsbg_engine::cards::db().len() + 1;
        let hidden = 8 * d / 3;
        let blocks = (0..layers)
            .map(|i| {
                let p = format!("blocks.{i}");
                Ok(Block {
                    n1: t.get(&format!("{p}.n1.weight"), &[d])?,
                    qkv: t.lin(&format!("{p}.qkv"), 3 * d, d, false)?,
                    qn: t.get(&format!("{p}.qn.weight"), &[d / heads])?,
                    kn: t.get(&format!("{p}.kn.weight"), &[d / heads])?,
                    out: t.lin(&format!("{p}.out"), d, d, false)?,
                    n2: t.get(&format!("{p}.n2.weight"), &[d])?,
                    up: t.lin(&format!("{p}.up"), 2 * hidden, d, false)?,
                    down: t.lin(&format!("{p}.down"), d, hidden, false)?,
                })
            })
            .collect::<Result<Vec<_>, String>>()?;
        Ok(Net {
            d,
            heads,
            card: t.get("card.weight", &[n_cards, d]).map_err(|e| format!("{e} (another card table: the network was trained on another engine)"))?,
            n_cards,
            glob: t.lin("glob", d, G_IN, true)?,
            minion: t.lin("minion", d, MINION_F, true)?,
            item: t.lin("item", d, ITEM_F, true)?,
            opp: t.lin("opp", d, OPP_F, true)?,
            goal: t.lin("goal", d, GOAL_G, true)?,
            goal_card: t.lin("goal_card", d, d, false)?,
            gift: t.lin("gift", d, d, false)?,
            more: t.lin("more", d, d, false)?,
            grown: t.lin("grown", d, GROWN_F, false)?,
            tally: t.lin("tally", d, TALLY_F, false)?,
            seen: t.get("seen", &[d])?,
            theirs: t.lin("theirs", d, THEIRS_F, false)?,
            worth: t.get("worth", &[d])?,
            copies: t.get("copies", &[d])?,
            ob1: t.lin("opp_board.0", d, MINION_F, true)?,
            ob2: t.lin("opp_board.2", d, d, true)?,
            slot: t.get("slot", &[N_TOKENS, d])?,
            blocks,
            norm: t.get("norm.weight", &[d])?,
            fixed: t.lin("fixed", 8, d, true)?,
            buy: t.lin("buy", 1, d, true)?,
            board_act: t.lin("board_act", 2, d, true)?,
            choose: t.lin("choose", 1, d, true)?,
            play: t.lin("play", 8, d, true)?,
            mag_h: t.lin("mag_h", d, d, false)?,
            mag_b: t.lin("mag_b", d, d, false)?,
            value1: t.lin("value.0", d, d, true)?,
            value2: t.lin("value.2", 8, d, true)?,
        })
    }

    /// Adds card c's embedding. Row 0 ("no card") is added too: it is not zero in a network whose
    /// card table was initialised under a text prior (model.py), and PyTorch adds it.
    fn emb(&self, c: i32, out: &mut [f32]) {
        let c = c.max(0) as usize;
        if c < self.n_cards {
            for (o, v) in out.iter_mut().zip(&self.card[c * self.d..(c + 1) * self.d]) {
                *o += v;
            }
        }
    }

    /// Which tokens to compute, and which of them other tokens attend to.
    fn tokens(x: &Input, policy: bool) -> (Vec<usize>, Vec<bool>) {
        let c = x.cards;
        let keep = |t: usize| match t {
            0 | 1 => true,
            _ if t < T_OPP => c[C_BOARD + t - T_BOARD] > 0,
            _ => c[C_OPP + t - T_OPP] > 0,
        };
        let mut need = [false; N_TOKENS];
        if policy {
            match x.legal {
                None => need = [true; N_TOKENS],
                Some(m) => {
                    need[0] = true;
                    for (a, _) in m.iter().enumerate().filter(|(_, l)| **l) {
                        match a {
                            _ if a < A_BUY => {}
                            _ if a < A_SELL => need[T_SHOP + a - A_BUY] = true,
                            _ if a < A_CHOOSE => need[T_BOARD + (a - A_SELL) % N_BOARD] = true,
                            _ if a < A_PLAY => need[T_CHOICE + a - A_CHOOSE] = true,
                            _ if a < A_MAGNETIZE => need[T_HAND + (a - A_PLAY) / 8] = true,
                            _ if a < A_MAGNETIZE + N_HAND * N_BOARD => {
                                need[T_HAND + (a - A_MAGNETIZE) / N_BOARD] = true;
                                need[T_BOARD + (a - A_MAGNETIZE) % N_BOARD] = true;
                            }
                            _ => {}
                        }
                    }
                }
            }
        }
        let toks: Vec<usize> = (0..N_TOKENS).filter(|&t| keep(t) || need[t]).collect();
        let keeps = toks.iter().map(|&t| keep(t)).collect();
        (toks, keeps)
    }

    /// The input embeddings of every computed token (rows of `h`, `start[s]` the first row of
    /// observation s), one matrix product per kind of token.
    fn embed(&self, xs: &[Input], toks: &[Vec<usize>], start: &[usize], h: &mut [f32]) {
        let d = self.d;
        #[derive(Default)]
        struct Group {
            x: Vec<f32>,
            rows: Vec<usize>,
        }
        impl Group {
            fn add(&mut self, f: &[f32], r: usize) {
                self.x.extend(f.iter().map(|v| symlog(*v)));
                self.rows.push(r);
            }
        }
        let (mut goal, mut goal_cards) = (Group::default(), vec![]);
        let (mut grown, mut tally, mut theirs) = <(Group, Group, Group)>::default();
        let (mut glob, mut minion, mut item, mut opp, mut ob) = <(Group, Group, Group, Group, Group)>::default();
        let mut ob_cards = vec![];
        let (mut gifts, mut gifted) = (vec![], vec![]);
        let (mut more, mut with_more) = (vec![], vec![]);
        for (s, x) in xs.iter().enumerate() {
            let (f, c) = (x.floats, x.cards);
            for (i, &t) in toks[s].iter().enumerate() {
                let r = start[s] + i;
                let row = &mut h[r * d..(r + 1) * d];
                row.copy_from_slice(&self.slot[t * d..(t + 1) * d]);
                if (T_BOARD..T_OPP).contains(&t) {
                    for (at, add) in [(F_WORTH, &self.worth), (F_COPIES, &self.copies)] {
                        let w = symlog(f[at + t - T_BOARD]);
                        if w != 0.0 {
                            row.iter_mut().zip(add).for_each(|(a, b)| *a += w * b);
                        }
                    }
                    let now = &f[F_GROWN + (t - T_BOARD) * GROWN_F..][..GROWN_F];
                    if now.iter().any(|&v| v != 0.0) {
                        grown.add(now, r);
                    }
                    let attached = |on: &[i32], to: &mut Vec<f32>, rows: &mut Vec<usize>| {
                        if on.iter().any(|&k| k > 0) {
                            let mut sum = vec![0.0; d];
                            on.iter().filter(|&&k| k > 0).for_each(|&k| self.emb(k, &mut sum));
                            to.extend(sum);
                            rows.push(r);
                        }
                    };
                    attached(&c[C_GIFT + (t - T_BOARD) * N_GIFT..][..N_GIFT], &mut gifts, &mut gifted);
                    if t < T_HAND {
                        attached(&c[C_MORE + (t - T_BOARD) * N_MORE..][..N_MORE], &mut more, &mut with_more);
                    }
                }
                match t {
                    0 => {
                        glob.add(&f[..G_IN], r);
                        goal.add(&f[F_GOAL..F_GOAL + GOAL_G], r);
                        tally.add(&f[F_TALLY..F_TALLY + TALLY_F], r);
                        let mut sum = vec![0.0; d];
                        c[C_GOAL..C_GOAL + GOAL_C].iter().filter(|&&k| k > 0).for_each(|&k| self.emb(k, &mut sum));
                        goal_cards.extend(sum);
                        c[..C_PLAYER].iter().for_each(|&k| self.emb(k, row));
                    }
                    1 => c[C_OWNED..C_BOARD].iter().chain(&c[C_TRINKETS..C_OPP]).for_each(|&k| self.emb(k, row)),
                    _ if t < T_HAND => {
                        let j = t - T_BOARD;
                        minion.add(&f[F_BOARD + j * MINION_F..][..MINION_F], r);
                        self.emb(c[C_BOARD + j], row);
                    }
                    _ if t < T_OPP => {
                        let (fo, co) = match t {
                            _ if t < T_SHOP => (F_HAND + (t - T_HAND) * ITEM_F, C_HAND + t - T_HAND),
                            _ if t < T_CHOICE => (F_SHOP + (t - T_SHOP) * ITEM_F, C_SHOP + t - T_SHOP),
                            _ => (F_CHOICE + (t - T_CHOICE) * ITEM_F, C_CHOICE + t - T_CHOICE),
                        };
                        item.add(&f[fo..fo + ITEM_F], r);
                        self.emb(c[co], row);
                    }
                    _ => {
                        let i = t - T_OPP;
                        opp.add(&f[F_OPP + i * OPP_F..][..OPP_F], r);
                        self.emb(c[C_OPP + i], row);
                        let ago = symlog(f[F_SEEN + i]);
                        row.iter_mut().zip(&self.seen).for_each(|(a, b)| *a += ago * b);
                        theirs.add(&f[F_THEIRS + i * THEIRS_F..][..THEIRS_F], r);
                        // Its last seen board, pooled: (MLP(minion) + card) summed over the minions there, / 7.
                        for j in 0..N_BOARD {
                            let k = c[C_OPP_BOARD + i * N_BOARD + j];
                            if k > 0 {
                                ob.add(&f[F_OPP_BOARD + (i * N_BOARD + j) * MINION_F..][..MINION_F], r);
                                ob_cards.push(k);
                            }
                        }
                    }
                }
            }
        }
        for (lin, cards, rows) in [(&self.goal_card, &goal_cards, &goal.rows), (&self.gift, &gifts, &gifted), (&self.more, &more, &with_more)] {
            let y = lin.rows(cards, rows.len());
            for (k, &r) in rows.iter().enumerate() {
                h[r * d..(r + 1) * d].iter_mut().zip(&y[k * d..(k + 1) * d]).for_each(|(a, b)| *a += b);
            }
        }
        for (g, lin) in [(&goal, &self.goal), (&grown, &self.grown), (&tally, &self.tally), (&theirs, &self.theirs), (&glob, &self.glob), (&minion, &self.minion), (&item, &self.item), (&opp, &self.opp)] {
            let y = lin.rows(&g.x, g.rows.len());
            for (k, &r) in g.rows.iter().enumerate() {
                h[r * d..(r + 1) * d].iter_mut().zip(&y[k * d..(k + 1) * d]).for_each(|(a, b)| *a += b);
            }
        }
        let mut hid = self.ob1.rows(&ob.x, ob.rows.len());
        hid.iter_mut().for_each(|v| *v = silu(*v));
        let mut y = self.ob2.rows(&hid, ob.rows.len());
        for (k, &r) in ob.rows.iter().enumerate() {
            let yk = &mut y[k * d..(k + 1) * d];
            self.emb(ob_cards[k], yk);
            h[r * d..(r + 1) * d].iter_mut().zip(yk.iter()).for_each(|(a, b)| *a += b / 7.0);
        }
    }

    /// Evaluates observations together, split between `threads`: those of one thread share each matrix product.
    pub fn forward(&self, xs: &[Input], policy: bool) -> Vec<Output> {
        let each = xs.len().div_ceil(threads()).max(1);
        std::thread::scope(|sc| {
            let mut parts = xs.chunks(each);
            let first = parts.next().unwrap_or(&[]);
            let others: Vec<_> = parts.map(|part| sc.spawn(move || self.here(part, policy))).collect();
            let mut out = self.here(first, policy);
            others.into_iter().for_each(|h| out.extend(h.join().expect("a thread of the network panicked")));
            out
        })
    }

    /// `forward`, on this thread alone.
    pub fn here(&self, xs: &[Input], policy: bool) -> Vec<Output> {
        // SAFETY: AVX2 says the CPU has what the function is compiled for.
        if *AVX2 { unsafe { self.here_avx2(xs, policy) } } else { self.pass(xs, policy) }
    }

    /// `pass`, its loops compiled for AVX2.
    #[target_feature(enable = "avx2,fma")]
    fn here_avx2(&self, xs: &[Input], policy: bool) -> Vec<Output> {
        self.pass(xs, policy)
    }

    #[inline(always)]
    fn pass(&self, xs: &[Input], policy: bool) -> Vec<Output> {
        let (d, heads) = (self.d, self.heads);
        let dh = d / heads;
        let scale = 1.0 / (dh as f32).sqrt();
        let mut toks = vec![];
        let mut keeps = vec![];
        let mut start = vec![0usize];
        for x in xs {
            debug_assert!(x.floats.len() == NET_FLOATS && x.cards.len() == NET_CARDS);
            let (t, k) = Net::tokens(x, policy);
            start.push(start.last().unwrap() + t.len());
            toks.push(t);
            keeps.push(k);
        }
        let rows = *start.last().unwrap();
        let mut h = vec![0.0f32; rows * d];
        self.embed(xs, &toks, &start, &mut h);
        let hidden = self.blocks.first().map_or(0, |b| b.down.inp);
        let mut hn = vec![0.0f32; rows * d];
        let mut qkv = vec![0.0f32; rows * 3 * d];
        let mut att = vec![0.0f32; rows * d];
        let mut up = vec![0.0f32; rows * 2 * hidden];
        let mut gate = vec![0.0f32; rows * hidden];
        let mut scores = vec![0.0f32; N_TOKENS];
        let n_blocks = self.blocks.len();
        for (bi, b) in self.blocks.iter().enumerate() {
            rmsnorm(&h, &b.n1, &mut hn);
            b.qkv.apply(&hn, rows, &mut qkv, false);
            for r in 0..rows {
                let row = &mut qkv[r * 3 * d..(r + 1) * 3 * d];
                for hd in 0..heads {
                    rmsnorm_inplace(&mut row[hd * dh..(hd + 1) * dh], &b.qn);
                    rmsnorm_inplace(&mut row[d + hd * dh..d + (hd + 1) * dh], &b.kn);
                }
            }
            // Only the player token is read off the last block when no policy is wanted.
            let last_only = !policy && bi + 1 == n_blocks;
            for s in 0..xs.len() {
                let n = toks[s].len();
                let queries = if last_only { 1 } else { n };
                for hd in 0..heads {
                    for i in 0..queries {
                        let qi = (start[s] + i) * 3 * d + hd * dh;
                        let mut mx = f32::NEG_INFINITY;
                        for j in 0..n {
                            if !keeps[s][j] {
                                continue;
                            }
                            let kj = (start[s] + j) * 3 * d + d + hd * dh;
                            let sc = dot(&qkv[qi..qi + dh], &qkv[kj..kj + dh]) * scale;
                            scores[j] = sc;
                            mx = mx.max(sc);
                        }
                        let mut z = 0.0;
                        for j in 0..n {
                            if keeps[s][j] {
                                scores[j] = exp(scores[j] - mx);
                                z += scores[j];
                            }
                        }
                        let o = (start[s] + i) * d + hd * dh;
                        att[o..o + dh].fill(0.0);
                        for j in 0..n {
                            if keeps[s][j] {
                                let p = scores[j] / z;
                                let vj = (start[s] + j) * 3 * d + 2 * d + hd * dh;
                                for (a, v) in att[o..o + dh].iter_mut().zip(&qkv[vj..vj + dh]) {
                                    *a += p * v;
                                }
                            }
                        }
                    }
                }
            }
            if last_only {
                // The player token of each observation: its row only.
                let mut g = vec![0.0f32; xs.len() * d];
                let mut a = vec![0.0f32; xs.len() * d];
                for s in 0..xs.len() {
                    g[s * d..(s + 1) * d].copy_from_slice(&h[start[s] * d..(start[s] + 1) * d]);
                    a[s * d..(s + 1) * d].copy_from_slice(&att[start[s] * d..(start[s] + 1) * d]);
                }
                b.out.apply(&a, xs.len(), &mut g, true);
                self.mlp(b, &mut g, xs.len(), hidden);
                for s in 0..xs.len() {
                    h[start[s] * d..(start[s] + 1) * d].copy_from_slice(&g[s * d..(s + 1) * d]);
                }
            } else {
                b.out.apply(&att, rows, &mut h, true);
                rmsnorm(&h, &b.n2, &mut hn);
                b.up.apply(&hn, rows, &mut up, false);
                swiglu(&up, &mut gate, hidden);
                b.down.apply(&gate, rows, &mut h, true);
            }
        }
        let mut out = Vec::with_capacity(xs.len());
        let mut g = vec![0.0f32; xs.len() * d];
        for s in 0..xs.len() {
            rmsnorm(&h[start[s] * d..(start[s] + 1) * d], &self.norm, &mut g[s * d..(s + 1) * d]);
        }
        let mut v = self.value1.rows(&g, xs.len());
        v.iter_mut().for_each(|x| *x = silu(*x));
        let v = self.value2.rows(&v, xs.len());
        for s in 0..xs.len() {
            let lg = &v[s * 8..(s + 1) * 8];
            let mx = lg.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
            let mut places = [0.0f32; 8];
            let mut z = 0.0;
            for (p, l) in places.iter_mut().zip(lg) {
                *p = exp(l - mx);
                z += *p;
            }
            places.iter_mut().for_each(|p| *p /= z);
            let value = places.iter().enumerate().map(|(k, p)| p * utility(k)).sum();
            let logits = if policy { self.policy(&h[start[s] * d..start[s + 1] * d], &toks[s]) } else { vec![] };
            out.push(Output { logits, value, places });
        }
        out
    }

    #[inline(always)]
    fn mlp(&self, b: &Block, x: &mut [f32], rows: usize, hidden: usize) {
        let mut hn = vec![0.0f32; rows * self.d];
        rmsnorm(x, &b.n2, &mut hn);
        let up = b.up.rows(&hn, rows);
        let mut gate = vec![0.0f32; rows * hidden];
        swiglu(&up, &mut gate, hidden);
        b.down.apply(&gate, rows, x, true);
    }

    /// The policy logits from one observation's final rows (`toks`: their tokens).
    fn policy(&self, h: &[f32], toks: &[usize]) -> Vec<f32> {
        let d = self.d;
        let mut hn = vec![0.0f32; h.len()];
        rmsnorm(h, &self.norm, &mut hn);
        let row = |t: usize| toks.iter().position(|&x| x == t).map(|i| &hn[i * d..(i + 1) * d]);
        let mut lg = vec![0.0f32; N_ACTIONS];
        let one = |l: &Lin, x: &[f32]| l.rows(x, 1);
        lg[..8].copy_from_slice(&one(&self.fixed, row(0).unwrap()));
        for i in 0..N_SHOP {
            if let Some(x) = row(T_SHOP + i) {
                lg[A_BUY + i] = one(&self.buy, x)[0];
            }
        }
        let mut mb = vec![None; N_BOARD];
        for j in 0..N_BOARD {
            if let Some(x) = row(T_BOARD + j) {
                let ba = one(&self.board_act, x);
                lg[A_SELL + j] = ba[0];
                lg[A_SELL + N_BOARD + j] = ba[1];
                mb[j] = Some(one(&self.mag_b, x));
            }
        }
        for i in 0..N_CHOICE {
            if let Some(x) = row(T_CHOICE + i) {
                lg[A_CHOOSE + i] = one(&self.choose, x)[0];
            }
        }
        let norm = (d as f32).sqrt();
        for hh in 0..N_HAND {
            if let Some(x) = row(T_HAND + hh) {
                lg[A_PLAY + hh * 8..A_PLAY + hh * 8 + 8].copy_from_slice(&one(&self.play, x));
                let mh = one(&self.mag_h, x);
                for (j, b) in mb.iter().enumerate() {
                    if let Some(b) = b {
                        lg[A_MAGNETIZE + hh * N_BOARD + j] = mh.iter().zip(b).map(|(a, b)| a * b).sum::<f32>() / norm;
                    }
                }
            }
        }
        lg
    }
}
