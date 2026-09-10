CREATE TABLE IF NOT EXISTS dw_projects (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  drama_id VARCHAR(64) NOT NULL,
  drama_name VARCHAR(255) NOT NULL,
  asset_code VARCHAR(64) NOT NULL,
  project_name VARCHAR(420) NOT NULL,
  creator_id BIGINT NOT NULL,
  creator_name VARCHAR(128) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'material_pending',
  progress INT NOT NULL DEFAULT 0,
  episode_count INT NOT NULL DEFAULT 0,
  subtitle_status VARCHAR(32) NOT NULL DEFAULT 'pending',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_dw_drama_asset (drama_id, asset_code),
  KEY idx_dw_projects_creator (creator_id),
  KEY idx_dw_projects_created (created_at)
);

CREATE TABLE IF NOT EXISTS dw_uploads (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id BIGINT NOT NULL,
  kind VARCHAR(24) NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  stored_path VARCHAR(1024) NOT NULL,
  file_size BIGINT NOT NULL DEFAULT 0,
  item_count INT NOT NULL DEFAULT 0,
  status VARCHAR(32) NOT NULL DEFAULT 'uploaded',
  detail_json JSON NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_dw_uploads_project (project_id, kind)
);

CREATE TABLE IF NOT EXISTS dw_rule_libraries (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  slot_no INT NOT NULL,
  name VARCHAR(128) NOT NULL,
  enabled TINYINT NOT NULL DEFAULT 1,
  created_by BIGINT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_dw_rule_slot (slot_no)
);

CREATE TABLE IF NOT EXISTS dw_rules (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  library_id BIGINT NOT NULL,
  intensity INT NOT NULL,
  hook_keywords TEXT NULL,
  breakpoint_keywords TEXT NULL,
  updated_by BIGINT NOT NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_dw_rule_level (library_id, intensity)
);

CREATE TABLE IF NOT EXISTS dw_edit_jobs (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id BIGINT NOT NULL,
  rule_library_id BIGINT NOT NULL,
  material_size VARCHAR(16) NOT NULL,
  material_count INT NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'queued',
  progress INT NOT NULL DEFAULT 0,
  message VARCHAR(500) NULL,
  created_by BIGINT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_dw_jobs_project (project_id, created_at)
);

CREATE TABLE IF NOT EXISTS dw_outputs (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  project_id BIGINT NOT NULL,
  job_id BIGINT NOT NULL,
  filename VARCHAR(255) NOT NULL,
  file_path VARCHAR(1024) NOT NULL,
  file_size BIGINT NOT NULL DEFAULT 0,
  duration_seconds DECIMAL(12,2) NULL,
  review_status VARCHAR(32) NOT NULL DEFAULT 'pending',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_dw_outputs_project (project_id, created_at)
);
