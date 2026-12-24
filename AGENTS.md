# 酒馆罗盘 TavernCompass：开发指引

国服（网易）炉石传说酒馆战棋的浮窗助手：做到 HDT 和 Firestone 的酒馆战棋功能里只靠日志能合法做到的全部内容，加上自己训练的出牌 AI；全局统计和攻略交给去中心化的社区节点共建。这里只写从代码里看不出来的规则。

- 界面、文档和回复用中文；代码、注释、提交信息用英文。
- **不向前兼容**：旧数据、旧配置、旧接口、旧网络文件直接改掉，不写迁移和兼容代码，也不留“以防旧数据”的默认值。改了数据库的 `SCHEMA`，现有的库用一次性脚本改好，脚本不进仓库。唯一的例外是自动更新：已装的浮窗要能升上来（见“发布”）。
- 文档写现行的规则和结论，经过留在 Git 历史里。本文件保持在 24 KB 以下（有的助手只读前 32 KB）。

| 要做什么 | 先读 |
| --- | --- |
| 改日志解析、对局状态、读内存、模拟的输入 | `docs/log-rules.md`（已验证的规律） |
| 改规则引擎，跟新补丁 | `engine/README.md` |
| 训练网络，建、改、删攻略 | `ai/README.md`（先看“试过的结论”，别重复试） |
| 社区条目、节点接口、上传的字段 | `docs/protocol.md`，取舍在 `docs/decentralization.md` |
| 攻略评级 | `docs/comp-rating.md` |
| 攻略文件格式，浮窗怎么用攻略 | `docs/guide-format.md` |
| 在另一台 Windows 上部署和实测 | `tools/remote/README.md`；维护者本机的流程在不进仓库的 `AGENTS.local.md` |

## 硬约束

- **只读日志、本机文件和游戏内存，不写内存，不注入，不干预客户端的连接。** 对局状态来自 `Power.log`。唯一写的是炉石的日志设置：启动时把 `docs/log-rules.md`“日志文件”一条里的那几个键写好，只改它们（`logwatch.fix_log_config`）。内存只用 `memory.py` 读（进程只开 `PROCESS_VM_READ`），只读游戏界面上显示、日志里没有的：本局 5 个种族、局末分数。加读别的之前先确认游戏界面上显示它；游戏不给玩家看的（比如 `m_raceCounts`）不读。玩家关掉读内存（`read_memory`）时，分数只来自 HDT 写的 `%APPDATA%\HearthstoneDeckTracker\BgsLastGames.xml`。
- **不用未授权的统计**：HSReplay 和 Firestone 的数据（static.zerotoheroes.com）要书面许可，炉石盒子没有接口。全局统计只来自玩家自己的 `hero_stats.json` 或社区节点，其余只用本机战绩。
- **参考项目**浅克隆到临时目录读，不放进本仓库，不运行里面的代码，不照抄无许可或 GPL 的代码：
  - 只读思路：Firestone（Zero-to-Heroes/firestone，无许可证）、`@firestone-hs/simulate-bgs-battle`（保留所有权利）、HDT 和 HSTracker 官方仓库（已改为保留所有权利）、cinder-hs、bg-sim、tavern-ledger（GPL/AGPL）。
  - MIT，可以参考：hs-game-converter-csharp-port（Firestone 的日志转事件层）、jbzdarkid/Hearthstone-Deck-Tracker（v1.60.7）、Archer222arc/HSTracker（v3.7.1）、BubbleCal/HSTracker、AutoTavern（MCG-NJU）、kumatch/hsbg-kifu（日志字段看它的 `docs/log-schema.md`）、python-hearthstone、hslog。
  - 读内存对照 Zero-to-Heroes/unity-spy-.net4.5（MIT）：`memory.OFF` 是它 `MonoLibraryOffsets.cs` 里 Unity 6000.3 x64 那一组；炉石升级 Unity 后读不到时（`error.log` 里有 `reading game memory`）照它更新，字段名和路径看 `UnitySpy.HearthstoneLib`。
  - 卡牌数据来自 HearthstoneJSON，版权归暴雪。
