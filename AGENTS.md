# 酒馆罗盘 TavernCompass：开发指引

国服（网易）炉石传说酒馆战棋的浮窗助手：只读日志做到 HDT 和 Firestone 的酒馆战棋功能，加上自己训练的出牌 AI；统计和攻略由去中心化的社区节点共建。

这里只写处处适用、从代码里看不出来的规则。每次会话都全文载入，保持在 12 KB 以下；只管一部分代码的规则放进那部分的文档。

## 地图

一份规则，一份日志解析，到处共用：

- `engine/`（规则）→ `sim/`（`bgsim`：胜率、出牌建议）→ 浮窗；`engine/` + `sim/src` → `ai/arena`（训练）和 `tools/complab`（推演攻略）。
- `taverncompass/`（日志、对局状态、浮窗）里的 `commons/`、`share.py`、`ratings.py` 也是社区节点 `node/compassnode` 的底子，`ai/tcai` 用它读真实对局。改这几处，两边都会变。

| 要改什么 | 先读 |
| --- | --- |
| 浮窗 `taverncompass/`：代码、界面、建议、本机数据 | `docs/overlay.md` |
| 日志解析、对局状态、读内存、模拟的输入 | `docs/log-rules.md`（已验证的规律） |
| 规则引擎 `engine/`、`sim/` | `engine/README.md` |
| 官方出了补丁；规则版本、旧对局按哪版重放 | `docs/patches.md` |
| 训练 `ai/` | `ai/README.md`；**提新想法之前先搜 `ai/EXPERIMENTS.md`**：试过的、正在试的、想到还没试的都在那里；**开练之前**过它的“开练之前”四关 |
| 社区条目、节点接口、上传的字段 | `docs/protocol.md`；取舍在 `docs/decentralization.md`；开站和网页在 `node/README.md` |
| 攻略：格式；来源、检查、去留；评级 | `docs/guide-format.md`；`docs/guide-research.md`；`docs/comp-rating.md` |
| 发布、自动更新、随炉石启动 | `docs/release.md` |
| 在 Windows 上部署、实测、看一局打得对不对 | `tools/remote/README.md`；维护者本机的流程在不进仓库的 `AGENTS.local.md` |
| 参考别的项目、换数据来源；加功能 | `docs/sources.md`；`docs/roadmap.md`（待做和不做的） |

## 写代码和写文档

- 界面、文档和回复用中文；代码、注释、提交信息用英文。
- **不向前兼容**：旧数据、旧配置、旧接口、旧网络文件直接改掉，不写迁移和兼容代码，也不留“以防旧数据”的默认值。改了数据库的 `SCHEMA`，现有的库用一次性脚本改好，脚本不进仓库。唯一的例外是自动更新（`docs/release.md`）。
- **写现行的规则和结论**，经过留在 Git 历史里；注释也一样，不写“以前是怎样的”。一件事只写一处，别处链过去。试过不行的也是结论，写进对应的文档，免得重试。
- **说快了、准了，要有数**：同一批输入，改前改后各跑一遍；没有数量级的余地就照实写。

## 硬约束

- **只读日志、本机文件和游戏内存，不写内存，不注入，不干预客户端的连接。** 对局状态来自 `Power.log`。
  - 炉石的文件里唯一写的是日志设置，只改 `docs/log-rules.md` 列出的那几个键（`logwatch.fix_log_config`）。
  - 内存只用 `memory.py` 读（进程只开 `PROCESS_VM_READ`），只读游戏界面上显示、日志里没有的：本局 5 个种族。加读别的之前先确认游戏界面上显示它；游戏不给玩家看的（比如 `m_raceCounts`）不读。
- **不用未授权的统计**：全局统计只来自玩家自己的 `hero_stats.json` 或社区节点，其余只用本机战绩。
- **不照抄无许可或 GPL 的代码**，参考项目的代码不进仓库、不运行。
- **隐私**：
  - 不截玩家的桌面：看浮窗用 `tools/preview.py` 在本机出图，要看游戏画面时让玩家自己截。
  - 日志里有玩家的 BattleTag：打印日志行的命令先遮掉（`sed -E 's/[^ =\[]+#[0-9]+/<ME>/g'`），或者经我们的解析器只打印需要的字段。进仓库的夹具必须先过 `tools/make_fixture.py`。
  - 浮窗不读 HDT 的文件；核对工具只读它的 `BgsLastGames.xml`，其中 `Player` 属性是账号编号，不打印。
  - 上传给节点的只有 `share.game_record` 里的字段和决策轨迹。加字段先想清楚能不能认出人，并同步改 `docs/protocol.md` 和 `commons/items.py` 的 `check_record`。
- **别人的攻略只供导入者自用**：进社区节点或仓库的 `guides/` 要作者本人发布并声明许可，仓库里只收 CC0；`guides/匿名.txt` 里留着的攻略内容不改，作废的整篇删（`docs/guide-research.md`）。

## 检查

**`tools/check.sh`**：看改了哪些文件，把该跑的一起跑，每项一行，失败的附日志。平常约 15 秒；动了规则、卡牌数据或 `sim/` 约 2 分半，包括重编、随机打牌和拿真实对局核对。`tools/check.sh 提交` 从那个提交算起，`--all` 全跑。没有 `node/.venv` 时按 `node/requirements-dev.txt` 用 uv 建。

它查不出、要自己做的：

| 改了什么 | 还要做什么 |
| --- | --- |
| 引擎的脚本 | 先 `python3 tools/patch.py scripts`。真实对局的三张报告（`real-options`、`real-fights`、`real-offers`）不算失败，要自己看：多出来的对不上，查到原因再提交；看过、不改的写在各自工具的开头（`tools/optioncheck.py`、`enginecheck.py`、`offercheck.py`）。`real-options` 拿游戏自己列出的“能点什么、能指谁”核对引擎，现在一处不差 |
| 只为提速 | 结果逐字节不变：打牌用 `python3 -m tcai.same` 比新旧两份编译，学习那一半见 `ai/README.md` |
| 解析或状态 | 用改前改后的代码跑同一批日志，比对战斗输入、回合记录、名次、对手；补丁后跑 `tools/unread.py`，看日志里有什么会变而我们没有读 |
| 界面 | `tools/preview.py` 出图，亲眼看一遍；网页在手机宽度也看一遍 |
| 新情形（双人、投降、重随、观战） | 先用 `tools/make_fixture.py` 把那局做成匿名夹具，再加测试 |
| 只在 Windows 上跑的（`IS_WIN` 分支、窗口句柄） | 让同一段 Python 逻辑在 Linux 上执行一遍；在 Windows 上跑起来后马上看 `%APPDATA%\TavernCompass\error.log` |
