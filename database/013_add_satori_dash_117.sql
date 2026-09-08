-- =============================================================================
-- 增量：数据源 117（剧目品类投放_minis）→ bi_satori_dash_117
-- 看板：dashboard_group/11/117（分组依据=总览，字段集同 135 spend）
-- 用法：mysql -u root -p tool_platform < database/013_add_satori_dash_117.sql
-- =============================================================================

USE tool_platform;

CREATE TABLE IF NOT EXISTS bi_satori_dash_117 (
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
  UNIQUE KEY uk_117_natural (is_total_row, stat_date, overview),
  UNIQUE KEY uk_117_hash (row_hash),
  KEY idx_117_date (stat_date),
  CONSTRAINT fk_117_source FOREIGN KEY (source_id) REFERENCES da_sources (id) ON DELETE CASCADE,
  CONSTRAINT fk_117_run FOREIGN KEY (sync_run_id) REFERENCES da_sync_runs (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据源 satori_dash_117 专用存储表（剧目品类投放_minis）';

INSERT INTO da_sources (
  code, name, dashboard_id, dashboard_group_id, dashboard_url, fact_table,
  schema_kind, enabled, sync_cron
)
SELECT
  'satori_dash_117',
  '剧目品类投放_minis',
  117,
  11,
  'https://satori-bi.shortswave.com/dashboard_group/11/117?p_Book%20Category=%5B%22%E9%85%8D%E9%9F%B3%E5%89%A7%22%2C%22%E8%87%AA%E5%88%B6AI%E5%89%A7%22%2C%22TT%E5%89%A7%22%2C%22%E5%A4%96%E9%83%A8%E5%90%88%E4%BD%9C%E5%89%A7%EF%BC%88AI%EF%BC%89%22%2C%22%E5%A4%96%E9%87%87%E7%9C%9F%E4%BA%BA%E5%89%A7%22%2C%22%E5%85%B6%E4%BB%96%22%5D&p_Book%20Language=%5B%22ALL%22%5D&p_DateRange=d_last_14_days_exclude_today&p_appcode=%5B%22A1160%22%2C%22A1167%22%2C%22A1168%22%2C%22A1172%22%2C%22A1173%22%2C%22A1177%22%2C%22A1178%22%2C%22A1179%22%2C%22A1180%22%2C%22A1181%22%2C%22A1182%22%2C%22A1193%22%2C%22A1244%22%5D&p_copyright=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_drama_id=%5B%22ALL%22%5D&p_%E4%B8%AD%E6%96%87%E5%90%8D=%5B%22ALL%22%5D&p_%E5%88%86%E7%BB%84%E4%BE%9D%E6%8D%AE=%5B%22%E6%80%BB%E8%A7%88%22%5D&p_%E6%98%AF%E5%90%A6%E4%BD%BF%E7%94%A8%E5%95%86%E5%93%81%E5%BA%93=ALL&p_%E7%B2%BE%E5%93%81%E5%89%A7=%5B%22IAP%E7%B2%BE%E5%93%81%E5%89%A7%22%2C%22%E9%9D%9E%E7%B2%BE%E5%93%81%E5%89%A7%22%5D',
  'bi_satori_dash_117',
  'spend',
  1,
  '0 8 * * *'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM da_sources WHERE code = 'satori_dash_117');

UPDATE da_sources
SET name = '剧目品类投放_minis',
    dashboard_id = 117,
    dashboard_group_id = 11,
    fact_table = 'bi_satori_dash_117',
    schema_kind = 'spend',
    dashboard_url = 'https://satori-bi.shortswave.com/dashboard_group/11/117?p_Book%20Category=%5B%22%E9%85%8D%E9%9F%B3%E5%89%A7%22%2C%22%E8%87%AA%E5%88%B6AI%E5%89%A7%22%2C%22TT%E5%89%A7%22%2C%22%E5%A4%96%E9%83%A8%E5%90%88%E4%BD%9C%E5%89%A7%EF%BC%88AI%EF%BC%89%22%2C%22%E5%A4%96%E9%87%87%E7%9C%9F%E4%BA%BA%E5%89%A7%22%2C%22%E5%85%B6%E4%BB%96%22%5D&p_Book%20Language=%5B%22ALL%22%5D&p_DateRange=d_last_14_days_exclude_today&p_appcode=%5B%22A1160%22%2C%22A1167%22%2C%22A1168%22%2C%22A1172%22%2C%22A1173%22%2C%22A1177%22%2C%22A1178%22%2C%22A1179%22%2C%22A1180%22%2C%22A1181%22%2C%22A1182%22%2C%22A1193%22%2C%22A1244%22%5D&p_copyright=%5B%22ALL%22%5D&p_cycle=%E5%A4%A9&p_drama_id=%5B%22ALL%22%5D&p_%E4%B8%AD%E6%96%87%E5%90%8D=%5B%22ALL%22%5D&p_%E5%88%86%E7%BB%84%E4%BE%9D%E6%8D%AE=%5B%22%E6%80%BB%E8%A7%88%22%5D&p_%E6%98%AF%E5%90%A6%E4%BD%BF%E7%94%A8%E5%95%86%E5%93%81%E5%BA%93=ALL&p_%E7%B2%BE%E5%93%81%E5%89%A7=%5B%22IAP%E7%B2%BE%E5%93%81%E5%89%A7%22%2C%22%E9%9D%9E%E7%B2%BE%E5%93%81%E5%89%A7%22%5D',
    enabled = 1
WHERE code = 'satori_dash_117';
