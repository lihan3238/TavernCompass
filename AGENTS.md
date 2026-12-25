# 酒馆罗盘 TavernCompass：开发指引

国服（网易）炉石传说酒馆战棋的浮窗助手：做到 HDT 和 Firestone 的酒馆战棋功能里只靠日志能合法做到的全部内容，加上自己训练的出牌 AI；统计和攻略由去中心化的社区节点共建。这里只写从代码里看不出来、而且处处适用的规则，其余在各自的文档里。

## 先读什么

| 要改什么 | 先读 |
| --- | --- |
| 浮窗 `taverncompass/`：代码、界面、建议、本机数据 | `docs/overlay.md` |
| 日志解析、对局状态、读内存、模拟的输入 | `docs/log-rules.md`（已验证的规律） |
| 规则引擎 `engine/`、`sim/` | `engine/README.md` |
| 官方出了补丁；规则版本、旧对局按哪版重放 | `docs/patches.md` |
| 训练 `ai/` | `ai/README.md`；**提新想法之前先搜 `ai/EXPERIMENTS.md`**，试过的都在那里 |
| 社区条目、节点接口、上传的字段 | `docs/protocol.md`；取舍在 `docs/decentralization.md`；开站在 `node/README.md` |
| 攻略格式；攻略的来源、检查、去留；评级 | `docs/guide-format.md`；`docs/guide-research.md`；`docs/comp-rating.md` |
| 发布、自动更新、随炉石启动 | `docs/release.md` |
| 在 Windows 上部署和实测 | `tools/remote/README.md`；维护者本机的流程在不进仓库的 `AGENTS.local.md` |
| 参考别的项目、换数据来源 | `docs/sources.md` |
| 加功能 | `docs/roadmap.md`（待做和不做的） |

## 写代码和写文档

- 界面、文档和回复用中文；代码、注释、提交信息用英文。
- **不向前兼容**：旧数据、旧配置、旧接口、旧网络文件直接改掉，不写迁移和兼容代码，也不留“以防旧数据”的默认值。改了数据库的 `SCHEMA`，现有的库用一次性脚本改好，脚本不进仓库。唯一的例外是自动更新（`docs/release.md`）。
- **文档写现行的规则和结论**，经过留在 Git 历史里。一件事只写一处，别处链过去；试过不行的也是结论，写进对应的文档，免得重试。
- 本文件每次会话都全文载入，保持在 12 KB 以下：只管一部分代码的规则放进那部分的文档。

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
- **别人的攻略只供导入者自用**：进社区节点或仓库的 `guides/` 要作者本人发布并声明许可，仓库里只收 CC0。B 站专栏挡自动抓取，不要绕：让玩家把配图存到本机，读图后按攻防、星级和卡牌描述在卡牌表里核对卡名，再生成攻略文件。
- **仓库的 `guides/`**：`匿名.txt` 是一位玩家自拟的，内容不改；`Claude.txt` 对照实战前三名写的；`推演.txt` 用 `tools/complab.py` 推演的，改自原篇的写 `基于`。被取代的旧版留在文件里：`基于` 要一环接一环，原篇才会让位。

## 检查

各项互不依赖，可以并行跑。

| 改了什么 | 跑什么 |
| --- | --- |
| 总要过 | `python3 -m unittest discover -s tests -t .`；`python3 -m pyflakes taverncompass tests node/compassnode node/nodetests tools/*.py tools/remote/*.py ai/tcai/*.py`。先 `cd sim && cargo build --release`，不然用到 `bgsim` 的测试会跳过 |
| `node/`、`share.py`、`commons/` | `PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node`（虚拟环境按 `node/requirements-dev.txt` 用 uv 建） |
| `node/web` | 在那里过 `pnpm check`、`pnpm lint`，再 `pnpm build`，把 `node/compassnode/static` 和源码一起提交：不跑 Docker 的站长只用提交的这份 |
| `engine/`、`sim/` | 改了脚本先 `python3 tools/patch.py scripts`；两处各跑 `cargo test --release --no-fail-fast`；重编 `sim/`、`tools/complab`、`ai/arena`；拿真实对局核对：`tools/enginecheck.py`（胜负、永久成长、买牌阶段每个动作）和 `tools/offercheck.py`（价格、铸币、刷出和发现的牌）。单张卡的测试看不出跨回合和概率的错，这两个能 |
| 只为提速 | 打出来的对局逐字节不变（`python3 -m tcai.same`，新旧两份编译各跑一次）；动了训练那一半，见 `ai/README.md` |
| 解析或状态 | 用改前改后的代码跑同一批日志，比对战斗输入、回合记录、名次、对手 |
| 新情形（双人、投降、重随、观战） | 先用 `make_fixture.py` 把那局做成匿名夹具，再加测试 |
| 只在 Windows 上跑的（`IS_WIN` 分支、窗口句柄） | 让同一段 Python 逻辑在 Linux 上执行一遍；在 Windows 上跑起来后马上看 `%APPDATA%\TavernCompass\error.log` |

**有没有漏读**：`tools/unread.py` 列出日志里会变、而局面快照没有读的标签，以及现役的牌会给玩家的、代码里没有提到的附加效果。出补丁后跑一次。

**实测**：`postgame.sh` 里 hslog 的名次读的是同一个标签，不算独立；HDT 没开时没有真值，出局时排行榜 1–8 应互不冲突。`tools/review.py` 看按住了几场战斗、有没有超时，`tools/simeval.py` 看模拟准不准，`tools/followed.py` 看照建议打的对局名次。
