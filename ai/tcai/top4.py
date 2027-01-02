"""Top4Bench: how well a player of the recruit phase does, on six tracks and in a ladder. None tells it what to build.

  python -m tcai.top4 NAME=NET ... [--human SET]        NET: a checkpoint, or a folder from Hugging Face (tcai.hub)

SET is a test set, by default the newest here; that of the leaderboard is public (huggingface.co/datasets/TavernCompass/Top4Bench).
Every game played is kept in runs/top4/<the day of SET>, so that it goes on where it stopped, and a new network only plays its own;
board.json there is the table of all of them. Two baselines play too: `random` picks any legal action, `scriptbot` is the engine's scripted bot.

Tracks: seat 0 against seven seats that follow the boards of real players whose games are kept out of
training, 2 x 2048 lobbies, the same for everybody.
  standard   opponents as strong as people meet
  elite      stronger ones
  takeover   goes on from a real player's board of turn 5 to 10
  newpatch   half of all cards, others in every game, show no number: only their stats and what is written on them
  barehand   the network alone, without what a program adds to its choices: whom to buff, or when to go up and save
  offmeta    the lobbies of `standard` and `elite` that lack the tribe it plays most

A network plays with what it learnt to play with: what its checkpoint or config.json has under `tactics` is added to lobbies.TACTICS
(Lodestar-1, 1.1 and Lodestar-2-7M had lobbies.SCAFFOLD), but on `barehand` and in the ladder, where all are treated alike.

Points: 100 for always first, 0 for always last; the index is the mean of the six. The ladder: every two share 512 lobbies, four
seats each; Elo by who outlasts whom (Bradley-Terry), the scripted bot at 1000.

Only scores of one test set compare, so each says which it is of.
"""
import argparse
import json
import time
from collections import Counter
from itertools import combinations
from pathlib import Path

import numpy as np
import torch

import tcarena
from .exam import Exams, main_tribe
from .export import read
from .lobbies import LIVE_RULES, TACTICS, test_set
from .model import net_of
from .play import finish, player

PLAYED = {"standard": ("fair", 0.0), "elite": ("hard", 0.0), "takeover": ("start", 0.0), "newpatch": ("fair", 0.5), "barehand": ("fair", 0.0)}
TRACKS = (*PLAYED, "offmeta")
SEEDS, GAMES, DUELS, THREADS = (540, 541), 2048, 512, 14
FACTS = dict(TACTICS)


class Chance(torch.nn.Module):
    """Any legal action, each as likely."""

    def __init__(self, actions):
        super().__init__()
        self.actions = actions

    def forward(self, floats, cards, tokens):
        return torch.rand(len(floats), self.actions, device=floats.device), torch.full((len(floats), 8), 0.125, device=floats.device)


def load(path, L, text):
    """The network, and what a program adds to its choices."""
    if path.is_dir():
        sd, args = read(path / "model.safetensors")[0], json.loads((path / "config.json").read_text()).get("training", {})
    else:
        state = torch.load(path, map_location="cpu", weights_only=True)
        sd, args = state.get("net", state), state.get("args", {})
    return net_of(sd, L, text).cuda().eval(), args.get("tactics", {})


def play(who, human, out):
    """Every game of `who` ({name: path, None for chance, "bot"}) that OUT lacks."""
    L, text = tcarena.layout(), np.load("runs/cardtext.npy")
    exams, held = Exams(human), {}
    some = next(p for p in who.values() if isinstance(p, Path))  # who plays by no network still needs one's shape to be asked by

    def of(name):
        if name not in held:
            net, adds = load(who[name] if isinstance(who[name], Path) else some, L, text)
            held[name] = (net, player(net), {**FACTS, **adds}) if isinstance(who[name], Path) else (net, Chance(L["N_ACTIONS"]), {})
        return held[name]

    def sit(arena, league, net, fns):
        with torch.inference_mode():
            return finish([(arena, league)], net, fns, L)[0]

    for name in who:
        for track, (kind, strange) in PLAYED.items():
            f = out / f"{name}.{track}.json"
            if f.exists():
                continue
            t, (net, fn, adds) = time.time(), of(name)
            TACTICS.clear()
            TACTICS.update({} if track == "barehand" else adds)
            exams.strange = strange
            row = {"places": [], "tribes": [], "mains": []}
            for seed in SEEDS:
                a = exams.arena(kind, GAMES, seed, THREADS)
                if who[name] == "bot":
                    a.set_bots([0])
                places, marks, about = sit(a, 0, net, (fn, None))
                row["places"] += places[:, 0].tolist()
                row["tribes"] += [list(x[0]) for x in about]
                row["mains"] += [main_tribe(g[-1][0][1]) if g else None for g in marks]
            f.write_text(json.dumps(row))
            print(f"{name:20} {track:10} place {np.mean(row['places']):.3f} {time.time() - t:.0f} s", flush=True)
        held.clear()
        torch.cuda.empty_cache()
    TACTICS.clear()
    TACTICS.update(FACTS)
    for pair in combinations([n for n in who if who[n] is not None], 2):
        a, b = sorted(pair, key=lambda n: (who[n] == "bot", n))  # the bot sits on the seats of the second
        f = out / f"duel.{a}.{b}.json"
        if f.exists() or (out / f"duel.{b}.{a}.json").exists():
            continue
        t, ((net, first, _), (_, second, _)) = time.time(), (of(a), of(b))
        arena = tcarena.Arena(DUELS, 777, LIVE_RULES, once=True, threads=THREADS)
        arena.set_tactics(**TACTICS)
        if who[b] == "bot":
            arena.set_bots([4, 5, 6, 7])
        places = sit(arena, DUELS, net, (first, second))[0]
        f.write_text(json.dumps({"a": a, "b": b, "places": places.tolist()}))
        print(f"{a} v {b}: {places[:, :4].mean():.2f} v {places[:, 4:].mean():.2f} {time.time() - t:.0f} s", flush=True)


