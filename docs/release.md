# Releases, automatic updates and starting

Read the first three sections before a release. Read all of it before changing `tools/ship.py`, `tools/release.py`, `tools/runtime.py`, `tools/boot.py`, `tools/macapp.py`, `tools/macboot.py`, `TavernCompass.pyw`, `update.py` or `follow.py`.

## One command each

Every command that sends something out works alike: it checks all there is to check, takes effect in one step that cannot be half done, and then looks at the result as a stranger would. After a failure nothing has changed, and the same command can be run again. Write new ones the same way.

| Command | Checks | The step that takes effect |
| --- | --- | --- |
| `tools/ship.py public "TITLE"` | everything is committed; the title is one line of English of up to 100 characters; no private words; nothing merged from others is washed away; `tools/check.sh` passes | one push: the public `main` gets one commit |
| `tools/ship.py release` | the same; both changelogs agree and have something that is not out yet; the six packages install and the signature holds | the same, then a draft release is turned into a real one: nobody sees it before every package is there |
| `tools/ship.py notes VERSION...` | both changelogs agree | the pages of versions that are out are made again from the changelogs, after a correction there |
| `tools/ship.py net FOLDER REPO VERSION` | no file is missing; no private words; the version is unused | one commit on Hugging Face, then a tag |
| `tools/ship.py data FOLDER REPO VERSION` | the same | the same, to a dataset repository |
| `tools/remote/deploy.sh --restart` | no game is being played; the package has arrived whole in a folder beside | renamed into place, and back again if that fails |

`tools/ship.py --dry-run ...` only checks; for `release` it prints the whole text of the page. **Private words** (names of machines, internal addresses, proxies, the mail address, the home folder) are read at that moment from `~/.ssh/config`, Git's settings, `AGENTS.local.md` and `local/`; the repository holds no list of them.

## Making a release

1. **Write the notes**, in `CHANGELOG.md` under `## 下一版：标题` and in `CHANGELOG.en.md` under `## Next: Title`. The page of the release is made of them; the version, the downloads and the link to all changes are added by the command.
   - **Title**: what this release is for, in a few words, such as "出牌建议更强 · Stronger play advice". Not a number, not "various fixes".
   - **First one or two sentences**: what is different for a player now. Somebody who reads only these has to know whether the release matters to them.
   - **Then points** under `### 新增`, `### 改进`, `### 修复`, `### 还没解决` (`New`, `Improved`, `Fixed`, `Not solved yet`), only those that are needed, the most noticeable first. A point is what the player saw before or sees now, never how it was done or what the code calls it. Who reported or made it is thanked by name, with the number of the issue.
   - **Numbers** only with what they were measured on, before and after side by side, and what they do not show. A known fault that players will run into is said.
   - A picture from `docs/images/`, linked from the root, when the interface changes. Names of cards as the game writes them in each language (`taverncompass/data/bg_cards.json`).
   - Both languages have the same points in the same order; the command checks that.
2. **Use it first**: install it on the maintainer's Windows and play a whole game; `error.log` stays empty.
3. `tools/ship.py --dry-run release` and read the page as a player would. Then `tools/ship.py release`, which also writes the version into the changelogs. Look at the page, and at whether an installed overlay has changed over.

At most one release a day; collect changes. Exceptions: it does not start, the advice is gone, a risk of bans.

The version is the moment of packaging in UTC (`BUILD`, the tag `v20270102.0100`). Installed overlays compare it and find their download by that tag, so its form cannot change.

## When it leaves beta

The overlay is no longer called a beta (README, changelog, the play advice) when all of these hold; that release says so in its title. The bars were set on 2027-01-02, before the results; write down a reason before changing one.

| Gate | Bar | Now |
| --- | --- | --- |
| Not short-sighted | at least 100 real games that followed the advice (`tools/followed.py`): first place in 45% or more, mean place 2.5 or better. First places count because over 80% of the places it loses are lost after turn 12 | 20 games, 30% first, mean 2.45 (the network before) |
| More than one way to play | where Mechs are in the lobby, at most half of the boards end as Mechs (`leaning` in the new exam); people with the overlay do so in 49% (246 games) | 87–88% |
| Steady | two weeks in a row without a fault that had to be mended the same day | not yet counted |
| Keeps up | one big patch followed: rules and network replaced within two days of its going live | balance patches only |
| For everyone | somebody has confirmed it on the global servers; the manual matches the interface in both languages | manual yes, global servers no |

