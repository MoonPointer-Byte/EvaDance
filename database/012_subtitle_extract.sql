-- 字幕提取（ASR）模块配置与任务索引
-- 幂等：可重复执行

CREATE TABLE IF NOT EXISTS se_settings (
  id TINYINT NOT NULL PRIMARY KEY,
  asr_provider VARCHAR(32) NOT NULL DEFAULT 'local',
  asr_api_base VARCHAR(512) NOT NULL DEFAULT 'https://api.openai.com/v1',
  asr_api_key VARCHAR(512) NOT NULL DEFAULT '',
  asr_model VARCHAR(128) NOT NULL DEFAULT 'base',
  default_language VARCHAR(16) NOT NULL DEFAULT 'zh',
  output_formats VARCHAR(64) NOT NULL DEFAULT 'srt,vtt,json,txt',
  updated_at DATETIME NULL,
  CONSTRAINT chk_se_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS se_jobs (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  job_id VARCHAR(64) NOT NULL,
  source_name VARCHAR(512) NOT NULL DEFAULT '',
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  language VARCHAR(16) NULL,
  duration_sec DOUBLE NULL,
  segment_count INT NOT NULL DEFAULT 0,
  artifact_dir VARCHAR(1024) NOT NULL DEFAULT '',
  error_summary TEXT NULL,
  created_at DATETIME NULL,
  finished_at DATETIME NULL,
  UNIQUE KEY uk_se_jobs_job_id (job_id),
  KEY idx_se_jobs_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
