# 开一个酒馆罗盘社区站

社区站是一个小网站，[bg.lihan3238.com](https://bg.lihan3238.com) 就是一个。代码、命令和协议文档里叫它节点（node）。它的工作：

- 保存一份社区数据（签过名的匿名对局、攻略、赞、操作记录），汇总成英雄统计、卡牌统计和攻略的实战排名；
- 收浮窗传来的数据，让大家在网页上发布、改进、点赞流派攻略，下载浮窗；
- 和其他社区站互相复制数据。每个浮窗也存着攻略和对局，社区站不是必需的，只是方便；
- 镜像浮窗的新版本，连着它的浮窗从这里更新，不用连 GitHub。

数据格式和接口见 [docs/protocol.md](../docs/protocol.md)。

社区站是一个进程加一个 SQLite 数据库文件，用 FastAPI（Python 网页框架）写成，一台很小的服务器就够用。

网页是一个单页应用（SPA，浏览器里只加载一次、之后换页不再整页刷新的网页）：源码在 `node/web`，构建结果提交在 `node/compassnode/static`，所以只跑社区站不需要 Node.js（JavaScript 运行环境）。服务端对每个页面路径都返回同一个外壳，数据从 `/api/v2/web/` 取（见 [protocol.md](../docs/protocol.md) 的“网页”一节）。网页不向别的网站发任何请求：没有外部脚本、字体和图片，也没有卡图。

前端选型：SvelteKit 3（Svelte 官方的网页应用框架；Svelte 5 用 runes 写响应式状态，组件编译成原生 JavaScript，不带虚拟 DOM 运行时）、Vite 8（前端构建工具）、TypeScript 6（带类型检查的 JavaScript）、Tailwind CSS 4（按类名写样式的 CSS 工具）。全站的脚本 gzip 压缩后共 74 KB，手机上也快；图表是几个手写的 SVG（矢量图）组件，几种小图不值得再引一个图表库。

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

要对外开放，前面再加一层 HTTPS，比如反向代理（nginx、Caddy）或 Cloudflare Tunnel。社区站放在 Cloudflare 后面时，会用 `CF-Connecting-IP` 区分访问者。这个地址只用来限制每天的提交量，只在内存里计数，不写进数据库；容器也不开访问日志。

本站每天向它同步的每个社区站介绍一次本站知道的社区站。写上 `COMPASSNODE_URL` 以后，还报上自己的网址：对方回头访问本站、确认是社区站以后，就会从本站同步，并在列表里列出本站，浮窗和别的社区站从这些列表里找到本站，分担同步的流量。地址要是 https 的公网地址；不写就不报自己，本站照样从别处同步，有玩家的浮窗同时连着本站和别的社区站时，浮窗也会把本站介绍过去。

不用 Docker 时（需要 [uv](https://docs.astral.sh/uv/)，一个 Python 包管理工具）：

```sh
uv venv node/.venv --python 3.12 && uv pip install --python node/.venv/bin/python -r node/requirements.txt
COMPASSNODE_DB=/path/compassnode.sqlite PYTHONPATH=.:node node/.venv/bin/uvicorn compassnode.app:app --port 8000 --no-access-log
```

### 设置（环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COMPASSNODE_DB` | `compassnode.sqlite`（镜像里是 `/data/compassnode.sqlite`） | 数据库文件 |
| `COMPASSNODE_NAME` | 酒馆罗盘社区 | 网页上显示的名字 |
| `COMPASSNODE_PEERS` | `https://bg.lihan3238.com` | 要关注的社区站地址，用逗号隔开，每 10 分钟复制一次。写成空值就不主动关注任何站 |
| `COMPASSNODE_URL` | 空 | 本站的公网地址（`https://...`），报给关注的社区站，让别人找到本站。空值不报 |
| `COMPASSNODE_TRACES` | `keep` | 对局的操作记录（轨迹，训练出牌 AI 用，占数据的大头）：`keep` 存 180 天；`relay` 只存 14 天，够存全量的站复制走；`drop` 不收也不取 |
| `COMPASSNODE_RELEASES` | 浮窗的 GitHub 发布页 | 镜像浮窗更新的来源，每小时取一次，存在数据库旁边的 `release/`；空值不镜像 |

新社区站关注一个已有的社区站后，第一次复制就会拿到它的全部数据；写了 `COMPASSNODE_URL` 的，几轮同步之后别的社区站也会关注它。站长不用互相登记：每个站还会试别的站列出和介绍的社区站，核对过才关注，自动找到的最多 64 个，7 天连不上就忘掉。玩家的浮窗默认连公共社区站，再从它的列表里随机挑别的社区站同步；要固定连你的站，在 `config.json` 的 `nodes` 里写上它的地址（关于页上有现成的一行），写在那里的几个站会被浮窗互相介绍。

存储：每天 1 千个玩家、每人 10 局时，`keep` 的数据库约 16 GB，`drop` 约 7 GB（见 [decentralization.md](../docs/decentralization.md) 的“规模”）。小服务器用 `relay` 或 `drop`。

### 放在 CDN 后面

每个响应都写了 `Cache-Control`（见 [protocol.md](../docs/protocol.md) 的“缓存”）：公开的读取 60 秒，带哈希的网页文件和浮窗压缩包永久，按访问者变的和 `POST` 不缓存。Cloudflare 默认不缓存 JSON 和网页，要加一条缓存规则（Caching → Cache Rules）：

- 条件：主机名是本站，请求方法是 `GET`，路径以 `/api/v2/` 开头，或者是网页的路径（`/`、`/guides`、`/cards`、`/nodes` 及其下的路径）；
- 动作：Eligible for cache；Edge TTL 选 “Use cache-control header if present, bypass cache if not”，Browser TTL 选 “Respect origin TTL”（都按源站的头）。

这样 `/api/v2/buckets`、`/api/v2/node`、`/api/v2/web/*`、`/api/v2/stats/*`、`/api/v2/guides` 和页面外壳由 Cloudflare 缓存 60 秒，`/api/v2/release/latest.json` 5 分钟，压缩包和 `/_app/immutable/*` 一年；`/api/v2/web/guides/{id}`（`private`）、出错的响应和所有 `POST`（`no-store`）照旧到源站。

## 管理

```sh
docker exec compassnode python -m compassnode list               # 攻略：编号、钥匙、作者、流派
docker exec compassnode python -m compassnode hide c7493a3f771d  # 在本站下架（所有副本）
docker exec compassnode python -m compassnode show c7493a3f771d  # 恢复（下次同步时取回）
docker exec compassnode python -m compassnode block <公钥>        # 屏蔽一把钥匙签的所有条目
docker exec compassnode python -m compassnode peers              # 关注的社区站和同步状态
docker exec compassnode python -m compassnode pull https://某社区站  # 关注并马上复制
docker exec compassnode python -m compassnode forget https://某社区站 # 停止关注，并删掉最先从它来的条目
docker exec compassnode python -m compassnode export /data/all.jsonl.gz  # 导出数据包
docker exec compassnode python -m compassnode load /tmp/all.jsonl.gz     # 导入数据包（逐条校验）
```

站长发布自己写的整份攻略文件时，每个流派发成一篇，用本站的站长钥匙签名（钥匙在数据库里，第一次用时生成）。文件里要写“许可：”：

```sh
docker cp 攻略.txt compassnode:/tmp/g.txt
docker exec compassnode python -m compassnode import 作者名 /tmp/g.txt
```

仓库附带的种子攻略（`guides/`）可以这样导入：编号和浮窗里的一致，所以不会和浮窗附带的那份重复。

新补丁加了卡：在仓库里重新生成卡牌表（`tools/make_cards.py`），再重新构建镜像。数据在 `compassnode-data` 卷里，重建镜像不会丢。

## 开发

```sh
uv pip install --python node/.venv/bin/python -r node/requirements-dev.txt
PYTHONPATH=. node/.venv/bin/python -m unittest discover -s node/nodetests -t node
```

网页（需要 Node.js 22.17 以上和 pnpm 12，pnpm 是 Node.js 的包管理工具）：

```sh
cd node/web
pnpm install
COMPASSNODE_URL=http://127.0.0.1:8000 pnpm dev   # 开发服务器，接口转给这个社区站
pnpm check && pnpm lint                          # 类型检查，格式和代码检查
pnpm build                                       # 写到 node/compassnode/static
```

`pnpm check` 用 svelte-check（Svelte 的类型检查工具），`pnpm lint` 用 Prettier（代码格式化工具）和 ESLint（JavaScript 代码检查工具）。改了 `node/web` 就重新 `pnpm build`，把 `node/compassnode/static` 和源码一起提交。同样的源码构建出的文件逐字节相同（版本号取源码的哈希），所以没改源码时重新构建不会产生改动。Docker 镜像总是从源码重新构建网页，不用提交的那份。
