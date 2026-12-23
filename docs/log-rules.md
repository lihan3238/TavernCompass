# 日志和内存里已验证的规律

改 `logparse`、`game`、`events`、`memory` 或给模拟的输入前先读这里。每条都有测试锁定（主要在 `tests/test_game.py`），改之前先读对应测试；发现新规律时写进来，并加测试。

- **两条流**：`GameState.*` 是服务器状态，`PowerTaskList.*` 是客户端播放动画时的重复。HDT 和 Firestone 的状态全来自 PowerTaskList，天然与动画同步。我们用 GameState 拿状态（更快），另从 PowerTaskList 只读 GameEntity 的 `TURN` 和 `STEP` 当"画面时钟"。
- **行里带的卡名是旧的**：`Entity=[entityName=… cardId=…]` 写的是客户端当时知道的卡，动画没放到时还是旧的。随从变形（`CHANGE_ENTITY`）以后的行仍带变形前的卡，所以它只用来补还不知道的卡，不覆盖已知的（30 份日志的 46 次变形，37 次曾被改回去）。
- **随从的主动技能**（Activate）本回合还能用时 `INTERACTABLE_OBJECT=1`，用完变 0，下回合恢复（30 份日志：用之前 75 次全是 1，用完 60 次全是 0）。
- **锁住的手牌**：`LITERALLY_UNPLAYABLE=1` 时本回合打不出（锁链，下回合开始变 0）。
- **英雄技能的数值**在技能实体的 `TAG_SCRIPT_DATA_NUM_1..4`，写的是卡面现在的数（厄祖玛特的触手多大），模拟器据此反推计数（`side.rs` 的 `power_counter`）。
- **本局累计的加成**挂在玩家实体的附加效果上，数值在 `TAG_SCRIPT_DATA_NUM_1/2`（`game.PLAYER_ENCHANTS`）：`BG25_011pe` 亡灵攻击力，`BG34_Giant_362pe` 野兽（不管哪张牌施放的戈德林的祝福），`BG_ShopBuff` 酒馆中的随从，`BG35_152pe` 其中 3 级或以下的，`BG_TTN_401pe` 召唤过的星元自动机。战斗里召唤的、刷新出来的和恶魔吞食的随从都带着它们，只看场上的身材会漏。
- **锁在手里的牌**带附加效果 `TB_BaconShop_HP_068e3`，数值是还剩几回合；锁着的不参加三连。
- **磁力**：吸附后的随从变成宿主上的附魔，认 `MAGNETIC=1`，标签 1489 是原卡的 dbf 编号；不要按编号后缀猜：催眠机器人吸附的是 `BG26_146e2`，`BG26_146e3` 是它自己的效果。吸附后那张牌立刻回卡池（官方 27.0 补丁说明）。
- **战斗**：服务器在战斗回合（`TURN` 偶数）开始时就算完，GameState 一秒内结束这场战斗，客户端还要演 12–45 秒。本方玩家实体上 `BACON_WON_LAST_COMBAT`=1 是赢；否则 `DAMAGE_DEALT_TO_HERO_LAST_TURN` 大于 0 是输，都没有是平。前期伤害上限是 GameEntity 的 `BACON_COMBAT_DAMAGE_CAP`（买牌阶段开始时更新：第 1–3 回合 5，4–7 回合 10，8 回合起 15，之后 `BACON_COMBAT_DAMAGE_CAP_ENABLED`=0 取消）。伤害 = 胜方酒馆等级 + 存活随从的酒馆等级，所以按开战阵容算的伤害是估计值。
- **战斗布置**：GameEntity 的 tag 3533 从 1 变 0 时两边阵容就位，此刻 PLAY 区里不属于本方的随从就是对手阵容。对手由一个 `BACON_DUMMY_PLAYER` 玩家实体控制；日志里它的标签按当场对手的昵称写，不是开局登记的名字，所以没登记过的玩家名都归它（`Game.dummy_entity_id`），否则对手的血宝石和酒馆法术加成全会丢。游戏只写非零的加成，所以 `NEXT_OPPONENT_PLAYER_ID` 变化时要清掉它上面的 `TAVERN_SPELL_*_INCREASE` 和 `BACON_BLOODGEMBUFF*`（HDT 的做法）。对手的计数在每场附到它玩家实体上的最新一个 `Bacon_TagTransferPlayerE` 附魔上。服务器布阵时也把对手战斗要用的手牌随从放进它的 HAND（夹具 `bg_hand_scout`：对手场上空着，只有手牌里的好斗的斥候，开战时召唤复制），所以双方手牌都要传给模拟，对手是哪一边按它在 PLAY 区的英雄认，不能靠它的随从。塔隆·血魔的技能指着的随从带附魔 `BG25_HERO_103pe`；技能的 `TAG_SCRIPT_DATA_ENT_1` 是一份放在一边的复制，不是装填的随从（`game.AIMED_POWERS`）。对手阿卡扎曼扎拉克的奥秘在布阵时放进它的 SECRET 区（不在 PLAY 区：`Game.in_secret`，夹具 `bg_akazamzarak_secret`）。对手塔维什（子弹上膛）装填的随从不在日志里（`TAG_SCRIPT_DATA_ENT_1` 指着的实体没出现过），开战时技能召唤一份复制（`CREATOR` 是技能），用它补进这场的输入（`Tracker._fired_load`，夹具 `bg_tavish_loaded`）。
- **名次**：
  - 赢时 `PLAYSTATE=WON` 先到，`PLAYER_LEADERBOARD_PLACE=1` 后到。本方获胜时最后一个对手的名次标签停在 1，要改成 2。
  - 输时（`CONCEDED` 只做标记，等之后的 LOST）名次在 `STATE=COMPLETE` 时定（`Tracker._conclude`），两个候选：LOST 那一刻本方英雄（或另放到 SETASIDE 的本方英雄副本）的名次，和 LOST 之后写到本方英雄上的名次，取没有对手占着的那个。单独出局时后者是与别人重复的旧值（夹具 `bg_two_games`、`bg_reconnect`）；两人同一轮出局时前者是临时值（夹具 `bg_shared_round`）。
  - 从菜单投降（夹具 `bg_concede`）：本方玩家实体上 tag 3479 变 1，紧接着本方英雄得到名次，然后客户端离开这局：没有 `PLAYSTATE`=LOST，也没有 `STATE=COMPLETE`，下一局的 CREATE_GAME 换了种子。所以这一局按那个名次马上结束（`Tracker._left`），不算中断。还活着的对手的名次停在离开那一刻，可能和本方重复。
  - 只剩两人、对方在买牌阶段离开（夹具 `bg_last_leaves`）：本方名次先变 1，之后还要和对方的旧阵容打一场，输了 `PLAYSTATE`=LOST，名次仍是 1。所以名次只认名次标签。对手全部出局后（`BgGame.won_already`）不再提醒、不再模拟。
