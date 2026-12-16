# 酒馆罗盘 TavernCompass

开源的炉石传说酒馆战棋浮窗助手，为国服（网易）客户端设计，界面是中文。它读游戏自己写的日志，另外从游戏内存里只读两样日志里没有的：本局的 5 个种族和局末分数。它把游戏不显示、也不方便自己算的信息，放在游戏画面两边的空白处。流派攻略和全局统计由玩家共建，数据去中心化保存。

> An open-source Hearthstone Battlegrounds overlay for Windows, built for the Chinese (NetEase) client. It reads the game's own log, and from the game's memory, read-only, just the lobby's five tribes and the rating after a game: no writing, no injection. Comp guides and anonymous game results are signed items: every overlay keeps a full copy and computes the statistics itself, and community nodes only relay them, so the community does not depend on any server. UI and docs are in Chinese.

![第 9 回合的示意图](docs/images/overlay.png)

示意图：深色的是浮窗，彩色框是游戏自己的界面区域。浮窗只占游戏画面两边的空白竖条和顶部正中。图由 `tools/preview.py` 用测试对局生成，不是真实截图；左上的“建议”来自还在训练的网络，发布的程序还没带网络。

## 功能

对局中：

- **致命提醒**：下一个对手上次的阵容全活就能打死你时，标红提醒；反过来能斩杀对方时，标绿提醒。
- **战斗模拟**：开战时用双方的真实阵容模拟 1 万场，给出胜负比例和伤害区间。结果等战斗动画演完才更新，不会提前剧透。
- **对手阵容**：下一个对手上次的阵容一直显示；鼠标停在排行榜的头像上，可以看任意一家的阵容。
- **流派攻略**：按本局的种族挑出离你最近的流派，列出你已有的核心卡和还缺的；商店里有还要的核心卡（缺的，或还没三连的）时，卡单里那张卡亮起黄底，商店里那张卡上也做标记；商店里的辅助卡用金色字标出。流派名后面是从对局里算出的评级（“T1 37局”，带 ? 是初步的），对局不够时是作者写的评级。
- **选英雄**：给出统计数据和攻略推荐。本局的 5 个种族从游戏内存里读出，不用自己点。
- **时空扭曲**：标出每个选项和你场面的契合程度，以及你跟的攻略推荐了哪些。
- **出牌建议**：买牌阶段给出下一步（买哪张、打出放第几位、卖哪个、升本、刷新、冻结、选哪个），要买的那张商店卡上也做标记。建议来自训练出的神经网络，再在模拟引擎里推演几步挑最好的；只用你看得到的信息，对手的阵容是上次交手时的。程序目录里有网络文件 `advisor.safetensors` 时才有（还没有发布训练好的网络），右键菜单里可以关掉。
- **卡图**：鼠标停在浮窗里的卡名上，旁边显示这张卡的图。第一次用到某张卡时从 HearthstoneJSON 下载，存进 `%APPDATA%\TavernCompass\cards\`；不想联网可以在右键菜单里关掉。

两局之间：对局总结（含分数变化，不需要 HDT）、逐回合复盘、本次会话的战绩；用 `python -m taverncompass --stats` 可以看你自己的长期统计。

游戏界面上看得到的（回合、血量、等级、种族等）不重复显示。浮窗只在炉石处于前台时出现，可以拖动，按 1920×1080 全屏设计。

## 安装

1. 安装 [Python](https://www.python.org/downloads/windows/) 3.12 或更高版本（Windows 版安装包），不需要其他依赖。
2. 从本仓库的 [Releases](https://github.com/lihan3238/TavernCompass/releases)（发布页）下载最新的 `TavernCompass-版本号.zip`，解压到一个你有写权限的目录（不要放在 `Program Files` 里）。压缩包里已经带了战斗模拟程序 `bgsim.exe`。
3. 双击 `TavernCompass.pyw` 启动。出了问题，看 `%APPDATA%\TavernCompass\error.log`。

**自动更新**：浮窗每 6 小时查一次有没有新版本。有的话在后台下载，核对发布签名（Ed25519，一种数字签名算法：只有发布者的私钥能签，改过一个字节都通不过）和文件哈希，解压到程序目录下的 `.update\`。等到没在打对局、炉石也不在前台时，浮窗自己重启换上新版，不打扰你。新版本启动失败，或者在头 3 分钟里崩溃，会自动换回旧版，之后也不再装那个版本。新版本先从你设置的社区节点找，再找 GitHub 的发布页。只发送这两个请求和程序版本号。不想自动更新，在右键菜单里关掉。直接从源码（git 仓库）运行时不会自动更新。

炉石要开着日志：在 `%LOCALAPPDATA%\Blizzard\Hearthstone\log.config` 的 `[Power]` 段里，写上 `LogLevel=1`、`FilePrinting=True`、`Verbose=True`；再在炉石安装目录的 `client.config` 里写上 `[Log]` 和 `FileSizeLimit.Int=-1`，否则日志写到 10 MB 就停（常常在对局中间）。装过 HDT（Hearthstone Deck Tracker，炉石记牌器）的电脑已经配好；没配好时，浮窗会提示。

## 流派攻略

攻略是纯文本文件，格式见 [docs/guide-format.md](docs/guide-format.md)。浮窗从三个地方读攻略：

- 你自己放进 `%APPDATA%\TavernCompass\guides\` 的；
- 从社区节点同步来的；
- 程序附带的种子攻略（`guides/`）。

## 社区数据

社区数据（匿名对局、攻略、赞）没有中心服务器：每条都带作者的签名，每个浮窗都存一份完整的副本，自己算统计和攻略排名。节点是一个小网站，任何人都能开，用来交换数据，也可以在上面：

- 发布攻略，也可以在别人的攻略基础上改进；
- 看攻略的实战评级：在第 6、8、10、12 回合走上这个流派的玩家，比同一回合还活着的人平均好多少名（[docs/comp-rating.md](docs/comp-rating.md)）；
- 看英雄和卡牌的统计。

要连上节点，在 `%APPDATA%\TavernCompass\config.json` 里写上节点地址，写几个都行：

```json
{"nodes": ["https://节点地址"]}
```

连上后，浮窗会同步社区数据。**上传默认关闭**，在右键菜单里打开。上传的是匿名记录，不带昵称、账号和具体时间，每局用单独的钥匙签名，别人无法把你的几局串起来；开了上传，每局还会上传这局的决策轨迹（每一步的局面和你的操作，给出牌建议的网络学习用，见 [docs/protocol.md](docs/protocol.md)）；为此浮窗把每局匿名化的日志存在 `%APPDATA%\TavernCompass\logs\`（最多 300 MB，`config.json` 写 `"keep_logs": false` 就不存）。打开前，可以先用 `python -m taverncompass --share-preview` 看会传什么。没有节点时，也可以用数据包交换：`--export-items 文件` 导出，`--import-items 文件` 导入。

- 协议和上传的字段：[docs/protocol.md](docs/protocol.md)
- 为什么这样设计：[docs/decentralization.md](docs/decentralization.md)
- 自己开节点：[node/README.md](node/README.md)

## 读游戏内存

本局的 5 个种族和局末分数不在日志里，浮窗像 HDT 和 Firestone 一样从游戏内存里读：只读，不改内存，不注入，只读这两样游戏界面上本来就显示的东西。网易的用户协议禁止“读取”游戏数据的第三方程序，按字面连只读日志的工具也算在内；目前没见过因为 HDT 或 Firestone 封号的公告，但风险由你自己判断。不想读，在右键菜单里选“不读游戏内存”：种族改为选英雄时点一下补上，分数只在 HDT 开着时从它的记录里读。

## 已知限制

- 炉石升级 Unity 版本后，读内存可能失效（`error.log` 里会写），要等更新；这期间种族要点选。
- 模拟还没算饰品、任务奖励和异常规则；出牌建议推演时也不知道这些。
- 双人模式还没有实测。

## 参与

欢迎写攻略、开节点、写代码，见 [CONTRIBUTING.md](CONTRIBUTING.md)。报告问题时请附上 `error.log`，不要贴原始的 `Power.log`：里面有你的 BattleTag（暴雪账号昵称）。

## 许可

- 代码：[AGPL-3.0](LICENSE)（开源许可：修改后发布或拿来提供网络服务，都要公开源码）。
- 读内存的方法和数据结构位置：来自 [UnitySpy](https://github.com/Zero-to-Heroes/unity-spy-.net4.5)（Firestone 用的读取库），MIT 许可，声明在 `taverncompass/memory.py` 末尾。
- 战斗模拟引擎：[HSBRSIM](https://github.com/Gallo13th/HSBRSIM)（开源的酒馆战棋战斗模拟器），MIT 许可，见 `sim/NOTICE.txt`。
- 攻略：版权归各自作者，按文件里写的许可使用；种子攻略是 CC0（放弃全部权利）。
- 卡牌数据和卡图：来自 [HearthstoneJSON](https://hearthstonejson.com/)（社区维护的炉石卡牌数据），版权归暴雪娱乐；卡图只在你的电脑上下载和缓存，不随程序发布。

本项目与暴雪娱乐、网易无关。
