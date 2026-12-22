# 酒馆罗盘 TavernCompass：开发指引

国服（网易）炉石传说酒馆战棋的浮窗助手：做到 HDT 和 Firestone 的酒馆战棋功能里只靠日志能合法做到的全部内容，全局统计和攻略交给去中心化的社区节点共建。界面、文档和回复用中文；代码、注释、提交信息用英文。不需要向前兼容：旧数据、旧配置、旧接口都可以直接改掉，兼容旧东西的代码直接删。功能说明在 README，节点协议在 `docs/protocol.md`，攻略格式在 `docs/guide-format.md`；这里只写从代码里看不出来的规则。维护者本机的部署和测试流程（如果有）在不进仓库的 `AGENTS.local.md`。

## 硬约束

- **只读日志、本机文件和游戏内存，不写内存，不注入，不干预客户端的连接。** 唯一写的是炉石的日志设置：启动时像 HDT 和 Firestone 一样，把下面“日志文件”一条里的那几个键写好，只改它们（`logwatch.fix_log_config`，用户 2026-12-17 同意）。对局状态来自 `Power.log`。内存只用 `memory.py` 读（进程只开 `PROCESS_VM_READ`），只读游戏界面上显示、日志里没有的：本局 5 个种族、局末分数；像 Firestone 那样不读游戏不给玩家看的（比如 `m_raceCounts`）。加读别的东西前先确认游戏界面上显示它。玩家关掉读内存（`read_memory`）时，分数只来自 HDT 写的 `%APPDATA%\HearthstoneDeckTracker\BgsLastGames.xml`。
- **不用未授权的统计**：HSReplay 和 Firestone 的数据（static.zerotoheroes.com）条款要求书面许可，炉石盒子没有接口。全局英雄、饰品、流派统计只来自玩家自己的 `hero_stats.json`（格式见 `docs/protocol.md`）或社区节点；其余统计只用本机战绩。
- **参考项目**（浅克隆到临时目录读，不放进本仓库，不运行里面的代码，不照抄无许可或 GPL 代码）：
  - Firestone（Zero-to-Heroes/firestone）无许可证，只读思路；它的日志转事件层 hs-game-converter-csharp-port 是 MIT；模拟器 `@firestone-hs/simulate-bgs-battle` 保留所有权利。
  - HDT 和 HSTracker 官方仓库已改为保留所有权利；参考 MIT 时期的分支：HDT 用 jbzdarkid/Hearthstone-Deck-Tracker（v1.60.7），HSTracker 用 Archer222arc/HSTracker（v3.7.1）和 BubbleCal/HSTracker。
  - 读内存：Zero-to-Heroes/unity-spy-.net4.5（MIT，UnitySpy 的炉石分支，Firestone 用它）。`memory.OFF` 是它 `MonoLibraryOffsets.cs` 里 Unity 6000.3 x64 那一组；炉石升级 Unity 后读不到时（`error.log` 里有 `reading game memory`），对照它更新。字段名和路径看它的 `UnitySpy.HearthstoneLib`。
  - MIT：AutoTavern（MCG-NJU）、Gallo13th/HSBRSIM 的 `rust/`、kumatch/hsbg-kifu（日志字段 `docs/log-schema.md`）、python-hearthstone、hslog。
  - GPL/AGPL：cinder-hs、bg-sim、tavern-ledger，只借鉴思路（本项目是 AGPL-3.0，但仍不照抄）。
  - 卡牌数据来自 HearthstoneJSON，版权归暴雪。
- **隐私**：
  - 不截玩家的桌面。看浮窗用 `tools/preview.py` 在本机出图；要看游戏画面时让玩家自己截。
  - 不读 HDT 的 `hsreplay_oauth`、`tier7_trial`、`upload_token_history.txt`。`BgsLastGames.xml` 的 `Player` 属性是账号编号，不打印、不入库、不上传。
  - 日志里有玩家的 BattleTag：任何打印日志行的命令都先遮掉（`sed -E 's/[^ =\[]+#[0-9]+/<ME>/g'`），或者经我们的解析器只打印需要的字段。进仓库的夹具必须先过 `tools/make_fixture.py`。
  - 上传给节点的只有 `share.game_record` 里的字段（`docs/protocol.md` 列出）；加字段先想清楚能不能认出人，并同步改 `docs/protocol.md` 和 `commons/items.py` 的 `check_record`。
