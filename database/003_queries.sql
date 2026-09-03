-- =============================================================================
-- 常用查询示例（初期联调参考，非迁移脚本）
-- =============================================================================

USE tool_platform;

-- 1) 用户最终有效权限
-- SELECT * FROM v_user_effective_permissions WHERE username = 'zhangsan';

-- 2) 用户组织档案（身份 / 职务 / 上级）
-- SELECT * FROM v_user_org_profile WHERE username = 'zhangsan';

-- 3) 某上级的直属下级
SELECT
  u.employee_no,
  u.real_name,
  COALESCE(u.job_title, p.name) AS job_title,
  d.name AS department_name
FROM users u
LEFT JOIN positions p ON p.id = u.position_id
LEFT JOIN departments d ON d.id = u.department_id
WHERE u.manager_id = (SELECT id FROM users WHERE username = 'admin')
  AND u.deleted_at IS NULL
ORDER BY u.employee_no;

-- 4) 某用户可见且有权使用的模块
SELECT
  m.code,
  m.name,
  m.category,
  m.status,
  m.permission_code
FROM modules m
JOIN v_user_effective_permissions ep
  ON ep.permission_code = m.permission_code
JOIN users u ON u.id = ep.user_id
WHERE u.username = 'zhangsan'
  AND m.is_visible = 1
  AND m.status <> 'disabled'
ORDER BY m.category, m.sort_order;

-- 5) 权限校验（应用层伪逻辑）：用户是否具备某权限
-- SELECT 1
-- FROM v_user_effective_permissions
-- WHERE username = ? AND permission_code = ?
-- LIMIT 1;

-- 6) 新功能上线流程（示意）
-- INSERT INTO permissions (code, name, description, category) VALUES (...);
-- INSERT INTO role_permissions (role_id, permission_id) VALUES (...);
-- INSERT INTO modules (code, name, ..., permission_code, ...) VALUES (...);
