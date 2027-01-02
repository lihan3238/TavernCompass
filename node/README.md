# 开一个酒馆罗盘社区站

社区站是一个小网站，[bg.lihan3238.com](https://bg.lihan3238.com) 就是一个。代码、命令和协议文档里叫它节点（node）。它的工作：

- 保存一份社区数据（匿名对局、攻略、赞、操作记录），自己收下的记成一本签了名的账，别人抄走时能核对，汇总成英雄统计、卡牌统计和攻略的实战排名；
- 收浮窗传来的数据，让大家在网页上发布、改进、点赞流派攻略，下载浮窗；
- 和其他社区站互相复制数据。每个浮窗也存着攻略和对局，社区站不是必需的，只是方便；
- 镜像浮窗的新版本，连着它的浮窗从这里更新，不用连 GitHub。

数据格式和接口见 [docs/protocol.md](../docs/protocol.md)。

社区站是一个进程加一个 SQLite 数据库文件，用 FastAPI（Python 网页框架）写成，一台很小的服务器就够用。

网页的构建结果提交在 `node/compassnode/static`，所以只跑社区站不需要 Node.js（JavaScript 运行环境）。网页不向别的网站发任何请求：没有外部脚本、字体和图片，也没有卡图。

## 运行

用 Docker（容器运行工具）。要在仓库根目录构建，因为社区站要用浮窗的卡牌表和攻略解析：

```sh
docker build -f node/Dockerfile -t compassnode .
docker run -d --name compassnode --restart unless-stopped \
  -p 127.0.0.1:8000:8000 -v compassnode-data:/data \
  -e COMPASSNODE_NAME="某某的酒馆罗盘社区" \
  -e COMPASSNODE_URL="https://你的网址" \
  compassnode
```

要对外开放，前面再加一层 HTTPS，比如反向代理（nginx、Caddy）或 Cloudflare Tunnel。社区站放在反向代理后面时，用 `X-Forwarded-For` 的最后一个地址区分访问者，也就是代理自己看到的那个（只信本机和内网来的代理，直接从公网来的请求写什么都不算）。Cloudflare Tunnel 和 Caddy 默认就写；nginx 要加一行 `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`，不加的话访问者能自己编一个。这个地址只用来限制每天的提交量，只在内存里计数，不写进数据库；容器也不开访问日志。

**让别人找到本站**：写上 `COMPASSNODE_URL`（https 的公网地址）。本站每天向它同步的社区站报上自己，对方核对过就会从本站同步，并在列表里列出本站；几轮之后整个网络都知道它，站长不用互相登记。不写也照样从别处同步。怎么核对、有哪些限额见 [protocol.md](../docs/protocol.md) 的“节点发现”。

**自动更新**：默认开着，不用管。社区站每小时找一次新发布（先问关注的社区站，再问 GitHub），核对签名后换过去，中断几秒。和浮窗用的是同一次发布、同一把签名钥匙。

- 新版起不来，或者一小时内退出，就退回上一版，以后跳过那个版本；新版要换数据库格式时先转换出一个新文件，旧文件留着供退回。
- 新版连续跑满一小时，旧数据库和旧程序就删掉，不留备份。
- 新版需要更高的 Python 版本时换不过去，日志里会说要重新构建镜像。平时重新构建只是为了更新镜像里的系统和 Python。
- 换下来的程序放在数据卷的 `programs/` 里；`docker logs compassnode` 里 `run.py:` 开头的行说明正在跑哪个版本，`/api/v4/node.bin` 的 `version` 也是。
- 不想自动更新就设 `COMPASSNODE_UPDATE=off`。

不用 Docker 时不会自动更新，要自己 `git pull` 再重启（需要 [uv](https://docs.astral.sh/uv/)，一个 Python 包管理工具）：

```sh
uv venv node/.venv --python 3.12 && uv pip install --python node/.venv/bin/python -r node/requirements.txt
COMPASSNODE_DB=/path/compassnode.sqlite PYTHONPATH=.:node node/.venv/bin/uvicorn compassnode.app:app --port 8000 --no-access-log
```

### 设置（环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COMPASSNODE_DB` | `compassnode.sqlite`（镜像里是 `/data/compassnode.sqlite`） | 数据库文件 |
| `COMPASSNODE_NAME` | 酒馆罗盘社区 | 网页上显示的名字 |
| `COMPASSNODE_PEERS` | `https://bg.lihan3238.com` | 要关注的社区站地址，用逗号隔开，每 10 分钟复制一次。**写在这里就是替它担保**：它收下的数据在本站全算；自动找到的站只算一小部分（[protocol.md](../docs/protocol.md) 的“谁算数”）。写成空值就不主动关注任何站 |
| `COMPASSNODE_URL` | 空 | 本站的公网地址（`https://...`），报给关注的社区站，让别人找到本站。空值不报 |
| `COMPASSNODE_TRACES` | `keep` | 对局的操作记录（轨迹，训练出牌 AI 用，占数据的大头）：`keep` 存 180 天；`relay` 只存 14 天，够存全量的站复制走；`drop` 不收也不取 |
| `COMPASSNODE_RELEASES` | 浮窗的 GitHub 发布页 | 新发布的来源（关注的社区站之外），每小时取一次，存在数据库旁边的 `release/`；空值不镜像，也不自动更新 |
| `COMPASSNODE_UPDATE` | `on` | `off`：社区站自己不自动更新（照样镜像浮窗的） |

新社区站第一次复制就会拿到所关注的站的全部数据。玩家的浮窗默认连公共社区站，再从它的列表里随机挑别的站同步；要固定连你的站，在浮窗 `config.json` 的 `nodes` 里写上它的地址（关于页上有现成的一行）。

存储：每天 1 千个玩家、每人 10 局时，`keep` 的数据库约 13.5 GB，`drop` 约 1 GB（见 [decentralization.md](../docs/decentralization.md) 的“规模”）。小服务器用 `relay` 或 `drop`。备份只要拷数据库；从备份恢复后，社区站先等一会儿（最多 20 分钟，期间提交和发布都请人稍后再来），从别的站抄回自己缺的那一段，再收新的。停了一小时以上再开也一样。

用别的站的数据库搭一个新站（比如公共站的机器坏了，从备用站拷一份）：数据库里有那个站的钥匙，两个站不能写同一本账，所以启动之前先跑一次 `python -m compassnode renew`，换成自己的账。如果新站接替的是以前的某个站，把那个站的公钥（`logs` 里有）写在后面，关注这个地址的站和浮窗才会继续算它以前的账。数据库全丢了、从空的开始也一样：启动之前跑 `renew 以前的公钥`（从关注本站的站的 `logs` 里查），旧账会从别的站抄回来。

### 放在 CDN 后面

每个响应都写了 `Cache-Control`（见 [protocol.md](../docs/protocol.md) 的“缓存”），Cloudflare 按默认设置就够：账的文件以 `.bin` 结尾，它默认就缓存，再多浮窗来同步，社区站也几乎不用回答。只有网页的外壳和数据它默认不缓存，访问的人很多时可以加一条规则（Caching → Cache Rules）：

- 条件：主机名是本站，请求方法是 `GET`，路径以 `/api/web/` 开头，或者是网页的路径（`/`、`/guides`、`/cards`、`/nodes` 及其下的路径）；
- 动作：Eligible for cache；Edge TTL 选 “Use cache-control header if present, bypass cache if not”，Browser TTL 选 “Respect origin TTL”（都按源站的头）。

### 只读的副本

不想跑程序，也能帮忙存一份：`python -m compassnode export 全部.zip`，解压到任何静态网站（对象存储、GitHub Pages）的根目录，它就是一个能被同步的只读社区站，内容别人自己核对。定期重新导出、覆盖上去就是最新的。

## 管理

```sh
docker exec compassnode python -m compassnode list               # 攻略：编号、钥匙、作者、流派
docker exec compassnode python -m compassnode hide c7493a3f771d  # 在本站下架（所有副本）；编号写前 12 位以上
docker exec compassnode python -m compassnode show c7493a3f771d  # 恢复
docker exec compassnode python -m compassnode block <公钥>        # 屏蔽一把钥匙签的攻略和赞
docker exec compassnode python -m compassnode unblock <公钥>      # 取消屏蔽
docker exec compassnode python -m compassnode peers              # 关注的社区站和同步状态
docker exec compassnode python -m compassnode logs               # 存着哪些账：公钥、对局、轨迹、帖子各多少，全算（counts）还是限量（found），谁的；最后标 forked 的，那个站签出过两套历史
docker exec compassnode python -m compassnode versions           # 近 14 天各版本浮窗来查更新的次数（不是人数；日期按容器的时区，默认 UTC）
docker exec compassnode python -m compassnode pull https://某社区站  # 关注它、替它担保，并马上复制
docker exec compassnode python -m compassnode forget https://某社区站 # 停止关注，并删掉它的账（也可以写账的公钥）
docker exec compassnode python -m compassnode export /data/all.zip   # 导出数据包
docker exec compassnode python -m compassnode load /tmp/all.zip      # 导入数据包（逐包核对）
```

站长发布自己写的整份攻略文件时，每个流派发成一篇，用本站的站长钥匙签名（钥匙在数据库里，第一次用时生成）。文件里要写“许可：”：

```sh
docker cp 攻略.txt compassnode:/tmp/g.txt
docker exec compassnode python -m compassnode import 作者名 /tmp/g.txt
```

新补丁加了卡：卡牌表跟着下一次发布自动换。数据在 `compassnode-data` 卷里，重建镜像不会丢。

## 开发

```sh
uv pip install --python node/.venv/bin/python -r node/requirements-dev.txt
PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node
```

网页（源码在 `node/web`，需要 Node.js 22.17 以上和它的包管理工具 pnpm 12）是一个单页应用（SPA，换页不整页刷新）：SvelteKit 3（网页应用框架）、Vite 8（构建工具）、TypeScript 6（带类型检查的 JavaScript）。样式是手写的 CSS，公用的在 `src/app.css`。图表是几个手写的 SVG（矢量图）组件，几种小图不值得再引一个图表库。

```sh
cd node/web
pnpm install
COMPASSNODE_URL=http://127.0.0.1:8000 pnpm dev   # 开发服务器，接口转给这个社区站
pnpm check && pnpm lint                          # 类型检查，格式和代码检查
pnpm build                                       # 写到 node/compassnode/static
```

`pnpm check` 用 svelte-check（Svelte 的类型检查工具），`pnpm lint` 用 Prettier（代码格式化工具）和 ESLint（JavaScript 代码检查工具）。改了 `node/web` 就重新 `pnpm build`，把 `node/compassnode/static` 和源码一起提交。同样的源码构建出的文件逐字节相同（版本号取源码的哈希），所以没改源码时重新构建不会产生改动。Docker 镜像总是从源码重新构建网页，不用提交的那份。

速度（一个核，354 局、21 篇攻略的真实数据，2026-12-30）：启动 0.3 秒，占内存 55–71 MB；接口和页面 1–2 毫秒，数据变了以后第一次要重算，最慢的英雄统计 57 毫秒；收一局 0.2 毫秒，收一条轨迹 2 毫秒，每满 64 条轨迹封一次包 1.8 秒，期间别的写入照常。网页第一次打开下载 83 KB，之后从缓存来。
