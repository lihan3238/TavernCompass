# 日志和内存里已验证的规律

改 `logparse`、`game`、`events`、`memory` 或给模拟的输入前先读这里。每条都有测试锁定（主要在 `tests/test_game.py`），改之前先读对应的测试；发现新规律就写进来，并加测试。“夹具”指 `tests/fixtures/` 里的匿名日志。

## 日志文件

- **只跟名字最大的 `Logs\Hearthstone_<时间>` 目录**，否则会把旧对局当直播重放。客户端退出时 `Power.log` 改名为 `Power_old.log`。
- **日志设置**：`log.config` 的 `[Power]` 需要 `LogLevel=1`、`FilePrinting=True`、`Verbose=True`；安装目录的 `client.config` 还要有 `[Log]` `FileSizeLimit.Int=-1`（HDT 和 Firestone 都写），否则 `Power.log` 到约 10 MB 就不再写，浮窗停在那一刻。
- **意外中断**：客户端崩溃或退出时日志就停在那里；再启动会新建目录，`Power.log` 要到进了对局才有。新目录一出现就算客户端重启了，没打完的对局标为 `interrupted`；重连回同一局就接着显示（`GameResumed`），进了别的对局，旧的那局不入库（`tests/test_tail.py`）。
- **重连**（夹具 `bg_reconnect`）：同一 `GAME_SEED` 再来一个 CREATE_GAME，重发全部状态。HDT 把重连时刻记成这局的 StartTime，按开局时间找 HDT 记录时要把重连时刻也算上。
- **一份日志有多局**：按 CREATE_GAME 分段，本方 PlayerID 每局都会变。`GAME_SEED` 每局唯一，是数据库主键。
- **换账号不用管**：换号要重开炉石，是一份新日志，本方按 `GameAccountId` 的 `hi` 不是 0 认。只有排位分数跟着账号走，而浮窗不显示分数；战绩按设备记，不分账号（用户决定，2026-12-26）。新号先打的教学（`GT_TUTORIAL`，以及 `GT_VS_AI` 的场景 3539，即酒馆战棋教学）当别的模式。
- **观战**：`Begin Spectating`（不含“2nd”）到 `End Spectator` 之间开始的对局不入库。行的格式取自 Firestone 的 MIT 转换器，还没在真实日志里见过：第一次观战后核对并做夹具。

## 读日志行

- **两条流**：`GameState.*` 是服务器状态，`PowerTaskList.*` 是客户端播放动画时的重复。HDT 和 Firestone 的状态全来自后者，天然与动画同步。我们用 GameState 拿状态（更快），从 PowerTaskList 只读 GameEntity 的 `TURN` 和 `STEP` 当“画面时钟”。
- **行里带的卡名是旧的**：`Entity=[entityName=… cardId=…]` 写的是客户端当时知道的卡。随从变形（`CHANGE_ENTITY`）以后的行仍带变形前的卡，所以它只用来补还不知道的卡，不覆盖已知的。
- **操作的对象**在 `BLOCK_START BlockType=PLAY` 行的 `Target=` 里（买和卖时，牌是拖到按钮上的对象）。由此知道现在开着的选择是哪个动作开的（`Tracker._opened_by`），选完后引擎才接得上那个动作剩下的部分。
- **附加效果的名字不可靠**：名字像某张牌的，要对着数值变化时别的牌的身材或价格核对过再用（`tools/offercheck.py`）。
- **回合**：`TURN` 奇数是买牌阶段，偶数是战斗。

## 对局和座位

- **种族**：
  - 完整的 5 个不在日志里，从内存读，选英雄时就有；读到的当作确认的，和卡牌确认的冲突时不收。读不到时才让玩家点（选英雄时和要补全、纠正时）。
  - 只带一个 `BACON_SUBSET_<X>` 标签的卡（英雄卡也算）确认种族 X；带两个的不算。不够 5 个时按卡池随从的 `CARDRACE` 计数补足（`BgGame.lobby_races`）。标签拼写：`MECH`、`QUILLBOAR`、`ELEMENTALS`。
