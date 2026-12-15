# 酒馆罗盘社区节点

一个节点就是一个小网站。它的工作：

- 保存一份社区数据（签过名的匿名对局、攻略、赞），汇总成英雄统计、卡牌统计和攻略的实战排名；
- 收浮窗推来的条目，让大家在网页上发布、改进、点赞流派攻略；
- 和其他节点互相复制数据。每个浮窗也存一份同样的数据，节点不是必需的，只是方便。

协议见 [docs/protocol.md](../docs/protocol.md)。

节点是一个进程加一个 SQLite 数据库文件，用 FastAPI（Python 网页框架）写成，一台很小的服务器就够用。

## 运行

用 Docker（容器运行工具）。要在仓库根目录构建，因为节点要用浮窗的卡牌表和攻略解析：

```sh
docker build -f node/Dockerfile -t compassnode .
docker run -d --name compassnode --restart unless-stopped \
  -p 127.0.0.1:8000:8000 -v compassnode-data:/data \
  -e COMPASSNODE_NAME="某某的酒馆罗盘节点" \
  -e COMPASSNODE_PEERS="https://另一个节点" \
  compassnode
```

要对外开放，前面再加一层 HTTPS，比如反向代理（nginx、Caddy）或 Cloudflare Tunnel。节点放在 Cloudflare 后面时，会用 `CF-Connecting-IP` 区分访问者。这个地址只用来限制每天的提交量，只在内存里计数，不写进数据库；容器也不开访问日志。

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
| `COMPASSNODE_PEERS` | 空 | 要关注的节点地址，用逗号隔开。每 10 分钟复制一次 |

新节点关注一个已有的节点后，第一次复制就会拿到它的全部数据。

## 管理

```sh
docker exec compassnode python -m compassnode list               # 攻略：编号、钥匙、作者、流派
docker exec compassnode python -m compassnode hide c7493a3f771d  # 在本节点下架（所有副本）
docker exec compassnode python -m compassnode show c7493a3f771d  # 恢复（下次同步时取回）
docker exec compassnode python -m compassnode block <公钥>        # 屏蔽一把钥匙签的所有条目
docker exec compassnode python -m compassnode peers              # 关注的节点和同步状态
docker exec compassnode python -m compassnode pull https://某节点  # 关注并马上复制
docker exec compassnode python -m compassnode forget https://某节点 # 停止关注，并删掉最先从它来的条目
docker exec compassnode python -m compassnode export /data/all.jsonl.gz  # 导出数据包
docker exec compassnode python -m compassnode load /tmp/all.jsonl.gz     # 导入数据包（逐条校验）
```

站长发布自己写的整份攻略文件时，每个流派发成一篇，用本节点的站长钥匙签名（钥匙在数据库里，第一次用时生成）。文件里要写“许可：”：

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
