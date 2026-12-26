# CityWar 架构与运行机制

> 本文依据仓库当前源码与配置整理。生产环境是否运行相同版本、环境变量和数据库配置，均为「待确认」。规则细节以实现为准，本文只描述模块边界和主要流程。

## 总览

CityWar 是 Python 单体 Web 服务，提供经典回合制和实时地图两种游戏模式。HTTP 页面与 REST 接口由 Flask 提供，游戏实时事件由 Flask-SocketIO 提供。两种模式共用房间/玩家身份和 Socket.IO 通道，但状态模型和推进方式不同。

主要依赖见 `requirements*.txt`：Flask、Flask-SocketIO、python-socketio、eventlet、Werkzeug；另外包含 MongoDB 客户端、bcrypt、cryptography，桌面端依赖 pywebview。具体版本以依赖文件为准。

## 启动及模块关系

### 应用初始化

`app.py` 创建 Flask 应用并安装 `ProxyFix`，按 `ONLINE_MODE` 选择 Socket.IO async mode（在线为 eventlet，否则为 threading），初始化 `RoomManager`，调用 `init_socket_events` 注册事件，再绑定全局 `map_manager` 的 Socket.IO 实例。

主要关系：

```text
浏览器/桌面 WebView
  ├─ HTTP → app.py 路由 → RoomManager / 用户与持久化模块
  └─ Socket.IO → websocket/events.py
                    ├─ 经典模式：RoomManager 与 websocket/events.py 结算编排
                    └─ Map Mode：game.mapmode.MapModeManager → MapGame

RoomManager ──经典房间快照──> game/persistence.py ──> MongoDB（可选）
MapModeManager ──地图快照──> game/mapmode/persistence.py ──> MongoDB（可选）
```

### 主要模块

- `app.py`：Flask 路由、在线认证/OAuth、用户数据处理、管理接口及应用初始化。
- `game/models.py`：`Player`、`Room`、`GameState`、`Action` 及阶段/行动枚举；提供面向客户端的字典视图。
- `game/manager.py`：进程内房间和玩家表，创建/加入/离开房间、经典模式行动校验与回合结算，以及 MongoDB 可用时的定时房间保存。当前经典模式主要执行逻辑在 `RoomManager.submit_action`、`RoomManager.process_round` 等方法。
- `game/logic.py`：定义 `GameLogic` 类，包含一套经典规则实现；在当前仓库的运行路径中未发现调用它的代码。它可能是遗留代码或未完成迁移，具体用途待确认，不能据此描述当前线上经典模式调用关系。
- `websocket/events.py`：Socket.IO 事件注册和编排。处理连接、房间、大厅、经典操作、AI/计时回调、地图操作及状态广播；经典行动由事件处理器调用 `RoomManager` 方法，之后由事件层编排结算和广播，是传输层与游戏状态之间的重要耦合点。
- `game/skills.py`：技能卡类型、定义及抽取/查询。
- `game/ai_player.py`：生成 AI 决策提示、调用配置的 AI API，并提供随机行动路径。
- `game/diplomacy.py`：经典模式聊天/外交对话数据及相关持久化逻辑（具体接入点以事件调用为准）。
- `game/mapmode/engine.py`：地图模式规则与状态，包括经济、人口、建筑、科技/国策、军队、外交、战斗、视野和序列化。
- `game/mapmode/data.py`、`regions.json`：加载区域数据、邻接、距离和路径。
- `game/mapmode/__init__.py`：持有 `room_id → MapGame`，运行后台 tick、广播回调和周期地图快照。
- `game/persistence.py`、`game/mapmode/persistence.py`：经典房间/会话与 Map Mode 对局的 MongoDB 存取。
- `templates/`、`static/`：网页模板、普通前端脚本和地图模式页面/资源。

## 经典回合制流程

1. `app.py::api_rooms`（`/api/rooms`）创建房间，或 `app.py::api_join_room`（`/api/rooms/<room_id>/join`）加入房间；`RoomManager` 在内存中保存房间和玩家。客户端取得玩家 ID 后通过 Socket.IO 进入大厅/游戏房间。
2. 房主通过 `websocket/events.py::on_start_game` 处理 `start_game` 事件。事件层检查房间、房主和非观战人数，再调用 `RoomManager.start_game` 建立经典游戏状态。
3. 玩家通过 `websocket/events.py::on_submit_action` 处理 `submit_action` 事件。事件层查找房间和玩家，再调用 `RoomManager.submit_action` 校验并保存行动；所有存活玩家提交后，事件层调用 `_process_round`，其通过 `RoomManager.process_round` 结算。
4. 回合规则主要在 `game/manager.py::RoomManager.process_round` 及其辅助方法中；`websocket/events.py` 负责死亡检查、阶段推进、决斗/拍卖/技能特殊流程、AI/Timer 编排和广播。`game/logic.py::GameLogic` 未发现处于此运行调用链中，具体用途待确认。
5. 状态通过房间广播或玩家定向事件同步。具体字段可见 `Player.to_dict`、`Room.to_dict`、`GameState.to_dict` 和事件层状态构造函数。