def scored(places):
    p = np.asarray(places, float)
    points = 100 * (8 - p) / 7
    return {"points": points.mean(), "se": points.std() / len(p) ** 0.5, "place": p.mean(), "first": (p == 1).mean(), "top4": (p <= 4).mean(), "games": len(p)}


def ladder(duels, rng=None):
    """{name: Elo}: a lobby counts as one game, won by the share of the 16 pairs of seats in which the one outlasts the other."""
    who = sorted({d[k] for d in duels for k in "ab"})
    wins = np.zeros((len(who), len(who)))
    for d in duels:
        p = np.array(d["places"])
        p = p[rng.integers(len(p), size=len(p))] if rng else p
        w, i, j = (p[:, :4, None] < p[:, None, 4:]).mean(), who.index(d["a"]), who.index(d["b"])
        wins[i, j], wins[j, i] = w * len(p) + 0.5, (1 - w) * len(p) + 0.5  # half a game each way: nobody is infinitely better
    games, s = wins + wins.T, np.ones(len(who))
    for _ in range(3000):
        s = wins.sum(1) / (games / (s[:, None] + s[None])).sum(1)
        s /= s.mean()
    elo = 400 * np.log10(s)
    return dict(zip(who, elo - elo[who.index("scriptbot")] + 1000))


def board(out):
    """The table of all that are in OUT, which is called after the test set."""
    table = {}
    for f in sorted(out.glob("*.standard.json")):
        name = f.name.removesuffix(".standard.json")
        cells = {t: json.loads((out / f"{name}.{t}.json").read_text()) for t in PLAYED}
        two = [cells["standard"], cells["elite"]]
        there = Counter(t for x in two for tribes in x["tribes"] for t in tribes)
        main = Counter(m for x in two for m in x["mains"] if m)
        own = max(there, key=lambda t: main[t] / there[t])
        tracks = {t: scored(x["places"]) for t, x in cells.items()}
        tracks["offmeta"] = scored([p for x in two for p, tribes in zip(x["places"], x["tribes"]) if own not in tribes])
        table[name] = {"set": out.name, "index": float(np.mean([tracks[t]["points"] for t in TRACKS])), "favourite": own, "devotion": main[own] / there[own], "tracks": tracks}
    duels = [json.loads(f.read_text()) for f in out.glob("duel.*.json")]
    if duels:
        rng = np.random.default_rng(1)
        elo, drawn = ladder(duels), [ladder(duels, rng) for _ in range(100)]
        for name, e in elo.items():
            table[name] |= {"elo": round(e), "elo_se": round(float(np.std([d[name] for d in drawn])))}
    (out / "board.json").write_text(json.dumps(table, indent=1, default=float))
    return table


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("nets", nargs="*", help="NAME=NET")
    ap.add_argument("--human", type=Path, default=test_set())
    args = ap.parse_args()
    out = Path("runs/top4") / json.loads((args.human / "about.json").read_text())["frozen"]
    out.mkdir(parents=True, exist_ok=True)
    if args.nets:
        play({"random": None, "scriptbot": "bot"} | {n: Path(p) for n, p in (x.split("=", 1) for x in args.nets)}, str(args.human), out)
    for name, x in sorted(board(out).items(), key=lambda z: -z[1]["index"]):
        print(f"{name:20} {x['index']:5.1f}  Elo {x.get('elo', '-')} ± {x.get('elo_se', '-')}  " + " ".join(f"{t} {x['tracks'][t]['points']:.1f}" for t in TRACKS) + f"  {x['favourite']} {x['devotion']:.0%}")


if __name__ == "__main__":
    main()