- **终局阵容**：`PLAYSTATE` 那一刻本方在 PLAY 区的随从，与 HDT 的 FinalBoard 逐个攻防一致。
- **种族**：只带一个 `BACON_SUBSET_<X>` 标签的卡（英雄卡也算）确认种族 X；带两个的不算。其余是玩家点选的，再按卡池随从的 `CARDRACE` 计数补足 5 个；确认的和点选的超过 5 个时卡牌优先（`BgGame.wrong_clicks`）。标签拼写：`MECH`、`QUILLBOAR`、`ELEMENTALS`。完整的 5 个种族不在日志里，从内存读（`GameState.s_instance.m_availableRacesInBattlegroundsExcludingAmalgam`，TAG_RACE 编号），选英雄时就有；读数和卡牌确认的冲突时不收。读到的当作确认的，读不到时才让玩家点（选英雄时和要补全、纠正时）。
- **对手**：
  - 座位号是英雄实体上的 `PLAYER_ID`，不是对局里的 PlayerID。下一个对手看本地玩家实体的 `NEXT_OPPONENT_PLAYER_ID`；第一个对手的这个标签在 CREATE_GAME 的玩家块里，早于 GameType 行。
  - 每个座位恰有一个常驻排行榜英雄：SETASIDE 且 CONTROLLER 不是本方，带名次、酒馆等级、三连。血量 = `HEALTH` + `ARMOR` − `DAMAGE`，护甲分开显示；降到 0 以下即出局。每场战斗另建的英雄副本战后移除，不能用来定座位英雄，但 PLAY 区那个带座位号，用来认这场的对手。
  - 只剩奇数个玩家时会和已出局玩家的旧阵容打（幽灵，英雄 `TB_BaconShop_HERO_KelThuzad`，带那个座位的 `PLAYER_ID`）；幽灵不掉血。
  - 名次在客户端重排排行榜时同一秒里来回跳几十次，所以全体对手面板每批输入只更新一次（`LobbyChanged`）。