- **攻略**：别人的攻略只供导入者自用；进社区节点或仓库的 `guides/` 要作者本人发布并声明许可（仓库里只收 CC0）。B 站专栏网页和接口都挡自动抓取，不要绕：让玩家把配图存到本机，读图后按攻防、星级和卡牌描述在卡牌表里核对卡名，再生成攻略文件。

## 检查

- `python3 -m unittest discover -s tests -t .` 和 `python3 -m pyflakes taverncompass tests node/compassnode node/nodetests tools/*.py tools/remote/*.py` 都要过；改了 `node/` 或 `share.py` 还要过 `PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node`（虚拟环境按 `node/requirements-dev.txt` 用 uv 建）。
- 节点网页的源码在 `node/web`（SvelteKit），改了要在那里过 `pnpm check` 和 `pnpm lint`，再 `pnpm build`，把生成的 `node/compassnode/static` 和源码一起提交：不跑 Docker 的站长只用提交的这份。
- 动了解析或状态的改动，用改前改后的代码跑同一批日志比对输出（战斗输入、回合记录、名次、对手）。
- Windows 上才有的代码路径（`IS_WIN` 分支、窗口句柄）Linux 测试跑不到：这类改动在 Linux 上至少要让同一段 Python 逻辑执行一遍（例如 `overlay.restack` 在平台判断前先读窗口状态），在 Windows 上跑起来后马上看 `%APPDATA%\TavernCompass\error.log`。Tk 回调里的异常不会让程序退出，但会让那个 `after` 循环停掉，所以循环体都包在 try 里再重新排程。
- 新情形（Duos、投降、英雄重随、观战等）先用 `make_fixture.py` 把那局做成匿名夹具，再加测试。
- 在另一台 Windows 上实测的脚本在 `tools/remote/`（见那里的 README）。`postgame.sh` 的对照里 hslog 的名次读的是同一个标签，不算独立；HDT 没开时没有真值，出局时排行榜 1–8 应互不冲突。`tools/review.py` 报按住了几场战斗、有没有超时，`tools/simeval.py` 报模拟准不准。

## 已验证的日志规律

每条都有测试锁定（主要在 `tests/test_game.py`），改之前先读对应测试。

