# 训练（开发工具，不随浮窗发布）

目标：用自我对弈训练一个招募阶段的策略网络，替掉推演里的贪心机器人，以后也给浮窗出买卖建议。

- `arena/`：对局场，Rust 写的 Python 扩展（PyO3，Rust 写 Python 扩展的框架）。很多个 8 人对局同时跑，引擎是 HSBRSIM（与 `tools/complab` 同一个提交）。每个决策做 Gumbel 搜索（Gumbel MuZero 的根节点做法，用真实模拟器代替学到的模型）：按策略分数抽 16 个候选动作，每个在换了随机种子的副本上执行，用价值网络打分；逐轮减半，留下的候选在新副本上多试几次。改进后的策略当训练目标，挑出的动作在真对局里执行。结束回合前按对下个对手「上次见过的阵容」的模拟战斗排站位。副本换种子，搜索就看不到真对局的未来。不选「移动」动作，站位靠出牌时放的位置。
- `tcai/model.py`：网络。把观测切成实体（自己、拥有的东西、场上 7 个、手牌 10 张、商店 8 张、选项 16 个、对手 7 个）送进 Transformer 编码器，策略从动作指向的那个实体读出，价值是 8 个名次的分布。
- `tcai/train.py`：一个进程里交替自我对弈和训练（专家迭代：网络学搜索的结果，搜索用网络打分）。定期让网络在 0 号座位、不带搜索，和 7 个引擎机器人打，平均名次记在运行目录的 `log.jsonl`（4.5 是和机器人一样强）。
- `tcai/cardtext.py`：用多语言句向量模型（multilingual-e5-small）把每张卡的中文名字和描述编成向量，`train.py --text` 把它投影后加到卡牌嵌入上：新补丁的卡一开始就挨着描述相近的卡。
- `tcai/pbt.py`：基于种群的训练（PBT，Population Based Training）。两台机器各跑一个运行，每半小时比一次最近几次评估，差的那个接过好的那个的权重，学习率和 c_q 各乘 0.8 或 1.25 后继续。两边的网络结构和 `--text` 要一样。

在训练机上：

```sh
cd ai/arena && cargo build --release   # 得到 target/release/libtcarena.so，改名 tcarena.abi3.so 放进 PYTHONPATH
PYTHONPATH=.:arena-lib python -m tcai.train runs/r1 --text cardtext.npy
python -m tcai.pbt runs/r1 训练机:路径/r2        # 另一台上的运行，用 scp 取
```