- **座位**：座位号是英雄实体上的 `PLAYER_ID`，不是对局里的 PlayerID。每个座位恰有一个常驻排行榜英雄：SETASIDE 且 CONTROLLER 不是本方，带名次、酒馆等级、三连。每场战斗另建的英雄副本战后移除，不能用来定座位英雄；但 PLAY 区那个带座位号，用来认这场的对手。
- **下一个对手**看本地玩家实体的 `NEXT_OPPONENT_PLAYER_ID`；第一个对手的这个标签在 CREATE_GAME 的玩家块里，早于 GameType 行。
- **血量** = `HEALTH` + `ARMOR` − `DAMAGE`，护甲分开显示；降到 0 以下即出局。
- **幽灵**：只剩奇数个玩家时会和已出局玩家的旧阵容打（英雄 `TB_BaconShop_HERO_KelThuzad`，带那个座位的 `PLAYER_ID`）；幽灵不掉血。
- **排行榜重排**：名次同一秒里来回跳几十次，所以全体对手面板每批输入只更新一次（`LobbyChanged`）。
- **自己的酒馆等级**：重开客户端后写在英雄实体的创建里，没有标签变化，所以每次变化都看一眼英雄的 `PLAYER_TECH_LEVEL`。
- **异常规则**是 `BACON_GLOBAL_ANOMALY_DBID`。

## 名次

- **赢**：`PLAYSTATE=WON` 先到，`PLAYER_LEADERBOARD_PLACE=1` 后到。最后一个对手的名次标签停在 1，要改成 2。
- **输**（`CONCEDED` 只做标记，等之后的 LOST）：名次在 `STATE=COMPLETE` 时定（`Tracker._conclude`）。两个候选：LOST 那一刻本方英雄（或另放到 SETASIDE 的副本）的名次，和 LOST 之后写到本方英雄上的名次；取没有对手占着的那个。单独出局时后者是与别人重复的旧值（夹具 `bg_two_games`、`bg_reconnect`）；两人同一轮出局时前者是临时值（夹具 `bg_shared_round`）。
- **从菜单投降**（夹具 `bg_concede`）：本方玩家实体上 tag 3479 变 1，紧接着本方英雄得到名次，然后客户端离开这局：没有 LOST，也没有 `STATE=COMPLETE`，下一局的 CREATE_GAME 换了种子。所以这一局按那个名次马上结束（`Tracker._left`），不算中断。还活着的对手的名次停在离开那一刻，可能和本方重复。
- **只剩两人、对方在买牌阶段离开**（夹具 `bg_last_leaves`）：本方名次先变 1，之后还要和对方的旧阵容打一场，输了 `PLAYSTATE`=LOST，名次仍是 1。所以名次只认名次标签。对手全部出局后（`BgGame.won_already`）不再提醒、不再模拟。
- **终局阵容**：`PLAYSTATE` 那一刻本方在 PLAY 区的随从，与 HDT 的 FinalBoard 逐个攻防一致。

## 战斗

- **时间**：服务器在战斗回合开始时就算完，GameState 一秒内结束这场战斗，客户端还要演 12–45 秒。
- **胜负**：本方玩家实体上 `BACON_WON_LAST_COMBAT`=1 是赢；否则 `DAMAGE_DEALT_TO_HERO_LAST_TURN` 大于 0 是输，都没有是平。
- **伤害** = 胜方酒馆等级 + 存活随从的酒馆等级，所以按开战阵容算的是估计值。前期上限是 GameEntity 的 `BACON_COMBAT_DAMAGE_CAP`，买牌阶段开始时更新：第 1–3 回合 5，4–7 回合 10，8 回合起 15，之后 `BACON_COMBAT_DAMAGE_CAP_ENABLED`=0 取消。
- **布置**：GameEntity 的 tag 3533 从 1 变 0 时两边阵容就位，此刻 PLAY 区里不属于本方的随从就是对手阵容。
- **对手由一个 `BACON_DUMMY_PLAYER` 玩家实体控制**：
  - 日志里它的标签按当场对手的昵称写，不是开局登记的名字，所以没登记过的玩家名都归它（`Game.dummy_entity_id`），否则对手的血宝石和酒馆法术加成全会丢。
  - 游戏只写非零的加成，所以 `NEXT_OPPONENT_PLAYER_ID` 变化时要清掉它上面的 `TAVERN_SPELL_*_INCREASE` 和 `BACON_BLOODGEMBUFF*`（HDT 的做法）。
  - 对手的计数在每场附到它玩家实体上的最新一个 `Bacon_TagTransferPlayerE` 附魔上。