- **两条流**：`GameState.*` 是服务器状态，`PowerTaskList.*` 是客户端播放动画时的重复。HDT 和 Firestone 的状态全来自 PowerTaskList，天然与动画同步。我们用 GameState 拿状态（更快），另从 PowerTaskList 只读 GameEntity 的 `TURN` 和 `STEP` 当"画面时钟"。
- **战斗**：服务器在战斗回合（`TURN` 偶数）开始时就算完，GameState 一秒内结束这场战斗，客户端还要演 12–45 秒。本方玩家实体上 `BACON_WON_LAST_COMBAT`=1 是赢；否则 `DAMAGE_DEALT_TO_HERO_LAST_TURN` 大于 0 是输，都没有是平。前期伤害上限是 GameEntity 的 `BACON_COMBAT_DAMAGE_CAP`（买牌阶段开始时更新：第 1–3 回合 5，4–7 回合 10，8 回合起 15，之后 `BACON_COMBAT_DAMAGE_CAP_ENABLED`=0 取消）。伤害 = 胜方酒馆等级 + 存活随从的酒馆等级，所以按开战阵容算的伤害是估计值。
- **战斗布置**：GameEntity 的 tag 3533 从 1 变 0 时两边阵容就位，此刻 PLAY 区里不属于本方的随从就是对手阵容。对手由一个 `BACON_DUMMY_PLAYER` 玩家实体控制；日志里它的标签按当场对手的昵称写，不是开局登记的名字，所以没登记过的玩家名都归它（`Game.dummy_entity_id`），否则对手的血宝石和酒馆法术加成全会丢。游戏只写非零的加成，所以 `NEXT_OPPONENT_PLAYER_ID` 变化时要清掉它上面的 `TAVERN_SPELL_*_INCREASE` 和 `BACON_BLOODGEMBUFF*`（HDT 的做法）。对手的计数在每场附到它玩家实体上的最新一个 `Bacon_TagTransferPlayerE` 附魔上。服务器布阵时也把对手战斗要用的手牌随从放进它的 HAND（夹具 `bg_hand_scout`：对手场上空着，只有手牌里的好斗的斥候，开战时召唤复制），所以双方手牌都要传给模拟，对手是哪一边按它在 PLAY 区的英雄认，不能靠它的随从。塔隆·血魔的技能指着的随从带附魔 `BG25_HERO_103pe`；技能的 `TAG_SCRIPT_DATA_ENT_1` 是一份放在一边的复制，不是装填的随从（`game.AIMED_POWERS`）。对手阿卡扎曼扎拉克的奥秘在布阵时放进它的 SECRET 区（不在 PLAY 区：`Game.in_secret`，夹具 `bg_akazamzarak_secret`）。对手塔维什（子弹上膛）装填的随从不在日志里（`TAG_SCRIPT_DATA_ENT_1` 指着的实体没出现过），开战时技能召唤一份复制（`CREATOR` 是技能），用它补进这场的输入（`Tracker._fired_load`，夹具 `bg_tavish_loaded`）。
- **名次**：
  - 赢时 `PLAYSTATE=WON` 先到，`PLAYER_LEADERBOARD_PLACE=1` 后到。本方获胜时最后一个对手的名次标签停在 1，要改成 2。
  - 输时（`CONCEDED` 只做标记，等之后的 LOST）名次在 `STATE=COMPLETE` 时定（`Tracker._conclude`），两个候选：LOST 那一刻本方英雄（或另放到 SETASIDE 的本方英雄副本）的名次，和 LOST 之后写到本方英雄上的名次，取没有对手占着的那个。单独出局时后者是与别人重复的旧值（夹具 `bg_two_games`、`bg_reconnect`）；两人同一轮出局时前者是临时值（夹具 `bg_shared_round`）。
  - 从菜单投降（夹具 `bg_concede`）：本方玩家实体上 tag 3479 变 1，紧接着本方英雄得到名次，然后客户端离开这局：没有 `PLAYSTATE`=LOST，也没有 `STATE=COMPLETE`，下一局的 CREATE_GAME 换了种子。所以这一局按那个名次马上结束（`Tracker._left`），不算中断。还活着的对手的名次停在离开那一刻，可能和本方重复。
  - 只剩两人、对方在买牌阶段离开（夹具 `bg_last_leaves`）：本方名次先变 1，之后还要和对方的旧阵容打一场，输了 `PLAYSTATE`=LOST，名次仍是 1。所以名次只认名次标签。对手全部出局后（`BgGame.won_already`）不再提醒、不再模拟。
- **终局阵容**：`PLAYSTATE` 那一刻本方在 PLAY 区的随从，与 HDT 的 FinalBoard 逐个攻防一致。
- **种族**：只带一个 `BACON_SUBSET_<X>` 标签的卡（英雄卡也算）确认种族 X；带两个的不算。其余是玩家点选的，再按卡池随从的 `CARDRACE` 计数补足 5 个；确认的和点选的超过 5 个时卡牌优先（`BgGame.wrong_clicks`）。标签拼写：`MECH`、`QUILLBOAR`、`ELEMENTALS`。完整的 5 个种族不在日志里，从内存读（`GameState.s_instance.m_availableRacesInBattlegroundsExcludingAmalgam`，TAG_RACE 编号），选英雄时就有；读数和卡牌确认的冲突时不收。读到的当作确认的，读不到时才让玩家点（选英雄时和要补全、纠正时）。
- **对手**：
  - 座位号是英雄实体上的 `PLAYER_ID`，不是对局里的 PlayerID。下一个对手看本地玩家实体的 `NEXT_OPPONENT_PLAYER_ID`；第一个对手的这个标签在 CREATE_GAME 的玩家块里，早于 GameType 行。
  - 每个座位恰有一个常驻排行榜英雄：SETASIDE 且 CONTROLLER 不是本方，带名次、酒馆等级、三连。血量 = `HEALTH` + `ARMOR` − `DAMAGE`，护甲分开显示；降到 0 以下即出局。每场战斗另建的英雄副本战后移除，不能用来定座位英雄，但 PLAY 区那个带座位号，用来认这场的对手。
  - 只剩奇数个玩家时会和已出局玩家的旧阵容打（幽灵，英雄 `TB_BaconShop_HERO_KelThuzad`，带那个座位的 `PLAYER_ID`）；幽灵不掉血。
  - 名次在客户端重排排行榜时同一秒里来回跳几十次，所以全体对手面板每批输入只更新一次（`LobbyChanged`）。
