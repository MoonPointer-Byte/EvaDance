-- =============================================================================
-- 工具平台 · 初期种子数据（与原型角色 / 模块对齐）
-- 依赖：先执行 001_schema.sql
-- 注意：示例密码统一为 Password123! 的 bcrypt 占位哈希，上线前务必更换
-- =============================================================================

USE tool_platform;

SET NAMES utf8mb4;

-- -----------------------------------------------------------------------------
-- 部门
-- -----------------------------------------------------------------------------
INSERT INTO departments (id, code, name, sort_order) VALUES
  (1, 'ops',     '运营部', 10),
  (2, 'rd',      '研发部', 20),
  (3, 'admin',   '管理部', 30)
ON DUPLICATE KEY UPDATE name = VALUES(name);

-- -----------------------------------------------------------------------------
-- 职务
-- -----------------------------------------------------------------------------
INSERT INTO positions (id, code, name, level_code, level_name, sort_order) VALUES
  (1, 'sys_admin',   '系统管理员', 'M3', '经理',     10),
  (2, 'ops_manager', '运营经理',   'M2', '经理',     20),
  (3, 'optimizer',   '优化师',     'P5', '高级专员', 30),
  (4, 'ops_analyst', '运营专员',   'P3', '专员',     40)
ON DUPLICATE KEY UPDATE
  name = VALUES(name),
  level_code = VALUES(level_code),
  level_name = VALUES(level_name);

-- -----------------------------------------------------------------------------
-- 角色
-- -----------------------------------------------------------------------------
INSERT INTO roles (id, code, name, description, is_system, sort_order) VALUES
  (1, 'admin',    '系统管理员', '全部功能与用户管理', 1, 10),
  (2, 'operator', '运营人员',   '常用工具与部分自动化 / Agent', 1, 20),
  (3, 'viewer',   '只读用户',   '仅可使用低风险只读工具', 1, 30)
ON DUPLICATE KEY UPDATE name = VALUES(name), description = VALUES(description);

-- -----------------------------------------------------------------------------
-- 权限点
-- -----------------------------------------------------------------------------
INSERT INTO permissions (id, code, name, description, category) VALUES
  (1,  'tools.bi_scraper',     'BI 数据抓取',       '访问 / 执行 BI 抓取工具',           'tools'),
  (2,  'tools.feishu_scraper', '飞书数据抓取',      '访问 / 执行飞书数据同步',           'tools'),
  (3,  'tools.csv_viewer',     'CSV 预览器',        '在线预览与编辑 CSV',               'tools'),
  (4,  'auto.assignment',      '分配规则引擎',      '配置与执行分配规则',               'automation'),
  (5,  'auto.scheduler',       '定时任务调度',      '管理定时流水线',                   'automation'),
  (6,  'auto.writeback',       '数据回写',          '执行结果回写目标系统',             'automation'),
  (7,  'agent.assignment',     '分配 Agent',        '使用分配 Agent',                   'agent'),
  (8,  'agent.audit',          '审计 Agent',        '使用审计 Agent',                   'agent'),
  (9,  'admin.users',          '用户管理',          '管理用户、角色与权限',             'admin'),
  (10, 'admin.settings',       '系统设置',          '平台全局设置',                     'admin'),
  (11, 'resources.read',       '资源中心阅读',      '查看资源文档与 API 说明',          'resources')
ON DUPLICATE KEY UPDATE name = VALUES(name), description = VALUES(description), category = VALUES(category);

-- -----------------------------------------------------------------------------
-- 角色权限
-- admin：全部
-- operator：工具全开 + 分配规则 + 分配 Agent + 资源阅读
-- viewer：仅 CSV + 资源阅读
-- -----------------------------------------------------------------------------
INSERT INTO role_permissions (role_id, permission_id)
SELECT 1, id FROM permissions
ON DUPLICATE KEY UPDATE role_id = VALUES(role_id);

INSERT INTO role_permissions (role_id, permission_id) VALUES
  (2, 1),  -- tools.bi_scraper
  (2, 2),  -- tools.feishu_scraper
  (2, 3),  -- tools.csv_viewer
  (2, 4),  -- auto.assignment
  (2, 7),  -- agent.assignment
  (2, 11), -- resources.read
  (3, 3),  -- tools.csv_viewer
  (3, 11)  -- resources.read
ON DUPLICATE KEY UPDATE role_id = VALUES(role_id);

