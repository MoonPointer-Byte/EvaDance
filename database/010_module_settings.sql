-- 各工具/自动化独立配置表（密钥脱敏读写；AGENT_LLM_API_KEY / MYSQL_* 不落库）
-- 幂等：可重复执行

CREATE TABLE IF NOT EXISTS ap_settings (
  id INT PRIMARY KEY DEFAULT 1,
  feishu_app_id VARCHAR(128) NOT NULL DEFAULT '',
  feishu_app_secret VARCHAR(256) NOT NULL DEFAULT '',
  default_receive_id_type VARCHAR(32) NOT NULL DEFAULT 'email',
  default_recipients_json JSON NULL,
  updated_at DATETIME NULL,
  CONSTRAINT chk_ap_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS da_settings (
  id INT PRIMARY KEY DEFAULT 1,
  satori_base_url VARCHAR(512) NOT NULL DEFAULT '',
  satori_email VARCHAR(256) NOT NULL DEFAULT '',
  satori_password VARCHAR(256) NOT NULL DEFAULT '',
  satori_session_cookie TEXT NULL,
  updated_at DATETIME NULL,
  CONSTRAINT chk_da_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS as_settings (
  id INT PRIMARY KEY DEFAULT 1,
  satori_base_url VARCHAR(512) NOT NULL DEFAULT '',
  satori_email VARCHAR(256) NOT NULL DEFAULT '',
  satori_password VARCHAR(256) NOT NULL DEFAULT '',
  satori_session_cookie TEXT NULL,
  satori_dashboard_url TEXT NULL,
  feishu_app_id VARCHAR(128) NOT NULL DEFAULT '',
  feishu_app_secret VARCHAR(256) NOT NULL DEFAULT '',
  feishu_bitable_url TEXT NULL,
  updated_at DATETIME NULL,
  CONSTRAINT chk_as_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS na_settings (
  id INT PRIMARY KEY DEFAULT 1,
  satori_base_url VARCHAR(512) NOT NULL DEFAULT '',
  satori_email VARCHAR(256) NOT NULL DEFAULT '',
  satori_password VARCHAR(256) NOT NULL DEFAULT '',
  satori_session_cookie TEXT NULL,
  satori_dashboard_url TEXT NULL,
  feishu_app_id VARCHAR(128) NOT NULL DEFAULT '',
  feishu_app_secret VARCHAR(256) NOT NULL DEFAULT '',
  feishu_bitable_url TEXT NULL,
  updated_at DATETIME NULL,
  CONSTRAINT chk_na_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS td_settings (
  id INT PRIMARY KEY DEFAULT 1,
  satori_base_url VARCHAR(512) NOT NULL DEFAULT '',
  satori_email VARCHAR(256) NOT NULL DEFAULT '',
  satori_password VARCHAR(256) NOT NULL DEFAULT '',
  satori_session_cookie TEXT NULL,
  bi_output_dir VARCHAR(512) NOT NULL DEFAULT './data',
  feishu_app_id VARCHAR(128) NOT NULL DEFAULT '',
  feishu_app_secret VARCHAR(256) NOT NULL DEFAULT '',
  feishu_output_dir VARCHAR(512) NOT NULL DEFAULT './data/feishu',
  updated_at DATETIME NULL,
  CONSTRAINT chk_td_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS ag_settings (
  id INT PRIMARY KEY DEFAULT 1,
  llm_base_url VARCHAR(512) NOT NULL DEFAULT '',
  llm_model VARCHAR(128) NOT NULL DEFAULT '',
  llm_api_key VARCHAR(512) NOT NULL DEFAULT '',
  react_max_steps INT NOT NULL DEFAULT 12,
  react_timeout_sec INT NOT NULL DEFAULT 300,
  updated_at DATETIME NULL,
  CONSTRAINT chk_ag_settings_singleton CHECK (id = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
