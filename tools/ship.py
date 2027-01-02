#!/usr/bin/env python3
"""What leaves this computer, one command each. Every check comes first; then one step that happens whole or not at all;
then what arrived is looked at as a stranger sees it. A command that failed may simply be given again.

  tools/ship.py public MESSAGE              what is committed, to the public repository's main, as one commit
  tools/ship.py release                     the same, and a signed release of it, which overlays and nodes update to (tools/release.py); its page is
                                            made of the newest section of CHANGELOG.md and CHANGELOG.en.md
  tools/ship.py notes VERSION...            the pages of versions that are out, once more from the changelogs
  tools/ship.py net FOLDER REPO VERSION     a network as tcai.hub `give` lays it out, to Hugging Face, under a tag that never moves
  tools/ship.py data FOLDER REPO VERSION    a dataset, likewise: a test set that is no longer in use (tcai.testset)
      --dry-run                             the checks alone

`master` itself is never pushed: its history names machines and networks. The public branch has one commit for each time this ran,
and those of others' pull requests. Nothing goes out that holds a private word (`private`), wherever it stands.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

REPO = "lihan3238/TavernCompass"
WHO = {"NAME": "lihan3238", "EMAIL": "140466644+lihan3238@users.noreply.github.com"}
HUB = "TavernCompass"  # on Hugging Face
TITLE = 100  # characters of a public commit's message: the rest is for the changelog
SECRET = r"BEGIN [A-Z ]*PRIVATE KEY|\b(hf|ghp|gho)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"


def git(*args: str, **kw) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True, **kw).stdout.strip()


def private() -> re.Pattern:
    """What only we know: the machines of ~/.ssh/config, this home folder, our own mail address, and the addresses and proxies in
    AGENTS.local.md and local/. Read where they stand, so that no list of them has to be kept, or could be published."""
    words = {str(Path.home()), git("config", "user.email")}
    ssh = Path.home() / ".ssh/config"
    if ssh.is_file():
        hosts = [h for line in re.findall(r"(?im)^\s*Host\s+(.+)$", ssh.read_text()) for h in line.split()]
        words.update(h for h in hosts if len(h) > 3 and not re.search(r"[*?!]|github|gitlab|huggingface", h))
    for notes in (ROOT / "AGENTS.local.md", *(ROOT / "local").glob("*.md")):
        text = notes.read_text(encoding="utf-8") if notes.is_file() else ""
        words.update(x for x in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text) if not x.startswith(("127.", "0.")))
        words.update(re.findall(r"127\.0\.0\.1:1\d{4}\b", text))
    return re.compile("|".join([*(rf"(?<![\w-]){re.escape(w)}(?![\w-])" for w in sorted(words)), SECRET]))


def refuse_private(files: dict[str, bytes]) -> None:
    """Raises if one of these files holds a private word. The word is not printed: the screen may be shared too."""
    look, found = private(), []
    for name, data in files.items():
        if b"\0" in data[:4096] and not name.endswith(".safetensors"):
            continue
        text = data[:1 << 20 if name.endswith(".safetensors") else None].decode("utf-8", "replace")
        found += [f"{name}:{text.count(chr(10), 0, m.start()) + 1}" for m in look.finditer(text)]
    if found:
        raise SystemExit("private words, nothing was sent:\n  " + "\n  ".join(found[:20]))


def tree_files() -> dict[str, bytes]:
    names = git("ls-tree", "-r", "-z", "--name-only", "HEAD").split("\0")
    ask = "".join(f"HEAD:{n}\n" for n in names if n)
    out = subprocess.run(["git", "cat-file", "--batch"], cwd=ROOT, check=True, input=ask.encode(), stdout=subprocess.PIPE).stdout
    files, at = {}, 0
    for n in filter(None, names):
        end = out.index(b"\n", at)
        size = int(out[at:end].rsplit(b" ", 1)[1])
        files[n], at = out[end + 1:end + 1 + size], end + size + 2
    return files


def ready() -> str:
    """The public branch as it is there, once all is well with what is to go on top of it."""
    if git("status", "--porcelain"):
        raise SystemExit("what is not committed would not go along: commit it first")
    git("fetch", "-q", "origin", "main")
    there = git("rev-parse", "origin/main")
    ours = set(git("log", "--format=%T", "HEAD").split())
    since = next((c for c, t in (x.split() for x in git("log", "--format=%H %T", "origin/main").splitlines()) if t in ours), None)
    if since is None:
        raise SystemExit("no commit of the public main is a state of this branch: is this the right one?")
    lost = [x[2:] for x in git("cherry", "HEAD", there, since).splitlines() if x[0] == "+"]
    if lost:
        raise SystemExit("merged there and not here, it would be undone. First: git cherry-pick " + " ".join(lost))
    refuse_private(tree_files())
    if git("rev-parse", there + "^{tree}") != git("rev-parse", "HEAD^{tree}") \
            and subprocess.run([ROOT / "tools/check.sh", there], cwd=ROOT).returncode:
        raise SystemExit("the checks failed, nothing was sent")
    return there


def push(there: str, message: str) -> str:
    """The commit that main is at then."""
    if git("rev-parse", there + "^{tree}") == git("rev-parse", "HEAD^{tree}"):
        print("the public repository has all of it already")
        new = there
    else:
        who = {f"GIT_{x}_{k}": v for x in ("AUTHOR", "COMMITTER") for k, v in WHO.items()}
        new = git("commit-tree", "HEAD^{tree}", "-p", there, "-m", message, env={**os.environ, **who})
        git("push", "-q", f"--force-with-lease=main:{there}", "origin", f"{new}:refs/heads/main")
        print(f"pushed: https://github.com/{REPO}/commit/{new[:12]}")
    git("update-ref", "refs/heads/public", new)
    return new


LOGS = {"CHANGELOG.md": "下一版", "CHANGELOG.en.md": "Next"}  # Chinese first; what heads the section of a version that is not out yet


def changes() -> dict[str, list[tuple[str, str]]]:
    """Every version in the changelogs, newest first ("": the one to come): its title and what it says, in Chinese and in English."""
    got = []
    for name, to_come in LOGS.items():
        text = (ROOT / name).read_text(encoding="utf-8")
        got.append({"" if m[1] == to_come else m[1]: (m[2].strip(), m[3].strip())
                    for m in re.finditer(rf"^## ({to_come}|\d{{8}}\.\d{{4}})(?:：|: )([^\n]+)\n(.*?)(?=^## |\Z)", text, re.M | re.S)})
    zh, en = got
    shape = lambda body: re.findall(r"(?m)^(- |### |\||!\[)", body)  # noqa: E731
    apart = [v or "the next one" for v in {**zh, **en} if v not in zh or v not in en or not zh[v][1] or shape(zh[v][1]) != shape(en[v][1])]
    if apart or list(zh) != list(en):
        raise SystemExit(f"{' and '.join(LOGS)} do not say the same, or nothing, of: {', '.join(apart) or 'the order of the versions'}")
    return {v: [zh[v], en[v]] for v in zh}


def title(version: str, said: list[tuple[str, str]]) -> str:
    return " · ".join([version, *(t for t, _ in said)])


def page(version: str, said: list[tuple[str, str]], before: str | None, files: list[str]) -> str:
    """A release's page: what is new, which of its files is for whom, and all that changed in the code since `before`."""
    at = f"https://github.com/{REPO}"
    zh, en = (re.sub(r"\]\((?!https?:|#)", f"]({at}/blob/v{version}/", re.sub(r"(!\[[^\]]*\]\()(?!https?:)", rf"\1{at}/raw/v{version}/", body)) for _, body in said)
    rows = [f"| {who} | [{name}]({at}/releases/download/v{version}/{name}) |" for who, name in
            (("Windows 10 / 11", f"TavernCompass-{version}.zip"), ("Mac（M 系列 · Apple silicon）", f"TavernCompass-{version}-mac.zip")) if name in files]
    return "\n\n".join([
        f"<details>\n<summary><b>English</b></summary>\n\n{en}\n\n</details>", zh, "### 下载 · Download",
        "\n".join(["| 系统 · System | 新装 · New install |", "| --- | --- |", *rows]),
        "已经装了的会自动更新，不用下载。· Installed overlays update by themselves.",
        "<sub>" + (f"[全部代码改动 · All changes in the code]({at}/compare/v{before}...v{version}) · " if before else "")
        + "其余文件供自动更新和社区站使用，`latest.json` 有签名，写着每个包的 SHA-256。· The other files are for updates and community sites; `latest.json` is signed and holds the SHA-256 of each.</sub>"]) + "\n"


