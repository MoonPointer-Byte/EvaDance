-- =============================================================================
-- 116 表：去掉看板统计列（累计*），补正式字段 GP1
-- 用法：mysql -u root -p tool_platform < database/008_fix_bi_satori_dash_116_columns.sql
-- =============================================================================

USE tool_platform;

SET @has_spend_cum := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'bi_satori_dash_116' AND COLUMN_NAME = 'spend_cum'
);
SET @sql := IF(@has_spend_cum > 0,
  'ALTER TABLE bi_satori_dash_116 DROP COLUMN spend_cum, DROP COLUMN revenue_d0_cum, DROP COLUMN roi0_cum',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has_gp1 := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'bi_satori_dash_116' AND COLUMN_NAME = 'gp1'
);
SET @sql := IF(@has_gp1 = 0,
  'ALTER TABLE bi_satori_dash_116 ADD COLUMN gp1 DECIMAL(20, 6) NULL COMMENT ''GP1'' AFTER roi0',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