- **双方的手牌都要传给模拟**：服务器布阵时也把对手战斗要用的手牌随从放进它的 HAND（夹具 `bg_hand_scout`：对手场上空着，只有手牌里的好斗的斥候，开战时召唤复制）。对手是哪一边按它在 PLAY 区的英雄认，不能靠它的随从。
- **几个英雄技能**：
  - 塔隆·血魔的技能指着的随从带附魔 `BG25_HERO_103pe`；技能的 `TAG_SCRIPT_DATA_ENT_1` 是一份放在一边的复制，不是装填的随从（`game.AIMED_POWERS`）。
  - 对手阿卡扎曼扎拉克的奥秘在布阵时放进它的 SECRET 区，不在 PLAY 区（`Game.in_secret`，夹具 `bg_akazamzarak_secret`）。
  - 对手塔维什（子弹上膛）装填的随从不在日志里（`TAG_SCRIPT_DATA_ENT_1` 指着的实体没出现过）。开战时技能召唤一份复制（`CREATOR` 是技能），用它补进这场的输入（`Tracker._fired_load`，夹具 `bg_tavish_loaded`）。
- **神明**（大厅有畸变怪时才生效）：大厅的神明是 GameEntity 的 `BACON_GLOBAL_OLD_GOD_DBID`。每个玩家有一个隐藏的 `BG_OldGod`，它的 `BACON_EVOLUTION_CARD_ID` 是哪个神明（战后会被改写，开战时的才对）；对手每场另建一个，建在本方名下、布阵前才交给对手（`Tracker._deity_of` 按当前控制者取最新的）。大小在玩家实体的 `BACON_OLD_GOD_ATTACK`/`HEALTH`，对手的写在假玩家上、战后归 0。模拟必须带上双方神明和回合数（范达尔的技能第 7 回合起才复制），缺一样就会把输的战斗算成必胜（`tests/test_sim.py` 的 `BgsimTest`）。

## 酒馆

