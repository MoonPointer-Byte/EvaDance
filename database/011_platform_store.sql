-- 平台业务配置 / 状态（非密钥、非 data/ 留痕）统一 MySQL
-- 幂等：可重复执行

CREATE TABLE IF NOT EXISTS pf_documents (
  doc_key VARCHAR(64) NOT NULL PRIMARY KEY,
  payload JSON NOT NULL,
  updated_at DATETIME NULL,
  note VARCHAR(255) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ag_runs (
  id VARCHAR(64) NOT NULL PRIMARY KEY,
  status VARCHAR(32) NOT NULL DEFAULT '',
  message VARCHAR(512) NULL,
  payload JSON NOT NULL,
  messages_json JSON NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL,
  INDEX idx_ag_runs_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