- **神明**（大厅有畸变怪时才生效）：大厅的神明是 GameEntity 的 `BACON_GLOBAL_OLD_GOD_DBID`。每个玩家有一个隐藏的 `BG_OldGod`，它的 `BACON_EVOLUTION_CARD_ID` 是哪个神明（战后会被改写，开战时的才对）；对手每场另建一个，建在本方名下、布阵前才交给对手（`Tracker._deity_of` 按当前控制者取最新的）。大小在玩家实体的 `BACON_OLD_GOD_ATTACK`/`HEALTH`，对手的写在假玩家上、战后归 0。模拟必须带上双方神明和回合数（范达尔的技能第 7 回合起才复制），缺一样就会把输的战斗算成必胜（`tests/test_sim.py` 的 `BgsimTest`）。
- **其他标签**：异常规则是 `BACON_GLOBAL_ANOMALY_DBID`。`TURN` 奇数是买牌阶段，偶数是战斗；商店是买牌阶段 PLAY 区里不归本方的随从和酒馆法术（法术占最后一格）。刷新、冻结、升本是本方的 `BLOCK_START BlockType=PLAY`，实体 `TB_BaconShop_8p_Reroll_Button`、`TB_BaconShopLockAll_Button`、`TB_BaconShopTechUp0N_Button`。铸币 = 本方玩家实体的 `RESOURCES` + `TEMP_RESOURCES` − `RESOURCES_USED`。
- **时空扭曲**：每局两次（`BACON_TOTAL_TIMEWARPS_FOR_GAME`=2），目前都在第 6、9 回合的买牌阶段开头：GameEntity 的 `BACON_TURNS_UNTIL_ALT_TAVERN` 每回合减 2，到 0 那回合来，`BACON_ALT_TAVERN_IN_PROGRESS` 标出那 30–45 秒；来源 `BG34_BlackMarket`。选项归本方、在 SETASIDE，选中的进手牌。倒计时和时空币（本方的 `BACON_ALT_TAVERN_COIN`）游戏自己显示。
- **选择分类**：`TB_BaconShop_Triples_01` 是三连奖励，来源为 HERO_POWER 的是英雄技能，其余是发现；饰品和任务按来源卡和选项类型判断。
- **重连**（夹具 `bg_reconnect`）：同一 `GAME_SEED` 再来一个 CREATE_GAME，重发全部状态。HDT 把重连时刻记成这局的 StartTime，按开局时间找 HDT 记录时要把重连时刻也算上。
- **意外中断**：客户端崩溃或退出时日志就停在那里；再启动会新建 `Logs\Hearthstone_<时间>` 目录，`Power.log` 要到进了对局才有。新目录一出现就算客户端重启了，没打完的对局标为 `interrupted`；重连回同一局就接着显示（`GameResumed`），进了别的对局，旧的那局不入库（`tests/test_tail.py`）。
- **多局日志**：本方 PlayerID 每局都会变（按 CREATE_GAME 分段解析）。`GAME_SEED` 每局唯一，是数据库主键。
- **观战**：`Begin Spectating`（不含"2nd"）到 `End Spectator` 之间开始的对局不入库。行的格式取自 Firestone 的 MIT 转换器，还没在真实日志里见过：第一次观战后核对并做夹具。
- **日志文件**：只跟名字最大的 `Logs\Hearthstone_<时间>` 目录，否则会把旧对局当直播重放；客户端退出时 `Power.log` 改名为 `Power_old.log`。`log.config` 的 `[Power]` 需要 `LogLevel=1`、`FilePrinting=True`、`Verbose=True`；安装目录的 `client.config` 还要有 `[Log]` `FileSizeLimit.Int=-1`（HDT 和 Firestone 都写），否则 `Power.log` 到约 10 MB 就不再写，浮窗停在那一刻（2026-12-15 在没装 HDT 的机器上，第二局中途停在 10,247,254 字节）。
- **日志里没有的**：分数和本局的 5 个种族，都从内存读（分数在 `GameState.s_instance.m_gameEntity` 的 `RatingChangeData`：`_NewRating` 和 `_RatingChange`，局末才有）。每局（和每次重连）一个新的 `GameState`，`Session._read_memory` 按它第一次出现时的对局认读数属于哪局。试过把 EndOfGame、Net、Packets、Bob、Rachelle、Ben、Party、Zone 类日志全开（2026-12-15）：`Net.log` 只在登录和局末记 `OnNetCacheObjReceived SAVE --> NetCacheBaconRatingInfo`，不写数值。不必再试。
- **译名**以卡牌文本为准，不要猜（ABERRATION 是"畸变怪"）；查不到官方译名的用中性说法（anomaly 写"规则"）。

