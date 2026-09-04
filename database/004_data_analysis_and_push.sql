-- =============================================================================
-- 数据分析：一数据源一张事实表（手工 DDL，不做运行时自动建表）
--   satori_dash_116 → bi_satori_dash_116（优化师投放数据_minis）
--   satori_dash_135 → bi_satori_dash_135（赠金和消耗数据_minis）
-- =============================================================================

USE tool_platform;

CREATE TABLE IF NOT EXISTS da_sources (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code              VARCHAR(64)     NOT NULL COMMENT '数据源编码',
  name              VARCHAR(128)    NOT NULL,
  dashboard_id      INT             NULL,
  dashboard_group_id INT            NULL,
  dashboard_url     TEXT            NOT NULL,
  fact_table        VARCHAR(64)     NOT NULL COMMENT '本源专用事实表名',
  enabled           TINYINT         NOT NULL DEFAULT 1,
  sync_cron         VARCHAR(64)     NOT NULL DEFAULT '0 8 * * *',
  last_sync_at      DATETIME(3)     NULL,
  last_status       VARCHAR(32)     NULL,
  last_row_count    INT             NULL,
  last_content_hash CHAR(64)        NULL,
  observed_columns_json JSON        NULL,
  created_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_da_sources_code (code),
  UNIQUE KEY uk_da_sources_fact (fact_table)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据分析-BI数据源';

CREATE TABLE IF NOT EXISTS da_sync_runs (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source_id       BIGINT UNSIGNED NOT NULL,
  started_at      DATETIME(3)     NOT NULL,
  finished_at     DATETIME(3)     NULL,
  status          VARCHAR(32)     NOT NULL,
  row_count       INT             NULL,
  content_hash    CHAR(64)        NULL,
  was_update      TINYINT         NOT NULL DEFAULT 0,
  message         TEXT            NULL,
  observed_columns_json JSON      NULL,
  PRIMARY KEY (id),
  KEY idx_da_sync_source (source_id),
  CONSTRAINT fk_da_sync_source FOREIGN KEY (source_id) REFERENCES da_sources (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据分析-同步运行';

-- 源 116 专用表（优化师投放；字段与 135 不同）
CREATE TABLE IF NOT EXISTS bi_satori_dash_116 (
  id                   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source_id            BIGINT UNSIGNED NOT NULL,
  sync_run_id          BIGINT UNSIGNED NOT NULL,
  stat_date            DATE            NULL COMMENT '日期',
  is_total_row         TINYINT         NOT NULL DEFAULT 0,
  optimizer            VARCHAR(128)    NULL COMMENT '优化师',
  spend                DECIMAL(20, 6)  NULL COMMENT '消耗',
  revenue_d0           DECIMAL(20, 6)  NULL COMMENT '首日收入',
  roi0                 DECIMAL(20, 8)  NULL COMMENT 'ROI0',
  gp1                  DECIMAL(20, 6)  NULL COMMENT 'GP1',
  row_hash             CHAR(64)        NOT NULL,
  extra_json           JSON            NULL,
  scraped_at           DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_116_natural (is_total_row, stat_date, optimizer),
  UNIQUE KEY uk_116_hash (row_hash),
  KEY idx_116_date (stat_date),
  KEY idx_116_optimizer (optimizer),
  CONSTRAINT fk_116_source FOREIGN KEY (source_id) REFERENCES da_sources (id) ON DELETE CASCADE,
  CONSTRAINT fk_116_run FOREIGN KEY (sync_run_id) REFERENCES da_sync_runs (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据源 satori_dash_116 专用存储表（优化师投放数据_minis）';

-- 源 135 专用表
CREATE TABLE IF NOT EXISTS bi_satori_dash_135 (
  id                   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source_id            BIGINT UNSIGNED NOT NULL,
  sync_run_id          BIGINT UNSIGNED NOT NULL,
  stat_date            DATE            NULL COMMENT '统计周期',
  is_total_row         TINYINT         NOT NULL DEFAULT 0,
  rn                   INT             NULL COMMENT 'rn',
  overview             VARCHAR(64)     NULL COMMENT '总览',
  spend                DECIMAL(20, 6)  NULL COMMENT '消耗',
  revenue_d0           DECIMAL(20, 6)  NULL COMMENT '首日收入',
  conversions          DECIMAL(20, 6)  NULL COMMENT '转化量',
  cash_spend           DECIMAL(20, 6)  NULL COMMENT '现金消耗',
  bonus_spend          DECIMAL(20, 6)  NULL COMMENT '赠金消耗',
  diff_amount          DECIMAL(20, 6)  NULL COMMENT '差异',
  bonus_spend_ratio    DECIMAL(20, 10) NULL COMMENT '赠金消耗比例',
  subsidy_amount       DECIMAL(20, 6)  NULL COMMENT '应补贴金额',
  roi0                 DECIMAL(20, 8)  NULL COMMENT 'ROI0',
  cash_spend_roi0      DECIMAL(20, 8)  NULL COMMENT '现金消耗ROI0',
  row_hash             CHAR(64)        NOT NULL,
  extra_json           JSON            NULL,
  scraped_at           DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_135_natural (is_total_row, stat_date, overview),
  UNIQUE KEY uk_135_hash (row_hash),
  KEY idx_135_date (stat_date),
  CONSTRAINT fk_135_source FOREIGN KEY (source_id) REFERENCES da_sources (id) ON DELETE CASCADE,
  CONSTRAINT fk_135_run FOREIGN KEY (sync_run_id) REFERENCES da_sync_runs (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据源 satori_dash_135 专用存储表';

CREATE TABLE IF NOT EXISTS ap_push_rules (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code            VARCHAR(64)     NOT NULL,
  name            VARCHAR(128)    NOT NULL,
  source_code     VARCHAR(64)     NOT NULL,
  enabled         TINYINT         NOT NULL DEFAULT 1,
  push_cron       VARCHAR(64)     NOT NULL DEFAULT '30 8 * * *',
  receive_id_type VARCHAR(16)     NOT NULL DEFAULT 'open_id',
  recipients_json JSON            NOT NULL,
  template_code   VARCHAR(64)     NOT NULL DEFAULT 'daily_summary',
  top_n           INT             NOT NULL DEFAULT 20,
  filter_start_date DATE          NULL COMMENT '推送数据起始日期',
  filter_end_date   DATE          NULL COMMENT '推送数据结束日期',
  last_push_at    DATETIME(3)     NULL,
  last_status     VARCHAR(32)     NULL,
  created_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_ap_push_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='自动推送-规则';

CREATE TABLE IF NOT EXISTS ap_push_runs (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  rule_id         BIGINT UNSIGNED NOT NULL,
  started_at      DATETIME(3)     NOT NULL,
  finished_at     DATETIME(3)     NULL,
  status          VARCHAR(32)     NOT NULL,
  recipient_count INT             NULL,
  message_preview TEXT            NULL,
  detail_json     JSON            NULL,
  PRIMARY KEY (id),
  KEY idx_ap_push_rule (rule_id),
  CONSTRAINT fk_ap_push_rule FOREIGN KEY (rule_id) REFERENCES ap_push_rules (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='自动推送-运行记录';
