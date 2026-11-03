# EVA Mac mini Broker HTTPS 切换门禁（2026-10-30）

本文件仅记录**独立候选测试阶段**，不代表生产已完成切换。

## 已完成的跨设备验证

- Mac mini 当前使用 DHCP 地址。MacBook 可直接访问 Mac mini 的 IP，但无法解析其 mDNS 名称。公司 IT 需提供 DHCP 保留地址与可从所有客户端解析的内部 DNS。
- 已创建仅用于传输测试的独立 HTTPS 服务（18443、2 天有效的临时 CA 与叶证书）。未连接生产数据库、会话或 XMP API。
- MacBook 显式信任测试 CA 时 TLS 校验通过；不信任该 CA 时拒绝握手（curl 返回 60）；使用主机名和显式地址解析也验证通过。
- 测试入口返回 service=eva-tls-transport-pilot、ready=false，不允许 GET/POST 触发 XMP 同步。测试结束已关闭 18443 监听。
- 临时 CA/证书仅验证传输链路，**不得信任到 macOS 系统根证书，也不得用于正式生产 Broker**。

## IT 需要提供的前置条件

1. 为 Mac mini 实际使用的 Wi-Fi 网卡批准 DHCP 地址预留，或者配置公司认可的固定地址策略；不要直接改生产 Mac 的网络设置以免失联。
2. 提供稳定且所有同事电脑都能解析的内部 Broker 主机名（真实公司域名），并记录 DNS 变更、TTL 和所有客户端的解析验证。
3. 提供经公司批准的 CA 签发且 SAN 包含该内部主机名的服务器证书，明确证书维护、吊销和续期。根/中间 CA 可给客户端做单独验证，服务器私钥必须保存在 Mac mini 的私有目录。
4. 只让客户端访问专用 HTTPS 反代端口，后端 Broker 只监听 127.0.0.1；不要记录会话 Cookie/请求正文，不要放宽 SSL 校验或替换原 EVA 的 8000/5173 端口。

## 同一 Mac mini 的两套进程

- EVA 主后端：XMP_SERVICE_MODE=client；EVA_XMP_CENTRAL_SYNC_OWNER=0；XMP_METADATA_BROKER_URL 和 XMP_CENTRAL_SYNC_BASE_URL 为**同一个受信任 HTTPS Broker 地址**；原后端不得注册每日 07:00 同步。
- 独立 Broker：XMP_SERVICE_MODE=broker；独立只读认证账号与专用写入账号；唯一有效租约；已验收 XMP_BROKER_DATA_DIR；只有此进程可以配置 XMP_SYNC_SCHEDULE_ENABLED=1。
- 有 tools.xmp-creative 权限的普通用户可发起手动同步；管理员仅管理账号，不因此自动获得业务权限。

## 可执行上线门禁

在 EVA 主后端/同事客户端对应的运行环境执行：

    python -m tools.eva_updater.acceptance.broker_https_readiness

它要求真实 DNS 解析、可信 TLS 验证和 /api/health/live 返回 service=xmp-broker 且 ready=true；只使用 GET，不带登录 Cookie，不调用生产 XMP API。--env-only 只验证本地配置，不等于放行。Broker 角色单独使用 macmini_upgrade_readiness.py 检查。

## 生产切换与回滚

切换前验证所有旧 XMP 作业结束，确认恢复数据、原代码、服务配置与 07:00 调度。只在受控维护窗口建立生产控制表、独立账号和写入触发器；在旧执行器停止后启用唯一 Broker Owner。验证真实账号、权限、索引、手动补抓、下一次 07:00 计划和审核插件。

失败回滚先停止 Broker、释放租约，再按审批的迁移逆向方案撤销会阻塞旧写入的触发器，恢复旧 EVA 和 07:00 同步。不能同时存在两套同步 Owner，不能清空 XMP 数据或重置账户。

## 当前结论

跨设备 HTTPS 传输测试通过；稳定 DNS、正式证书和生产 Broker 配置**未完成**。生产 Mac mini 服务/数据库未迁移，main 未合并；原每天 07:00 同步保留。