## 代码约定

- 分层：`logparse` → `game`/`events` → `store`、`stats`、`hdt`、`memory`、`cards`、`guides`、`share`、`sim`、`pool` → `panels/`（纯数据面板）→ `session`（事件变面板、入库、模拟请求、动画对齐）→ `layout`、`overlay`、`window`（tkinter）→ `app`。新功能先在 `panels` 出面板数据并写测试，最后才动 tkinter。
- 事件带的 `game` 是活对象，事件在整批输入解析完后才处理：要看事件那一刻的状态，用 `Event.state` 快照或事件自带的副本（`CombatStarted.at_start`）。
- 按区域找实体用 `Game.in_play`（解析器在设 `ZONE` 时维护），不要遍历 `Game.entities`（局末上万个）。
- **动画对齐**：战斗开始时 `Session` 拿那一刻的副本显示，并用真实阵容请求"本场"模拟；直到画面时钟到下一回合或 `STEP=FINAL_GAMEOVER` 才切回现状，结束面板也等最后一场演完；最多等 `SCREEN_WAIT`。没有 PowerTaskList 行时（夹具、回放）不等。
- 数据库按 `PRAGMA user_version` 迁移：改表时改 `SCHEMA`、加大 `SCHEMA_VERSION`，在 `MIGRATIONS` 末尾加从上一版升级的 SQL。
- 面板内容没变时不重绘。窗口不抢焦点，只在炉石在前台时显示，叠放顺序固定（`window` 里的 `stack`）。
- **发布与自动更新**：`tools/release.py` 用已提交的文件打包并签名（私钥不进仓库，公钥在 `update.RELEASE_KEYS`），出两个包：只有程序的更新包，和给新玩家的完整包（再加 `tools/runtime.py` 做的 Windows Python `runtime/<编号>/` 和双击用的 `酒馆罗盘.exe`）。更新包只能有旧版 `update.TOP` 认的顶层项、清单的 `python` 留在 3.12：自己装 Python 的旧浮窗靠它升级，再自己取运行环境。浮窗只装签名对、比自己的 `BUILD` 新的版本；运行环境编号变了才下完整包，在那里跑通 `update.SMOKE` 才用。`酒馆罗盘.exe` 是运行环境里 Python 官方签名的 `pythonw.exe` 的副本（`tools/boot.py` 是它的 `sitecustomize.py`），不要换成自己编译的 exe：没签名会被 SmartScreen 拦。替换、换运行环境、回滚和让 `酒馆罗盘.exe` 跟上运行环境都由 `TavernCompass.pyw` 在导入本包之前做，所以启动器只用标准库、不导入本包。`deploy.sh` 写入当时的 `BUILD` 并清掉 `.update`，不动 `runtime/`：部署的副本和玩家一样从发布页取运行环境。
- **随炉石开关**（用户 2026-12-17 要求）：Windows 上双击和开机启动的都是等待进程（`TavernCompass.pyw` 的 `Waiter`），炉石进程出现时它用 `--now` 拉起浮窗，浮窗在炉石进程消失 20 秒后退出（`follow.py`），所以 `watch.sh` 里浮窗进程跟着炉石起停是正常的。开机启动项（`HKCU\...\Run` 的 `TavernCompass`）是本程序在自己的两个目录和炉石日志设置之外唯一写的地方。
- 卡牌表 `taverncompass/data/bg_cards.json` 由 `tools/make_cards.py` 从 HearthstoneJSON 的 zhCN `cards.json` 生成，新补丁加卡后重新生成。

## 界面原则

