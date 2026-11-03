-- MANUAL ADMINISTRATOR MIGRATION ONLY. Never included in automatic startup.
-- Drain old XMP workers first. Do not reset xc_settings or existing xc_jobs.
CREATE DATABASE eva_xmp_control CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE TABLE eva_xmp_control.xmp_sync_control (
 resource VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
 owner_node_id VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 owner_host VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 owner_data_dir VARCHAR(1024) NOT NULL,
 writer_login VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 gate_revision INT NOT NULL DEFAULT 0,
 sync_scope CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
 updated_through DATE NULL,
 enabled TINYINT NOT NULL DEFAULT 0,
 holder_id VARCHAR(192) CHARACTER SET ascii COLLATE ascii_bin NULL,
 fencing_token BIGINT UNSIGNED NOT NULL DEFAULT 0,
 lease_until DATETIME(6) NULL,
 updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
-- Administrator inserts one resource='xmp-sync' row with actual node/host and a
-- dedicated MySQL login. enabled=0 until the accepted service is ready.
