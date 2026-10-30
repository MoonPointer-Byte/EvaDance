-- Optional, additive migration for approved XMP users' shared video-review registry.
-- Apply only to an isolated test database during MacBook development.
-- DO NOT run on the Mac mini production MySQL without separate rollout approval and verified backup.
-- Preserves xc_material_catalog, vr_jobs, review reports and all existing XMP snapshots.
CREATE TABLE IF NOT EXISTS vr_xmp_review_registry (
  metadata_scope CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  local_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  review_version VARCHAR(68) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  state VARCHAR(16) NOT NULL,
  job_id VARCHAR(64) NOT NULL DEFAULT '',
  owner_user_id BIGINT UNSIGNED NULL,
  md5_file_id VARCHAR(64) NOT NULL DEFAULT '',
  verdict VARCHAR(16) NOT NULL DEFAULT '',
  report_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL,
  completed_at DATETIME NULL,
  lease_expires_at DATETIME NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (metadata_scope, local_id, review_version),
  KEY idx_vr_xmp_job (job_id),
  KEY idx_vr_xmp_state_lease (state, lease_expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