- **隐私**：
  - 不截玩家的桌面。看浮窗用 `tools/preview.py` 在本机出图；要看游戏画面时让玩家自己截。
  - 不读 HDT 的 `hsreplay_oauth`、`tier7_trial`、`upload_token_history.txt`。`BgsLastGames.xml` 的 `Player` 属性是账号编号，不打印、不入库、不上传。
  - 日志里有玩家的 BattleTag：打印日志行的命令先遮掉（`sed -E 's/[^ =\[]+#[0-9]+/<ME>/g'`），或者经我们的解析器只打印需要的字段。进仓库的夹具必须先过 `tools/make_fixture.py`。
  - 上传给节点的只有 `share.game_record` 里的字段。加字段先想清楚能不能认出人，并同步改 `docs/protocol.md` 和 `commons/items.py` 的 `check_record`。
- **攻略的来源**：别人的攻略只供导入者自用；进社区节点或仓库的 `guides/` 要作者本人发布并声明许可（仓库里只收 CC0）。B 站专栏挡自动抓取，不要绕：让玩家把配图存到本机，读图后按攻防、星级和卡牌描述在卡牌表里核对卡名，再生成攻略文件。

## 检查

各项互不依赖，可以并行跑：

- 总要过：`python3 -m unittest discover -s tests -t .`；`python3 -m pyflakes taverncompass tests node/compassnode node/nodetests tools/*.py tools/remote/*.py ai/tcai/*.py`。没编 `sim/` 时用到 bgsim 的测试会跳过，所以先 `cd sim && cargo build --release`。
- 改了 `node/` 或 `share.py`：`PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node`（虚拟环境按 `node/requirements-dev.txt` 用 uv 建）。
- 改了 `node/web`（SvelteKit）：在那里过 `pnpm check` 和 `pnpm lint`，再 `pnpm build`，把生成的 `node/compassnode/static` 和源码一起提交：不跑 Docker 的站长只用提交的这份。
- 改了 `engine/` 或 `sim/`：两处各跑 `cargo test --release --no-fail-fast`；重编 `sim/`、`tools/complab`、`ai/arena`（都按路径用引擎）；再拿真实对局核对：`tools/enginecheck.py`（胜负、永久成长、买牌阶段每个动作）和 `tools/offercheck.py`（价格、铸币、刷出和发现的牌）。单张卡的测试看不出跨回合和概率的错，这两个能。
- 只为提速的改动：打出来的对局逐字节不变（`ai/tcai/same.py`，新旧两份编译各跑一次）；动了训练那一半，指标要接得上、大考同种子成绩不变（`ai/README.md`“速度”）。
- 动了解析或状态：用改前改后的代码跑同一批日志，比对战斗输入、回合记录、名次、对手。
- 新情形（Duos、投降、英雄重随、观战等）先用 `make_fixture.py` 把那局做成匿名夹具，再加测试。
- 只在 Windows 上跑的代码（`IS_WIN` 分支、窗口句柄）Linux 测试跑不到：至少让同一段 Python 逻辑在 Linux 上执行一遍，在 Windows 上跑起来后马上看 `%APPDATA%\TavernCompass\error.log`。Tk 回调里的异常不会让程序退出，但会停掉那个 `after` 循环，所以循环体都包在 try 里再重新排程。
- 实测：`postgame.sh` 里 hslog 的名次读的是同一个标签，不算独立；HDT 没开时没有真值，出局时排行榜 1–8 应互不冲突。`tools/review.py` 看按住了几场战斗、有没有超时，`tools/simeval.py` 看模拟准不准，`tools/followed.py` 看照建议打的对局名次。

## 代码约定

- 分层：`logparse` → `game`/`events` → `store`、`stats`、`hdt`、`memory`、`cards`、`guides`、`share`、`sim`、`pool` → `panels/`（纯数据面板）→ `session`（事件变面板、入库、模拟请求、动画对齐）→ `layout`、`overlay`、`window`（tkinter）→ `app`。新功能先在 `panels` 出面板数据并写测试，最后才动 tkinter。
- 事件带的 `game` 是活对象，事件在整批输入解析完后才处理：要看事件那一刻的状态，用 `Event.state` 快照或事件自带的副本（`CombatStarted.at_start`）。
- 按区域找实体用 `Game.in_play`，不要遍历 `Game.entities`（局末上万个）。
- **动画对齐**：日志比画面早 12–45 秒。战斗开始时 `Session` 拿那一刻的副本显示，并用真实阵容请求“本场”模拟；直到画面时钟到下一回合或 `STEP=FINAL_GAMEOVER` 才切回现状，最多等 `SCREEN_WAIT`。没有 PowerTaskList 行时（夹具、回放）不等。
- 面板内容没变时不重绘。窗口不抢焦点，只在炉石在前台时显示，叠放顺序固定（`window` 里的 `stack`）。
- 卡牌表 `taverncompass/data/bg_cards.json` 由 `tools/make_cards.py` 从 HearthstoneJSON 生成，新补丁后重新生成。译名以卡牌文本为准，不要猜（ABERRATION 是“畸变怪”）；查不到官方译名的用中性说法（anomaly 写“规则”）。

