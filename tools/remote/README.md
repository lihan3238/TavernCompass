# 远程开发脚本

这些脚本给在 Linux 或 WSL（Windows 上的 Linux 子系统）里开发、在另一台 Windows 电脑上打游戏的人用。它们通过 SSH 部署和检查浮窗。

先在 Windows 上开启 OpenSSH 服务器（Windows 自带的远程登录服务），在 `~/.ssh/config` 里给它起一个别名，再设置环境变量：

```sh
export TC_HOST=我的游戏电脑   # ssh 别名
export TC_HOST=local          # 或者：就在运行这个 WSL 的 Windows 上打（不走 SSH）
```

| 脚本 | 作用 |
| --- | --- |
| `deploy.sh [--restart]` | 把程序复制到那边的 `%USERPROFILE%\TavernCompass`。`bgsim.exe` 只在变了时才传。加 `--restart` 会在桌面会话里重启浮窗（用一个计划任务 `TavernCompass`）：计划任务启动的是等待进程，炉石开着时它马上带着同样的参数（`--trace`）拉起浮窗，并把自己连同参数登记为开机启动 |
| `watch.sh` | 每 20 秒检查一次，每有变化打一行：开局、结束（附 HDT 的名次）、`error.log` 增长、浮窗、等待进程或炉石的进程起停（浮窗在炉石关掉 20 秒后退出，炉石再开时回来） |
| `postgame.sh` | 一局结束后，取回日志、HDT 结果和浮窗的 trace，比较本程序、hslog（HearthSim 的日志解析库，用作对照）和 HDT 给出的名次、英雄和终局阵容，再评估模拟准确率；每局的商店抽牌累积到 `~/.local/share/taverncompass/pool-draws.jsonl`，用 `tools/pooleval.py` 检验刷新概率 |
| `ps.sh 脚本.ps1` | 在那边运行一个 PowerShell 脚本 |
| `local.sh` | `TC_HOST=local` 时由上面的脚本载入：不走 SSH，直接调用本机 Windows 的程序 |
| `restart.ps1`、`status.ps1`、`extract.py` | 在 Windows 上运行的部分：重启浮窗、给 `watch.sh` 的一行状态、把最新 `Power.log` 的 GameState 行压缩取回 |

`postgame.sh` 用到的对照环境：

```sh
uv venv .venv-oracle && uv pip install --python .venv-oracle/bin/python hslog==1.20.0 hearthstone==9.24.0
```

**看一局打得对不对**：hslog 的名次读的是同一个标签，不算独立；HDT 没开时没有真值，出局时排行榜 1–8 应互不冲突。`tools/review.py` 看按住了几场战斗、有没有超时，`tools/simeval.py` 看模拟准不准，`tools/followed.py` 看照建议打的对局名次。

只在不打对局时重启浮窗：重启会从头重读当前日志，不会丢数据，但画面会闪。