-- -----------------------------------------------------------------------------
-- 功能模块（对应原型 FEATURES）
-- -----------------------------------------------------------------------------
INSERT INTO modules (
  code, name, description, category, permission_code, status, icon, route_path, sort_order, is_visible
) VALUES
  ('bi-scraper',     'BI 数据抓取',   '从 Satori BI 系统自动抓取报表数据',     'tools',      'tools.bi_scraper',     'ready', 'database', '/tools/bi-scraper',     10, 1),
  ('feishu-scraper', '飞书数据抓取',  '同步飞书多维表格数据到本地',           'tools',      'tools.feishu_scraper', 'ready', 'cloud',    '/tools/feishu-scraper', 20, 1),
  ('csv-viewer',     'CSV 预览器',    '在线预览和编辑 CSV 数据文件',          'tools',      'tools.csv_viewer',     'ready', 'file',     '/tools/csv-viewer',     30, 1),
  ('assignment',     '分配规则引擎',  '按规则自动分配优化师权重与比例',       'automation', 'auto.assignment',      'ready', 'shuffle',  '/automation/assignment', 10, 1),
  ('scheduler',      '定时任务调度',  '配置 Cron 表达式定时执行流水线',       'automation', 'auto.scheduler',       'beta',  'clock',    '/automation/scheduler',  20, 1),
  ('writeback',      '数据回写',      '将处理结果自动回写到目标系统',         'automation', 'auto.writeback',       'beta',  'upload',   '/automation/writeback',  30, 1),
  ('assign-agent',   '分配 Agent',    'AI 辅助分析数据并生成分配建议',        'agent',      'agent.assignment',     'new',   'cpu',      '/agent/assignment',      10, 1),
  ('audit-agent',    '审计 Agent',    '自动审查分配结果并标记异常',           'agent',      'agent.audit',          'new',   'shield',   '/agent/audit',           20, 1)
ON DUPLICATE KEY UPDATE
  name = VALUES(name),
  description = VALUES(description),
  category = VALUES(category),
  permission_code = VALUES(permission_code),
  status = VALUES(status),
  icon = VALUES(icon),
  route_path = VALUES(route_path),
  sort_order = VALUES(sort_order);

-- -----------------------------------------------------------------------------
-- 资源中心
-- -----------------------------------------------------------------------------
INSERT INTO resources (code, title, description, resource_type, url, permission_code, sort_order, status) VALUES
  ('manual',    '平台使用手册',     '功能介绍、权限说明与常见问题',     'doc',       '/resources/manual',    'resources.read', 10, 1),
  ('api-docs',  'API 文档',         'RESTful 接口参考与鉴权方式',       'api',       '/resources/api',       'resources.read', 20, 1),
  ('dev-guide', '新功能开发指南',   '如何向平台注册新工具模块',         'guide',     '/resources/dev-guide', 'resources.read', 30, 1),
  ('changelog', '更新日志',         '版本迭代记录与功能变更',           'changelog', '/resources/changelog', 'resources.read', 40, 1)
ON DUPLICATE KEY UPDATE title = VALUES(title), description = VALUES(description);

-- -----------------------------------------------------------------------------
-- 示例用户（含身份 / 职务 / 上级关系）
-- 组织关系：李管理(无上级) → 张三；张三 → 王观察
-- password_hash 为占位，生产环境请重置
-- -----------------------------------------------------------------------------
INSERT INTO users (
  id, username, display_name, real_name, employee_no, email, mobile, gender,
  password_hash, avatar_text, department_id, position_id, job_title, job_level,
  manager_id, hire_date, employment_type, employment_status, status
) VALUES
  (1, 'admin', '李管理', '李管理', 'E0001', 'admin@company.com', '13800000001', 1,
   '$2b$12$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2.uheWG/igi', '李',
   3, 1, '系统管理员', 'M3', NULL, '2024-01-01', 'fulltime', 'active', 1),
  (2, 'zhangsan', '张三', '张三', 'E1002', 'zhangsan@company.com', '13800000002', 1,
   '$2b$12$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2.uheWG/igi', '张',
   1, 3, '优化师', 'P5', 1, '2025-03-15', 'fulltime', 'active', 1),
  (3, 'viewer', '王观察', '王观察', 'E1003', 'viewer@company.com', '13800000003', 2,
   '$2b$12$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2.uheWG/igi', '王',
   1, 4, '运营专员', 'P3', 2, '2026-01-08', 'fulltime', 'probation', 1)
ON DUPLICATE KEY UPDATE
  display_name = VALUES(display_name),
  real_name = VALUES(real_name),
  employee_no = VALUES(employee_no),
  email = VALUES(email),
  mobile = VALUES(mobile),
  gender = VALUES(gender),
  department_id = VALUES(department_id),
  position_id = VALUES(position_id),
  job_title = VALUES(job_title),
  job_level = VALUES(job_level),
  manager_id = VALUES(manager_id),
  hire_date = VALUES(hire_date),
  employment_type = VALUES(employment_type),
  employment_status = VALUES(employment_status);

INSERT INTO user_roles (user_id, role_id, granted_by) VALUES
  (1, 1, 1),
  (2, 2, 1),
  (3, 3, 1)
ON DUPLICATE KEY UPDATE granted_by = VALUES(granted_by);

-- -----------------------------------------------------------------------------
-- 示例操作日志（对应原型「操作记录」）
-- -----------------------------------------------------------------------------
INSERT INTO operation_logs (user_id, module_code, action, result, summary, created_at) VALUES
  (2, 'bi-scraper',  'run',           'success', '运行 BI 数据抓取',           '2026-09-02 10:32:00.000'),
  (2, 'assignment',  'view',          'success', '查看分配规则',               '2026-09-01 16:45:00.000'),
  (2, 'assign-agent','access_denied', 'denied',  '尝试访问 Agent 控制台',     '2026-09-01 14:20:00.000');