## 界面

- **放什么**：只放游戏不显示、玩家不方便算、马上用得上的。游戏界面上一眼能看到或一想就知道的不做（回合、名次、对手的血量和等级、本局种族、商店里的三连、时空扭曲倒计时、操作说明）；过去对局的记录不在对局中显示，放到两局之间和 `--stats`。
- **布局**：游戏画面是居中的 4:3 区域，两边是空的竖条（1920×1080 时各约 225–230 像素宽）。主窗口在左边竖条从排行榜顶往下，全体对手在它下面；攻略在右边竖条顶上，随从表在它下面；顶部横幅在酒馆老板上方；悬停卡在排行榜头像旁边；小标记贴在商店卡和英雄选项上。游戏各部分的几何在 `layout.py` 和 `tools/preview.py`。
- 竖条窄：用小一号字（`Panel.compact`），卡名按宽度装行，放不下就分页。加内容后用 `tools/preview.py` 的整屏示意图确认没压到游戏。
- 尺寸按 1920×1080 全屏、桌面缩放 125% 设计（雅黑 10 号一个汉字约 17 像素、8 号约 14）；别的分辨率和缩放由 `layout.text_scale` 换算，像素写死的只有边距。
- **文案**像游戏里的提示，不像说明书：数字和短词（“6 本”“满伤 5”“11% 出货”），不写整句、不加括号说明、不用“·”串联（同一行的几项用两个空格隔开，`base.SEP`），不加“约”“至少”，一眼能懂的不加标签。后果写成条件式（“输了可能死”；“输了 X% 会死”是输的那些里死的比例），不写成预测；模型预计的名次不上界面。
- 要马上处理的用带底色的样式（`overlay.CHIP`）：`hot` 是商店里有的、攻略或推演还要的核心卡，和时空扭曲里攻略推荐的选项；`alert` 可能被打死；`win` 可能斩杀。商店里的辅助卡只用金色字，不是必买。
- 看界面：`tools/preview.py 输出目录 [--guides 目录]`。Tk 要带 Xft，否则中文会变成 `\u` 转义（anaconda 的 Tk 就没有）：Debian/Ubuntu 上用系统的 `python3-tk`。

## 目标阵容和攻略

- 全浮窗只有一个目标（`Session._target`），右边竖条、商店标记、时空扭曲和出牌建议都用它：玩家固定的攻略；否则自动跟的（`Session._chosen`：`guides.fit` 到 `ADOPT` 就跟，别的高出 `SWITCH` 才换）；还没有攻略对得上时，用网络推演出的阵容。分值和门槛在真实阵容上量过，改之前重新量，并带上玩家自己文件夹里的攻略。
- **竞技场照同一套规则打**（`ai/arena` 的 `take_up`、`Comp::fit`）：改一处就改两处。目标给买卖、选择、升本和刷新加减 logit（`sim/src/comp.rs`），是策略的固定部分，网络训练时能压掉不对的。
- 攻略按内容寻址（`guides.comp_id`）：不要改它的归一化，改了等于让全网攻略换名。`GuideBook` 按编号去重（玩家的、社区的、程序附带的依次优先），还没有评级时，被别的攻略 `基于` 的让位。
- 仓库的 `guides/`（CC0）：`匿名.txt` 是一位玩家自拟的，内容不改；`Claude.txt` 按卡牌文本对照实战前三名写的；`推演.txt` 用 `tools/complab.py` 推演的，改自原篇的写 `基于`。被新版取代的旧版留在文件里：`基于` 要一环接一环，原篇才会让位。删除、合并攻略只看实战。

## 引擎、模拟和出牌 AI

