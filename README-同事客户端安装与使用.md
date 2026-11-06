# EVA 同事客户端安装与使用（Apple Silicon Mac）

## 1. 安装前准备

1. 确认电脑是 Apple Silicon（M1/M2/M3/M4 等），不是 Intel Mac。
2. 从公司飞书获取管理员提供的真实 `client.env`。
3. 将整个安装包解压到本机固定目录，例如 `~/Applications/EvaDance`。
4. 将真实的 `client.env` 放到项目根目录，和「同事」安装/启动/停止三个 `.command` 文件放在同一层。不要放进 `scripts/lan` 或 `frontend`。
5. `client.env` 的 `MYSQL_HOST` 必须填写上级 Mac 的固定内网 IP，不能填写 `127.0.0.1`；端口通常为 3306，数据库为 `tool_platform`。

## 2. 一键安装与启动

1. 右键「同事」安装 EVA.command，选择“打开”；首次运行如被 macOS 拦截，按系统提示允许。
2. 安装器从包内运行时、wheelhouse、Node、FFmpeg 和前端依赖离线安装，不需要 Homebrew/PyPI/npm 在线下载。
3. 安装完成后双击「同事」启动 EVA.command。
4. 浏览器打开 `http://127.0.0.1:5173`，使用公司 EVA 账号登录。
5. 停止服务时双击「同事」停止 EVA.command。停止器只按当前安装目录的 PID、命令和工作目录核对后发送 TERM，不会 pkill 或强杀其他程序。

## 3. client.env 放置位置

正确目录结构：

```text
EvaDance/
├── client.env                 ← 从飞书取得，放在这里
├── 「同事」安装 EVA.command
├── 「同事」启动 EVA.command
├── 「同事」停止 EVA.command
├── installer/
├── backend/
├── frontend/
├── extensions/
└── scripts/
```

如果公司飞书只提供模板，可复制 `client.env.example` 为 `client.env`，再填写：

- `MYSQL_HOST`：上级 Mac 的固定内网 IP
- `MYSQL_PORT`：3306
- `MYSQL_USER` / `MYSQL_PASSWORD`：管理员发放的客户端专用数据库账号密码
- `MYSQL_DATABASE`：tool_platform

不要把真实密码写进截图、日报或代码仓库。

## 4. Chrome 审核插件安装

1. 打开 Chrome，访问 `chrome://extensions`。
2. 打开右上角“开发者模式”。
3. 点击“加载已解压的扩展程序”。
4. 选择安装包目录下的 `extensions/evadance-video-review` 文件夹。
5. 打开该扩展的“详细信息”→“扩展程序选项”。
6. EVA 平台地址填写 `http://127.0.0.1:5173`，点击保存。
7. 先在 EVA 网页登录，再使用插件提交审核；服务端批量审核要求真实 EVA 登录账号。

每台同事电脑运行自己的本地 EVA 前后端，因此插件地址是本机的 5173，不是上级 Mac 的 IP。上级 Mac 的固定内网 IP 只填写在 `client.env` 的 MYSQL_HOST 中。

## 5. 各模块使用边界

- **XMP 模块**：同事端可以手动提交同步请求；请求进入中央 MySQL 队列，由上级服务器上的中央 XMP Worker 执行。客户端不运行每日 7 点计划，也不运行中央队列 Worker。
- **视频审核模块**：插件一次提交完整名单，服务器端批量调度器分批创建审核任务；浏览器关闭或刷新不负责继续派发。审核任务状态与报告写入共享数据库。
- **短剧管理模块**：客户端使用共享账号和数据库；Drama Worker 只在上级服务器运行，同事端不启动该 Worker。
- **报告输出**：服务器批量审核生成的报告保存在中央服务器配置的报告目录。需要调整时，管理员必须在服务器 Mac 本机登录 EVA → **XMP 模块 → 中央素材目录 → 审核报告输出位置**，选择服务器上的目录并保存。该设置对应执行 Worker 的本机磁盘，客户端不能远程修改服务器磁盘路径。

## 6. 角色隔离（安装器强制）

客户端固定写入：
- `XMP_SERVICE_MODE=client`
- `XMP_SYNC_SCHEDULE_ENABLED=0`
- `EVA_XMP_CENTRAL_QUEUE_WORKER=0`
- `EVA_XMP_CENTRAL_SYNC_OWNER=0`
- `EVA_XMP_LEGACY_SINGLE_OWNER=0`
- `EVA_REVIEW_BATCH_DISPATCHER=0`
- `DRAMA_WORKER_ENABLED=0`
- `VIDEO_REVIEW_DETACHED_RUNNER=1`
- `VIDEO_REVIEW_OPEN_ACCESS=0`

不要手动把客户端改成 server/legacy owner 模式。