def released() -> dict[str, list[str]]:
    """The versions that are out, newest first, and the files of each."""
    out = subprocess.run(["gh", "api", f"repos/{REPO}/releases?per_page=100"], check=True, stdout=subprocess.PIPE, text=True).stdout
    return {r["tag_name"][1:]: [a["name"] for a in r["assets"]] for r in json.loads(out) if not r["draft"]}


def release(dry: bool) -> None:
    import time

    import release as builder
    from taverncompass import update
    out, said = released(), changes()
    top = next(iter(said))
    if top in out:
        raise SystemExit("the changelogs have nothing new: write a section " + " and ".join(f"`## {t}`" for t in LOGS.values()))
    there, version = ready(), top or time.strftime("%Y%m%d.%H%M", time.gmtime())
    if not top and not dry:  # the version is written into the changelogs; one that failed after this is taken up again
        for name, to_come in LOGS.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            (ROOT / name).write_text(re.sub(rf"(?m)^## {to_come}(?=：|: )", f"## {version}", text, count=1), encoding="utf-8")
        git("commit", "-q", "-m", f"Release {version}", "--", *LOGS)
    with tempfile.TemporaryDirectory() as d:
        files = builder.build(Path(d), version=version)[1]
        text = page(version, said[top], next(iter(out), None), [f.name for f in files])
        if dry:
            print(f"\n{title(version, said[top])}\n\n{text}")
            return
        at = push(there, title(version, said[top][1:]))
        # gh sends the files to a draft and shows it to others only once they are all there
        subprocess.run(["gh", "release", "create", "v" + version, *map(str, files), "-R", REPO, "--target", at, "--title", title(version, said[top]), "--notes", text], check=True)
    with urllib.request.urlopen(f"https://github.com/{REPO}/releases/download/v{version}/latest.json", timeout=60) as r:
        got = update.manifest_body(json.loads(r.read()))
    if got["version"] != version:
        raise SystemExit(f"published, but what is there says {got['version']}: look at the page")
    print(f"released {version}. A network on trial here is replaced by the update: install it again between two games (tools/remote/deploy.sh)")


