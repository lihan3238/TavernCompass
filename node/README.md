# 开一个酒馆罗盘社区站

社区站是一个小网站，[bg.lihan3238.com](https://bg.lihan3238.com) 就是一个。代码、命令和协议文档里叫它节点（node）。它的工作：

- 保存一份社区数据（签过名的匿名对局、攻略、赞、操作记录），汇总成英雄统计、卡牌统计和攻略的实战排名；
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

要对外开放，前面再加一层 HTTPS，比如反向代理（nginx、Caddy）或 Cloudflare Tunnel。社区站放在反向代理后面时，用它写的 `CF-Connecting-IP` 或 `X-Forwarded-For` 区分访问者（只信本机和内网来的代理，直接从公网来的请求写什么都不算）。这个地址只用来限制每天的提交量，只在内存里计数，不写进数据库；容器也不开访问日志。

**让别人找到本站**：写上 `COMPASSNODE_URL`（https 的公网地址）。本站每天向它同步的社区站报上自己，对方核对过就会从本站同步，并在列表里列出本站；几轮之后整个网络都知道它，站长不用互相登记。不写也照样从别处同步。怎么核对、有哪些限额见 [protocol.md](../docs/protocol.md) 的“节点发现”。

**自动更新**：默认开着，不用管。社区站每小时找一次新发布（先问关注的社区站，再问 GitHub），核对签名后换过去，中断几秒。和浮窗用的是同一次发布、同一把签名钥匙。

- 新版起不来，或者一小时内退出，就退回上一版，以后跳过那个版本；新版要换数据库格式时先转换出一个新文件，旧文件留着供退回。
- 新版连续跑满一小时，旧数据库和旧程序就删掉，不留备份。
- 新版需要更高的 Python 版本时换不过去，日志里会说要重新构建镜像。平时重新构建只是为了更新镜像里的系统和 Python。
- 换下来的程序放在数据卷的 `programs/` 里；`docker logs compassnode` 里 `run.py:` 开头的行说明正在跑哪个版本，`/api/v3/node` 的 `version` 也是。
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
| `COMPASSNODE_PEERS` | `https://bg.lihan3238.com` | 要关注的社区站地址，用逗号隔开，每 10 分钟复制一次。写成空值就不主动关注任何站 |
| `COMPASSNODE_URL` | 空 | 本站的公网地址（`https://...`），报给关注的社区站，让别人找到本站。空值不报 |
| `COMPASSNODE_TRACES` | `keep` | 对局的操作记录（轨迹，训练出牌 AI 用，占数据的大头）：`keep` 存 180 天；`relay` 只存 14 天，够存全量的站复制走；`drop` 不收也不取 |
| `COMPASSNODE_RELEASES` | 浮窗的 GitHub 发布页 | 新发布的来源（关注的社区站之外），每小时取一次，存在数据库旁边的 `release/`；空值不镜像，也不自动更新 |
| `COMPASSNODE_UPDATE` | `on` | `off`：社区站自己不自动更新（照样镜像浮窗的） |

新社区站第一次复制就会拿到所关注的站的全部数据。玩家的浮窗默认连公共社区站，再从它的列表里随机挑别的站同步；要固定连你的站，在浮窗 `config.json` 的 `nodes` 里写上它的地址（关于页上有现成的一行）。

存储：每天 1 千个玩家、每人 10 局时，`keep` 的数据库约 16 GB，`drop` 约 2 GB（见 [decentralization.md](../docs/decentralization.md) 的“规模”）。小服务器用 `relay` 或 `drop`。

### 放在 CDN 后面

每个响应都写了 `Cache-Control`（见 [protocol.md](../docs/protocol.md) 的“缓存”）：公开的读取 60 秒，带哈希的网页文件和浮窗压缩包永久，按访问者变的、浮窗的更新清单和 `POST` 不缓存。Cloudflare 默认不缓存 JSON 和网页，要加一条缓存规则（Caching → Cache Rules）：

- 条件：主机名是本站，请求方法是 `GET`，路径以 `/api/v3/` 开头，或者是网页的路径（`/`、`/guides`、`/cards`、`/nodes` 及其下的路径）；
- 动作：Eligible for cache；Edge TTL 选 “Use cache-control header if present, bypass cache if not”，Browser TTL 选 “Respect origin TTL”（都按源站的头）。

## 管理

```sh
docker exec compassnode python -m compassnode list               # 攻略：编号、钥匙、作者、流派
docker exec compassnode python -m compassnode hide c7493a3f771d  # 在本站下架（所有副本）
docker exec compassnode python -m compassnode show c7493a3f771d  # 恢复（下次同步时取回）
docker exec compassnode python -m compassnode block <公钥>        # 屏蔽一把钥匙签的所有条目
docker exec compassnode python -m compassnode unblock <公钥>      # 取消屏蔽
docker exec compassnode python -m compassnode peers              # 关注的社区站和同步状态
docker exec compassnode python -m compassnode versions           # 近 14 天各版本浮窗来查更新的次数（不是人数；日期按容器的时区，默认 UTC）
docker exec compassnode python -m compassnode pull https://某社区站  # 关注并马上复制
docker exec compassnode python -m compassnode forget https://某社区站 # 停止关注，并删掉最先从它来的条目
docker exec compassnode python -m compassnode export /data/all.items  # 导出数据包
docker exec compassnode python -m compassnode load /tmp/all.items     # 导入数据包（逐条校验）
```

站长发布自己写的整份攻略文件时，每个流派发成一篇，用本站的站长钥匙签名（钥匙在数据库里，第一次用时生成）。文件里要写“许可：”：

```sh
docker cp 攻略.txt compassnode:/tmp/g.txt
docker exec compassnode python -m compassnode import 作者名 /tmp/g.txt
```

仓库附带的种子攻略（`guides/`）可以这样导入：编号和浮窗里的一致，所以不会和浮窗附带的那份重复。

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
