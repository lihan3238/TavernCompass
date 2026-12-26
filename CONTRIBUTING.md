# 参与酒馆罗盘

## 攻略

- 在任意社区站（比如 [bg.lihan3238.com](https://bg.lihan3238.com)）上点“发布攻略”，或者给仓库的 `guides/` 提 PR（Pull Request，合并请求），格式见 [docs/guide-format.md](docs/guide-format.md)。
- 只发布自己写的。改进别人的攻略时写上 `基于：原编号`，并确认原攻略的许可允许修改。
- 随仓库发布的攻略只收 CC0（放弃全部权利）。还没实战检验过的流派，评级写“待验证”。

## 社区站

自己开一个社区站，见 [node/README.md](node/README.md)。

## 代码

动手前先读一遍 [AGENTS.md](AGENTS.md)：硬约束（只读、不注入、数据来源、隐私）、改哪里先读哪份文档、提交前跑哪些检查。它同时也是给 AI 编程助手看的说明。想加功能，先看 [docs/roadmap.md](docs/roadmap.md) 的待做和不做。

- 提交前跑 `tools/check.sh`：它看你改了什么，挑该跑的检查。只装了 Python 3.12 时，至少要过 `python3 -m unittest discover -s tests -t .`，任何系统都能跑；浮窗界面本身只在 Windows 上运行。
- 不需要开游戏也能看界面：`tools/preview.py 输出目录` 会把各个浮窗画成图片。
- 进仓库的日志，必须先用 `tools/make_fixture.py` 去掉身份信息。

提交即表示你同意按 AGPL-3.0 发布你的代码。
