-- =============================================================================
-- 工具平台 · 初期数据库结构
-- 目标引擎：MySQL 8.0+ / MariaDB 10.5+（utf8mb4）
-- 覆盖：用户与部门、RBAC、功能模块注册、操作审计
-- =============================================================================

CREATE DATABASE IF NOT EXISTS tool_platform
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE tool_platform;

SET NAMES utf8mb4;

-- -----------------------------------------------------------------------------
-- 1. 部门
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS departments (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code          VARCHAR(64)     NOT NULL COMMENT '部门编码，唯一',
  name          VARCHAR(128)    NOT NULL COMMENT '部门名称',
  parent_id     BIGINT UNSIGNED NULL COMMENT '上级部门，预留树形结构',
  sort_order    INT             NOT NULL DEFAULT 0,
  status        TINYINT         NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_departments_code (code),
  KEY idx_departments_parent (parent_id),
  CONSTRAINT fk_departments_parent
    FOREIGN KEY (parent_id) REFERENCES departments (id)
    ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='部门';

-- -----------------------------------------------------------------------------
-- 2. 职务（组织内职务字典，用户挂职务）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS positions (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code          VARCHAR(64)     NOT NULL COMMENT '职务编码',
  name          VARCHAR(128)    NOT NULL COMMENT '职务名称，如 优化师 / 运营经理',
  level_code    VARCHAR(32)     NULL COMMENT '职级编码，如 P5 / M2',
  level_name    VARCHAR(64)     NULL COMMENT '职级名称，如 高级专员 / 经理',
  description   VARCHAR(512)    NULL,
  sort_order    INT             NOT NULL DEFAULT 0,
  status        TINYINT         NOT NULL DEFAULT 1 COMMENT '1启用 0停用',
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_positions_code (code)
) ENGINE=InnoDB COMMENT='职务字典';

-- -----------------------------------------------------------------------------
-- 3. 用户（账号 + 身份 + 组织关系 + 职务）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,

  -- 登录账号
  username          VARCHAR(64)     NOT NULL COMMENT '登录名',
  password_hash     VARCHAR(255)    NOT NULL COMMENT '密码哈希，禁止存明文',
  status            TINYINT         NOT NULL DEFAULT 1 COMMENT '账号状态：1正常 0禁用 2待激活',
  access_level      TINYINT         NOT NULL DEFAULT 2 COMMENT '普通用户等级：1全部业务权限 2按模块授权',
  last_login_at     DATETIME(3)     NULL,

  -- 身份信息
  employee_no       VARCHAR(64)     NOT NULL COMMENT '工号，组织内唯一身份标识',
  real_name         VARCHAR(128)    NOT NULL COMMENT '真实姓名',
  display_name      VARCHAR(128)    NOT NULL COMMENT '平台显示名，可与真实姓名不同',
  email             VARCHAR(255)    NOT NULL COMMENT '工作邮箱',
  mobile            VARCHAR(32)     NULL COMMENT '手机号',
  gender            TINYINT         NOT NULL DEFAULT 0 COMMENT '0未知 1男 2女',
  avatar_url        VARCHAR(512)    NULL COMMENT '头像 URL',
  avatar_text       VARCHAR(8)      NULL COMMENT '无头像时的占位文字',

  -- 组织与上级
  department_id     BIGINT UNSIGNED NULL COMMENT '所属部门',
  manager_id        BIGINT UNSIGNED NULL COMMENT '直属上级用户 ID',
  position_id       BIGINT UNSIGNED NULL COMMENT '职务（关联 positions）',
  job_title         VARCHAR(128)    NULL COMMENT '职务名称冗余/自定义展示，便于查询',
  job_level         VARCHAR(32)     NULL COMMENT '职级冗余，如 P5',
  hire_date         DATE            NULL COMMENT '入职日期',
  employment_type   ENUM('fulltime', 'parttime', 'intern', 'contractor', 'other')
                                    NOT NULL DEFAULT 'fulltime' COMMENT '用工类型',
  employment_status ENUM('active', 'probation', 'suspended', 'resigned')
                                    NOT NULL DEFAULT 'active' COMMENT '在职状态',

  created_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  deleted_at        DATETIME(3)     NULL COMMENT '软删除时间',

  PRIMARY KEY (id),
  UNIQUE KEY uk_users_username (username),
  UNIQUE KEY uk_users_email (email),
  UNIQUE KEY uk_users_employee_no (employee_no),
  KEY idx_users_department (department_id),
  KEY idx_users_manager (manager_id),
  KEY idx_users_position (position_id),
  KEY idx_users_status (status),
  KEY idx_users_real_name (real_name),
  CONSTRAINT fk_users_department
    FOREIGN KEY (department_id) REFERENCES departments (id)
    ON DELETE SET NULL,
  CONSTRAINT fk_users_manager
    FOREIGN KEY (manager_id) REFERENCES users (id)
    ON DELETE SET NULL,
  CONSTRAINT fk_users_position
    FOREIGN KEY (position_id) REFERENCES positions (id)
    ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='用户：账号、身份、上级与职务';

-- -----------------------------------------------------------------------------
-- 4. 角色
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code          VARCHAR(64)     NOT NULL COMMENT '角色编码：admin / operator / viewer',
  name          VARCHAR(128)    NOT NULL COMMENT '角色显示名',
  description   VARCHAR(512)    NULL,
  is_system     TINYINT         NOT NULL DEFAULT 0 COMMENT '1系统内置不可删',
  sort_order    INT             NOT NULL DEFAULT 0,
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_roles_code (code)
) ENGINE=InnoDB COMMENT='角色';