- **商店**是买牌阶段 PLAY 区里不归本方的随从和酒馆法术，法术占最后一格。
- **按钮**：刷新、冻结、升本是本方的 `BLOCK_START BlockType=PLAY`，实体 `TB_BaconShop_8p_Reroll_Button`、`TB_BaconShopLockAll_Button`、`TB_BaconShopTechUp0N_Button`。
- **铸币** = 本方玩家实体的 `RESOURCES` + `TEMP_RESOURCES` − `RESOURCES_USED`。
- **本局的计数**在本方玩家实体上：`NUM_SPELLS_PLAYED_THIS_GAME` 是全部法术，标签 3088 是酒馆法术（哪些算见 [engine/README.md](../engine/README.md)），标签 3873 是触发过的战吼，铜须让它多算一次。
- **没有做成的操作**：把牌拖起来又放下，或者目标不对，日志里也有这个动作，但前后局面一字不差（`trace.void`，99 局里 13 次）。核对规则和训练都跳过它们。
- **本回合的计数**：`NUM_MINIONS_PLAYED_THIS_TURN` 使用的随从，标签 430 施放的法术，5088 施放的酒馆法术；使用的元素没有单独的标签，用 2878（本局的）减去回合开始时的值（4809 看着像，对不上）。标签 3927 是上一个施放的酒馆法术（dbf 编号），法术要选的都选完才改；三连奖励和鲜血宝石不算。
- **战斗送来的牌**：偶数 `TURN`（战斗）里进入本方 HAND 的新实体，记作 `COMBAT_CARDS`，和战后手牌的变化一致。手牌满 10 张时送的牌没有实体，日志里看不出丢了什么。
- **冻结**：下一回合的牌是新实体，日志里没有和旧牌的对应。它们按原来的次序排在最前面，后面才是补的牌；时空扭曲的回合要等选完才出现。有的效果在回合结束时才冻结，所以看 `MAIN_CLEANUP` 那一刻的 `FROZEN`。认出来的牌记作 `kept`（28 个这样的回合全部对上）。
- **之后几次刷新带来的饲料**写在玩家的附加效果 `BG35_150pe` 上，三个数是接下来三次各几只。下次时空扭曲多给的时空币是 `BACON_BLACK_MARKET_EXTRA_CHRONUM`。
- **免费刷新**会留到下一回合。次数写在 `BACON_FREE_REFRESH_COUNT` 上，可能在本方玩家实体、刷新按钮或本方的附加效果 `Bacon_Free_Refresh_Player_Ench` 上，取最大的：时空扭曲进行时本回合的按钮还没写上，只有附加效果上有。
- **选择分类**：`TB_BaconShop_Triples_01` 是三连奖励，来源为 HERO_POWER 的是英雄技能，其余是发现；饰品和任务按来源卡和选项类型判断。
  - 日志一次只给一个选择，看不出后面还有没有。快照里的 `nth` 是同一张牌在同一个动作里已经问过几次，引擎把打开它的动作重做一遍，算出还剩几个（金色战吼、“发现两张”、远行计划）。
  - 饰品选项的 `COST` 是现在的价格：等于原价，和战队合得来的便宜 2 枚（5 次报价都如此）。任务选项的 `TAG_SCRIPT_DATA_ENT_1` 指向它的奖励。
  - 回合开始时的选择会拦住排在后面的：先是英雄技能和饰品，再是随从从左到右，手风琴机器人的铸币在选完以后才到。
  - 时间到了还没选，游戏自己选一个，日志里没有这次选择。
- **时空扭曲**：每局两次（`BACON_TOTAL_TIMEWARPS_FOR_GAME`=2），目前都在第 6、9 回合的买牌阶段开头；来源 `BG34_BlackMarket`。
  - GameEntity 的 `BACON_TURNS_UNTIL_ALT_TAVERN` 每回合减 2，到 0 那回合来；`BACON_ALT_TAVERN_IN_PROGRESS` 标出那 30–45 秒。英雄技能（比如平行时间线）会多开一次，来源是英雄技能实体，那时它也是 1。
  - 它排在回合开始之前：“到下回合为止”的效果在挑牌时还在，挑完才消失，铸币和商店也是那时才更新。
  - 选项归本方、在 SETASIDE，选中的进手牌。没有离开的选项：还有买得起的就一直给选择，买不起了自动结束（109 次都如此）。
  - 每次给 2 币，带加币效果的牌再加。本方的 `BACON_ALT_TAVERN_COIN` 是整局给过的总数，不减花掉的，所以余额 = 它 − 整局每次选中时那张牌的 `COST`（要在选下时记：牌进手牌后费用会变）。

## 随从、手牌和加成