经典模式主要以玩家行动和阶段变化驱动，不是按固定时间 tick 推进。

## 实时地图模式流程

1. 创建 `room_type='map_mode'` 房间时，`RoomManager.create_room` 调用 `map_manager.create_game`，从非观战房间玩家创建 `MapGame`。
2. `mm_join` 将连接关联到玩家并返回地图状态；选地和颜色操作由 `mm_pick`、`mm_set_color` 等事件处理。
3. 房主开始时，事件层调用 `MapGame.try_start` 检查选地冲突并开始模拟。冲突会按玩家定向推送。
4. 客户端通过 `mm_action` 传递统一操作名和参数，事件层映射到引擎的殖民、征兵、建造、行军、解散或研究/国策方法。
5. `MapModeManager._loop` 约每 0.25 秒醒来一次；满足 tick 间隔后调用 `game.tick(dt)`。代码对 dt 设有上限，减少长时间阻塞造成的一次性大步结算。
6. tick 返回 dirty 内容后，事件回调为各玩家计算视野过滤后的 `mm_delta`。每 5 秒还会推送完整状态兜底；MongoDB 可用时每 10 秒保存进行中的地图对局。

具体经济、战争、建筑和外交数值位于 `game/mapmode/engine.py`，区域拓扑数据位于 `game/mapmode/regions.json`。客户端地图渲染和消息处理主要在 `static/map/game.html`。

## 前后端通信

- HTTP：页面路由和 REST 接口位于 `app.py`，包括房间创建/加入、状态查询、认证和管理接口。
- Socket.IO：客户端事件注册在 `websocket/events.py`；前端脚本通过 Socket.IO 客户端发送事件、订阅更新。
- 经典模式使用多个命名事件分别表达操作和结果。
- Map Mode 将多数游戏内操作包装为 `mm_action`，状态更新使用全量 `mm_state` 与增量 `mm_delta`，视野生成由引擎和事件层配合完成。
- 前端和后端协议的完整字段约定目前分散在 JS/HTML 与 Python 事件处理器中；集中协议文档为「待建设/待确认」。

## 数据与持久化

- 经典模式的核心可变状态在进程内 `RoomManager.rooms`、`RoomManager.players` 中。
- `Player` 保存身份显示、城池、存活/观战、技能、行动、联盟和状态效果等字段；`Room` 保存玩家集合、类型、容量、密码和 `GameState`；`GameState` 保存轮次、阶段、行动、消息和拍卖/决斗等状态。
- `game/persistence.py` 将房间快照写入 MongoDB；代码配置房间恢复窗口 24 小时，消息快照最多留 100 条。登录会话也由该模块存取，代码定义 30 天有效期。
- 经典房间启动恢复由 `game/manager.py::RoomManager._restore_and_start_flush` 调用 `game/persistence.py::load_rooms`；只恢复保存时间在 24 小时窗口内且非结束、非空的房间。`load_rooms` 对单个文档恢复异常会记录并跳过。会话则通过 `load_sessions` 恢复 30 天内记录，并由 `app.py` 过滤不存在或游客用户。该快照不是进程内所有瞬时对象状态的完整镜像，未序列化字段或 Timer/连接状态不能据此认为可恢复。
- 用户数据由 `app.py` 管理：配置 MongoDB 时使用用户集合；否则使用 `data/users.json`（优先选择可写 `/data`）。
- Map Mode 有独立快照序列化/恢复模块：`app.py` 在 MongoDB 可用时调用 `game.mapmode.persistence::restore_all`，重建房间/玩家和 `MapGame.from_snapshot`；`MapModeManager._loop` 每 10 秒保存进行中的局。快照只恢复持久化模块和引擎快照明确保存的字段，Socket 连接需玩家重新加入；恢复失败的单局会记录错误并跳过。是否覆盖全部瞬时状态待确认。
- MongoDB 未配置或连接失败时，相关持久化可能不可用；线上是否配置及数据卷行为为「待确认」。

## 部署入口

- Docker 配置复制 nginx、服务端代码和静态资源；`start.sh` 启动 nginx，再以 Gunicorn eventlet worker 启动 `app:app`，配置单 worker。
- `render.yaml` 中的服务配置使用 `python server.py`，并设置 `ONLINE_MODE=1`；这是仓库内平台配置，不足以确认 Railway 当前实际采用的部署设置。
- `server.py` 支持端口参数/环境变量，导入应用并运行 Socket.IO。
- `run.py` 使用 pywebview 作为桌面 WebView 外壳，并调用本地服务器启动逻辑。Windows/macOS/Linux 启动脚本及打包 spec 文件也存在。
- Hugging Face Spaces、Railway 当前部署提交、环境变量、数据库连接和持久化卷配置均为「待确认」。
