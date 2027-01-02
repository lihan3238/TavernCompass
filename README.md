<div align="center">

<img src="node/web/static/favicon.svg" width="96" alt="">

# 酒馆罗盘 TavernCompass

**炉石传说酒馆战棋的开源浮窗：致命提醒、战斗模拟、对手阵容、流派攻略，<br>还有一个拿玩家的真实阵容当对手练出来的出牌 AI。**

[![最新版本](https://img.shields.io/github/v/release/lihan3238/TavernCompass?display_name=tag&label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases/latest)
[![下载](https://img.shields.io/github/downloads/lihan3238/TavernCompass/total?label=%E4%B8%8B%E8%BD%BD&color=e8a33d)](https://github.com/lihan3238/TavernCompass/releases)
[![许可](https://img.shields.io/github/license/lihan3238/TavernCompass?label=%E8%AE%B8%E5%8F%AF)](LICENSE)

[English](README.en.md) · [下载](https://github.com/lihan3238/TavernCompass/releases/latest) · [使用说明](docs/manual.md) · [社区站](https://bg.lihan3238.com) · [模型和测试集](https://huggingface.co/TavernCompass) · [参与](CONTRIBUTING.md)

</div>

![第 9 回合的示意图](docs/images/overlay.png)

<sub>示意图，由 `tools/preview.py` 用测试对局画成：深色的是浮窗，彩色框是游戏自己的界面。浮窗只占两边的空白竖条和顶部正中。</sub>

## 它做什么

- **致命提醒**：下一个对手可能打死你时标红，你可能斩杀对方时标绿。
- **战斗模拟**：开战时用双方真实阵容打 1 万场，给出胜负比例和伤害区间。结果等动画演完才更新，不剧透。
- **对手阵容**：下一个对手上次的阵容一直显示；鼠标停在排行榜头像上，看任意一家。
- **流派攻略**：玩家写，排名、评级和淘汰全看真实对局；按本局种族和你手里的牌排好，点一篇就列出还缺的核心卡，商店里有的会亮起来。
- **出牌建议**（测试版）：买、卖、打出、升本、刷新、冻结，下一步做什么。
- **两局之间**：对局总结、逐回合复盘、本次战绩。

支持 Windows 和 M 系列芯片的 Mac，国服和全球服，中文和英文，1080p 到 4K。免费开源，没有广告。

## 安装

**Windows**：不用装 Python，不用管理员权限。

1. 在[社区站](https://bg.lihan3238.com)或[发布页](https://github.com/lihan3238/TavernCompass/releases/latest)下载 `TavernCompass-版本号.zip`（约 50 MB）。
2. 解压到你有写权限的地方，比如 `D:\`，不要放进 `Program Files`。
3. 双击里面的 `酒馆罗盘.exe`。

只要双击这一次。以后它随炉石开关，自动更新，装坏了自己退回。

**Mac**：见[使用说明](docs/manual.md#mac)，第一次打开要在系统设置里点一次“仍要打开”。

设置、卸载、没有日志、连不上社区站，也都在[使用说明](docs/manual.md)里。

## 安全和隐私

- **只读**：读游戏自己写的日志；Windows 版另外从内存里读一样东西，本局的 5 个种族，游戏界面上本来就显示。不改内存，不注入，不碰网络连接。
- **风险由你判断**：网易的用户协议按字面禁止一切“读取”游戏数据的第三方程序，只读日志的工具也算在内。目前没见过因为 HDT、Firestone 这类工具封号的公告。读内存可以在右键菜单里关掉。
- **对局默认匿名上传**给社区站，用来算英雄统计和攻略评级、训练和考核出牌 AI；清洗过的一部分会作为公开测试集发布。记录里没有昵称、账号和具体时间，也没有能把你的几局连到一起的东西。[怎么关、会传什么](docs/manual.md#上传和隐私)。

## 出牌 AI

一个神经网络，叫 **Lodestar（北辰）**，在模拟引擎里从零练出来：对手是它自己和照真实对局阵容走的座位，只按最后的名次学。规则拿 728 局真实对局、14 万多步核对过，[对不上的只有 6 步](tools/enginecheck.py)。

它还是测试版，毛病我们知道：**太偏爱机械，升本比真人晚**。怎么练、试过什么、哪些没成，都公开在 [`ai/`](ai/README.md)（英文）；我们以前练的网络、社区练的网络、没成的试验和测试集都在 [Hugging Face](https://huggingface.co/TavernCompass)，你可以接着练，也可以拿自己的 AI 来打 [Top4Bench 排行榜](https://huggingface.co/spaces/TavernCompass/Top4Bench)。

## 社区

攻略、评级和统计由玩家共建，在[社区站](https://bg.lihan3238.com)上看和写。没有中心服务器：谁都能[开一个社区站](node/README.md)，站之间互相同步，每个浮窗也存着全部攻略，一个站关了数据还在。

写攻略、开社区站、写代码、一起练 AI，从[参与](CONTRIBUTING.md)开始。报告问题请附上 `error.log`，不要贴 `Power.log`：里面有你的 BattleTag（战网昵称）。

## 已知限制

- 双人模式没有胜率和出牌建议，别的都有。
- 异常规则、人人有饰品或任务的玩法，胜率不算，网络也没练过（现在都没开）。
- 全球服没有人确认过；客户端和国服是同一份，应该能用。

## 许可

代码和网络是 [AGPL-3.0](LICENSE)，测试集是 CC0。用到的别人的东西：读内存的方法来自 [UnitySpy](https://github.com/Zero-to-Heroes/unity-spy-.net4.5)（MIT），战斗引擎来自 [AutoTavern](https://github.com/MCG-NJU/AutoTavern) 的[一个分支](https://github.com/Gallo13th/HSBRSIM)（MIT，见 `engine/LICENSE`），卡牌数据和卡图来自 [HearthstoneJSON](https://hearthstonejson.com/)，版权归暴雪娱乐；别人写的攻略版权归作者。

本项目与暴雪娱乐、网易无关。