- 定下的原则：游戏界面上一眼能看到或一想就知道的不做（回合、自己的等级和名次、对手的血量和等级、本局种族、商店里的三连和对子、上回合胜负、时空扭曲倒计时和时空币、操作说明）；只是过去对局的记录、对眼下决定没有直接帮助的（自己用某英雄、某种族、某张卡的战绩，上一场的模拟）不在对局中显示，放到两局之间和 `--stats`。浮窗只放游戏不显示、玩家不方便算、马上用得上的。
- 布局：游戏画面是居中的 4:3 区域，两边是空的竖条（1920×1080 时各约 225–230 像素宽）。主窗口在左边竖条从排行榜顶往下，全体对手在它下面；攻略（有网络时是本局推演）在右边竖条顶上，随从表在它下面；顶部横幅在酒馆老板上方；悬停卡在排行榜头像旁边；小标记贴在商店卡和英雄选项上。游戏各部分的几何（HDT 的）在 `layout.py` 和 `tools/preview.py`。改布局时加大 `window.LAYOUT`，玩家保存过的位置会被清掉。
- 竖条窄：这些窗口用小一号字（`Panel.compact`），卡名按宽度装行，叠在别的窗口下面的最高到竖条底，放不下就分页。加内容后用 `tools/preview.py` 的整屏示意图确认没压到游戏。
- 尺寸：按 1920×1080 全屏、桌面缩放 125% 设计；雅黑 10 号一个汉字约 17 像素、8 号约 14 像素。别的分辨率和缩放下字号按炉石窗口的高度和屏幕缩放换算（`layout.text_scale`，4K、150% 是 1.67 倍），和游戏画面保持同样比例；像素写死的只有边距。
- 文案像游戏里的提示，不像说明书：数字和短词（“6 本”“满伤 5”“11% 出货”），不写整句、不加括号说明、不用“·”串联（同一行的几项用两个空格隔开，`base.SEP`），不加“约”“至少”这类缓冲词，一眼能懂的不加标签。后果仍写成条件式（“输了可能死”；模拟时“输了 X% 会死”是输的那些里死的比例），不写成预测。
- 要马上处理的用带底色的样式（`overlay.CHIP`）：`hot` 商店里有的、攻略或推演还要的核心卡（缺的，或还没三连的），在卡单里就地高亮：看到就买，没有就刷新；时空扭曲时攻略推荐的选项（卡单里的，或要点里按全名写的）；商店里的辅助卡只用金色字，不是必买，`alert` 可能被打死，`win` 可能斩杀；新出现时闪几下，之后常亮。
- 看界面：`tools/preview.py 输出目录 [--guides 目录]`。Tk 要带 Xft，否则中文会变成 `\u` 转义（anaconda 的 Tk 就没有）：Debian/Ubuntu 上用系统的 `python3-tk`。

## 战斗模拟

