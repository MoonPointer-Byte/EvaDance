-- Manual migration for the designated central host only.
-- Existing production index must be preserved; readers never execute DDL.
CREATE TABLE IF NOT EXISTS `xc_material_catalog` (
  `material_key` char(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  `folder_type` tinyint NOT NULL,
  `material_id` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `local_id` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `name` varchar(512) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `folder_id` bigint DEFAULT NULL,
  `folder_name` varchar(512) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `designer` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `tags` varchar(512) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `video_url` text COLLATE utf8mb4_unicode_ci,
  `media_ref_kind` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'empty',
  `material_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'video',
  `created_time` datetime NOT NULL,
  `updated_time` datetime DEFAULT NULL,
  `is_deleted` tinyint NOT NULL DEFAULT '0',
  `snapshot_at` datetime NOT NULL,
  PRIMARY KEY (`material_key`),
  KEY `idx_xc_catalog_date` (`folder_type`,`created_time`),
  KEY `idx_xc_catalog_folder_date` (`folder_type`,`folder_id`,`created_time`),
  KEY `idx_xc_catalog_local` (`folder_type`,`local_id`),
  KEY `idx_xc_catalog_snapshot` (`snapshot_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
