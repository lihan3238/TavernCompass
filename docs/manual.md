# 使用说明

[English](manual.en.md) · 安装见 [README](../README.md#安装)

## 平常怎么用

- **右键浮窗**出菜单：出牌建议、自动识别种族、语言、随炉石开关都在里面。
- **流派攻略**在右边竖条，由玩家写、从社区站同步来：绿色推荐，白色是核心卡这局都会出，黄色缺几张，红色打不成（在“全部”里）。流派名后面的 T0、T1 是从对局里算出的[评级](comp-rating.md)。点一篇就列出还缺的核心卡；“先用”是高配没来之前顶着的卡，高配到了就不再提它，换下来的列在“可卖”。选中的攻略只给你看，不影响出牌建议。
- **窗口可以拖**，位置会记住，换屏幕、换窗口大小都跟着游戏走。
- 长期战绩、每篇攻略的评级：在程序文件夹里运行 `run-console.bat --stats`（只有 Windows 版有）。

## 设置

改 `config.json`：Windows 在 `%APPDATA%\TavernCompass\`，Mac 在 `~/Library/Application Support/TavernCompass/`。

| 写上 | 效果 |
| --- | --- |
| `"language": "en"` | 界面用英文（`"zh"` 是中文）；不写就跟着游戏 |
| `"auto_update": false` | 不自动更新 |
| `"share_enabled": false` | 不上传对局 |
| `"keep_logs": false` | 不在本机存匿名化的对局日志（最多占 300 MB） |
| `"nodes": ["https://bg.lihan3238.com", "https://另一个社区站"]` | 连哪几个社区站；`[]` 是一个也不连 |

文件写错了（比如多一个逗号），浮窗会提示，并且不联网、不上传，也不动你的文件；改好后重开浮窗。

自己的攻略放进旁边的 `guides` 文件夹，写法见[攻略文件格式](guide-format.md)。

## 上传和隐私

每局结束后上传一份记录：英雄、名次、各回合的阵容，和你每一步看到的局面、做的操作。**没有**昵称、账号、具体时间，也没有能把你的几局连到一起的东西，只传给你连的社区站。完整的字段见[协议](protocol.md)。

- **用在哪**：英雄统计、攻略评级、出牌 AI 的训练和考试。社区站的数据谁都能取；清洗过的一部分会放进 [Hugging Face 上的公开测试集](https://huggingface.co/datasets/TavernCompass/Top4Bench)。
- **想看会传什么**：`run-console.bat --share-preview`。
- **不想传**：`"share_enabled": false`。
- **连不上社区站**，也能用文件交换：`run-console.bat --export-items 文件` 导出，`--import-items 文件` 导入。

浮窗只往程序文件夹和上面那个设置文件夹里写东西；之外只有一项开机启动，和炉石的日志设置。

## 随炉石开关

后台留一个很小的等待进程（任务管理器里的 `pythonw.exe`），炉石启动就打开浮窗，炉石关掉 20 秒后退出。它登记为当前用户的开机启动项。

- 菜单里的“退出酒馆罗盘”只关这一次，下次开炉石它会再出来。
- 不想要，把菜单里的“随炉石自动开关”点成“关”。
- **卸载**：先点成“关”，再删掉程序文件夹（Mac 是把它拖进废纸篓）。

## 更新

每 6 小时查一次，在后台下载，核对发布者的签名，下次随炉石启动时换上，不打断对局。新版启动失败，或者头 3 分钟里崩溃，自动换回旧的。查更新时只发送程序版本号。每版改了什么见[更新记录](../CHANGELOG.md)。

## 炉石的日志

浮窗靠它读对局，会自己写好设置；写的时候炉石开着，重启一次炉石才生效。写不进去时手动改两处：

- `%LOCALAPPDATA%\Blizzard\Hearthstone\log.config` 的 `[Power]` 段：`LogLevel=1`、`FilePrinting=True`、`Verbose=True`；
- 炉石安装目录的 `client.config`，`[Log]` 段：`FileSizeLimit.Int=-1`，否则日志写到 10 MB 就停。

Mac 上第一个文件在 `~/Library/Preferences/Blizzard/Hearthstone/log.config`。

## Mac

要 M 系列芯片、macOS 12 以上。在一台 M1 的 MacBook Air 上用国服客户端实测过。

1. 在[社区站](https://bg.lihan3238.com)点“Mac 版”，或者从[发布页](https://github.com/lihan3238/TavernCompass/releases/latest)下载 `TavernCompass-版本号-mac.zip`。
2. 解压，把“酒馆罗盘”**拖进“应用程序”文件夹**，从那里打开。
3. macOS 说无法验证它（我们没有苹果的付费证书）：点“完成”，到“系统设置”的“隐私与安全性”里找到它，点“仍要打开”。只要这一次。

和 Windows 版不同的：完全不读内存，种族从见过的牌推断，开头几回合可能不全；没有程序坞图标，右键浮窗出菜单；自动更新不换里面的 Python，哪天要换了得重新下载。

**刚装好战网就打不开炉石，或者浮窗说没有日志**：把战网和炉石都完全退出，再从“应用程序”打开战网。

## 出了问题

看设置文件夹里的 `error.log`，到 [Issues](https://github.com/lihan3238/TavernCompass/issues) 报告时附上它。**不要贴 `Power.log`**：里面有你的 BattleTag。

- **种族认不出**：炉石升级后内存里的位置会变，浮窗自己会重新找；找不到时从见过的牌推断。
- **`酒馆罗盘.exe` 是什么**：Python 官方签名的 `pythonw.exe` 换了个名字，用 `runtime` 文件夹里的 Python 启动浮窗。
- **从源码运行**：要 Python 3.12 以上，不会自动更新，也不随炉石开关。
