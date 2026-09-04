-- =============================================================================
-- 自动推送：规则支持日期筛选字段
-- 用法：mysql -u root -p tool_platform < database/009_ap_push_rule_filters.sql
-- =============================================================================

USE tool_platform;

SET @has_start := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ap_push_rules' AND COLUMN_NAME = 'filter_start_date'
);
SET @sql := IF(@has_start = 0,
  'ALTER TABLE ap_push_rules ADD COLUMN filter_start_date DATE NULL COMMENT ''推送数据起始日期'' AFTER top_n',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has_end := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ap_push_rules' AND COLUMN_NAME = 'filter_end_date'
);
SET @sql := IF(@has_end = 0,
  'ALTER TABLE ap_push_rules ADD COLUMN filter_end_date DATE NULL COMMENT ''推送数据结束日期'' AFTER filter_start_date',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
