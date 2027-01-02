# 参与酒馆罗盘

[English](CONTRIBUTING.en.md)

| 想做什么 | 从哪开始 |
| --- | --- |
| 报告问题、说哪一步建议不对 | 开一个 [issue](https://github.com/lihan3238/TavernCompass/issues/new/choose)，有现成的表格 |
| 写攻略、改进别人的攻略 | [社区站](https://bg.lihan3238.com)上点“发布攻略”，格式见 [docs/guide-format.md](docs/guide-format.md) |
| 开一个社区站 | [node/README.md](node/README.md) |
| 一起练 AI | [下面](#一起练-ai) |
| 改代码 | [下面](#改代码) |

攻略只发布自己写的；改进别人的写上 `基于：原编号`，并确认原作者的许可允许。收进仓库 `guides/` 的只收 CC0（放弃全部权利）。

## 一起练 AI

不用等谁同意。一张家用显卡、几个小时就能帮上忙；没成的结果一样有用，一样记下来、署上你的名字。

**公开的东西**，都在 [Hugging Face](https://huggingface.co/TavernCompass)：

| 是什么 | 用来 |
| --- | --- |
| [网络](https://huggingface.co/TavernCompass)：我们的 Lodestar（北辰）和社区练的 | 接着练，或者当对手、当老师 |
| [没过线的短训](https://huggingface.co/TavernCompass/Lodestar-2-Trials) | 我们只练了几小时就放下的想法。练得久了会怎样，没有人知道 |
| [测试集](https://huggingface.co/datasets/TavernCompass/Top4Bench) | 清洗过的真实对局，和各个网络在上面每一桌的名次。拿它考，你的成绩能直接和我们的比 |
| [排行榜](https://huggingface.co/spaces/TavernCompass/Top4Bench) | 你的模型打上 `top4bench` 标签就会出现在上面 |

**四步**：

1. **挑一题**。从[试验记录](ai/EXPERIMENTS.md#being-tried)（英文）排着的小实验里，或者没过线的短训里挑一个；自己的想法也行，先在记录里搜试过没有。开一个[训练实验的 issue](https://github.com/lihan3238/TavernCompass/issues/new?template=3-experiment.yml)，写明只改什么、看到什么结果算成、什么结果就放弃。已经有人在做的，去那里说一声。
2. **跑**。怎么编、怎么练，见 [ai/README.md](ai/README.md#how-to-run)（英文）。除了要试的那一处，别的都一样，再用不同的种子原样练两三次当对照：只换种子，名次就能差 0.06。
3. **考**。用公开的测试集：`python3 -m tcai.exam 对照.pt 你的.pt --human 测试集文件夹 --out 成绩.npz`。
4. **把结果贴在 issue 里**：起点和版本、代码的提交、完整的命令、几个种子、误差多大、哪些没验证，再附上 `成绩.npz`。用 AI 协助没有问题，写一句就行；数字要真跑出来，结论自己看过再发。

**交上来以后**：

| 交的是 | 怎么处理 |
| --- | --- |
| 结果，不管成没成 | 核对后写进试验记录，注明 issue 和你的名字 |
| 过了线的改动 | 换一批种子，在没公开的测试集上复核；过了就进下一条长训的配方 |
| 只为提速的改动 | 证明结果没变就合并（[怎么证明](ai/README.md#what-a-change-must-keep)） |
| 你练的网络 | 用没公开的测试集复核；比我们的强，就学过来或者换成它 |

**网络欢迎放进我们的 [Hugging Face 组织](https://huggingface.co/TavernCompass)**，留在自己名下也行，排行榜一样收录。想放进来，在[一起练](https://github.com/lihan3238/TavernCompass/issues/5)里说一声你的用户名，维护者会发邀请。名字自己取，样式是“名字-代数-参数量”，和我们的 `Lodestar-2-7M` 一样，同一代练得更久就叫 2.1；在 `config.json` 里写上 `author`，排行榜就会署你的名。搬进来以后说明页还是你改，但要转出去得找组织管理员。

大改动不用先拆成小的，也不用和现在的代码兼容：用你自己的代码考完，交上每一桌的名次就能比。从我们的网络接着练的，许可也是 AGPL-3.0。

## 改代码

动手前读一遍 [AGENTS.md](AGENTS.md)（英文）：硬约束（只读、不注入、隐私），改哪里先读哪份文档。用 AI 编程助手的话，它会自己读。想加功能，先看 [docs/roadmap.md](docs/roadmap.md)。

- **提交前**跑 `tools/check.sh`，它看你改了什么，挑该跑的检查；提了 PR，GitHub 上会再跑一遍。只装了 Python 3.12 时，至少要过 `python3 -m unittest discover -s tests -t .`。
- **看界面**不用开游戏：`tools/preview.py 输出目录` 把各个浮窗画成图片。
- **日志**进仓库之前，必须用 `tools/make_fixture.py` 去掉身份信息。
- 一个 PR 只做一件事。提交即表示你同意按 AGPL-3.0 发布你的代码。
