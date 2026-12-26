# CityWar 开发与运行指南

本文根据仓库源码、依赖文件和部署配置整理。真实生产环境与当前仓库配置是否一致为「待确认」。不要把本地启动说明当成生产操作授权。

## 环境与依赖

- Dockerfile 使用 `python:3.11-slim`。
- `requirements.txt` 包含 Flask、Flask-SocketIO、python-socketio、eventlet、Werkzeug、pywebview、pymongo、bcrypt 和 cryptography；`requirements-server.txt` 包含共同的服务端依赖，但不含 pywebview，另含 Gunicorn。Dockerfile 明确复制并安装 `requirements-server.txt`。
- `runtime.txt` 的仓库内容为 `3.11.12`；Dockerfile 基础镜像写作 `python:3.11-slim`。这只说明仓库配置，不能证明各线上平台实际运行的 Python 小版本。
- 仓库没有在本指南中假定存在某个测试框架或完整测试套件；测试覆盖情况需在后续盘点时确认。

## 本地启动路径

### 命令行服务

`server.py` 可独立启动 Flask-SocketIO 服务。示例：

```sh
python server.py
python server.py --port 5001
```

程序优先使用 `--port` 参数，其次读取 `PORT`，未设置 `PORT` 时从默认 5000 端口开始寻找可用端口（`server.py` 的 `__main__`）。未设置在线模式时，`app.py` 选择 Socket.IO threading async mode。

在运行前应先按项目实际依赖环境安装依赖。此文档不包含自动安装或启动命令，避免不同平台/虚拟环境下误操作；确切开发环境初始化方式为「待确认」。

### 桌面端

`run.py` 使用 pywebview 建立桌面窗口，并经 `server.py` 启动本地服务。项目还提供 `build_windows.bat`、`build_macos.sh`、`citywar-*.spec` 和 `launcher/` 脚本。各平台打包产物、依赖和完整人工验收步骤需维护者补充确认。

## 在线服务启动结构

### Docker / Hugging Face Space 配置路径

仓库 Dockerfile 基于 Python 3.11 slim，安装 nginx 和服务端依赖，复制应用、游戏模块、WebSocket 模块、静态资源和模板，设置 `ONLINE_MODE=1`、`PORT=7860`，入口为 `start.sh`。`start.sh` 后台启动 nginx，再以前台 Gunicorn eventlet worker（单 worker）绑定本地 5000 端口。

Dockerfile 注释提到 HF 的 `/data` 挂载由 Space 存储设置负责；是否已在实际 Space 配置不能从仓库确认。

### `render.yaml` 配置路径

仓库 `render.yaml` 是 Render 风格的服务配置，写有 Python web service、`pip install -r requirements-server.txt` 和 `python server.py`，并设置 `ONLINE_MODE=1`、生成 `SECRET_KEY`。它不能证明 Railway 实际使用此配置；Railway 与 Hugging Face Spaces 当前部署入口和环境变量为「待确认」。

## 关键环境变量（源码可确认用途）

| 变量 | 源码用途 | 备注 |
|---|---|---|
| `ONLINE_MODE` | 决定在线登录门禁及 Socket.IO async mode | 识别 `1`、`true`、`yes`（大小写不敏感） |
| `SECRET_KEY` | Flask secret key | 源码含默认值；生产环境是否覆盖为「待确认」 |
| `PORT` | `server.py` 的监听端口；Docker 默认 7860 | 平台实际值为「待确认」 |
| `MONGODB_URI` | 用户/房间/会话/地图持久化等 MongoDB 连接 | 是否在生产配置为「待确认」 |
| `OAUTH_CALLBACK_URL` | OAuth 回调地址 | 在线模式下源码有 HF 默认回调地址 |

AI 服务还有用户级配置接口和配置字段，具体提供方、密钥及可用性取决于运行时配置，需按 `app.py` 与 `game/ai_player.py` 核实，不在此推断。

## 代码定位

- Flask 路由、认证和初始化：`app.py`
- Socket.IO 事件及状态广播：`websocket/events.py`
- 经典房间管理、数据模型、规则：`game/manager.py`、`game/models.py`、`game/logic.py`
- AI、技能和外交：`game/ai_player.py`、`game/skills.py`、`game/diplomacy.py`
- 地图模式：`game/mapmode/engine.py`、`game/mapmode/data.py`、`game/mapmode/persistence.py`
- 前端页面：`templates/`、`static/js/`；地图模式页面主要为 `static/map/game.html`
- 数据和部署：`game/persistence.py`、`Dockerfile`、`start.sh`、`nginx.conf`、`render.yaml`

## 修改后的检查建议

1. 先复核 `git status`、分支和最近提交，确保不会覆盖已有改动。
2. 检查任务范围对应的前后端事件名、参数和序列化字段，尤其是 `websocket/events.py` 与 JS/HTML 的配对。
3. 查看 `git diff`，确认只包含获授权文件。
4. 先盘点仓库现有测试，再运行与改动直接相关的测试或静态检查。测试命令和覆盖情况当前「待确认」；不要声称未运行的检查已通过。
5. 不要为验证而连接生产数据库、启动线上部署、修改平台设置或触发推送。

## 待维护者确认

- 支持的本地操作系统、Python 版本范围及推荐虚拟环境流程。
- 当前存在且受维护的自动化测试、测试命令与 CI 状态。
- Railway 与 Hugging Face Spaces 实际构建入口、启动命令、MongoDB 和持久化卷配置。
- 桌面端各平台打包是否仍受支持及对应验收步骤。
