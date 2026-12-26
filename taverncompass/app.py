"""Entry point: follow Power.log, track the Battlegrounds game, show panels.

python -m taverncompass                    overlay window
python -m taverncompass --headless         print panels instead of drawing a window
python -m taverncompass --replay PATH      replay a saved Power.log (nothing is recorded)
python -m taverncompass --stats            your recorded results per hero
python -m taverncompass --import-items F   add a bundle of community items (from a node or a friend)
python -m taverncompass --export-items F   write your copy of the community items to a file
python -m taverncompass --fix-logs         turn on the game's logging the overlay reads
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import follow
from .config import APP_DIR, COMMUNITY_STATS, COMP_RATINGS, LOGS_DIR, load_config, nodes, save_config
from .gamelog import Keeper
from .guides import GuideBook
from .logwatch import Tail, find_hs_dir, fix_log_config, log_config_problem
from .report import print_guides, print_stats
from .session import Session
from .stats import ChainStats, JsonFileStats
from .store import Store


def run_headless(session: Session, tail: Tail | None, seconds: float):
    shown = [None, None]

    def show():
        if session.panel is not shown[0]:
            print(session.panel.text(), flush=True)
        if session.lobby_panel is not shown[1]:
            print(session.lobby_panel.text() if session.lobby_panel else "[全体对手] —", flush=True)
        shown[:] = session.panel, session.lobby_panel

    end = time.time() + seconds if seconds else None
    while tail is not None and (end is None or time.time() < end):
        lines, switched = tail.poll()
        if switched:
            session.set_log_path(tail.path)
        session.feed(lines)
        if not tail.behind:
            session.caught_up()
            session.tick()
            show()
            time.sleep(0.25)


# Seconds a thread that wants Python's lock waits before the one holding it must let go. Tk takes the
# lock back after every call into it, some hundreds a redraw: beside the community thread at work a
# redraw then took 0.2 s with the default 5 ms, 2 ms with this. Not 1 ms: a wait that long is Windows'
# clock tick of 15 ms, and it was twice as slow as the default (Python 3.14, 2026-12-26).
SWITCH = 0.0005


def lower_priority():
    """The game comes first: run below normal priority (Windows)."""
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS


def main(argv=None):
    ap = argparse.ArgumentParser(prog="taverncompass")
    ap.add_argument("--headless", action="store_true", help="print panels instead of drawing a window")
    ap.add_argument("--replay", help="replay a saved Power.log (nothing is recorded)")
    ap.add_argument("--hs-dir", help="Hearthstone install folder")
    ap.add_argument("--seconds", type=float, default=0, help="headless: stop after N seconds")
    ap.add_argument("--stats", action="store_true", help="print your recorded results per hero and exit")
    ap.add_argument("--trace", help="append every panel change to this JSON-lines file")
    ap.add_argument("--share-preview", action="store_true",
                    help="print the anonymous records the community upload would send next, and exit")
    ap.add_argument("--import-items", metavar="FILE", help="add a bundle of community items to your copy, and exit")
    ap.add_argument("--export-items", metavar="FILE", help="write your copy of the community items, and exit")
    ap.add_argument("--fix-logs", action="store_true", help="turn on the logging the overlay reads (log.config,"
                    " client.config), and exit")
    args = ap.parse_args(argv)

    APP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    if args.fix_logs:  # the waiting launcher, before Hearthstone starts (a running game reads them at its next start)
        fix_log_config(find_hs_dir(args.hs_dir or cfg.get("hs_dir")))
        return 0
    store = Store(APP_DIR / "games.sqlite")
    guide_dir = Path(cfg.get("guides_dir", APP_DIR / "guides"))
    builtin = Path(__file__).resolve().parent.parent / "guides"  # beside the package
    if args.stats:
        code = print_stats(store)
        print_guides(GuideBook(guide_dir, builtin=builtin, ratings_path=APP_DIR / COMP_RATINGS))
        return code
    if args.share_preview:
        from .share import game_record, unshared_traces
        for stream in (sys.stdout, sys.stderr):  # a redirected Windows stream would escape the Chinese
            stream.reconfigure(encoding="utf-8")
        rows = store.unshared()
        traces = [{"lobby": lobby, "trace": t} for _, found in unshared_traces(store, APP_DIR / LOGS_DIR)
                  for lobby, _, t in found]
        print(json.dumps([game_record(r) for r in rows] + traces, ensure_ascii=False, indent=1))
        print(f"上面是还没上传的 {len(rows)} 局对局记录和 {len(traces)} 局操作记录（给出牌 AI 学习用）："
              "不带昵称、账号和具体时间，每局用一把新密钥签名", file=sys.stderr)
        if not cfg.get("share_enabled", True):
            print('上传已关闭：要上传，在 config.json 里删掉 "share_enabled": false', file=sys.stderr)
        return 0
    if args.import_items or args.export_items:
        from .commons.store import OverlayStore
        from .commons.sync import export_bundle, import_bundle
        commons = OverlayStore(APP_DIR / "commons.sqlite")
        if args.export_items:
            print(f"导出了 {export_bundle(commons, Path(args.export_items))} 条社区数据到 {args.export_items}")
        else:
            got = import_bundle(commons, Path(args.import_items))
            print(f"新加 {got['new']} 条，已有 {got['known']} 条，不收 {got['refused'] + got['invalid']} 条；"
                  "开着的浮窗一分钟内会用上")
        return 0
    stats = ChainStats([JsonFileStats(Path(cfg.get("stats_file", APP_DIR / "hero_stats.json"))),
                        JsonFileStats(APP_DIR / COMMUNITY_STATS)])
    guides = GuideBook(guide_dir, builtin=builtin, ratings_path=APP_DIR / COMP_RATINGS)
    guides.write_howto()

    if args.replay:
        session = Session(store, stats, record=False, trace_path=args.trace, guides=guides)
        session.live = True
        session.set_log_path(args.replay)
        with open(args.replay, encoding="utf-8", errors="replace") as f:
            if args.headless:
                shown = None
                for line in f:
                    session.feed([line])
                    if session.panel is not shown:
                        shown = session.panel
                        print(shown.text(), flush=True)
            else:
                session.feed(f)
        session.close()
        if args.headless:
            return 0
        from .window import run_window
        return run_window(session, None, cfg) or 0

    lower_priority()
    sys.setswitchinterval(SWITCH)
    hs = find_hs_dir(args.hs_dir or cfg.get("hs_dir"))
    written = fix_log_config(hs)  # as HDT and Firestone do; a running game reads them at its next start
    problem = log_config_problem(hs) or (None if hs else "找不到炉石的安装目录：在 %APPDATA%\\TavernCompass\\config.json"
                                                       ' 里写炉石所在的文件夹，比如 "hs_dir": "D:/Hearthstone"')
    from .sim import EXE, NET, AdviceWorker, OddsWorker, PlanWorker, Simulator
    sim_exe = Path(__file__).resolve().parent.parent / EXE  # deploy.sh puts it beside the package
    odds = OddsWorker(Simulator(sim_exe)) if cfg.get("simulate", True) and sim_exe.is_file() else None
    net = sim_exe.parent / NET
    networked = sim_exe.is_file() and net.is_file()
    advisor = AdviceWorker(Simulator(sim_exe), net) if networked else None
    planner = PlanWorker(Simulator(sim_exe), net) if networked else None
    from . import memory
    notice = []  # shown on the idle panel until the first game starts
    if written and memory.IS_WIN and memory.find_pid():
        notice.append("重启一次炉石，浮窗才能读到对局" if any(p.name == "log.config" for p in written)
                      else "重启一次炉石，日志才不会在对局中途停")
    if "share_enabled" not in cfg and nodes(cfg):  # uploading is on unless turned off: say so once
        notice.append("对局匿名上传到社区站")
        cfg["share_enabled"] = True
        save_config(cfg)
    leave = None
    if follow.available() and not args.headless:
        leave = follow.Leave(lambda: cfg.get(follow.FOLLOW, True), lambda: memory.find_pid() is not None)
        if follow.FOLLOW not in cfg:  # following is on unless turned off: say so once
            notice.append("以后随炉石自动开关  右键可关")
            cfg[follow.FOLLOW] = True
            save_config(cfg)
        if cfg.get(follow.FOLLOW, True) and not follow.waiter_running():  # started by hand
            follow.start_waiter()
    watcher = memory.Watcher().start() if memory.IS_WIN and cfg.get("read_memory", True) else None
    session = Session(store, stats, trace_path=args.trace, problem=problem,
                      guides=guides, odds=odds, memory=watcher, advisor=advisor, planner=planner,
                      keeper=Keeper(APP_DIR / LOGS_DIR) if cfg.get("keep_logs", True) else None, notice=notice)
    tail = Tail(hs) if hs else None
    from .guides import COMMUNITY_DIR
    from .share import Sync
    Sync(APP_DIR, lambda: nodes(cfg), APP_DIR / COMMUNITY_STATS,
         enabled=lambda: bool(nodes(cfg) and cfg.get("share_enabled", True)), guides_dir=guide_dir / COMMUNITY_DIR,
         log=lambda m: print(m, file=sys.stderr),
         book=GuideBook(guide_dir, builtin=builtin, ratings_path=APP_DIR / COMP_RATINGS)).start()
    if args.headless:
        if tail is None:
            print(problem, file=sys.stderr)
            return 2
        run_headless(session, tail, args.seconds)
    else:
        from .update import Updater, file_log
        from .window import run_window
        updater = Updater(cfg, log=file_log(APP_DIR / "update.log")).start()
        run_window(session, tail, cfg, updater, leave)
    return 0


if __name__ == "__main__":
    sys.exit(main())
