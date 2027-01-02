"""The English of every text (i18n.t), keyed by the Chinese where it is used. Short: the windows are narrow."""

TEXTS = {
    # tribes and keywords (events.py), and the keywords in a letter or two (panels/base.py)
    "混合": "Mixed", "全部": "All", "野兽": "Beast", "恶魔": "Demon", "龙": "Dragon", "元素": "Elemental", "机械": "Mech",
    "鱼人": "Murloc", "娜迦": "Naga", "海盗": "Pirate", "野猪人": "Quilboar", "亡灵": "Undead", "畸变怪": "Aberration",
    "圣盾": "Shield", "嘲讽": "Taunt", "复生": "Reborn", "剧毒": "Poison", "烈毒": "Venom", "风怒": "Windfury", "潜行": "Stealth",
    "盾": "D", "嘲": "T", "生": "R", "毒": "P", "烈": "V", "风": "W", "潜": "S",
    "金": "Golden ", "金色": "Golden",

    # results and turns
    "胜": "W", "负": "L", "平": "Tie", "{w}胜 {l}负 {d}平": "{w}W {l}L {d}T",
    "本回合": "this turn", "1 回合前": "last turn", "{n} 回合前": "{n} turns ago", "本回合|narrow": "now", "{n} 回合前|narrow": "{n}t ago",
    "第 {n} 回合出局|narrow": "out t{n}",
    "{n} 回合": "{n} turns", "{n} 本": "Tier {n}", "观战 {title}": "Watching: {title}",

    # between games (panels/between.py)
    "酒馆罗盘": "TavernCompass", "等待对局": "Waiting for a game", "本次 {n} 局  均 {avg} 名": "Session: {n} played  avg {avg}",
    "还有 {n} 局": "{n} more", "对局中断": "Game interrupted", "{hero}  第 {n} 回合中断": "{hero}  stopped on turn {n}",
    "这局": "This game", "重连后继续": "Goes on once you reconnect",
    "对局复盘": "Review", "回合": "Turn", "等级": "Tier", "对手|column": "Foe", "结果": "Result", "血": "HP",
    "离开观战": "stopped watching", "阵容": "Comp", "战斗": "Fights", "操作": "Shop",
    "刷新 {a}  冻结 {b}": "refresh ×{a}  freeze ×{b}", "  浪费铸币 {n}": "  {n} Gold unspent", "对局结束": "Game over",
    "新对局": "New game", "等待选择英雄…": "Waiting for the hero choice…", "不计战绩": "Not recorded",

    # the hero choice (panels/hero.py)
    "攻略：{comps}": "Guide: {comps}", " 锁": " (locked)", "英雄": "Hero", "均名": "Avg", "前四": "Top 4", "选取": "Picked",
    "{hero}  适合 {comps}": "{hero}  good for {comps}", "社区战绩还太少，分不出英雄强弱": "Too few community games yet to rank heroes",
    "英雄选择": "Hero choice",

    # opponents and the shop pool (panels/lobby.py, tiers.py)
    "对手|title": "Opponents", "第 {n} 回合出局": "out on turn {n}", "三连": "Triples", "升本|times": "Upgrades", "未交手": "Not fought yet",
    "中立": "Neutral", "全种族": "All tribes", "法术": "Spells", "种族待定 {n}/5": "{n} of 5 tribes known", "{n} 本随从": "Tier {n}",

    # the comp guide (panels/ingame.py)
    "收起": "Close", "攻略": "Guide", "已有核心": "Core owned",
    "没有{tribes}": "no {tribes}", "少 {n} 张": "{n} missing",
    "全部 {n} 篇 ▾": "All {n} ▾", "换": "change", "推荐阵容": "Comp guide",
    "有": "Have", "缺": "Need", "刷新": "Refresh", "{p} 出货": "{p} to hit", "不到 1% 出货": "under 1% to hit",
    "本局没有": "Not in lobby", "可能没有": "May be out", "辅助": "Support", "成型": "Timing", "核心": "Core",
    "过渡": "Early", "先用": "For now", "补齐": "To add", "可卖": "Done with",

    # warnings, odds and the next opponent
    "输了可能死": "A loss may kill you", "赢了可能斩杀": "A win may kill",
    "它第 {n} 回合满伤 {d}  你 {hp} 血": "Up to {d} from its turn {n} board  you have {hp}", "它满伤 {d}  你 {hp} 血": "Up to {d} damage  you have {hp}",
    "你满伤 {d}  它 {hp} 血": "Up to {d} damage  it has {hp}", "旧阵容": "ghost", "对手|next": "Next", "上次": "Last", "模拟": "Odds",
    "胜 {w}  平 {d}  负 {l}": "Win {w}  Tie {d}  Loss {l}", "输了 {p} 会死": "{p} of losses kill you", "赢了 {p} 斩杀": "{p} of wins kill",
    "赢了打 {d}": "Win deals {d}", "输了掉 {d}": "Loss takes {d}", "按第 {n} 回合阵容": "by its turn {n} board", "下一场": "Next fight",
    "对 {name} 旧阵容": "vs {name} (ghost)", "对 {name}": "vs {name}", "本场": "This fight", "模拟中…": "Simulating…", "算不出": "No odds",

    # counters
    "血宝石": "Blood Gem", "酒馆法术": "Tavern spells", "元素|counter": "Elementals", " 攻": " Attack", "神明": "Deity",
    "下回合 +{n} 铸币": "+{n} Gold next turn", "免费刷新 ×{n}": "Free refresh ×{n}", "铸币上限 {n}": "Max Gold {n}",
    "规则": "Anomaly", "名次": "Place", "第 1 名已定": "1st place is yours", "酒馆战棋": "Battlegrounds",
    "时空扭曲": "Timewarped", "饰品": "Trinket", "任务": "Quest",

    # the advice
    "建议": "Advice", "升本": "Upgrade Tavern", "冻结": "Freeze", "英雄技能": "Hero Power", "黑暗赠礼": "Dark Gift",
    "左边的": "(left)", "右边的": "(right)", "左数第 {k} 个": "(no. {k} from left)", "左边": "left option", "右边": "right option",
    "给 {name}": "on {name}", "第 {n} 位": "position {n}", "打出 {name}": "Play {name}", "吸附到 {name}": "magnetize to {name}",
    "{name} 移到第 {n} 位": "Move {name} to position {n}", "买": "Buy", "买 {name}": "Buy {name}", "卖 {name}": "Sell {name}",
    "选 {name}": "Choose {name}", "使用 {name}": "Use {name}", "技能 {name}": "Hero Power: {name}",

    # windows and the right-click menu (overlay.py, window.py)
    "第 {a}/{b} 页  点击翻页": "Page {a}/{b}  click to turn", "展开": "Unfold", "折叠": "Fold", "退出酒馆罗盘": "Quit TavernCompass",
    "开": "On", "关": "Off", "全体对手": "All opponents", "战斗模拟": "Combat odds", "随从表": "Minions by tier", "出牌建议": "Advice",
    "指头像看阵容": "Boards on portrait hover", "指卡名看卡图": "Card pictures on hover", "自动识别种族": "Detect lobby tribes",
    "随炉石自动开关": "Open and close with Hearthstone", "浮窗放回原位": "Reset window positions", "随从": "Minions",

    # hints and problems (app.py, config.py, logwatch.py)
    "重启一次炉石，浮窗才能读到对局": "Restart Hearthstone once so the overlay can read your games",
    "重启一次炉石，日志才不会在对局中途停": "Restart Hearthstone once so its log does not stop mid-game",
    "对局匿名上传到社区站": "Games are uploaded anonymously to the community",
    "以后随炉石自动开关  右键可关": "Opens and closes with Hearthstone from now on  right-click to change",
    "炉石没开日志，浮窗读不到对局：缺少 {path}，写法见使用说明的“炉石的日志”，写好后重启炉石":
        "Hearthstone writes no log, so games cannot be read: {path} is missing. See Hearthstone's log in the manual, then restart Hearthstone",
    "炉石日志没开全：log.config 的 [Power] 要写 LogLevel=1、FilePrinting=True、Verbose=True，写好后重启炉石":
        "Hearthstone's log is not fully on: [Power] in log.config needs LogLevel=1, FilePrinting=True, Verbose=True. Then restart Hearthstone",
    "炉石日志写到 10 MB 就停，浮窗会在对局中途卡住：在 {path} 里写 [Log] 和 FileSizeLimit.Int=-1，写好后重启炉石":
        "Hearthstone's log stops at 10 MB, often mid-game: write [Log] and FileSizeLimit.Int=-1 in {path}, then restart Hearthstone",
    "找不到炉石：开着炉石再打开一次浮窗": "Hearthstone was not found: open this overlay again while the game runs",
    "config.json 读不出来，先不联网，改好再打开一次：{error}": "config.json cannot be read; offline until it is mended and the overlay opened again: {error}",
    "config.json 写错了  没联网": "config.json has a mistake  offline",

    # the command line (app.py, report.py)
    "上面是还没上传的 {a} 局对局记录和 {b} 局操作记录（给出牌 AI 学习用）：不带昵称、账号和具体时间，也不带能把几局连到一起的东西":
        "Above: {a} game records and {b} decision traces (the advisor learns from them) not uploaded yet. No name, account or"
        " exact time, and nothing that links your games",
    '上传已关闭：要上传，在 config.json 里删掉 "share_enabled": false': 'Uploading is off: to turn it on, remove "share_enabled": false from config.json',
    "导出了 {n} 条社区数据到 {file}": "Wrote {n} community items to {file}",
    "新加 {n} 条；开着的浮窗一分钟内会用上": "{n} new. A running overlay uses them within a minute",
    "攻略 {n} 篇": "{n} guides", "{comp}：已淘汰（{why}）": "{comp}: retired ({why})", "{comp}：{tier}，{n} 局": "{comp}: {tier}, {n} games",
    "{comp}：认不出 {names}": "{comp}: names not recognized: {names}",
    "还没有记录到完整对局。": "No complete game recorded yet.", "共 {n} 局，平均排名 {avg}": "{n} games, average place {avg}",
    "场次": "N", "局": "N", "吃鸡": "1st", "选过的卡": "Cards picked", "终局阵容": "Final board",
    "大厅有该种族": "Tribe in lobby", "种族组合（2 局以上）": "Tribe sets (2+ games)",

    # what the ratings say of a guide (ratings.py)
    "卡牌已退环境": "its cards left the pool", "数据显示偏弱": "weak in the games", "最近没人走": "nobody plays it lately",
    "核心卡很少一起出现": "its core rarely comes together", "同类有更好的版本": "a better version exists",
    "退环境": "out of pool", "偏弱": "weak", "没人走": "unplayed", "不成套": "not a comp", "有更好版本": "superseded", "淘汰": "retired",

    # guides: files and checks (guides.py, commons/items.py)
    "{file}：无法读取（{error}，请存成 UTF-8）": "{file}: cannot be read ({error}; save it as UTF-8)",
    "{file}：没有找到“流派：”开头的段落": "{file}: no line that starts with \"Comp:\"",
    "核心不到 2 张": "fewer than 2 core cards", "核心已退环境：{cards}": "core cards no longer in the pool: {cards}",
    "成型阵容": "Final board", "最终阵容": "Final board",
    "成型阵容里不是卡名、当说明显示的：{words}": "on the final board but no card, shown as a note: {words}",
    "时空扭曲的卡靠运气，不当成型的目标，要和能刷到的写在一格：{cards}":
        "Timewarped cards come by luck and are no goal: write them with the shop card for the same place: {cards}",
    "核心多半是没写的种族：{cards}": "most of the core is of tribes it does not name: {cards}",
    "攻略太长：最多 8 KB，约 2700 个汉字": "The guide is too long: 8 KB at most",
    "一篇只能写一个流派（以“流派：”开头）": "One comp per guide (it starts with \"Comp:\")", "请写作者名": "Write the author's name",
    "请写许可（比如 CC0 1.0）": "Write the license (CC0 1.0, say)", "核心卡至少要能认出 2 张": "At least 2 core cards must be recognized",
    "本站正在核对自己的记录，请过几分钟再试": "This node is checking its records. Please try again in a few minutes.",
    "核心卡最多 {n} 张，其余写进辅助卡": "At most {n} core cards; put the others under Support",
    "这些名字对不上卡牌：{names}": "These names match no card: {names}", "“基于”要写原攻略的编号，至少前 {n} 位": "\"Based on\" takes the original guide's id, its first {n} digits at least",
    "作者：{name}": "Author: {name}", "许可：{name}": "License: {name}",
    "_格式说明.txt|file": "_guide-format.txt",

    # the community site's answers (node/compassnode)
    "今天发得太多了，明天再来": "Too many posts today, come back tomorrow", "请求格式不对：要用 JSON": "Bad request: send JSON",
    "没有这篇攻略": "No such guide", "卡池里没有这张卡": "No such card in the pool", "请从列表里选许可": "Pick a license from the list",
    "请确认这是你自己写的（改进别人的攻略时，原攻略的许可要允许修改），并同意按所选许可公开":
        "Confirm that you wrote this yourself (to improve someone's guide, its license must allow changes) and agree to publish it"
        " under the license you picked",
    "一模一样的攻略已经有了": "An identical guide is already here",
    "没能保存：被本站下架或屏蔽了，或者你撤回过这一篇": "Not saved: this site took it down or blocks you, or you took this guide back before",
    "这篇攻略不是用这个浏览器发布的": "This guide was not published from this browser",
    "还没有“流派：”开头的一行": "No line starts with \"Comp:\" yet", "先写“流派：名称”": "Start with \"Comp: name\"",
    "核心卡写 3 张以上": "Name 3 or more core cards", "要点写写怎么运营（40 字以上）": "Tips: say how to play it (40 letters or more)",
    "成型写几本、第几回合，比如“6 本，第 9 回合前后”": "Timing: say the tier and the turn, like \"Tier 6, around turn 9\"",
    "写适合的英雄": "Name heroes it suits",
    "写成型阵容，比如“成型阵容：甲×2、乙>丙”：乙没来之前先用丙":
        "Write the final board, like \"Final board: A ×2, B>C\": C holds B's place until B is there", "写辅助卡或过渡卡": "Name support or early cards",
}

