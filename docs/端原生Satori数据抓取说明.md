# 端原生 Satori 数据抓取说明

## 与现有 MINIS 抓取的关系

端原生不新建登录或 HTTP 客户端，直接复用 `backend/integrations/satori_scraper/` 的现有链路：

1. `SatoriClient` 使用服务端环境变量中的账号密码或 session cookie 登录；
2. `GET /api/dashboards/{dashboard_id}` 读取 widget 和 query ID；
3. `GET /api/page/{dashboard_id}/parameter` 读取默认参数；
4. `POST /api/queries/{query_id}/sync_results` 获取 JSON 结果；
5. `parse_query_result` 将结果转换为 DataFrame。

这是 Satori 页面自身使用的内部 API，不是抓取渲染后的 HTML 表格。

## 端原生差异

- 数据页：仪表盘组 `11` 下的 dashboard `136`（「投放回收数据_端原生」）。
- 应传入用户在 Satori 中确认过的完整 dashboard URL，代码保留其中的 `appcode`、`position`、`类型`、`是否外部`、`分组依据`等固定筛选。
- 收入周期必需列：`统计周期`、`campaign_name`、`drama_id`、`消耗`、`首日收入`；实际导出不含 `cn_title`。
- 累计周期除上述列外还必须包含 `cn_title`，用于剧目展示和映射审计。
- 同一张表查询两次：
  - 收入周期：用于按 `campaign_name` 解析优化师并聚合三组收入；
  - 累计周期：用于按 `drama_id` 聚合剧目消耗。
- 默认覆盖的日期参数名为 `DateRange`，可由调用方显式修改，不在底层猜测。
- 未硬编码 query ID：默认遍历 widget，选择第一个包含全部必需列的表格；也可显式传入 `widget_index`。
- 2026-09-03 真实联调确认：dashboard 136 的明细表是 query `726`，参数使用 `DateRange`；query `743` 是另一张仅接受 `daterange/appcode/copyright/cycle` 的汇总表。query ID 仅记录于文档供对账，运行时仍动态发现。
- 收入查询使用 `campaign_name + drama_id` 分组；累计 spend 查询使用 `drama_id/campaign_id/campaign_name/advertiser_name/advertiser_id/cn_title` 分组。
- 每个 query 只传它自身声明支持的参数，避免 Satori 以 HTTP 200 包装业务 `status_code=400` 的错误。

## 边界

`native.py` 只负责获取原始数据和校验列。以下工作属于分配业务层，不放进通用爬虫：

- `campaign_name` 的优化师匹配顺序和三组归属；
- 金额的精确十进制聚合；
- `drama_id` 与飞书 `record_id` / 资产 code 的映射；
- 低消耗收入比例池与高消耗均分池的分配。

其中前两项已由 `backend/assignment_agent/native_input.py` 承接：优化师规则顺序由调用方传入，金额使用 `Decimal` 聚合，不使用二进制浮点数。

## 当前静态人员快照

- 在通讯录部门自动同步可用前，端原生使用 `config/native_optimizer_groups_2026-08-14.yaml` 中经业务确认的静态分组。
- 快照来源为「优化师分组聚合_2026_8_14.xlsx」，运行报告必须展示基准日期 `2026-08-14`，不得把它描述为实时组织架构。
- `aliases` 用于补充 Satori `campaign_name` 中的英文名或缩写；别名必须指向已归组人员，未匹配人员只进入异常报告，不得猜测归组。
- `native_dry_run.py` 仅按 `drama_id` 关联飞书 `record_id`、计算精确收入占比并报告缺失/重复，不执行外部写入。
- 消耗 `< 10000` 进入收入比例池，消耗 `>= 10000` 进入三组均分池；均分余数给收入最低组。
- Satori 无历史记录按消耗 `0` 进入比例池，同时保留“无历史投放数据”提示。
- 当前只建议到一组/二组/三组，不选择组内具体优化师；人员选择规则未确认前不得实现或回填。
- 飞书「分配组」实际为人员字段（type 11），不是一/二/三组的选项字段。最终回填语义仍需业务确认，本阶段不实现正式写入。

真实账号、密码和 Cookie 仅能放在 `.env`，禁止写入本说明、源码、日志或提交记录。

端原生与优化师分配**共用** `SATORI_BASE_URL` / `SATORI_EMAIL` / `SATORI_PASSWORD`，但仪表盘和飞书应用必须分开：

| 用途 | 环境变量 |
|------|----------|
| 优化师分配飞书 | `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（表格在 `config.yaml`） |
| 端原生仪表盘 | `NATIVE_SATORI_DASHBOARD_URL` |
| 端原生飞书 | `NATIVE_FEISHU_APP_ID` / `NATIVE_FEISHU_APP_SECRET` / `NATIVE_FEISHU_BITABLE_URL` |

不要把端原生仪表盘写进 `SATORI_DASHBOARD_URL`，也不要把端原生表格写进 `FEISHU_BITABLE_URL`，否则会覆盖优化师分配配置。