-- -----------------------------------------------------------------------------
-- 5. 用户-角色（多对多，支持一人多角色）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_roles (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id       BIGINT UNSIGNED NOT NULL,
  role_id       BIGINT UNSIGNED NOT NULL,
  granted_by    BIGINT UNSIGNED NULL COMMENT '授权人',
  granted_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_roles (user_id, role_id),
  KEY idx_user_roles_role (role_id),
  CONSTRAINT fk_user_roles_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_user_roles_role
    FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE CASCADE,
  CONSTRAINT fk_user_roles_granted_by
    FOREIGN KEY (granted_by) REFERENCES users (id) ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='用户角色绑定';

-- -----------------------------------------------------------------------------
-- 6. 权限点
-- 约定：code 使用点分命名，如 tools.bi_scraper / auto.assignment / admin.users
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS permissions (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code          VARCHAR(128)    NOT NULL COMMENT '权限编码，全局唯一',
  name          VARCHAR(128)    NOT NULL COMMENT '权限名称',
  description   VARCHAR(512)    NULL,
  category      VARCHAR(64)     NOT NULL COMMENT 'tools / automation / agent / admin / resources',
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_permissions_code (code),
  KEY idx_permissions_category (category)
) ENGINE=InnoDB COMMENT='权限点';

-- -----------------------------------------------------------------------------
-- 7. 角色-权限
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS role_permissions (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  role_id         BIGINT UNSIGNED NOT NULL,
  permission_id   BIGINT UNSIGNED NOT NULL,
  created_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_role_permissions (role_id, permission_id),
  KEY idx_role_permissions_perm (permission_id),
  CONSTRAINT fk_role_permissions_role
    FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE CASCADE,
  CONSTRAINT fk_role_permissions_permission
    FOREIGN KEY (permission_id) REFERENCES permissions (id) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='角色权限绑定';

-- -----------------------------------------------------------------------------
-- 8. 用户级权限覆盖（可选：在角色之外单独授权 / 显式拒绝）
-- effect: allow | deny；deny 优先于角色授权
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_permission_overrides (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         BIGINT UNSIGNED NOT NULL,
  permission_id   BIGINT UNSIGNED NOT NULL,
  effect          ENUM('allow', 'deny') NOT NULL DEFAULT 'allow',
  reason          VARCHAR(512)    NULL,
  granted_by      BIGINT UNSIGNED NULL,
  expires_at      DATETIME(3)     NULL COMMENT '过期时间，空表示长期有效',
  created_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_perm_override (user_id, permission_id),
  KEY idx_upo_permission (permission_id),
  KEY idx_upo_expires (expires_at),
  CONSTRAINT fk_upo_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_upo_permission
    FOREIGN KEY (permission_id) REFERENCES permissions (id) ON DELETE CASCADE,
  CONSTRAINT fk_upo_granted_by
    FOREIGN KEY (granted_by) REFERENCES users (id) ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='用户权限覆盖（细粒度）';

-- -----------------------------------------------------------------------------
-- 9. 功能模块注册表（后续新功能主要往这里加）
-- category 对应导航：tools / automation / agent / resources / intro
-- status：ready=稳定 beta=测试 new=新上线 disabled=下线
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS modules (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code              VARCHAR(64)     NOT NULL COMMENT '模块编码，如 bi-scraper',
  name              VARCHAR(128)    NOT NULL,
  description       VARCHAR(512)    NULL,
  category          VARCHAR(64)     NOT NULL COMMENT 'tools / automation / agent / resources',
  permission_code   VARCHAR(128)    NOT NULL COMMENT '访问该模块所需权限编码',
  status            ENUM('ready', 'beta', 'new', 'disabled') NOT NULL DEFAULT 'ready',
  icon              VARCHAR(64)     NULL COMMENT '前端图标 key',
  route_path        VARCHAR(255)    NULL COMMENT '前端路由或入口路径',
  sort_order        INT             NOT NULL DEFAULT 0,
  is_visible        TINYINT         NOT NULL DEFAULT 1 COMMENT '是否在卡片列表展示',
  created_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_modules_code (code),
  KEY idx_modules_category (category),
  KEY idx_modules_status (status),
  KEY idx_modules_permission (permission_code),
  CONSTRAINT fk_modules_permission
    FOREIGN KEY (permission_code) REFERENCES permissions (code)
    ON UPDATE CASCADE
) ENGINE=InnoDB COMMENT='功能模块（可扩展）';

-- -----------------------------------------------------------------------------
-- 10. 资源中心条目（文档 / API / 指南等）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS resources (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code            VARCHAR(64)     NOT NULL,
  title           VARCHAR(256)    NOT NULL,
  description     VARCHAR(512)    NULL,
  resource_type   ENUM('doc', 'api', 'guide', 'changelog', 'other') NOT NULL DEFAULT 'doc',
  url             VARCHAR(1024)   NULL COMMENT '外链或站内路径',
  permission_code VARCHAR(128)    NULL COMMENT '为空表示登录即可访问',
  sort_order      INT             NOT NULL DEFAULT 0,
  status          TINYINT         NOT NULL DEFAULT 1 COMMENT '1发布 0草稿',
  created_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_resources_code (code),
  KEY idx_resources_type (resource_type),
  CONSTRAINT fk_resources_permission
    FOREIGN KEY (permission_code) REFERENCES permissions (code)
    ON UPDATE CASCADE
    ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='资源中心';

-- -----------------------------------------------------------------------------
-- 11. 操作审计日志（个人中心「操作记录」、权限拒绝审计）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS operation_logs (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id       BIGINT UNSIGNED NULL COMMENT '匿名或已删用户可为空',
  module_code   VARCHAR(64)     NULL,
  action        VARCHAR(128)    NOT NULL COMMENT '如 run / view / access_denied',
  result        ENUM('success', 'failed', 'denied') NOT NULL,
  summary       VARCHAR(512)    NOT NULL COMMENT '面向用户的简要描述',
  detail        JSON            NULL COMMENT '扩展上下文',
  ip_address    VARCHAR(64)     NULL,
  user_agent    VARCHAR(512)    NULL,
  created_at    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_oplogs_user_time (user_id, created_at),
  KEY idx_oplogs_module (module_code),
  KEY idx_oplogs_result (result),
  KEY idx_oplogs_created (created_at),
  CONSTRAINT fk_oplogs_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL
) ENGINE=InnoDB COMMENT='操作审计日志';

-- -----------------------------------------------------------------------------
-- 12. 便捷视图：解析某用户最终有效权限
-- 规则：角色权限 ∪ allow 覆盖 − deny 覆盖（未过期）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_user_effective_permissions AS
SELECT DISTINCT
  u.id AS user_id,
  u.username,
  p.id AS permission_id,
  p.code AS permission_code,
  p.name AS permission_name,
  p.category
FROM users u
JOIN user_roles ur ON ur.user_id = u.id
JOIN role_permissions rp ON rp.role_id = ur.role_id
JOIN permissions p ON p.id = rp.permission_id
WHERE u.status = 1
  AND u.deleted_at IS NULL
  AND NOT EXISTS (
    SELECT 1
    FROM user_permission_overrides upo
    WHERE upo.user_id = u.id
      AND upo.permission_id = p.id
      AND upo.effect = 'deny'
      AND (upo.expires_at IS NULL OR upo.expires_at > CURRENT_TIMESTAMP(3))
  )

UNION

SELECT DISTINCT
  u.id AS user_id,
  u.username,
  p.id AS permission_id,
  p.code AS permission_code,
  p.name AS permission_name,
  p.category
FROM users u
JOIN user_permission_overrides upo ON upo.user_id = u.id
JOIN permissions p ON p.id = upo.permission_id
WHERE u.status = 1
  AND u.deleted_at IS NULL
  AND upo.effect = 'allow'
  AND (upo.expires_at IS NULL OR upo.expires_at > CURRENT_TIMESTAMP(3));

-- -----------------------------------------------------------------------------
-- 13. 用户组织档案视图（身份 + 部门 + 职务 + 上级）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_user_org_profile AS
SELECT
  u.id,
  u.username,
  u.employee_no,
  u.real_name,
  u.display_name,
  u.email,
  u.mobile,
  u.gender,
  u.department_id,
  d.name AS department_name,
  u.position_id,
  COALESCE(u.job_title, p.name) AS job_title,
  COALESCE(u.job_level, p.level_code) AS job_level,
  p.name AS position_name,
  p.level_name AS position_level_name,
  u.manager_id,
  m.real_name AS manager_name,
  m.employee_no AS manager_employee_no,
  m.display_name AS manager_display_name,
  u.hire_date,
  u.employment_type,
  u.employment_status,
  u.status AS account_status,
  u.last_login_at,
  u.created_at
FROM users u
LEFT JOIN departments d ON d.id = u.department_id
LEFT JOIN positions p ON p.id = u.position_id
LEFT JOIN users m ON m.id = u.manager_id
WHERE u.deleted_at IS NULL;
