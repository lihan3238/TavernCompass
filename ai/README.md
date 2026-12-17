# 训练（开发工具，不随浮窗发布）

目标：用自我对弈训练一个招募阶段的策略网络，浮窗的出牌建议和本局推演用它（`sim/src/advise.rs`、`plan.rs`）；以后也替掉 `tools/complab` 推演里的贪心机器人。

- `arena/`：对局场，Rust 写的 Python 扩展（PyO3，Rust 写 Python 扩展的框架）。很多个 8 人对局同时跑，引擎是 HSBRSIM（与 `tools/complab` 同一个提交）。每个决策做 Gumbel 搜索（Gumbel MuZero 的根节点做法，用真实模拟器代替学到的模型）：按策略分数抽 16 个候选动作，每个在换了随机种子的副本上执行，用价值网络打分；逐轮减半，留下的候选在新副本上多试几次。改进后的策略当训练目标，挑出的动作在真对局里执行。结束回合前按对下个对手「上次见过的阵容」的模拟战斗排站位。副本换种子，搜索就看不到真对局的未来。不选「移动」动作，站位靠出牌时放的位置。
- `tcai/model.py`：网络。把观测切成实体（自己、拥有的东西、场上 7 个、手牌 10 张、商店 8 张、选项 16 个、对手 7 个）送进 Transformer 编码器，策略从动作指向的那个实体读出，价值是 8 个名次的分布。
- `tcai/train.py`：先模仿（`--imitate`）：引擎的脚本机器人不用网络，一秒能打上百局，只记它们 5% 的决策（每局只留几个样本，价值头才学不会认局），网络先学到机器人的水平。然后一个进程里交替自我对弈和训练（专家迭代：网络学搜索的结果，搜索用网络打分）。定期让网络在 0 号座位、不带搜索，和 7 个引擎机器人打，平均名次记在运行目录的 `log.jsonl`（4.5 是和机器人一样强）。
- `tcai/human.py`：把真实对局变成训练样本。来源有两种：本机存档的 Power.log（经 `taverncompass/trace.py` 变成 trace，即一局里玩家每个招募决策前的局面和所做的动作）和从社区站取来的 trace 文件。bgsim 的 `replay` 请求（`sim/src/replay.rs`）在引擎里重建每个决策前的局面，给出网络的观测、掩码和动作编号；引擎做不了这个动作，或者结果不靠随机、却和日志里的下一个局面对不上，这个决策就不要，按原因记在 `summary.json`。调站位不算决策（网络没有这个动作），投降的对局不用。每个来源一个 `.npz`（NumPy 的压缩数组文件），来源、bgsim 和 trace 版本都没变就不重算。每十个大厅留一个不训练（held-out，留出集）。`boards.jsonl` 是各场战斗里双方的真实阵容（不含幽灵）。
- `train.py --human 目录`：每批样本里 `--human-frac`（默认 0.1）来自真实对局，策略目标是玩家的动作（和模仿机器人时一样平滑），价值目标是那局的名次。评估记录多三项：`human_top1`，留出大厅里网络首选的动作就是玩家动作的比例；`human_vl`，那里的名次损失；`vs_real`，网络每回合结束时的阵容和同一回合的真实阵容模拟对战的胜率（平局算半场）。
- `tcai/cardtext.py`：用多语言句向量模型（multilingual-e5-small）把每张卡的中文名字和描述编成向量，`train.py --text` 把它投影后加到卡牌嵌入上：新补丁的卡一开始就挨着描述相近的卡。
- `tcai/pbt.py`：基于种群的训练（PBT，Population Based Training）。两台机器各跑一个运行，每半小时比一次最近几次评估，差的那个接过好的那个的权重，学习率和 c_q 各乘 0.8 或 1.25 后继续。两边的网络结构和 `--text` 要一样。

在训练机上：

```sh
PYTHONPATH=.:ai python3 -m tcai.human  # 在仓库根目录，要先编好 sim（bgsim）；输出到 ~/.local/share/taverncompass/human/
cd ai/arena && cargo build --release   # 得到 target/release/libtcarena.so，改名 tcarena.abi3.so 放进 PYTHONPATH
PYTHONPATH=.:arena-lib python -m tcai.train runs/r1 --text cardtext.npy --human ~/.local/share/taverncompass/human
python -m tcai.pbt runs/r1 训练机:路径/r2        # 另一台上的运行，用 scp 取
```
