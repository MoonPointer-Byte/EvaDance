-- =============================================================================
-- 增量：数据源 116（优化师投放数据_minis）→ bi_satori_dash_116
-- 用法：mysql -u root -p tool_platform < database/006_add_satori_dash_116.sql
-- =============================================================================

USE tool_platform;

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

INSERT INTO da_sources (code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table, enabled, sync_cron)
SELECT
  'satori_dash_116',
  '优化师投放数据_minis',
  116,
  11,
  'https://satori-bi.shortswave.com/dashboard_group/11/116?p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D&p_copyright=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_daterange=d_last_14_days_exclude_today',
  'bi_satori_dash_116',
  1,
  '0 8 * * *'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM da_sources WHERE code = 'satori_dash_116');

UPDATE da_sources
SET name = '优化师投放数据_minis',
    dashboard_id = 116,
    dashboard_group_id = 11,
    fact_table = 'bi_satori_dash_116',
    dashboard_url = 'https://satori-bi.shortswave.com/dashboard_group/11/116?p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D&p_copyright=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_daterange=d_last_14_days_exclude_today'
WHERE code = 'satori_dash_116';
