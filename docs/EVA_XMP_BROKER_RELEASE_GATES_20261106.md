# EVA XMP Broker 发布与客户端自动配置门禁（2026-11-06）

## 当前证据
- Mac mini 中央索引297,826条，最近成功快照2026-11-03 07:25:09。
- 2026-11-05补抓19,612条失败：分页返回重复，旧索引保留。
- 2026-11-06 07:00抓取659条失败：XMP API响应体读取错误。
- 远程代理离线，HTTPS Broker及唯一Owner/租约没有完成生产验收。

## 上线必须满足
1. IT批准稳定的公司内网FQDN与Mac mini固定地址；同事电脑DNS解析一致。
2. IT批准SAN包括该FQDN的TLS证书；服务器私钥只存Mac mini，公开CA可装客户端。
3. Broker后端只监听127.0.0.1，HTTPS反代不记录Cookie与请求正文，禁止关闭TLS校验。
4. 完整备份后停旧XMP同步Owner；配置专用数据库账户、控制表及唯一租约，严禁旧新Owner并行。
5. 可信HTTPS下GET /api/health/live必须返回service=xmp-broker和ready=true。
6. 普通用户身份验证、授权、手动提交、定时任务、真实XMP入库快照与数量对账完成。
7. API分页重复/响应体读取错误另行定位，不可把20k条抓取进度误认为成功入库。

## 同事安装包预置规则
- 正式可用时附带broker-profile.json（HTTPS域名、公开CA相对路径、CA SHA256）和config/xmp-company-ca.pem。
- 安装器先删除旧XMP中央地址，再验证DNS/CA/HTTPS/ready=true；通过后一次写入XMP_CENTRAL_SYNC_BASE_URL和XMP_METADATA_BROKER_URL。
- 客户端XMP_SERVICE_MODE=client、EVA_XMP_CENTRAL_SYNC_OWNER=0、EVA_XMP_LEGACY_SINGLE_OWNER=0、XMP_SYNC_SCHEDULE_ENABLED=0。
- 任何失败时拒绝写入中央地址；可用其它本地功能，但不能声称手动同步正常。
- 证书/域名须由IT独立确认指纹；profile自带的SHA256只能用于文件完整性，不能证明颁发者可信。

## 当前发布边界
这条分支的客户端配置和测试只是预发布候选。Mac mini未恢复、Broker证书/服务未验收时，不合并生产、不将其宣称为即装即用。
