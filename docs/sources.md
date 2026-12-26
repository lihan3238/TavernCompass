# 参考项目和数据来源

参考项目浅克隆到临时目录读，不放进本仓库，不运行里面的代码，不照抄无许可或 GPL 的代码。

| 项目 | 许可 | 用来 |
| --- | --- | --- |
| Firestone（Zero-to-Heroes/firestone） | 无 | 只读思路 |
| `@firestone-hs/simulate-bgs-battle`；HDT 和 HSTracker 的官方仓库 | 保留所有权利 | 只读思路 |
| cinder-hs、bg-sim、tavern-ledger | GPL/AGPL | 只读思路 |
| hs-game-converter-csharp-port（Firestone 的日志转事件层） | MIT | 日志事件 |
| jbzdarkid/Hearthstone-Deck-Tracker（v1.60.7）、Archer222arc/HSTracker（v3.7.1）、BubbleCal/HSTracker | MIT | HDT、HSTracker 改许可以前的样子 |
| kumatch/hsbg-kifu | MIT | 日志字段（它 `docs/` 里的 `log-schema.md`） |
| python-hearthstone、hslog | MIT | 日志解析的对照 |
| AutoTavern（MCG-NJU） | MIT | 引擎的来源（`engine/README.md`），训练的做法 |
| Zero-to-Heroes/unity-spy-.net4.5 | MIT | 读内存 |

- **读内存**：`memory.OFF` 是 unity-spy 的 `MonoLibraryOffsets.cs` 里 Unity 6000.3 x64 那一组。炉石升级 Unity 后读不到时（`error.log` 里有 `reading game memory`）照它更新，字段名和路径看 `UnitySpy.HearthstoneLib`。
- **卡牌数据**来自 HearthstoneJSON 和 hsdata（分工见 [patches.md](patches.md)），版权归暴雪。卡池份数按 hearthstone.wiki.gg。
- **统计**：HSReplay 和 Firestone 的数据（static.zerotoheroes.com）要书面许可，炉石盒子没有接口，都不用。
