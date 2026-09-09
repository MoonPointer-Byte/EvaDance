-- 内嵌式视频剪辑 · 工程 / 素材 / 渲染任务；成片走 data/tools/video-edit/exports/
CREATE TABLE IF NOT EXISTS ve_projects (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  project_id VARCHAR(64) NOT NULL,
  title VARCHAR(255) NOT NULL DEFAULT '未命名工程',
  status VARCHAR(32) NOT NULL DEFAULT 'draft',
  project_json MEDIUMTEXT NOT NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uk_ve_projects_id (project_id),
  KEY idx_ve_projects_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ve_assets (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  asset_id VARCHAR(64) NOT NULL,
  project_id VARCHAR(64) NOT NULL DEFAULT '',
  kind VARCHAR(32) NOT NULL DEFAULT 'video',
  filename VARCHAR(512) NOT NULL DEFAULT '',
  path VARCHAR(1024) NOT NULL DEFAULT '',
  duration_sec DOUBLE NOT NULL DEFAULT 0,
  size_bytes BIGINT NOT NULL DEFAULT 0,
  created_at DATETIME NULL,
  UNIQUE KEY uk_ve_assets_id (asset_id),
  KEY idx_ve_assets_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ve_jobs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  job_id VARCHAR(64) NOT NULL,
  project_id VARCHAR(64) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  export_path VARCHAR(1024) NOT NULL DEFAULT '',
  error_summary TEXT NULL,
  logs_json MEDIUMTEXT NULL,
  created_at DATETIME NULL,
  finished_at DATETIME NULL,
  UNIQUE KEY uk_ve_jobs_id (job_id),
  KEY idx_ve_jobs_project (project_id),
  KEY idx_ve_jobs_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
