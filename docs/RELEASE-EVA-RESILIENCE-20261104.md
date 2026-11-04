# EVA 可靠性、XMP 素材现存性与账号找回：候选发布验收单

> 本分支仅为 **MacBook 开发候选版本**。不要直接把这些代码拉进 Mac mini 当前运行目录；
> 先完成下方的验收、数据库备份、发布/回滚计划并在维护窗口切换。

## 范围与配置

1. **Mac mini 无人登录开机恢复**：`scripts/macmini/boot-mysql.sh` 和
   `boot-eva.sh` 由系统级 LaunchDaemon（运行用户 apple）启动。服务先等待
   MySQL / `/Volumes/1T移动硬盘` / 生产数据符号链接 / 版本 pin；
   后端、前端、Drama Worker 由现有启动脚本管理，检测端口占用避免重复。
   配置要求生产唯一 `XMP_SERVICE_MODE=legacy`、
   `EVA_XMP_LEGACY_SINGLE_OWNER=1`、`EVA_XMP_CENTRAL_SYNC_OWNER=1`。
2. **长时间审核**：`VIDEO_REVIEW_DETACHED_RUNNER=1` 仅供验收通过后在指定服务器启用，
   默认 `0`。HTTP/浏览器断线不会自动取消已受理的审核；后端独立进程写报告；
   应检查没有重复 /start、没有跨客户端误判运行中任务。
3. **按需管理员重置密码**：不提供邮箱自助找回、SMTP 或验证码；仅具有账号管理权限的系统管理员，在用户明确忘记密码时主动为指定普通用户设置一次性临时密码。仅被重置的用户会撤销旧会话并强制首次登录改密；其他员工原密码、登录状态和权限不受该操作影响。
4. **XMP 历史素材**：`xc_material_catalog` 是历史索引，不代表仍在 XMP；
   当前 297826 条且 is_deleted 全为 0；2026-11-04 07:00 同步失败。
   新版对候选素材提交付费审核前，必须在指定中央 XMP 主机实时核对 Local ID、
   原文件名、URL；无法复核时安全拒绝，而不是直接付费。
   新增“核对本页 XMP 实时状态”，**并未**清理旧索引或自动生成删除墓碑。
5. **Excel 报告**：后端存在有效目标目录时自动另存；EVA 原始报告永不因外盘不可用
   而删除。浏览器下载是另一条独立链路；插件队列入队不等于文件下载成功。
   原本已完成的任务可在 EVA 视频审核“近期任务”独立下载，无须再次付费审核。

## 发布前阻断项（尚未通过）

- [ ] Mac mini 原库、生产 `data`、.env、配置及 SQLite 形成新鲜且异机保存的备份；
      对数据库和文件分别验收恢复，记录真实数据目录、行数和校验结果。
- [ ] 在隔离服务器测试系统级 LaunchDaemon 实际启动和停止、磁盘未挂载时等待、
      登录用户后不重复启动 Homebrew mysql LaunchAgent；不要留下双 MySQL 主进程。
- [ ] Mac mini 维护窗口由管理员使用 sudo 安装 LaunchDaemons，
      清理旧用户级 MySQL 的自动启动冲突；保留旧版启动/回滚入口。
- [ ] 完成一次真实冷启动且 **不登录 macOS** 的服务恢复验收：MySQL、
      后端 8000、前端 5173、Drama Worker、XMP 唯一调度者；验证外盘 mount、
      全链路登录及数据写入。此项不能只用 shell 语法检查代替。
- [ ] 在隔离 MySQL 验证 password_change_required 字段幂等迁移与管理员重置、首次改密；正式库仍需备份和受控发布，不安装邮箱验证码表、不配置 SMTP。
- [ ] 有实际 VPN/RC2 同事设备参与测试：视频上传/URL、跨网请求、浏览器关闭/重开、
      后台服务重启、长任务、报告下载，不得重复收费。
- [ ] 用已获授权的 XMP Local ID 测试已删除、权限不足、名称变更、官网 API 不可用，
      以及 11 月 2–3 日样本；对疑似删除记录不得直接从生产库批量删除。
- [ ] 修复/补抓 11 月 4 日 XMP 07:00 同步失败并单独核验；当前补抓不是本 PR 的已完成项。
- [ ] 为独立审核 Worker 进行并发 4+ 批次长跑、用户取消、崩溃重启、
      WebUI 重新挂接、报告完成/外部目录断开/恢复的回归。
- [ ] PR 代码审查、产物清单及版本 pin 更新，完成生产受控发布，测后再合并或发布。
      生产旧版目录及 `data` 符号链接不能随意移动、重命名或清理。

## Mac mini 安装说明（维护窗口、非即时执行）

在候选版本完成上述验证并更新 Mac mini 安全发布目录后，由服务器管理员在
Mac mini 的**本机终端**、针对那次已验收的发布目录运行：

```bash
sudo /bin/bash scripts/macmini/install-unattended-daemons.sh
```

安装脚本写入系统 LaunchDaemons 与版本 pin，但不主动重启在线的 MySQL/EVA；
它仍需解决旧用户级 LaunchAgent 自动启动的冲突，再做无用户登录冷启动验收。
不要从现有生产目录直接 `git pull` 覆盖服务代码，不要把生产 .env 上传到 GitHub。

## 当前测试证据

- Python 关键单元/回归：115 passed（MacBook 离线）。
- 插件报告下载专项：40 passed。
- Vite/TypeScript build：passed。
- boot-eva/mysql/install bash -n：passed；LaunchDaemon plutil：passed。
- 真实 VPN + Mac mini cold boot + 07:00 运行：**未验收**。
