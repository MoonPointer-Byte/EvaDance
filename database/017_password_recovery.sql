-- Email ownership must be proven by a one-time code; never persist plaintext codes.
CREATE TABLE IF NOT EXISTS auth_password_reset_requests (
  email_hash CHAR(64) NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  code_hash CHAR(64) NOT NULL,
  requested_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  expires_at DATETIME(3) NOT NULL,
  attempts INT NOT NULL DEFAULT 0,
  used_at DATETIME(3) NULL,
  PRIMARY KEY (email_hash),
  KEY idx_password_reset_expiry (expires_at),
  KEY idx_password_reset_user (user_id),
  CONSTRAINT fk_password_reset_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB COMMENT='短时邮箱验证码（只保存哈希）';
