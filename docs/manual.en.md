# Manual

[中文](manual.md) · To install, see the [README](../README.en.md#install)

## Everyday use

- **Right-click the overlay** for its menu: play advice, tribe detection, language, opening with Hearthstone.
- **Comp guides** are on the right, written by players and synced from the community site: green is recommended, white has all its core cards in this lobby, yellow lacks some, red (under "All") cannot be built. T0 and T1 behind a name are [ratings](comp-rating.md) worked out from real games. Click one to see which core cards you still need; "For now" is the card that holds a place until the better one comes. Once it is there the first is no longer suggested, and is listed under "Done with". The guide you pick is for you; the play advice does not follow it.
- **Drag a window** and it stays there, and moves with the game when you change its size or screen.
- Long-term stats and guide ratings: run `run-console.bat --stats` in the program's folder (Windows only).

## Settings

In `config.json`, in `%APPDATA%\TavernCompass\` or, on a Mac, `~/Library/Application Support/TavernCompass/`.

| Setting | What it does |
| --- | --- |
| `"language": "en"` | `"en"` or `"zh"`; without it, the language of your game |
| `"auto_update": false` | don't update automatically |
| `"share_enabled": false` | don't upload games |
| `"keep_logs": false` | don't keep anonymized game logs on this computer (up to 300 MB) |
| `"nodes": ["https://bg.lihan3238.com"]` | the community sites to connect to; `[]` for none |

If the file has a mistake, such as one comma too many, the overlay says so, stays offline, uploads nothing and leaves your file alone. Mend it and open the overlay again.

Your own guides go in the `guides` folder beside it, as plain text. The keys work in English (`Comp:`, `Tribes:`, `Core:`, `Support:`, `Early:`, `Timewarp:`, `Heroes:`, `Timing:`, `Tips:`), and so do card names. The site's "Publish a guide" page checks them as you type.

## Uploads and privacy

After each game one record is sent: the hero, the place, the boards turn by turn, and for each of your actions what you saw and did. It holds **no** nickname, account or exact time, and nothing that links your games to each other. It goes only to the community sites you connect to. Every field is in the [protocol](protocol.md) (in Chinese).

- **What for:** hero stats, guide ratings, and training and examining the play AI. Anyone can fetch what the sites hold; a cleaned part of it goes into the [public test set on Hugging Face](https://huggingface.co/datasets/TavernCompass/Top4Bench).
- **To see what would be sent:** `run-console.bat --share-preview`.
- **To send nothing:** `"share_enabled": false`.
- **No way to reach a site?** Exchange files: `run-console.bat --export-items FILE` and `--import-items FILE`.

The overlay writes only in its own folder and the settings folder, apart from one start-up entry and Hearthstone's log settings.

## Opening with Hearthstone

A small process waits in the background (`pythonw.exe` in the Task Manager), opens the overlay when Hearthstone starts, and closes it 20 seconds after Hearthstone is gone. It is a start-up entry of your user account.

- "Quit TavernCompass" in the menu closes it for now; it is back with the next Hearthstone.
- To stop that, turn off "Open and close with Hearthstone" in the menu.
- **To uninstall,** turn that off first, then delete the folder (on a Mac, move the app to the Trash).

## Updates

It looks every 6 hours, downloads in the background, checks the publisher's signature and puts the update in place with the next start of Hearthstone, never during a game. If a new version fails to start or crashes in its first 3 minutes, the old one comes back. Only the program's version is sent when it asks. What changed is in the [changelog](../CHANGELOG.en.md).

## Hearthstone's log

The overlay reads games from it and turns it on by itself. If Hearthstone was running at that moment, restart it once. If the settings cannot be written, change them by hand:

- in `%LOCALAPPDATA%\Blizzard\Hearthstone\log.config`, section `[Power]`: `LogLevel=1`, `FilePrinting=True`, `Verbose=True`;
- in `client.config` in Hearthstone's folder, section `[Log]`: `FileSizeLimit.Int=-1`, or the log stops at 10 MB.

On a Mac the first file is `~/Library/Preferences/Blizzard/Hearthstone/log.config`.

## Mac

Apple silicon, macOS 12 or later. Tested on an M1 MacBook Air with the Chinese client.

1. Get `TavernCompass-<version>-mac.zip` from the [community site](https://bg.lihan3238.com) ("For Mac") or the [releases](https://github.com/lihan3238/TavernCompass/releases/latest).
2. Unzip it, **move the app to the Applications folder**, and open it from there.
3. macOS says it cannot verify the app, because we have no paid Apple certificate. Click Done, then in System Settings, Privacy & Security, find TavernCompass and click Open Anyway. You do this once.

Unlike on Windows, it never reads memory: tribes are told from the cards seen, so the first turns may miss some. It has no Dock icon; right-click the overlay for the menu. Updates do not replace the Python inside the app; if that ever has to change, you download it again.

**Hearthstone won't start right after you installed Battle.net, or the overlay finds no log:** quit both completely, then open Battle.net from Applications.

## When something goes wrong

Look at `error.log` in the settings folder, and attach it when you open an [issue](https://github.com/lihan3238/TavernCompass/issues). **Never attach `Power.log`:** it has your BattleTag in it.

- **Tribes are missing.** After an engine upgrade of Hearthstone their place in memory moves. The overlay looks for it again, and until then tells them from the cards seen.
- **What is `酒馆罗盘.exe`?** Python's own signed `pythonw.exe` under another name; it starts the overlay with the Python in `runtime`.
- **From source:** Python 3.12 or later; no automatic updates, and it does not open with Hearthstone.