- **引擎**在 `engine/`（MIT，来源见它的 README），一份规则三处用：`sim/`（浮窗的 `bgsim`）、`tools/complab`（推演攻略）、`ai/arena`（训练）。卡牌编号是表里的位置：新牌接在表尾，不挪、不删。观测、动作或编号变了要重新训练；规则或卡池变了，网络的旧成绩不能再比。
- 引擎的局面不存盘，字段可以随便改。`Game` 里的玩家、卡池是写时才复制的（`Shared`）：写之前先看要不要写，写一个没变的字段也会复制整个玩家。打对局的线程用 `guard::spawn` 起：后期的亡语连锁会超过默认的栈。
- **胜率**（`sim.OddsWorker`）：战斗动画中用当场真实阵容；买牌阶段用你现在的阵容对下个对手上次交手时的，超过 2 回合的不用（`SIM_MAX_AGE`，更旧的不准）。伤害上限、致命和伤害区间在 Python 端（`sim.odds`）。
- **新版本的牌**：两边有引擎缺的或没写效果的牌（`unknown`）时不显示胜率；自己场上或手里有时不给建议，只在酒馆里有就当它不存在。
- **刷新概率**（`pool.py`）按 hearthstone.wiki.gg 的卡池份数减去看得到的、不放回抽样算；看不到的被拿走的份数会让真实概率更低，所以是上限。
- **出牌建议**（`sim/src/recruit.rs`、`advise.rs`、`sim.AdviceWorker`）：网络由 `ai/tcai/export.py` 导出，`--check` 核对 bgsim 和 PyTorch。发布用的放在 `ai/advisor.safetensors`（不进 git；没有它就不给建议），试用的不放那里。网络的输入由 bgsim 和竞技场共用，所以网络文件和 bgsim 要一起换。
- **策略不写死**（用户要求）：游戏规则和读数放在代码里，买卖、给谁、升本这类取舍由网络决定。网络看不到的事实（净赚几枚铸币、加成给谁更强）在 `sim/src/tactics.rs` 算成加分，网络可以不听。加一条先在真实局面和竞技场里量（至少 2048 局，512 局出过假提升），没用的不留。
- **建议里不出现的**：结束回合、离开时空扭曲（玩家做不了）、解冻、冻完马上又要刷新的冻结、会把自己扣死的操作。随从放第几位只在影响相邻随从时说。不加开战前的站位规则：不知道真对手时，各种自动摆法都不比玩家自己摆的好。
- **推演**（`sim/src/plan.rs`、`sim.PlanWorker`）：没跟攻略时，网络从当前局面自己打 16 局到终局，一次 2–11 秒，所以每回合只在日志进入买牌阶段时问一次，用单独的 bgsim 进程。
- Windows 版：`cargo build --release --target x86_64-pc-windows-gnu`，前向比 WSL 里慢约 1.5 倍。`net.rs` 用自己的 `exp`，因为 mingw 的 `expf` 慢 15 倍。
- 引擎还原不了的：异常规则、饰品和任务的进度、对手的神明大小。

## 社区数据

