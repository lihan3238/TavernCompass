# 发布、自动更新和启动

改 `tools/release.py`、`tools/runtime.py`、`tools/boot.py`、`TavernCompass.pyw`、`update.py`、`follow.py` 之前读。

## 打包

- `tools/release.py` 用已提交的文件打包并签名（私钥不进仓库，公钥在 `update.RELEASE_KEYS`），出三个包：只有程序的更新包；给新玩家的完整包，再加 Windows Python `runtime/<编号>/` 和 `酒馆罗盘.exe`；社区站的程序（`-node.zip`）。发布的 exe 旁边放 `NOTICE.txt`（MIT 许可要求）。
- 有 `ai/advisor.safetensors` 就一起打进去；没有时，已装的浮窗保留原来的。网络文件和 `bgsim` 的输入由同一份代码定，要一起换。
- `酒馆罗盘.exe` 是运行环境里 Python 官方签名的 `pythonw.exe` 的副本，不要换成自己编译的：没签名会被 SmartScreen（Windows 的下载拦截）拦。
- 部署的副本（`tools/remote/deploy.sh`）写入当时的 `BUILD` 并清掉 `.update`，不动 `runtime/`：和玩家一样从发布页取运行环境。

## 为已装的浮窗保留

项目不向前兼容，这里是唯一的例外，不要当兼容代码删：

- 更新包只能有旧版 `update.TOP` 认的顶层项。
- 清单的 `python` 留在 3.12：自己装 Python 的旧浮窗靠它升级，再自己取运行环境。
- 替换、换运行环境、回滚都由 `TavernCompass.pyw` 在导入本包之前做，所以它只用标准库，不导入本包。

## 社区站的自动更新

浮窗和社区站用同一次发布，版本总是对得上，所以改了 `node/` 也要发布。社区站怎么换、怎么退回见 `node/run.py`，给站长看的说明在 [node/README.md](../node/README.md)。

- `run.py` 在镜像里，自己不会更新：它只用标准库，只靠这几样东西认程序：`BUILD`、`compassnode.app:app`、`taverncompass.commons.store.FORMAT`、`/healthz`。这几样要一直在。
- **换数据库格式（`store.FORMAT`）的那次发布**，要带 `python -m compassnode convert 旧文件 新文件`，只管从上一个格式转过来；下次换格式时换掉它。没有它，所有社区站都会退回旧版。发布前拿公共社区站的数据库副本试转一次。
- 镜像的 `BUILD` 是构建时刻，所以从 `main` 构建的镜像比之前的发布新，不会被换回旧的。

## 随炉石开关

用户要求：双击和开机启动的都是等待进程（`TavernCompass.pyw` 的 `Waiter`），炉石出现时它拉起浮窗，炉石消失 20 秒后浮窗退出（`follow.py`）。所以 `watch.sh` 里浮窗进程跟着炉石起停是正常的。

开机启动项（`HKCU\...\Run` 的 `TavernCompass`）是本程序在自己的两个目录和炉石日志设置之外唯一写的地方。
