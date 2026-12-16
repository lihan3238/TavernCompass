"""Entry point: follow Power.log, track the Battlegrounds game, show panels.

python -m taverncompass                    overlay window
python -m taverncompass --headless         print panels instead of drawing a window
python -m taverncompass --replay PATH      replay a saved Power.log (nothing is recorded)
python -m taverncompass --stats            your recorded results per hero
python -m taverncompass --import-items F   add a bundle of community items (from a node or a friend)
python -m taverncompass --export-items F   write your copy of the community items to a file
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .config import APP_DIR, COMMUNITY_STATS, COMP_RATINGS, LOGS_DIR, load_config, nodes
from .gamelog import Keeper
from .guides import GuideBook
from .hdt import HdtResults
from .logwatch import Tail, find_hs_dir, log_config_problem
from .report import print_stats
from .session import Session
from .stats import ChainStats, JsonFileStats
from .store import Store


def run_headless(session: Session, tail: Tail | None, seconds: float):
    def show():
        if session.dirty:
            print(session.panel.text(), flush=True)
            session.dirty = False
        if session.lobby_dirty:
            print(session.lobby_panel.text() if session.lobby_panel else "[全体对手] —", flush=True)
            session.lobby_dirty = False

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
    ap.add_argument("--export-items", metavar="FILE", help="write your copy of the community items (.jsonl or"
                    " .jsonl.gz), and exit")
    args = ap.parse_args(argv)

    APP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    store = Store(APP_DIR / "games.sqlite")
    if args.stats:
        return print_stats(store)
    if args.share_preview:
        from .share import SETTLE, game_record
        for stream in (sys.stdout, sys.stderr):  # a redirected Windows stream would escape the Chinese
            stream.reconfigure(encoding="utf-8")
        rows = store.unshared(time.time() - SETTLE)
        traces = store.unshared_traces()
        print(json.dumps([game_record(r) for r in rows] + [{"lobby": lobby, "trace": json.loads(data)}
                                                            for lobby, _, data in traces], ensure_ascii=False, indent=1))
        print(f"上面是还没上传的 {len(rows)} 局对局记录和 {len(traces)} 局操作记录（给出牌 AI 学习用）："
              "不带昵称、账号和具体时间，每局用一把新密钥签名", file=sys.stderr)
        if not cfg.get("share_enabled"):
            print("上传没打开：要上传，在浮窗上点右键，选“匿名上传我的对局”", file=sys.stderr)
        return 0
    if args.import_items or args.export_items:
        from .commons.store import ItemStore
        from .commons.sync import export_bundle, import_bundle
        commons = ItemStore(APP_DIR / "commons.sqlite")
        if args.export_items:
            print(f"导出了 {export_bundle(commons, Path(args.export_items))} 条社区数据到 {args.export_items}")
        else:
            got = import_bundle(commons, Path(args.import_items))
            print(f"新加 {got['new']} 条，已有 {got['known']} 条，不收 {got['refused'] + got['invalid']} 条；"
                  "开着的浮窗一分钟内会用上")
        return 0
    stats = ChainStats([JsonFileStats(Path(cfg.get("stats_file", APP_DIR / "hero_stats.json"))),
                        JsonFileStats(APP_DIR / COMMUNITY_STATS)])
    guide_dir = Path(cfg.get("guides_dir", APP_DIR / "guides"))
    builtin = Path(__file__).resolve().parent.parent / "guides"  # beside the package
    guides = GuideBook(guide_dir, builtin=builtin, ratings_path=APP_DIR / COMP_RATINGS)
    guides.write_howto()

    if args.replay:
        session = Session(store, stats, record=False, trace_path=args.trace, guides=guides)
        session.live = True
        session.set_log_path(args.replay)
        with open(args.replay, encoding="utf-8", errors="replace") as f:
            if args.headless:
                for line in f:
                    session.feed([line])
                    if session.dirty:
                        print(session.panel.text(), flush=True)
                        session.dirty = False
            else:
                session.feed(f)
        session.close()
        if args.headless:
            return 0
        from .window import run_window
        return run_window(session, None, cfg) or 0

    lower_priority()
    hs = find_hs_dir(args.hs_dir or cfg.get("hs_dir"))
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
    watcher = memory.Watcher().start() if memory.IS_WIN and cfg.get("read_memory", True) else None
    session = Session(store, stats, trace_path=args.trace, problem=problem, hdt=HdtResults(cfg.get("hdt_results")),
                      guides=guides, odds=odds, memory=watcher, advisor=advisor, planner=planner,
                      keeper=Keeper(APP_DIR / LOGS_DIR) if cfg.get("keep_logs", True) else None)
    tail = Tail(hs) if hs else None
    from .guides import COMMUNITY_DIR
    from .share import Sync
    Sync(APP_DIR, lambda: nodes(cfg), APP_DIR / COMMUNITY_STATS,
         enabled=lambda: bool(nodes(cfg) and cfg.get("share_enabled")), guides_dir=guide_dir / COMMUNITY_DIR,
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
        run_window(session, tail, cfg, updater)
    return 0


if __name__ == "__main__":
    sys.exit(main())