- **神明**（大厅有畸变怪时才生效）：大厅的神明是 GameEntity 的 `BACON_GLOBAL_OLD_GOD_DBID`。每个玩家有一个隐藏的 `BG_OldGod`，它的 `BACON_EVOLUTION_CARD_ID` 是哪个神明（战后会被改写，开战时的才对）；对手每场另建一个，建在本方名下、布阵前才交给对手（`Tracker._deity_of` 按当前控制者取最新的）。大小在玩家实体的 `BACON_OLD_GOD_ATTACK`/`HEALTH`，对手的写在假玩家上、战后归 0。模拟必须带上双方神明和回合数（范达尔的技能第 7 回合起才复制），缺一样就会把输的战斗算成必胜（`tests/test_sim.py` 的 `BgsimTest`）。
- **其他标签**：异常规则是 `BACON_GLOBAL_ANOMALY_DBID`。`TURN` 奇数是买牌阶段，偶数是战斗；商店是买牌阶段 PLAY 区里不归本方的随从和酒馆法术（法术占最后一格）。刷新、冻结、升本是本方的 `BLOCK_START BlockType=PLAY`，实体 `TB_BaconShop_8p_Reroll_Button`、`TB_BaconShopLockAll_Button`、`TB_BaconShopTechUp0N_Button`。铸币 = 本方玩家实体的 `RESOURCES` + `TEMP_RESOURCES` − `RESOURCES_USED`。
- **时空扭曲**：每局两次（`BACON_TOTAL_TIMEWARPS_FOR_GAME`=2），目前都在第 6、9 回合的买牌阶段开头：GameEntity 的 `BACON_TURNS_UNTIL_ALT_TAVERN` 每回合减 2，到 0 那回合来，`BACON_ALT_TAVERN_IN_PROGRESS` 标出那 30–45 秒；来源 `BG34_BlackMarket`。选项归本方、在 SETASIDE，选中的进手牌。每次给 2 币，带加币效果的牌再加；本方的 `BACON_ALT_TAVERN_COIN` 是整局给过的总数，不减花掉的，所以余额 = 它 − 整局每次选中时那张牌的 `COST`（要在选下时记：牌进手牌后费用会变）。没有离开的选项：还有买得起的就一直给选择，买不起了自动结束（57 局 109 次都如此）。英雄技能（比如平行时间线）会多开一次，来源是英雄技能实体，那时 `BACON_ALT_TAVERN_IN_PROGRESS` 也是 1。倒计时和余额游戏自己显示。
- **回溯伤害**的随从（灵魂回溯者、灰烬腐蚀者、时空扭曲回溯者、时空扭曲阿克蒙德）只在买牌阶段有用：战斗输了的伤害照扣（31 场都如此），所以致命提醒不用管它们。
- **坚韧**（被攻击时受的伤减半，主动攻击时照常）在日志里的标签是 `KEYWORD_RESILIENT`，不是 `RESILIENT`；多由“时空扭曲故事”给。
- **免费刷新**会留到下一回合。次数写在 `BACON_FREE_REFRESH_COUNT` 上，可能在本方玩家实体、刷新按钮或本方的附加效果 `Bacon_Free_Refresh_Player_Ench` 上，取最大的：时空扭曲进行时本回合的按钮还没写上，只有附加效果上有。
- **选择分类**：`TB_BaconShop_Triples_01` 是三连奖励，来源为 HERO_POWER 的是英雄技能，其余是发现；饰品和任务按来源卡和选项类型判断。
- **重连**（夹具 `bg_reconnect`）：同一 `GAME_SEED` 再来一个 CREATE_GAME，重发全部状态。HDT 把重连时刻记成这局的 StartTime，按开局时间找 HDT 记录时要把重连时刻也算上。
- **意外中断**：客户端崩溃或退出时日志就停在那里；再启动会新建 `Logs\Hearthstone_<时间>` 目录，`Power.log` 要到进了对局才有。新目录一出现就算客户端重启了，没打完的对局标为 `interrupted`；重连回同一局就接着显示（`GameResumed`），进了别的对局，旧的那局不入库（`tests/test_tail.py`）。
- **多局日志**：本方 PlayerID 每局都会变（按 CREATE_GAME 分段解析）。`GAME_SEED` 每局唯一，是数据库主键。
- **观战**：`Begin Spectating`（不含"2nd"）到 `End Spectator` 之间开始的对局不入库。行的格式取自 Firestone 的 MIT 转换器，还没在真实日志里见过：第一次观战后核对并做夹具。
- **日志文件**：只跟名字最大的 `Logs\Hearthstone_<时间>` 目录，否则会把旧对局当直播重放；客户端退出时 `Power.log` 改名为 `Power_old.log`。`log.config` 的 `[Power]` 需要 `LogLevel=1`、`FilePrinting=True`、`Verbose=True`；安装目录的 `client.config` 还要有 `[Log]` `FileSizeLimit.Int=-1`（HDT 和 Firestone 都写），否则 `Power.log` 到约 10 MB 就不再写，浮窗停在那一刻（2026-12-15 在没装 HDT 的机器上，第二局中途停在 10,247,254 字节）。
- **日志里没有的**：分数和本局的 5 个种族，都从内存读（分数在 `GameState.s_instance.m_gameEntity` 的 `RatingChangeData`：`_NewRating` 和 `_RatingChange`，局末才有）。每局（和每次重连）一个新的 `GameState`，`Session._read_memory` 按它第一次出现时的对局认读数属于哪局。试过把 EndOfGame、Net、Packets、Bob、Rachelle、Ben、Party、Zone 类日志全开（2026-12-15）：`Net.log` 只在登录和局末记 `OnNetCacheObjReceived SAVE --> NetCacheBaconRatingInfo`，不写数值。不必再试。
