<div align="center">

<img src="node/web/static/favicon.svg" width="96" alt="">

# 酒馆罗盘 TavernCompass

**国服炉石传说酒馆战棋的开源浮窗：致命提醒、战斗模拟、对手阵容、流派攻略，<br>还有一个用玩家真实对局训练的出牌 AI。**

[![最新版本](https://img.shields.io/github/v/release/lihan3238/TavernCompass?label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases/latest)
[![下载](https://img.shields.io/github/downloads/lihan3238/TavernCompass/total?label=%E4%B8%8B%E8%BD%BD&color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases)
[![许可](https://img.shields.io/github/license/lihan3238/TavernCompass?label=%E8%AE%B8%E5%8F%AF)](LICENSE)
[![Stars](https://img.shields.io/github/stars/lihan3238/TavernCompass?style=social)](https://github.com/lihan3238/TavernCompass/stargazers)

[下载](https://github.com/lihan3238/TavernCompass/releases/latest) · [社区站](https://bg.lihan3238.com) · [功能](#功能) · [出牌 AI](#出牌-ai训练中) · [社区](#社区没有中心服务器) · [安装](#安装) · [参与](CONTRIBUTING.md)

</div>

![第 9 回合的示意图](docs/images/overlay.png)

<sub>示意图：深色的是浮窗，彩色框是游戏自己的界面区域，浮窗只占游戏画面两边的空白竖条和顶部正中。图由 `tools/preview.py` 用测试对局生成，不是真实截图；左上的“建议”来自还在训练的网络，发布的程序还没带网络。</sub>

> An open-source Hearthstone Battlegrounds overlay for Windows, built for the Chinese (NetEase) client: lethal warnings, combat simulation, opponents' boards, comp guides, and a move advisor in training (a network that plays itself and players' real boards in a full rules engine; players' opt-in decision traces). It reads the game's own log, and from memory, read-only, just the lobby's tribes and the rating: no writing, no injection. Guides and anonymous results are signed items that every overlay keeps and checks itself; community sites such as [bg.lihan3238.com](https://bg.lihan3238.com) only relay them, so nothing depends on a central server. UI and docs are in Chinese.

## 为什么用它

- **为国服做**：中文界面，网易客户端，从 1080p 到 4K、各种缩放自动适配，和游戏画面同比例。
- **只给你算不过来的**：回合、血量、等级这些游戏里一眼能看到的不重复显示；浮窗只放游戏不显示、自己不方便算、马上用得上的。
- **不剧透**：战斗模拟的结果等战斗动画演完才更新。
- **不打扰**：只在炉石在前台时出现，不抢焦点；新版本在你不打对局时静默装好，装坏了自动回滚。
- **安全**：只读游戏日志和两样界面上本来就显示的内存数据，不改内存、不注入、不碰网络连接。
- **数据属于玩家**：免费开源，没有广告；攻略和统计由玩家共建，每个浮窗都存一份全部攻略和最近对局，不依赖任何公司的服务器。

## 功能

对局中：

- **致命提醒**：下一个对手上次的阵容全活就能打死你时，标红提醒；反过来能斩杀对方时，标绿提醒。
- **战斗模拟**：开战时用双方的真实阵容模拟 1 万场，给出胜负比例和伤害区间。
- **对手阵容**：下一个对手上次的阵容一直显示；鼠标停在排行榜的头像上，可以看任意一家的阵容。
- **流派攻略**：按本局种族和你手里的牌自动挑最合适的流派，列出已有的和还缺的核心卡；商店里有还要的核心卡时，卡单和商店那张卡一起亮起来。流派名后面是从对局里算出的评级（比如 T1）。点开标题可以固定跟一篇，选“自动选”就交还给它。
- **推荐阵容**：开局还看不出方向时，网络每回合从你现在的局面自己打 16 局到终局，用打进前四的那些局的阵容当目标，直到你手里的牌对上某篇攻略。
- **刷新概率**：攻略里还缺的卡，刷一次能出现的概率，按卡池余量和看得到的卡算。
- **选英雄**：给出统计数据和攻略推荐。本局的 5 个种族自动读出，不用自己点。
- **时空扭曲**：标出每个选项和你场面的契合程度，以及攻略推荐了哪些。
- **出牌建议**：买牌阶段给出下一步：买、打出、给谁、卖、升本、刷新、冻结、选哪个。见“出牌 AI”。
- **卡图**：鼠标停在浮窗里的卡名上，旁边显示这张卡的图（第一次用到时下载，右键菜单里可以关）。

出牌建议、商店标记和时空扭曲都朝同一个目标走，不会各说各的。

两局之间：对局总结、逐回合复盘、本次会话的战绩。在程序文件夹里运行 `run-console.bat --stats`，可以看长期统计、每篇攻略的评级和认不出的卡名。

## 出牌 AI（训练中）

出牌建议来自一个神经网络，不是查表：

- **在模拟引擎里练**：一半对局和自己、过去的自己同桌，一半和照真实对局阵容走的对手同桌，只按最后的名次学。
- **在你的局面里想几步**：每次给建议前，在引擎里推演候选动作，挑最好的。只用你看得到的信息，对手的阵容是上次交手时的。
- **贴着真实的大厅**：开了上传的浮窗，每局结束后把这局的操作记录（每一步的局面和你的操作，匿名）传给社区站；训练用的对手、开局和考试都来自这些真实对局。
- **随自动更新送达**：网络达标后放进发布包。没有网络文件时不给建议，右键菜单里也可以关掉。

现在还在训练，还没有发布网络。代码和训练记录在 [`ai/`](ai/README.md)。

## 社区：没有中心服务器

![社区站的流派页](docs/images/community.png)

在社区站 [bg.lihan3238.com](https://bg.lihan3238.com) 可以：

- 发布流派攻略，也可以在别人的攻略基础上改进；
- 看攻略的实战评级：走上这个流派的玩家，比同一回合在走攻略的人平均好多少名，以及哪些攻略已淘汰、为什么（[docs/comp-rating.md](docs/comp-rating.md)）；
- 看英雄和卡牌的统计；
- 下载浮窗（它镜像了 GitHub 的发布页，GitHub 打不开时用它）。

浮窗默认连这个社区站，自动同步攻略和统计。社区数据（匿名对局、攻略、赞、操作记录）不归任何人：每条都带发布者的数字签名，改一个字签名就对不上；每个社区站都存一份完整副本，每个浮窗也存着全部攻略和最近四周的对局，自己算统计和排名，不用相信哪个网站算的数。社区站谁都能开，开了以后互相同步；一个站关了，数据还在别处。

**你打的对局默认匿名上传**，算进英雄统计和攻略评级，也给出牌 AI 训练用。记录不带昵称、账号和具体时间，每局用一把新密钥签名，别人没法把你的几局对到同一个人；而且只传给你自己连的社区站。

这些都在 `%APPDATA%\TavernCompass\config.json` 里改：

| 写上 | 效果 |
| --- | --- |
| `"share_enabled": false` | 不上传对局 |
| `"keep_logs": false` | 不在本机存匿名化的对局日志（操作记录从它提取，最多占 300 MB） |
| `"nodes": ["https://bg.lihan3238.com", "https://另一个社区站"]` | 连几个社区站，它们会互相认识 |
| `"nodes": []` | 一个社区站也不连 |

想看会传什么，运行 `run-console.bat --share-preview`。连不上社区站时，也可以用数据包交换：`run-console.bat --export-items 文件` 导出，`--import-items 文件` 导入。

- 协议和上传的字段：[docs/protocol.md](docs/protocol.md)
- 为什么这样设计：[docs/decentralization.md](docs/decentralization.md)
- 自己开社区站：[node/README.md](node/README.md)

### 流派攻略

攻略是纯文本文件，放进 `%APPDATA%\TavernCompass\guides\` 就能用；格式和浮窗从哪些地方读攻略见 [docs/guide-format.md](docs/guide-format.md)。

## 安装

不用装 Python，也不用管理员权限：

1. 在社区站 [bg.lihan3238.com](https://bg.lihan3238.com) 点“下载浮窗”，或者从 [Releases](https://github.com/lihan3238/TavernCompass/releases)（发布页）下载 `TavernCompass-版本号.zip`（约 19 MB）。名字里带 `-update` 的小压缩包是自动更新用的，不用下它。
2. 解压到一个你有写权限的地方，比如 `D:\`（不要放在 `Program Files` 里）。
3. 打开解压出来的 `TavernCompass` 文件夹，双击 `酒馆罗盘.exe`。只要双击这一次：以后炉石一开浮窗就出来，炉石关了浮窗也退出，开机后也是这样。

出了问题，看 `%APPDATA%\TavernCompass\error.log`。浮窗只往程序文件夹和 `%APPDATA%\TavernCompass` 里写东西，另外写一项开机启动和炉石的日志设置（见下），不改系统设置。

**随炉石开关**：双击后，后台留一个很小的等待进程（任务管理器里是一个 `pythonw.exe`），每 3 秒看一眼炉石开了没有：炉石启动就打开浮窗，炉石关掉 20 秒后浮窗退出。它把自己登记为当前用户的开机启动项（注册表 `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run` 下的 `TavernCompass`）。

- 右键菜单的“退出酒馆罗盘”只关掉这一次的浮窗，下次开炉石时它会再出来。
- 不想要这样，在右键菜单里把“随炉石自动开关”点成“关”：开机启动项删掉，等待进程退出，之后双击就一直开着，直到你从菜单退出。
- 删除 `TavernCompass` 文件夹之前，也先点成“关”，否则等待进程还在用里面的文件，删不干净。

**自动更新**：浮窗每 6 小时查一次新版本，在后台下载，核对发布者的数字签名后放好，下次随炉石启动时换上，不会在对局中打扰你。新版本启动失败或头 3 分钟里崩溃，会自动换回旧的。查更新只发送程序版本号，社区站只按天累计次数，不记是谁。不想自动更新，在 `config.json` 里写 `"auto_update": false`。

**炉石的日志**：浮窗靠它读对局，会自己写好设置（和 HDT、Firestone 一样，只改这几项）；写的时候炉石开着的话，重启一次炉石才生效，浮窗会提示。炉石装在需要管理员权限的目录、写不进去时，手动改这两处：

- `%LOCALAPPDATA%\Blizzard\Hearthstone\log.config` 的 `[Power]` 段：`LogLevel=1`、`FilePrinting=True`、`Verbose=True`；
- 炉石安装目录的 `client.config`：`[Log]` 段写 `FileSizeLimit.Int=-1`，否则日志写到 10 MB 就停，常常在对局中间。

**其他**：

- `酒馆罗盘.exe` 就是 Python 官方的 `pythonw.exe`（带 Python 软件基金会的数字签名）换了个名字，用 `runtime` 文件夹里的 Python（一种编程语言，浮窗用它写成）启动浮窗。
- 命令行功能用文件夹里的 `run-console.bat`；不带参数双击它，会在控制台里打印浮窗解析到的事件，排查问题用。
- 直接从源码运行要自己装 Python 3.12 或更高版本，不会自动更新，也不随炉石开关。

## 安全与隐私：读游戏内存

本局的 5 个种族不在日志里，浮窗像 HDT 和 Firestone 一样从游戏内存里读：只读，不改内存，不注入，只读这一样，它在游戏界面上本来就显示。网易的用户协议禁止“读取”游戏数据的第三方程序，按字面连只读日志的工具也算在内；目前没见过因为 HDT 或 Firestone 封号的公告，但风险由你自己判断。不想读，在右键菜单里把“自动识别种族”点成“关”：种族改从见过的牌推断，开头几回合可能不全。

## 已知限制

- 炉石升级 Unity 版本后，读内存可能失效（`error.log` 里会写），要等更新；这期间种族从见过的牌推断。
- 模拟还没算饰品、任务奖励和异常规则；出牌建议和本局推演也不知道这些。
- 双人模式还没有实测。

## 参与

欢迎写攻略、开社区站、写代码，见 [CONTRIBUTING.md](CONTRIBUTING.md)。报告问题时请附上 `error.log`，不要贴原始的 `Power.log`：里面有你的 BattleTag（暴雪账号昵称）。

## 许可

- 代码：[AGPL-3.0](LICENSE)（开源许可：修改后发布或拿来提供网络服务，都要公开源码）。
- 读内存的方法和数据结构位置：来自 [UnitySpy](https://github.com/Zero-to-Heroes/unity-spy-.net4.5)（Firestone 用的读取库），MIT 许可，声明在 `taverncompass/memory.py` 末尾。
- 战斗模拟引擎（`engine/`）：来自 [HSBRSIM](https://github.com/Gallo13th/HSBRSIM) 对 [AutoTavern](https://github.com/MCG-NJU/AutoTavern)（开源的酒馆战棋模拟器）的分支，MIT 许可，见 `engine/LICENSE`。
- 攻略：版权归各自作者，按文件里写的许可使用；种子攻略是 CC0（放弃全部权利）。
- 卡牌数据和卡图：来自 [HearthstoneJSON](https://hearthstonejson.com/)（社区维护的炉石卡牌数据），版权归暴雪娱乐；卡图只在你的电脑上下载和缓存，不随程序发布。

本项目与暴雪娱乐、网易无关。
