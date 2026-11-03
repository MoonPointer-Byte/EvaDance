# EVA Mac mini 升级门禁（2026-10-30）

目标开发分支：`feat/eva-integrated-20261030`。**本分支尚未获准在 Mac mini 生产切换。**

## 已核实的兼容差异

Mac mini 现有 XMP 每日 07:00 定时任务依赖数据库 `xc_settings.schedule_enabled=1`。最新开发代码只有在 `XMP_SERVICE_MODE=broker`、`XMP_SYNC_SCHEDULE_ENABLED=1`、单一指定主机的租约检查成功时才注册该定时任务。Mac mini 目前没有这些环境变量，直接拉取重启会跳过定时注册。

Mac mini 的生产库尚无 `vr_xmp_review_registry` 表。新共享审核历史默认关闭，应继续关闭，直到迁移 `database/029_xmp_shared_review_registry.sql` 完成独立验证。

## 新版服务角色部署拓扑（须独立演练）

- **Mac mini EVA 主后端**：`XMP_SERVICE_MODE=client`、`EVA_XMP_CENTRAL_SYNC_OWNER=0`。使用 `XMP_METADATA_BROKER_URL` 代理素材身份查询，使用 `XMP_CENTRAL_SYNC_BASE_URL` 代理手动同步。二者均须指向经 CA 验证的 HTTPS Broker；EVA 主后端不能注册 `xc_daily_crawl`。
- **Mac mini 独立 Broker 进程**：`XMP_SERVICE_MODE=broker`、`EVA_XMP_CENTRAL_SYNC_OWNER=1`、`XMP_SYNC_SCHEDULE_ENABLED=1`，使用专用最小权限数据库账号、唯一稳定节点 ID；只有该进程注册每天 07:00 的同步。
- **同事端 EVA**：`XMP_SERVICE_MODE=client`、`EVA_XMP_CENTRAL_SYNC_OWNER=0`。授权的普通 XMP 用户可以经有效 EVA 会话请求集中同步；管理员角色不自动拥有业务权限。
- 禁止以 HTTP 内网地址传递会话 Cookie；没有可信 HTTPS 或租约门禁时禁止生产切换。
- 切换前保留旧 07:00 计划；确认无正在进行的旧任务后，受控启用唯一 Broker Owner，绝不同时运行两套定时器。

## 批准生产升级前必须完成

1. 备份并在隔离实例验证恢复生产 MySQL、XMP 索引和服务配置；记录来源提交、备份校验值及回滚入口。
2. 在独立 MySQL 中验证租约和写入门禁。生产迁移必须由授权人员在停掉旧同步任务的维护窗口执行；`database/manual/20261014_xmp_sync_lease.sql` 与 `database/manual/20261014_xmp_job_gate.sql` **不得自动运行**。
3. 在唯一受控 XMP 节点配置 `XMP_SERVICE_MODE=broker`、`EVA_XMP_CENTRAL_SYNC_OWNER=1`、`XMP_SYNC_SCHEDULE_ENABLED=1`、稳定的 `XMP_SERVICE_NODE_ID`、专用最小权限数据库账号和绝对路径 `XMP_BROKER_DATA_DIR`；同步控制表中的主机、索引目录和写入账号必须严格匹配。其他同事端必须保持非 Owner，不允许额外全库同步。
4. 升级前在目标主机运行 `python -m tools.eva_updater.acceptance.macmini_upgrade_readiness`。出现 `BLOCKED` 绝不切换生产。即使检查为 PASS，仍须验证租约独占、历史 XMP 索引、次日 07:00 定时、手动补抓、账号权限、审核结果以及插件断线恢复。
5. 如需启用跨同事共享审核历史，在可恢复备份、隔离测试及新表迁移验证后再单独开启 `EVA_SHARED_XMP_REVIEW_REGISTRY=1`；不可把旧视频内容的完成记录复用于新内容。
6. 验收失败时，按备份恢复旧版进程、代码与环境配置，保证只有一个获授权的定时同步 Owner。不得通过清空数据库、重建 XMP 表或重置用户密码解决兼容问题。

## 当前结论

Mac mini 尚不满足新版 XMP Broker 的启动条件，**不能直接 `git pull` 升级**。该只读检查工具负责阻断不具备前提的切换，不会在生产库执行 DDL 或采集付费视频审核任务。
