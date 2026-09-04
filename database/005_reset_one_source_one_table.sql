-- =============================================================================
-- 一次性重置：清空旧共用事实表，重建一源一表 + 种子数据源（116 / 135）
-- 用法：mysql -u root -p tool_platform < database/005_reset_one_source_one_table.sql
-- 注意：会清空 da_sources / da_sync_runs / 相关 bi_* 数据
-- =============================================================================

USE tool_platform;

SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS bi_drama_daily;
DROP TABLE IF EXISTS bi_bonus_spend_daily;
DROP TABLE IF EXISTS bi_satori_dash_116;
DROP TABLE IF EXISTS bi_satori_dash_135;
DELETE FROM da_sync_runs;
DELETE FROM da_sources;
DELETE FROM ap_push_runs;
DELETE FROM ap_push_rules;
SET FOREIGN_KEY_CHECKS = 1;

-- fact_table 列
SET @col_exists := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'da_sources' AND COLUMN_NAME = 'fact_table'
);
SET @sql := IF(@col_exists = 0,
  'ALTER TABLE da_sources ADD COLUMN fact_table VARCHAR(64) NULL COMMENT ''本源专用事实表名'' AFTER dashboard_url',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

CREATE TABLE bi_satori_dash_116 (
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

CREATE TABLE bi_satori_dash_135 (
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

INSERT INTO da_sources (code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table, enabled, sync_cron)
VALUES
(
  'satori_dash_116',
  '优化师投放数据_minis',
  116,
  11,
  'https://satori-bi.shortswave.com/dashboard_group/11/116?p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D&p_copyright=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_daterange=d_last_14_days_exclude_today',
  'bi_satori_dash_116',
  1,
  '0 8 * * *'
),
(
  'satori_dash_135',
  '赠金和消耗数据_minis',
  135,
  11,
  'https://satori-bi.shortswave.com/dashboard_group/11/135?p_DateRange=d_last_14_days_exclude_today&p_appcode=%5B%22A1177%22%2C%22A1181%22%2C%22A1182%22%5D&p_copyright=%5B%22ALL%22%5D&p_country=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_drama_id=%5B%22ALL%22%5D&p_sid=%5B%22ALL%22%5D&p_%E4%B8%AD%E6%96%87%E5%90%8D=%5B%22ALL%22%5D&p_%E5%88%86%E7%BB%84%E4%BE%9D%E6%8D%AE=%5B%22%E6%80%BB%E8%A7%88%22%5D&p_%E7%B2%BE%E5%93%81%E5%89%A7=%5B%22IAP%E7%B2%BE%E5%93%81%E5%89%A7%22%2C%22%E9%9D%9E%E7%B2%BE%E5%93%81%E5%89%A7%22%5D',
  'bi_satori_dash_135',
  1,
  '0 8 * * *'
);

-- 补全 fact_table NOT NULL（若列为可空）
UPDATE da_sources SET fact_table = 'bi_satori_dash_116' WHERE code = 'satori_dash_116' AND (fact_table IS NULL OR fact_table = '');
UPDATE da_sources SET fact_table = 'bi_satori_dash_135' WHERE code = 'satori_dash_135' AND (fact_table IS NULL OR fact_table = '');

INSERT INTO ap_push_rules (code, name, source_code, enabled, push_cron, receive_id_type, recipients_json, template_code, top_n)
VALUES ('daily_drama_summary', '赠金消耗日推', 'satori_dash_135', 1, '30 8 * * *', 'open_id', '[]', 'daily_summary', 20);
