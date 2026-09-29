# 短剧管理工作台

这是一个本地/内网运行的短剧自动化切片工作台。支持项目管理、剧集上传、ZIP 自动解包、字幕生成与校验、成片审核、用户管理和 Docker 部署。规则库管理已拆为独立后台。

## Docker 快速启动

适用于 Windows 和 Mac。使用者不需要安装 Python、Node、FFmpeg、OCR、Whisper 等项目依赖；先安装并启动 Docker Desktop 即可。

面向非技术使用者的中文说明见 `USER_GUIDE.md`。如果是在开发目录里查看，也可以看 `使用说明.md`。

### Windows

1. 解压项目文件夹。
2. 双击 `start-docker.bat`。
3. 等待镜像构建完成后，打开浏览器访问：

```text
http://127.0.0.1:8080
```

### Mac

1. 解压项目文件夹。
2. 双击 `start-docker.command`，或在终端运行：

```bash
./start-docker.command
```

3. 等待镜像构建完成后，打开浏览器访问：

```text
http://127.0.0.1:8080
```

如果 Mac 提示脚本没有权限，可在终端执行一次：

```bash
chmod +x start-docker.command
```

### 通用命令

也可以手动运行：

```bash
cp .env.example .env
docker compose up --build
```

停止服务：

```bash
docker compose down
```

如果使用一键脚本，Windows 双击 `stop-docker.bat`，Mac 双击 `stop-docker.command` 即可停止。

后台运行：

```bash
docker compose up -d --build
```

查看日志：

```bash
docker compose logs -f
```

## 默认账号

首次运行会自动创建管理员账号：

```text
账号：LW
密码：123456
```

登录后进入“用户管理”可以添加用户、删除用户、修改密码。普通用户不能进入用户管理。

账号数据库保存在：

```text
data/auth/users.db
```

密码使用 PBKDF2-SHA256 加盐哈希保存，不会明文落盘。

## 内网访问与规则库后台

本机开发环境可直接启动局域网工作台：

### Mac

```bash
./start-lan.command
```

### Windows

双击：

```text
start-lan.bat
```

服务会监听：

```text
http://0.0.0.0:8080
```

局域网内其他人使用你的电脑 IP 访问，例如：

```text
http://192.168.1.25:8080
```

规则库后台是独立入口，默认仅允许在运行服务的本机访问：

```text
http://127.0.0.1:8080/rules-admin
```

普通工作台只展示规则库名称选项，不返回 Hook/断点关键词。规则库完整内容和编辑接口要求管理员账号，并且默认只允许本机访问。确需临时开放规则库后台时，可设置环境变量 `RULE_ADMIN_LOCAL_ONLY=0`，但不建议在共享电脑或局域网环境开启。

## 持久化目录

Docker 会把这些目录挂载到宿主机，重启容器不会丢：

```text
config/   配置和规则
data/     上传素材、账号库
outputs/  处理结果和成片
work/     运行日志和中间文件
```

ASR/OCR 模型缓存使用 Docker named volume 保存，首次生成字幕时可能会下载模型，第一次会比较慢。

## 环境变量

复制 `.env.example` 为 `.env` 后可按需修改：

```text
APP_PORT=8080
WORKBENCH_SESSION_SECRET=please-change-this-random-session-secret
LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
DOCKER_PLATFORM=linux/amd64
```

说明：

- `APP_PORT`：浏览器访问端口，默认 8080。
- `WORKBENCH_SESSION_SECRET`：登录会话签名密钥，分享给别人前建议改成一串随机长文本。
- `LLM_API_KEY`：可选。没有 Key 时，本地 ASR/OCR 仍可运行，LLM 融合能力会降级。
- `DOCKER_PLATFORM=linux/amd64`：默认用于兼容 Windows、Intel Mac 和 Apple Silicon Mac。Apple Silicon Mac 会走 Docker Desktop 模拟层，速度会慢一些，但依赖兼容性更稳。
- `DRAMA_FEISHU_APP_ID` / `DRAMA_FEISHU_APP_SECRET`：短剧多维表使用的专属飞书自建应用凭据，优先级最高。EVA 集成模式下会其次复用迁移保留的短剧凭据，最后才回退到通用 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`。
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET`：独立部署时的通用飞书凭据回退项，建议写入权限为 `600` 的 `.env.local`。
- `FEISHU_BITABLE_APP_TOKEN` / `FEISHU_BITABLE_TABLE_ID` / `FEISHU_BITABLE_VIEW_ID`：批量导入使用的多维表格位置。
- `BATCH_IMPORT_ALLOWED_SMB_HOSTS`：允许从飞书资源地址访问的共享盘服务器白名单。

## 使用流程

1. 登录工作台。
2. 在“项目管理”新建项目。
3. 进入“剧集配置”，上传视频、SRT 或 ZIP。
4. ZIP 会自动解包出视频和 SRT，并在上传管理里展示配对结果。
5. 选择素材尺寸和规则库，点击“确认剪辑”。
6. 进入“成片管理”审核、预览、通过或下载成片。

### 批量自动创建项目

1. 先在 Finder 中挂载飞书“资源地址”对应的 SMB 共享盘。
2. 在“项目管理 → 批量自动创建”中粘贴多个剧目 ID，支持换行、空格或逗号分隔。
3. 点击“检查匹配结果”。系统会只读查询飞书，并校验共享盘 `正片` 目录、连续集数和飞书总集数。
4. 检查结果无误后点击“确认并开始导入”。项目名采用 `剧目ID-剧名-资产Code`，视频按集数复制到项目输入目录。
5. 已存在相同剧目 ID 的项目会跳过；单个项目失败不会中断其余项目。
6. 系统优先检查资源目录或名称包含“字幕”的文件夹。只有 SRT 非空、格式有效且覆盖全部剧集时才整套导入；否则自动进入字幕生成流程。
7. 所有项目会先创建并显示在项目列表中，之后依次展示“导入正片资源、导入已有字幕、自动生成字幕”等实时状态。

## 更新镜像

代码更新后重新构建：

```bash
docker compose up --build
```

如果想清理镜像缓存后重新构建：

```bash
docker compose build --no-cache
docker compose up
```

## 目录迁移

把整个项目文件夹复制到另一台 Windows/Mac 后，只要 Docker Desktop 可用，运行启动脚本即可。`data/`、`outputs/`、`config/` 会保留原账号、项目、规则和成片。