def notes(versions: list[str], dry: bool) -> None:
    """The pages of versions that are out, once more from the changelogs."""
    out, said = released(), changes()
    for v in versions:
        before = next((x for x in list(out)[list(out).index(v) + 1:]), None)
        text = page(v, said[v], before, out[v])
        if dry:
            print(f"\n{title(v, said[v])}\n\n{text}")
            continue
        subprocess.run(["gh", "release", "edit", "v" + v, "-R", REPO, "--title", title(v, said[v]), "--notes-file", "-"], input=text, check=True, text=True)


def start(path: Path) -> bytes:
    """What refuse_private looks at: all of a text, the beginning of anything else (weights run to gigabytes)."""
    with path.open("rb") as f:
        head = f.read(1 << 20)
        return head if path.suffix == ".safetensors" or b"\0" in head[:4096] else head + f.read()


def told_to_the_hub(folder: Path, name: str) -> None:
    """The scores of config.json, into the card's metadata: the Hub shows them, finds the model by them, and the leaderboard finds it by its tag."""
    from huggingface_hub import EvalResult, ModelCard
    got = json.loads((folder / "config.json").read_text()).get("top4bench")
    if not got:
        return
    card = ModelCard.load(folder / "README.md")
    values = {"index": got["index"], **{t: v["points"] for t, v in got["tracks"].items()}}
    card.data.model_name = name
    card.data.eval_results = [EvalResult(task_type="reinforcement-learning", task_name="Hearthstone Battlegrounds, recruit phase", dataset_type=f"top4bench-{t}",
                                         dataset_name=f"Top4Bench: {t}", metric_type="points", metric_name="Points (100: always first)", metric_value=x) for t, x in values.items()]
    card.data.tags = sorted({*(card.data.tags or []), "top4bench"})
    card.save(folder / "README.md")


