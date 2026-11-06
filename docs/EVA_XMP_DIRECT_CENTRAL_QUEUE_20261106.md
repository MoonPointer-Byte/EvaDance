# EVA XMP 中央同步队列发布说明（2026-11-06）

## 决策：取消独立 HTTPS Broker

复用 Mac mini 现有 EVA 后端、原账号和权限、原 MySQL、原定时调度器，不部署任何新的独立 Broker 进程或新增 Broker 登录。
旧 broker_app.py 和 central_sync.py 兼容代码保留但不再由手动同步路由调用；不得将旧的独立 Broker 开发分支合并到正式主线。

## 新流程

1. 同事本地 EVA 登录原账号（必须具备 tools.xmp-creative 权限）。
2. POST /api/tools/xmp-creative/crawl 将规范化的日期/文件夹写入现有中央 MySQL 的 xc_sync_requests，立即返回 queued 任务 ID；不传送 Cookie 到另一台机器，不调用 XMP。
3. 日期/文件夹指纹对正在排队和运行的请求全公司去重，两个同事提交相同范围复用一个任务。
4. Mac mini 唯一 XMP Owner 设置 EVA_XMP_CENTRAL_QUEUE_WORKER=1 后，在现有 APScheduler 中每 8 秒领取一个请求，受原 XMP 单机锁/租约保护。
5. 每天 07:00 定时同步也进入同一队列，并优先于尚未启动的手动请求，避免互相抢占锁。
6. 后台 Worker 使用现有 crawl_videos、分页/重试、断点和完整性校验。完整抓取后先把企业视频元数据写入 xc_material_catalog，并在同一 MySQL 事务中提交 xc_jobs 的 done；任何入库失败都回滚、保留旧索引，不会虚报成功。原材料主键按 Local ID 匹配并保留，缺失行按稳定散列新增，不因查询结果缺失擅自删除历史素材。
7. 请求 ID 与真实 XMP job ID 相同，服务重启后可从共享数据库对账，防止不确定状态下重复抓取。
8. 同事通过原 GET /jobs/{job_id} 查询状态，关闭浏览器不会终止任务。

## 不影响历史审核的上线步骤

先等当前 Mac mini 11 月 4-6 日补抓结束；不允许中断正在进行的 XMP 或视频审核任务。
备份代码、数据库和原索引；在 Mac mini 升级后端并仅由 Owner 创建 xc_sync_requests 表；绝不让同事安装器执行 DDL。
生产启用前保持 EVA_XMP_CENTRAL_QUEUE_WORKER=0；启用后验证 Cron、8 秒 Worker、重启恢复、重复请求去重、权限拒绝、正式入库时间戳和结果数量。
同事客户端设置 XMP_SERVICE_MODE=client、XMP_SYNC_SCHEDULE_ENABLED=0、EVA_XMP_CENTRAL_QUEUE_WORKER=0、EVA_XMP_CENTRAL_SYNC_OWNER=0、EVA_XMP_LEGACY_SINGLE_OWNER=0。
同事安装包不填写 XMP_CENTRAL_SYNC_BASE_URL、XMP_METADATA_BROKER_URL，不包含 HTTPS Broker 的证书、私钥或账号配置。
通过现有中央 MySQL 访问队列需要公司内网连接和数据库最小权限；保持原安全管控。
原 XMP 官方实时素材核验接口仍应保留正式 XMP 权限/新鲜度检查，不允许使用旧缓存 URL 直接付费审核。

## 回滚

回滚时先禁用 Mac mini EVA_XMP_CENTRAL_QUEUE_WORKER，恢复原后端版本；新队列表保留进行人工对账，不删除任何历史素材索引、任务、视频审核记录。
