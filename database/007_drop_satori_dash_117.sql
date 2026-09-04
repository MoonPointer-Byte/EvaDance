-- =============================================================================
-- 移除无权限数据源 117
-- 用法：mysql -u root -p tool_platform < database/007_drop_satori_dash_117.sql
-- =============================================================================

USE tool_platform;

SET FOREIGN_KEY_CHECKS = 0;
DELETE FROM da_sync_runs
WHERE source_id IN (SELECT id FROM da_sources WHERE code = 'satori_dash_117');
DELETE FROM da_sources WHERE code = 'satori_dash_117';
DROP TABLE IF EXISTS bi_satori_dash_117;
SET FOREIGN_KEY_CHECKS = 1;