# guides.HOWTO
HOWTO = """# TavernCompass comp guides (files that start with "_", like this one, are not read)
#
# Put .txt or .md files (UTF-8) in this folder; one file can hold several comps.
# Each line is "Key: value"; a line without a key goes on with the one before.
# Write card and hero names as in the game, English or Chinese. A part of a name is enough
# ("Goldrinn") when only one card has it; run-console.bat --stats lists the names that match nothing.
# Separate names with commas, slashes or two spaces.
#
# Author, Source, License and Season before the first "Comp:" hold for every comp in the file.
#
# Author:
# Source: (a link, or "own")
# License: (others' guides are for your own use; ask the author before you share one)
# Season:
#
# Comp: (its name, required: each comp starts with this line)
# Tribes: (the tribes the lobby must have, like "Mech"; leave it out for a neutral comp)
# Core: (the cards it needs)
# Final board: (who stands there in the end, like "A ×2, B>C": two of A; C holds B's place until B is there and is not shown after that)
# Support: (cards that help)
# Early: (cards bought on the way and sold later)
# Timewarp: (the Timewarped cards to take)
# Heroes: (heroes it suits)
# Timing: (like "Tier 6, around turn 9")
# Tips: (how to play it, as many lines as you like)
# Based on: (when you improve someone's guide: the original's id, its first 12 digits at least, like 3f2a9c81d0e4)
#
# To share a guide you wrote, use "Publish a guide" on a community site (https://bg.lihan3238.com, say).
"""