def hub(kind: str, folder: Path, repo: str, version: str, dry: bool) -> None:
    """A folder as the whole of a repository on Hugging Face, in one commit, and a tag on it."""
    try:
        from huggingface_hub import HfApi
    except ImportError:  # only this needs it
        os.execvp("uv", ["uv", "run", "-q", "--isolated", "--managed-python", "--no-project", "--with", "huggingface_hub", "python", *sys.argv])
    files = {str(p.relative_to(folder)): p for p in sorted(folder.rglob("*")) if p.is_file()}
    lacking = {"README.md", "README_zh.md", "LICENSE", *(["config.json"] if kind == "model" else [])} - files.keys()
    if lacking or not any(n.endswith("model.safetensors" if kind == "model" else ".jsonl") for n in files):
        raise SystemExit(f"{folder} lacks {', '.join(sorted(lacking)) or 'the weights or the data'}")
    if kind == "model":
        told_to_the_hub(folder, repo)
    refuse_private({n: start(p) for n, p in files.items()})
    api, anyone, name, its = HfApi(), HfApi(token=False), f"{HUB}/{repo}", {"repo_type": kind}
    if api.repo_exists(name, **its) and version in {t.name for t in api.list_repo_refs(name, **its).tags}:
        raise SystemExit(f"{name} has {version} already, and a tag does not move: take the next number")
    print(f"{len(files)} files, {sum(p.stat().st_size for p in files.values()) / 1e6:.0f} MB, for {name} {version}")
    if dry:
        return
    api.create_repo(name, exist_ok=True, **its)
    api.upload_folder(repo_id=name, folder_path=folder, delete_patterns="*", commit_message=f"{repo} {version}", **its)  # one commit
    api.create_tag(name, tag=version, tag_message=f"{repo} {version}", **its)
    there = {f.rfilename: f for f in anyone.repo_info(name, revision=version, files_metadata=True, **its).siblings}
    wrong = [n for n, p in files.items() if n not in there or there[n].lfs and there[n].lfs.sha256 != hashlib.sha256(p.read_bytes()).hexdigest()]
    if wrong:
        raise SystemExit(f"it went up, but these are not there as they are here: {wrong}")
    print(f"https://huggingface.co/{'datasets/' if kind == 'dataset' else ''}{name}/tree/{version}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("public").add_argument("message", help=f"one line in English, of up to {TITLE} characters: what changed")
    sub.add_parser("release")
    sub.add_parser("notes").add_argument("versions", nargs="+", metavar="20270101.1621")
    for name, repo, version in (("net", "Lodestar-2-18M", "2027-01-02"), ("data", "Top4Bench", "2026-12-30")):
        a = sub.add_parser(name)
        a.add_argument("folder", type=Path)
        a.add_argument("repo", help=repo)
        a.add_argument("version", help=version)
    args = ap.parse_args()
    if args.do in ("net", "data"):
        hub("model" if args.do == "net" else "dataset", args.folder, args.repo, args.version, args.dry_run)
    elif args.do == "release":
        release(args.dry_run)
    elif args.do == "notes":
        notes(args.versions, args.dry_run)
    else:
        if len(args.message) > TITLE or "\n" in args.message:
            raise SystemExit(f"a title of one line and up to {TITLE} characters, please: the rest belongs in the changelog")
        there = ready()
        if not args.dry_run:
            push(there, args.message)


if __name__ == "__main__":
    main()