- 引擎是 HSBRSIM 的 `rust/`（AutoTavern 引擎的 MIT 分支），用我们的 fork（lihan3238/HSBRSIM）的 `tc-pin` 分支（卡牌数据换成了正式服现行平衡，HearthstoneJSON 260263），按 Cargo git 依赖固定在提交 `ddab77e`，不拷进仓库。`sim/`、`tools/complab`、`ai/arena` 固定同一个提交：顾问网络读的卡牌编号和观测由它定，三处一起改，改了要重新训练。引擎的错误改在 fork 上，每个修复一个分支并向上游提 PR（Gallo13th/HSBRSIM#2–#9），`tc-pin` 合并全部修复。发布的 exe 旁边放 `NOTICE.txt`（MIT 要求）。`sim/` 是薄壳 `bgsim`（协议和输入映射写在 `sim/src/main.rs` 开头）；伤害上限、致命和伤害区间在 Python 端（`sim.odds`）。Windows 版 `cargo build --release --target x86_64-pc-windows-gnu`；拉依赖慢就设 `CARGO_NET_GIT_FETCH_WITH_CLI=true`。
- 两种用法（`sim.OddsWorker`，后台线程，只算最新一次）：战斗动画中用当场真实阵容；买牌阶段用你现在的阵容对下个对手上次交手时的阵容，只在那阵容不超过 2 回合时（`SIM_MAX_AGE`：更旧的阵容 11 场里 5 场说必胜实际输了）。
- 刷新概率（`pool.py`，攻略块的“刷一次”）：卡池份数按 hearthstone.wiki.gg（设计师 2024 年的推文：随从 1–7 级每种 15/15/13/11/9/7/5 份，金色占 3 份；商店 1 级 3 个随从，2、4、6 级各加 1），减去看得到的（自己的场面和手牌、对手上次的阵容），按不放回抽样算。看不到的被拿走的份数会让真实概率更低：算出的是上限。
- 准确率看 `tools/simeval.py`（开战时真实阵容：最可能的结果约九成猜对）；没猜对的多是按印刷数值跑的卡（`simeval` 末尾列出）。
- 出牌建议（`sim/src/recruit.rs`、`advise.rs`）：网络在 `ai/` 训练，`ai/tcai/export.py` 导出成 `ai/advisor.safetensors`（不进 git；发布和部署时放在 bgsim.exe 旁边，没有它浮窗就不给建议），导出后用 `--check` 核对 bgsim 和 PyTorch 的输出。引擎还原不了的：异常规则、酒馆随从的全局加成（只还原了元素的）、饰品和任务的进度、对手的神明大小。搜索预算 400 ms 单核（`sim.AdviceWorker`）。同一台机器上 Windows 版的前向比 WSL 里慢约 1.5 倍；mingw 的 `expf` 比 glibc 的慢 15 倍，所以 `net.rs` 用自己的 `exp`。
- 本局推演（`sim/src/plan.rs`、`sim.PlanWorker`）：有网络时右边竖条默认显示它，不显示手写攻略（菜单里可换回，bgsim 出错时也退回攻略）。网络从当前招募阶段自己打 16 局到终局，前向占 99% 的时间：一次单核 2–7 秒，Windows 上 3–11 秒（一局 40–140 次前向，批量跑也只快 1.5 倍：矩阵乘法已经接近单核峰值）。所以每回合只问一次，在日志进入买牌阶段时（画面还要演 12–45 秒战斗），用单独的 bgsim 进程，不让出牌建议等。对手先按机器人的打法补上没交过手的回合（`catch_up`），不补时推演太乐观。名次分布和前四比例只进 bgsim 的输出和 trace（评估用），不上界面：那是预测，而且前期不准（对手的英雄技能还不知道，推演里没有；现在的网络拿厨师曲奇从第 1 回合推演前四 0%，那局实际第 1）。
- 跟哪个流派（`sim/src/comp.rs`）：推演的标题点开有三种，自由（网络自己的打法，默认）、自动（跟最贴近的那篇；每回合对最合适的 3 篇各推演 8 局、同一组随机数，这局累积下来别的好出两个标准误才换，`Session._auto_pick`）、钉住一篇。跟着的流派按攻略的核心、辅助、过渡、饰品和成型给买卖、选择、升本和刷新加减 logit（核心 4，量法和结果在 `WEIGHT`），出牌建议的搜索和推演都带上；价值不变，所以跟流派代价太大时搜索会离开它。名次只用来挑，不上界面。

## 社区数据与攻略