- **卡面上现在的数**在实体自己的 `TAG_SCRIPT_DATA_NUM_1..4`：
  - 英雄技能的（厄祖玛特的触手多大），模拟器据此反推计数（`side.rs` 的 `power_counter`）。选过的技能直接换成选中的那张：杜加尔的狮鹫飞行途中是 `BG20_HERO_283p_t1` 到 `_t3`，数是还剩几回合，到了变回 `BG20_HERO_283p`；拥抱元素是 `BG22_HERO_001p_t1` 到 `_t4`。
    - 第一个数是还剩多少，卡面上的其余数字多半不写（自然的平衡只写 `[17]`）；为了部落！和点亮酒馆是 `[还差几个, 现在给多少]`，战刃飞旋是 `[还差几个, 本回合还能触发几次]`。翠绿魔珠买了几个随从写在 `BACON_VERDANTSPHERES`，热闹非凡集了几张奖券写在 `BACON_COMEONECOMEALL`，酒馆里带奖券的牌有 `DARKMOON_TICKET=1`（`game.POWER_COUNT`）。
    - 每局一次的技能用掉后 `HERO_POWER_DISABLED=1`，被鲨鱼饵重置就变回 0：别用本局的使用次数推（`power_off`）。
    - 鼠王的技能每回合换成另一张牌：`TB_BaconShop_HP_041a` 到 `_l` 各是一个种族，从本局有的种族里随机，不会和上回合相同（7 局都如此）。
    - 有的技能记着哪几张牌，日志里没有列出，由我们自己记（`power_memory`）：战刃飞旋本回合买的随从、扔进汤锅的随从、上一条飞行路线（下次不再给选）。
  - 随从的强化进度：次序和卡面不一定一样，有的还多写一个强化次数（时空扭曲鱼人画家是 `[9, 9, 8]`）；任务随从写的是还剩多少，0 是已经完成；每回合限 3 次的写 `[剩几次, 3]`，用完是 `[0, 3]`；“每花费 N 枚铸币后”的写 `[还差几枚, 到期几次, N, 0]`（刚好还差 N 枚时也有 0，别读成已经满了），有选择没答完时到期的先记在第二个数上，答完才生效。时空扭曲高级侦查员每回合升 2 级：2、4、6。
  - 任务奖励和饰品的进度（冶炼室到了几级、还剩几回合）写在它们自己的实体上（`extra_data`，`side.rs` 的 `held_counter`）。
  - 日志没有标签的累计数（投球手的强化、本回合施放了几个酒馆法术）从看得到的那张牌的数反推，商店里的也算（`side.rs` 的 `counter_for`、`COUNTED`）。
- **下回合开始就没有的关键词**由这几个附加效果给：神殿守护者 `BG37_312e`（风怒）、`e2`（复生）、`e3`（嘲讽）、`e4`（坚韧）、`e5`（剧毒）、`e6`（圣盾），无面死灵法师 `BG37_512e2`，四张元素祈咒 `BG37_890e` 到 `893e`，复生庇佑 `TB_BaconShop_HP_024e2`（`side.rs` 的 `UNTIL_NEXT_TURN`）。
- **主动技能**（Activate）本回合还能用时 `INTERACTABLE_OBJECT=1`，用完变 0，下回合恢复。
- **手牌**：
  - `LITERALLY_UNPLAYABLE=1` 时本回合打不出（锁链，下回合开始变 0）。锁在手里的牌带附加效果 `TB_BaconShop_HP_068e3`，数值是还剩几回合；锁着的不参加三连。
  - “用了一张就弃掉其余”的一组牌（游荡摧心怪、无面行动者）：标签 `BACON_LINKED_CARD_IN_HAND_ID` 只说同组的还有没有在手里；哪一组、还能用几张写在牌的附加效果（法术 `BG36_307e`，随从 `BG36_308e`）的 `TAG_SCRIPT_DATA_NUM_2` 和 `_1`。用掉一张，另一张消失（16 次里 16 次）；因别的效果弃掉一张，另一张留下，不再相连。
  - 惊扰墓穴给的亡灵带附加效果 `BG34_888e`，只在当回合有：这时打出来就死。
  - 法术牌的 `TAG_SCRIPT_DATA_NUM_1` 已经含全部加成，比“基础 + 酒馆法术加成”多出来的是滑滑给这张牌的。
