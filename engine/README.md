# 引擎

酒馆战棋单人模式的规则引擎：战斗、招募、牌池、8 人大厅、网络的观测。`sim/`（浮窗用的 `bgsim`）、`ai/arena`（训练）、`tools/complab`（推演）都按路径用这一份。

- **来源**：AutoTavern（南京大学 MCG 组的酒馆战棋模拟器）的 TavernGym，经 HSBRSIM（Gallo13th 的分支，补全到 37.2.0.258741）的 `rust/crates/hsbg-engine`，2026-12-23 从我们 fork 的提交 `1175c2a`（lihan3238/HSBRSIM 的 `tc-pin`）原样搬入，之后在这里维护。搬入前每处改动的动机和证据在那个提交的 `rust/FORK.md`。已发布的旧版浮窗的源码还指向那个 fork，不要删它。
- **许可**：本目录是 MIT（`LICENSE`、`NOTICE`，原作者署名保留），仓库其余部分是 AGPL-3.0。HSBRSIM 仓库 `rust/` 以外的内容没有许可，不要拷进来。
- **数据**：`data/cards.json` 是卡牌表，现在是正式服 37.2 现行平衡（HearthstoneJSON，2026-12-23 核对）。出新补丁时用 `tools/engine_cards.py` 更新：旧牌留在原位、新牌接在表尾（网络认的是位置，不能挪），并列出要改脚本的牌。
- **规则以实战日志为准**：卡面有歧义时，先在日志里找这张卡怎么结算，把依据写在脚本旁边；找不到就写明是按哪张同类牌推断的。
- **新补丁**：更新卡牌表后，`cargo run --release --example content_report` 列出还没写效果的牌（`script::implemented`）；写好之前浮窗不显示涉及它们的胜率和建议。
- **测试**：`cd engine && cargo test --release --no-fail-fast`。改了结算还要跑 `python3 tools/enginecheck.py`：单张卡的测试看不出跨回合的错（2026-12-23 查出 7 张牌在战斗里给的“永久”属性打完就丢，单测全过）。脚本里“永久获得”的一律用 `buff_perm`、`counter_perm`、`give_kw_perm`。
