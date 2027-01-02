"""Where the overlay keeps its files (%APPDATA%\\TavernCompass, on macOS ~/Library/Application Support/TavernCompass)
and its settings (config.json)."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

from .i18n import t

APP_DIR = Path(os.environ.get("APPDATA") or Path.home() / ("Library/Application Support" if sys.platform == "darwin" else ".config")) \
    / "TavernCompass"  # TavernCompass.pyw's data_dir is the same
COMMUNITY_STATS = "community_stats.json"  # written by the community sync (share.Sync)
COMP_RATINGS = "comp_ratings.json"  # comp id -> its rating learned from games (share.Sync.write_ratings)
LOGS_DIR = "logs"  # finished games' anonymized logs (gamelog.Keeper), turned into traces (share.Sync)
DEFAULT_NODES = ["https://bg.lihan3238.com"]  # the project's public community node


def nodes(cfg: dict) -> list[str]:
    """The community nodes: config.json's list when it has one (an empty list: not connected),
    otherwise the public node."""
    return list(cfg.get("nodes", DEFAULT_NODES))


class Settings(dict):
    """config.json as it was read. The file is the player's, who may edit it while the overlay runs: `save_config` writes only what
    was changed here, and takes in what was changed there. `broken`: what is wrong with a file that cannot be read."""

    def __init__(self, *args, broken: str | None = None, **kw):
        super().__init__(*args, **kw)
        self.broken = broken
        self.was = copy.deepcopy(dict(self))  # as in the file


def _read() -> dict:
    p = APP_DIR / "config.json"
    if not p.exists():
        return {}
    with open(p, encoding="utf-8-sig") as f:  # Notepad and PowerShell 5 write a BOM
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("not {...}")
    return cfg


def load_config() -> Settings:
    """The settings. Of a file that cannot be read nobody knows what it turned off: nothing is sent or fetched."""
    try:
        return Settings(_read())
    except (OSError, ValueError) as e:
        print(t("config.json 读不出来，先不联网，改好再打开一次：{error}", error=e), file=sys.stderr)
        return Settings({"nodes": [], "share_enabled": False, "auto_update": False, "card_art": False}, broken=str(e))


def save_config(cfg: Settings):
    """Write what changed since the file was read; one that cannot be read stays as the player left it."""
    if cfg.broken is not None:
        return
    try:
        now = _read()
    except (OSError, ValueError):  # being edited, or broken since
        return
    for k in cfg.keys() | cfg.was.keys():
        if k not in cfg:
            now.pop(k, None)
        elif k not in cfg.was or cfg[k] != cfg.was[k]:
            now[k] = cfg[k]
    p = APP_DIR / "config.json"
    tmp = p.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(now, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except OSError as e:  # no room, or held by an editor: the setting holds until the overlay closes
        print(f"config.json: {e!r}", file=sys.stderr)
        return
    cfg.clear()
    cfg.update(now)
    cfg.was = copy.deepcopy(now)