- **造物**（普崔塞德教授拼的亡灵）：`CardID` 是第一张牌的，两半在 `MODULAR_ENTITY_PART_1`（第二张）和 `MODULAR_ENTITY_PART_2`（它自己），值是 dbf 编号；两张牌的效果都有。
- **给属性的酒馆法术**带标签 4254（引擎的 `script::STAT_SPELLS` 照它列）。
- **磁力**：吸附后的随从变成宿主上的附魔，认 `MAGNETIC=1`，标签 1489 是原卡的 dbf 编号。不要按编号后缀猜：催眠机器人吸附的是 `BG26_146e2`，`BG26_146e3` 是它自己的效果。吸附后那张牌立刻回卡池（官方 27.0 补丁说明）。同一种牌吸附多次并成一个附魔，数值是合计：手风琴机器人写的是一共给几枚铸币，附魔哨卫写的是一共加多少身材，除以卡面的数得到份数。
- **坚韧**（被攻击时受的伤减半，主动攻击时照常）在日志里的标签是 `KEYWORD_RESILIENT`，不是 `RESILIENT`；多由“时空扭曲故事”给。
- **回溯伤害**的随从（灵魂回溯者、灰烬腐蚀者、时空扭曲回溯者、时空扭曲阿克蒙德）只在买牌阶段有用：战斗输了的伤害照扣，所以致命提醒不用管它们。
- **本局累计的加成**挂在玩家实体的附加效果上，数值在 `TAG_SCRIPT_DATA_NUM_1/2`（`game.PLAYER_ENCHANTS`）。战斗里召唤的、刷新出来的和恶魔吞食的随从都带着它们，只看场上的身材会漏。

  | 附加效果 | 加成给 |
  | --- | --- |
  | `BG25_011pe` | 亡灵的攻击力 |
  | `BG34_Giant_362pe` | 野兽（不管哪张牌施放的戈德林的祝福） |
  | `BG_ShopBuff`、`BG35_152pe` | 酒馆中的随从；其中 3 级或以下的 |
  | `BG_ShopBuff_Elemental` | 酒馆里的元素 |
  | `BG31_873pe2` | 本回合的酒馆随从（名字像阿克蒙德，来自灰烬腐蚀者，每回合清零） |
  | `BG_TTN_401pe` | 召唤过的星元自动机 |
  | `BG34_854pe` | 每次刷新后，随机一个随从 |
  | `BG31_816pe`、`BG36_305pe` | 投球手；软泥怪 |
  | `BG31_330e`、`BG31_HERO_006pe`、`BG37_009e` | 下一张酒馆法术便宜（前两个）、下一张战吼随从便宜。可能挂在英雄实体上，几份相加，买一张全部用掉 |

  没有数值的（`game.PLAYER_EFFECTS`）有就是生效，比如 `BGS_Treasures_030e` 是本回合战吼多触发一次（布莱恩的好戏），`BG31_881te2` 是下回合开始时到期的时间管理。赢家的面包挂在随从身上：`BG36_883e` 的两个数就是打赢后再给多少，施放时已经算进加成。玩家标签 1853 是本局英雄受到的伤害。
- **按种族的酒馆加成**（艾欧娜尔的眷顾，`BG35_912`）：玩家身上的效果只有一个，不写种族和数值，再施放也不变。所以逐次累加：每次施放是一个 `POWER` 块，种族是目标的种族（融合怪算全部种族），数值是法术牌那时的 `TAG_SCRIPT_DATA_NUM_1/2`（`BgGame.tavern_types`）。酒馆里该种族的随从各带一个 `BG_ShopBuff_MultiRace_Ench`，上面是累计的总数（3/3 加三次 3/5 是 12/18），双种族的也只带一个；浮窗中途才启动时从它补上以前的。

## 内存

日志里没有本局的 5 个种族，从内存读：`GameState.s_instance.m_availableRacesInBattlegroundsExcludingAmalgam`（TAG_RACE 编号）。每局（和每次重连）一个新的 `GameState`，`Session._read_memory` 按它第一次出现时的对局认读数属于哪局。