- 运行时数据在 `%APPDATA%\TavernCompass\`：`games.sqlite`、`commons.sqlite`（社区集合）、`identity.json`（本机钥匙，不外传）、`community_stats.json`、`comp_ratings.json`、`config.json`、`error.log`、`update.log`、`guides\`（`社区\` 子目录由同步程序维护，文件名是攻略编号）、`logs\`（每局匿名化的日志，`gamelog.Keeper`）、`cards\`（卡图，`cardart.py`）。
- 攻略按内容寻址（`guides.comp_id`）：同一文本处处同号，`GuideBook` 按编号去重（玩家的、社区的、程序附带的 `guides/` 依次优先），还没有评级时，被别的攻略 `基于` 的让位。改 `comp_id` 的归一化会改掉所有编号，等于让全网攻略换名：不要改。
- 社区数据是带签名的条目组成的集合（`taverncompass/commons/`，只用标准库，浮窗和节点共用；协议见 `docs/protocol.md`，设计取舍见 `docs/decentralization.md`）。各处的结果必须一致：凡是二选一都留编号小的，`check` 只看条目本身和收到的日期；判定有效性的代码（签名、正文规则、合并规则）一改，旧副本和新副本就会分叉，所以要改就提升条目版本 `v`。对局用每局推出的一次性钥匙签名（`Identity.for_game`），不要改成主钥匙：那会让一个玩家的所有对局可被关联。
- 统计和攻略评级在 `ItemStore` 和 `ratings.py` 里算，浮窗用自己的副本加本机对局算（`Sync.write_ratings`），不用节点算的数。浮窗的副本只有最近 28 天对局里按编号抽的样本（`OverlayStore`，见 `docs/protocol.md`）：所有浮窗必须用同一条抽样规则，改它会改掉每个浮窗的数，但不改什么条目有效。评级的做法（按地标回合的阵容认流派，和同一回合在走攻略的人比，每篇单独评级并定状态，淘汰每次从数据重算、不是删除）和参数见 `docs/comp-rating.md`，都在 `tools/guidesim.py` 的模拟社区里量过，改之前先跑它比较（`tests/test_ratings.py`）。管理（`hide`、`block`）只管本机的副本，不传播删除。
- **真实对局进训练**全在程序里完成，不靠开发脚本：浮窗存下每局的匿名日志，同步线程用 `trace.py` 提取决策轨迹，开了上传就作为 `trace` 条目传给节点；训练端 `ai/tcai/pull.py` 从节点拉，`tcai.human` 经 bgsim 的 `replay` 核对后转成样本。改了 `trace.from_log` 的输出就加大 `trace.VERSION`：浮窗更新后会用存着的日志重新提取、重新上传。
- 浮窗端（`share.py`）的同步线程总在跑（算统计、写社区攻略），默认连项目的公共节点 https://bg.lihan3238.com（`config.DEFAULT_NODES`，跑在维护者的服务器上，经 Cloudflare），`config.json` 的 `nodes` 写了就用它，写空表就不联网（另两处联网：悬停卡名时从 HearthstoneJSON 下卡图，`cardart.py`，菜单里可关；自动更新，`update.py`，`auto_update`）。联网、上传、自动更新不放进右键菜单，只在 `config.json` 里改（用户 2026-12-18 定的）；上传默认开（`share_enabled`，用户 2026-12-17 定的：各客户端的对局都作为数据来源），配置里还没有这个键时，空闲面板提示一次并写进配置；`--share-preview` 打印将要上传的内容。测试里用 `items.DIFFICULTY` 降低工作量。
- 浮窗怎么挑节点拉取、推送、介绍节点写在 `share.py` 开头；自己的条目只推给配置的节点：随便挑的节点能按来源地址把一个玩家的对局串起来。节点的公开 `GET` 会被浏览器和 CDN 缓存 60 秒（`app.CachePolicy`），随访问者变的 `GET` 要自己设 `private`。
- 仓库的 `guides/` 是种子攻略（CC0）：`匿名.txt` 是一位玩家自拟的 19 个流派，`Claude.txt` 是 2 个按卡牌文本、对照实战前三名阵容写的，`推演.txt` 是 10 篇用 `tools/complab.py` 推演改的新版本（`基于` 原篇，评级都是“待验证”）。建、改、删攻略的流程（只认实战阵容，推演只改卡单）在 `ai/README.md` 的“流程”。

## 待做（按价值排序）

1. **模拟输入还缺的**：饰品和任务奖励的进度计数（只传了持有哪些）、英雄技能的数值（`power_data` 已传，引擎只认 `sim/src/side.rs` 的 `POWER_DATA` 里映射过的）、异常规则；对手阵容只取 `NUM_TURNS_IN_PLAY` ≤ 1 的随从（Firestone 的做法）。
2. **计数**还缺要按卡认的：雏龙、体积扩大器、甲虫、永恒骑士、星元自动机的下一只多大、娜迦的法术计数（tag 3809）。
3. **悬停卡补全**：对手的神明（`SecretDeityDnt` 的 `BACON_EVOLUTION_CARD_ID`）、投降或掉线（tag 3479）、饰品和任务奖励。
4. **边界情形实测**：Duos（`GT_BATTLEGROUNDS_DUO*`，名次按队伍 1–4；排行榜位置 = 队伍名次 × 2 − `BACON_DUO_PLAYER_FIGHTS_FIRST_NEXT_COMBAT`）、投降后 HDT 记的名次（第一次是 HDT 没开时）、英雄重随（同一实体 `CHANGE_ENTITY` 换卡，`BACON_NUM_MULLIGAN_REFRESH_USED`）、观战。
5. **截图核对**：酒馆老板的按钮和金币位置；英雄选项上的小标记、悬停卡的位置（商店卡上的已核对）；游戏是不是一直显示异常规则（是的话就不再显示）。
6. **攻略里的变体**：一篇攻略写几种成型方向（比如前期和后期的核心不同），节点分别统计。
7. **对局可信度**：签名只防篡改不防编造。在同一大厅的多个上传者之间交叉核对（名次、英雄互不冲突），没人核对的大厅降权。
8. **去中心化的下一步**（`docs/decentralization.md`）：浮窗的管理界面（下架、屏蔽钥匙）、DHT 节点发现、数据包分享码。

不做：悬停是哪个头像（读内存也能拿到，光标位置已经够用）、对手昵称和分数、Duos 队友阵容、"断线重连"跳过动画（在干预连接）。
