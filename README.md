---
title: City War
emoji: 🏰
colorFrom: blue
colorTo: gray
sdk: docker
app_file: server.py
pinned: false
license: mit
---

# 城池战争 CityWar

CityWar 是一款多人策略游戏，提供经典回合制和 Map Mode 实时地图两种玩法。浏览器是主要客户端；桌面启动器以 pywebview 打开本地或在线服务。

- **经典模式**：玩家按轮提交行动，服务器统一结算；包含攻城、防守、打野、约战、技能卡、拍卖和联盟等机制。
- **Map Mode**：在世界区域地图上选择出生地，经营领土、建设、征兵、行军、战斗并进行外交。研究和国策由游戏时钟推进。
- **联机**：Flask 提供页面和 HTTP API，Flask-SocketIO 负责大厅、对局操作和状态广播。

分类指南见网站 [`/docs`](http://localhost:5000/docs)。地图说明见 [地图模式规则](地图模式规则.md)；具体数值以当前服务端实现为准。

## 快速开始

建议使用 Python 3.11（仓库 `runtime.txt` 指定 3.11.12）。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python3 server.py
```

Windows 激活命令：`.venv\Scripts\activate`。服务默认监听 5000 端口，可使用 `python3 server.py --port 5001` 指定端口。打开 `http://localhost:5000` 创建房间并分享房间号；局域网玩家访问服务器的局域网地址即可加入。

`python3 run.py` 启动 pywebview 桌面入口。在线模式的登录要求由部署的 `ONLINE_MODE` 配置决定。

## 游戏模式

### 经典模式

房间默认上限 8 人，开始至少需要两名非观战玩家。玩家在行动阶段提交行动，完成后由服务器统一结算。行动包括攻城、防守、打野、约战和跳过；从第 3 轮起可修城、结盟或解盟。技能卡、拍卖、决斗和特殊状态由事件层与房间管理器共同处理。最后剩下的存活玩家获胜。

### Map Mode

房间创建时建立地图对局。选地阶段玩家选择出生区域；玩家都选好且没有冲突后，房主才能开始。服务端限制地图房间人数为 2 至 32 人。

开局后，服务器按游戏时钟结算经济、人口、建筑队列、军队移动和战斗。玩家可殖民、征兵、建设/拆除、调兵、设置军情公开，并进行科技研究、国策推进和外交。暂停通过玩家投票处理，地图视野按玩家过滤。

主要实现位于 `game/mapmode/engine.py`、`game/mapmode/data.py` 和 `static/map/game.html`。服务端拒绝殖民存在其他玩家正数驻军的无主地。规则参数以当前引擎实现为准。

## 房间与通信

首页可创建或加入房间，房间号为短数字代码，可设置密码。大厅支持聊天、观战和房间管理；经典模式支持添加 AI 玩家。游戏页面分别为 `/game/<room_id>`（经典）与 `/mgame/<room_id>`（地图）；`/map` 是地图入口/预览页。

前端通过 Socket.IO 发送操作并接收状态。Map Mode 常见操作由 `mm_action` 进入引擎，状态由 `mm_state` 与 `mm_delta` 同步。

## 本地开发与测试

服务端依赖可以单独安装：

```sh
python -m pip install -r requirements-server.txt
```

`requirements.txt` 还包含 pywebview 桌面端依赖。Map Mode 回归测试使用 pytest：

```sh
python -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m pytest -p no:cacheprovider tests/mapmode/ -q
```

测试用合成状态，不需启动 Web 服务或数据库；现有自动化测试主要覆盖 Map Mode，不代表完整经典模式测试套件。

## 配置与部署

| 变量 | 用途 |
|---|---|
| `ONLINE_MODE` | 在线登录门禁及 Socket.IO async mode；识别 `1`、`true`、`yes`。 |
| `PORT` | `server.py` 监听端口；默认 5000。 |
| `SECRET_KEY` | Flask 会话密钥；生产环境应设强随机值。 |
| `MONGODB_URI` | 可选 MongoDB 连接；持久化依赖实际连接成功。 |
| `OAUTH_CALLBACK_URL` | OAuth 回调地址；第三方登录还需对应客户端凭据。 |

Docker 安装 `requirements-server.txt`，`start.sh` 启动 nginx 和单 worker Gunicorn/eventlet。GitHub `main` 推送会触发 HF 同步。Railway 的实际构建、环境变量和数据库配置以平台设置为准。

## 源码导航

- `app.py`：Flask 页面/API、认证与应用初始化。
- `websocket/events.py`：Socket.IO 事件与状态广播。
- `game/models.py`、`game/manager.py`：经典模式模型和房间/回合管理。
- `game/logic.py`：另有一套 `GameLogic`；当前经典模式主要运行路径以 `RoomManager` 和事件层为准。
- `game/mapmode/`：地图引擎、区域数据和持久化。
- `templates/`、`static/`：页面、客户端脚本和样式。
- `docs/ai-history/`：维护架构、开发指南及风险记录。

实现与说明不一致时，以当前源码为准。