- 运行时数据在 `%APPDATA%\TavernCompass\`：`games.sqlite`、`commons.sqlite`（社区集合）、`identity.json`（本机钥匙，不外传）、`community_stats.json`、`comp_ratings.json`、`config.json`、`error.log`、`update.log`、`guides\`（`社区\` 由同步程序维护）、`logs\`（每局匿名化的日志）、`cards\`（卡图）。
- 社区数据是带签名的条目组成的集合（`taverncompass/commons/`，只用标准库，浮窗和节点共用）。各处的结果必须一致：凡是二选一都留编号小的，`check` 只看条目本身和收到的日期。判定有效性的代码（签名、正文规则、合并规则、卡牌表里的 `pool`）一改，旧副本和新副本就会分叉，所以要改就提升条目版本 `v`。对局用每局推出的一次性钥匙签名（`Identity.for_game`），不要改成主钥匙：那会让一个玩家的所有对局可被关联。
- 统计和攻略评级由浮窗用自己的副本加本机对局算，不用节点算的数。副本只有最近 28 天对局里按编号抽的样本（`OverlayStore`）：所有浮窗必须用同一条抽样规则。评级的参数在 `tools/guidesim.py` 的模拟社区里量过，改之前先跑它比较。管理（`hide`、`block`）只管本机的副本，不传播删除。
- **真实对局进训练**：浮窗存下每局的匿名日志，同步线程用 `trace.py` 提取决策轨迹，开了上传就传给节点；训练端 `tcai.pull` 从节点拉，`tcai.human` 经 bgsim 的 `replay` 核对后转成样本。改了 `trace.from_log` 的输出就加大 `trace.VERSION`：浮窗更新后会用存着的日志重新提取、重新上传。
- 浮窗默认连项目的公共节点 https://bg.lihan3238.com（`config.DEFAULT_NODES`），`config.json` 的 `nodes` 写了就用它，写空表就不联网。另两处联网：卡图（`cardart.py`，菜单里可关）和自动更新（`auto_update`）。联网、上传、自动更新只在 `config.json` 里改，不放进右键菜单；上传默认开（`share_enabled`），第一次在空闲面板提示一次；`--share-preview` 打印将要上传的内容（这几条都是用户定的）。
- 自己的条目只推给配置的节点：随便挑的节点能按来源地址把一个玩家的对局串起来。节点的公开 `GET` 会被浏览器和 CDN 缓存 60 秒（`app.CachePolicy`），随访问者变的要自己设 `private`。测试里用 `items.DIFFICULTY` 降低工作量。

## 发布

- `tools/release.py` 用已提交的文件打包并签名（私钥不进仓库，公钥在 `update.RELEASE_KEYS`），出两个包：只有程序的更新包，和给新玩家的完整包（再加 Windows Python `runtime/<编号>/` 和 `酒馆罗盘.exe`）。发布的 exe 旁边放 `NOTICE.txt`（MIT 要求）。
- **为已装的浮窗保留，不要当兼容代码删**：更新包只能有旧版 `update.TOP` 认的顶层项，清单的 `python` 留在 3.12（自己装 Python 的旧浮窗靠它升级，再自己取运行环境）；替换、换运行环境、回滚都由 `TavernCompass.pyw` 在导入本包之前做，所以它只用标准库、不导入本包。
- `酒馆罗盘.exe` 是运行环境里 Python 官方签名的 `pythonw.exe` 的副本，不要换成自己编译的 exe：没签名会被 SmartScreen 拦。
- 部署的副本（`deploy.sh`）写入当时的 `BUILD` 并清掉 `.update`，不动 `runtime/`：和玩家一样从发布页取运行环境。
- **随炉石开关**（用户要求）：双击和开机启动的都是等待进程（`TavernCompass.pyw` 的 `Waiter`），炉石出现时它拉起浮窗，炉石消失 20 秒后浮窗退出（`follow.py`），所以 `watch.sh` 里浮窗进程跟着炉石起停是正常的。开机启动项（`HKCU\...\Run` 的 `TavernCompass`）是本程序在自己的两个目录和炉石日志设置之外唯一写的地方。

## 待做（按价值排序）

1. **出牌 AI 的后期**：第 13 回合起身材落后真人，升本少（`ai/README.md`“现在的成绩”）。
2. **模拟输入还缺的**：饰品和任务奖励的进度计数、卡面不显示计数的英雄技能（显示的由 `sim/src/side.rs` 的 `power_counter` 反推）、异常规则。
3. **计数**还缺要按卡认的：雏龙、体积扩大器、甲虫、永恒骑士、星元自动机的下一只多大、娜迦的法术计数（tag 3809）。
4. **悬停卡补全**：对手的神明（`SecretDeityDnt` 的 `BACON_EVOLUTION_CARD_ID`）、投降或掉线（tag 3479）、饰品和任务奖励。
5. **边界情形实测**：Duos（`GT_BATTLEGROUNDS_DUO*`，名次按队伍 1–4；排行榜位置 = 队伍名次 × 2 − `BACON_DUO_PLAYER_FIGHTS_FIRST_NEXT_COMBAT`）、投降后 HDT 记的名次、英雄重随（同一实体 `CHANGE_ENTITY` 换卡，`BACON_NUM_MULLIGAN_REFRESH_USED`）、观战。
6. **截图核对**：酒馆老板的按钮和金币位置；英雄选项上的小标记、悬停卡的位置（商店卡上的已核对）；游戏是不是一直显示异常规则（是的话就不再显示）。
7. **攻略里的变体**：一篇攻略写几种成型方向，节点分别统计。
8. **对局可信度**：签名只防篡改不防编造。在同一大厅的多个上传者之间交叉核对，没人核对的大厅降权。
9. **去中心化的下一步**（`docs/decentralization.md`）：浮窗的管理界面（下架、屏蔽钥匙）、DHT 节点发现、数据包分享码。

不做：悬停是哪个头像（光标位置已经够用）、对手昵称和分数、Duos 队友阵容、“断线重连”跳过动画（在干预连接）。