On the same day Hugging Face gets the generation it surpassed and the test set used until then ([ai/process.md](../ai/process.md#publishing-and-release)).

## Packaging

- `tools/release.py` packs and signs the committed files (the private key is in no repository, the public one in `update.RELEASE_KEYS`) into six packages: the update, program only; the play network (`-net-<fingerprint>.zip`); the full package for new players, which has both and the Windows Python in `runtime/<number>/` and `酒馆罗盘.exe`; the community node (`-node.zip`); the Mac's update and full package (below). `NOTICE.txt` lies beside the exe, as the MIT licence asks.
- **The network is a package of its own**: about 35 MB against 3 MB for the program. The manifest names its fingerprint (`net.holds`); an overlay downloads it only if it holds another one, and if it cannot get it, does not take this version at all. The two change and go back together, because one set of code decides what both the network and `bgsim` take as input. Released without `ai/advisor.safetensors`, installed overlays keep the one they have.
- `酒馆罗盘.exe` is a copy of `pythonw.exe` from the runtime, signed by Python. Do not replace it with one we compile: unsigned, SmartScreen would block it.
- A deployed copy (`tools/remote/deploy.sh`) gets the current `BUILD` and loses its `.update`; `runtime/` is left alone, and comes from the release page as it does for players.

## The Mac version

Packed on Linux along with the rest (`tools/macapp.py`): Rust's own linker cross-compiles `bgsim`, `rcodesign` signs. `uv` must find a Python 3.14, to compile the `.pyc`.

- **The `.app` never changes once installed**, or its signature breaks: it holds Python and a first copy of the program. What runs is in `~/Library/Application Support/TavernCompass/program`, put there by `tools/macboot.py`; updating, trying out and going back work as on Windows. The program inside a newer `.app` is installed as an update too.
- **It has an entry of its own in the manifest, `mac`**; nothing is added to the Windows update (first point of the next section). Python does not change with an update: to change it, raise `python` in the manifest, and Mac users download again.
- **The signature is ad hoc**, the kind that costs nothing: Apple's certificate has a yearly fee. So on first start the user has to choose "Open Anyway" in System Settings. Opened without being moved to Applications, macOS runs a temporary copy, and starting at login would point to a path that soon vanishes; so it only says so and does not start.
- **Start the overlay with `open -n`**, not directly from the waiting process: as its child, the system delays its timers (50 ms become about 90) and every window takes half a second to show for the first time. Started over ssh, it and `bgsim` are put on the slow cores as well, so speed cannot be measured there.
- **To try it**: `tools/macapp.py FOLDER` packs the working tree; send it over with `tar` and open it. Before changing the interface read the top of `taverncompass/mac.py` and what `docs/overlay.md` says about the Mac.

## Kept for installed overlays

The project has no backward compatibility. This is the exception; do not remove it as compatibility code:

- An update may only hold top-level names that the installed version's `update.TOP` knows.
- Community nodes mirror releases under `/release/` (`update.MIRROR`), and that address stays. Which versions are still in use: `python -m compassnode versions` on the public node.
- Replacing, changing the runtime and going back are done by `TavernCompass.pyw` before it imports this package, so it uses the standard library only. While files are moved `.update/moving` says which, and the launcher itself goes last: a start after a power cut undoes what was half done. What cannot be moved in gets one restart (`.update/tried`), then waits for the next start.
- When `store.FORMAT` changes, an overlay makes its `commons.sqlite` anew from the nodes and carries over what was on its way to them (`Logs._open`): the log a waiting trace was read from may be gone. If the tables `outbox` or `sent` change, their rows have to be converted there.

## How community nodes update

Overlay and node come from the same release and always match, so a change in `node/` needs a release too. How a node changes over and goes back is in `node/run.py`; what its owner needs to know is in [node/README.md](../node/README.md).

- `run.py` is in the image and does not update itself. It uses the standard library only and knows the program by these: `BUILD`, `compassnode.app:app`, `taverncompass.commons.store.FORMAT`, `/healthz`. They have to stay.
- **A release that changes the database's format (`store.FORMAT`)** must bring `python -m compassnode convert OLD NEW`, from the last format only (the last one written is in Git: `git log -- node/compassnode/convert.py`). Without it every node falls back to the old version. Try it on a copy of the public node's database before the release, and delete it once all nodes have changed over.
- The image's `BUILD` is the moment it was built, so an image built from `main` is newer than the releases before it and is not replaced by an old one.

## Starting and stopping with Hearthstone

Asked for by the user: a double click and the start at login both run the waiting process (`Waiter` in `TavernCompass.pyw`). It starts the overlay when Hearthstone appears, and the overlay ends 20 seconds after Hearthstone is gone, 3 while an update waits, so that a Hearthstone started again at once gets the new version (`follow.py`). So it is normal in `watch.sh` that the overlay's process comes and goes with Hearthstone.

The entry for the start at login (`TavernCompass` under `HKCU\...\Run`; on the Mac a file in `~/Library/LaunchAgents`) is the only thing the program writes outside its own two folders and Hearthstone's log settings.
