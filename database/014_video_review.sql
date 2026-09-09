-- 视频审核（短剧成片质检）模块表 · 全部配置走 MySQL，产物走 data/tools/video-review/
CREATE TABLE IF NOT EXISTS vr_settings (
  id TINYINT NOT NULL PRIMARY KEY,
  api_base_url VARCHAR(512) NOT NULL DEFAULT 'https://api.exchangetoken.ai/v1',
  api_key VARCHAR(1024) NOT NULL DEFAULT '',
  model_name VARCHAR(128) NOT NULL DEFAULT 'gemini-3.5-flash-lite',
  ffmpeg_dir VARCHAR(1024) NOT NULL DEFAULT '',
  default_lang VARCHAR(32) NOT NULL DEFAULT '',
  default_mode VARCHAR(32) NOT NULL DEFAULT 'balanced',
  default_blooper TINYINT NOT NULL DEFAULT 1,
  default_cncheck TINYINT NOT NULL DEFAULT 1,
  default_stylecheck TINYINT NOT NULL DEFAULT 1,
  default_contcheck TINYINT NOT NULL DEFAULT 1,
  default_violcheck TINYINT NOT NULL DEFAULT 1,
  default_viol_region VARCHAR(32) NOT NULL DEFAULT 'general',
  updated_at DATETIME NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS vr_jobs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  job_id VARCHAR(64) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  mode VARCHAR(32) NOT NULL DEFAULT 'balanced',
  lang VARCHAR(32) NOT NULL DEFAULT '',
  input_summary TEXT NULL,
  inputs_json MEDIUMTEXT NULL,
  options_json TEXT NULL,
  video_count INT NOT NULL DEFAULT 0,
  artifact_dir VARCHAR(1024) NOT NULL DEFAULT '',
  report_paths_json TEXT NULL,
  error_summary TEXT NULL,
  created_at DATETIME NULL,
  finished_at DATETIME NULL,
  UNIQUE KEY uk_vr_jobs_job_id (job_id),
  KEY idx_vr_jobs_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
