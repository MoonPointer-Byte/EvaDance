"""Email-verified password recovery. Codes are never stored or returned in plaintext."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
import smtplib
import ssl
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage

from backend.db import db_conn

logger = logging.getLogger(__name__)
_RESPONSE = "如果邮箱已绑定正常账号，验证码将发送到该邮箱（请检查垃圾邮件）。"
_EMAIL_RE = re.compile(r"^[^\s@\x00-\x1f]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
_lock = threading.Lock()
_recent: dict[str, list[float]] = {}


def _normalize_email(email: str) -> str:
    value = (email or "").strip().lower()
    if len(value) > 255 or not _EMAIL_RE.fullmatch(value):
        raise ValueError("请输入有效的注册邮箱")
    return value


def _delivery_ready() -> bool:
    return bool(os.getenv("EVA_SMTP_HOST") and os.getenv("EVA_SMTP_FROM"))


def _code_hash(email: str, code: str) -> str:
    return hashlib.sha256(f"{email}\0{code.upper()}".encode()).hexdigest()


def _rate_limit(email: str, remote_ip: str | None) -> bool:
    """Application-side throttle, supplemented by durable database cooldown."""
    now = time.monotonic()
    key = hashlib.sha256(f"{email}\0{remote_ip or ''}".encode()).hexdigest()
    with _lock:
        for old_key in list(_recent):
            _recent[old_key] = [stamp for stamp in _recent[old_key] if now - stamp < 3600]
            if not _recent[old_key]:
                del _recent[old_key]
        entries = _recent.setdefault(key, [])
        if len(entries) >= 5 or (entries and now - entries[-1] < 60):
            return False
        entries.append(now)
        return True


def _send_code(email: str, code: str) -> None:
    host = os.environ["EVA_SMTP_HOST"].strip()
    sender = os.environ["EVA_SMTP_FROM"].strip()
    port = int(os.getenv("EVA_SMTP_PORT", "587"))
    tls = os.getenv("EVA_SMTP_SSL", "0") == "1"
    username = os.getenv("EVA_SMTP_USERNAME", "")
    password = os.getenv("EVA_SMTP_PASSWORD", "")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = email
    msg["Subject"] = "EVA 账号密码重置验证码"
    msg.set_content(f"您的 EVA 密码重置验证码为：{code}\n有效期 10 分钟，仅可使用一次。\n如果不是您申请，请忽略此邮件。")
    factory = smtplib.SMTP_SSL if tls else smtplib.SMTP
    with factory(host=host, port=port, timeout=15, context=ssl.create_default_context()) if tls else factory(host=host, port=port, timeout=15) as smtp:
        if not tls:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        if username:
            smtp.login(username, password)
        smtp.send_message(msg)


def request_reset(email: str, remote_ip: str | None = None) -> str:
    from backend.auth import service

    normalized = _normalize_email(email)
    if not _delivery_ready():
        raise RuntimeError("邮箱找回尚未配置邮件服务，请联系管理员重置密码")
    if not _rate_limit(normalized, remote_ip):
        return _RESPONSE

    service.ensure_auth_schema()
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    code = secrets.token_hex(6).upper()
    code_hash = _code_hash(normalized, code)
    send_to = None
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id,email FROM users WHERE email=%s AND status=1 AND deleted_at IS NULL LIMIT 2", (normalized,))
        users = cur.fetchall()
        if len(users) == 1:
            cur.execute("SELECT requested_at FROM auth_password_reset_requests WHERE email_hash=%s FOR UPDATE", (digest,))
            previous = cur.fetchone()
            if not previous or (datetime.now() - previous["requested_at"]).total_seconds() >= 120:
                cur.execute(
                    "INSERT INTO auth_password_reset_requests(email_hash,user_id,code_hash,requested_at,expires_at,attempts,used_at) "
                    "VALUES(%s,%s,%s,NOW(3),DATE_ADD(NOW(3), INTERVAL 10 MINUTE),0,NULL) "
                    "ON DUPLICATE KEY UPDATE user_id=VALUES(user_id),code_hash=VALUES(code_hash),"
                    "requested_at=VALUES(requested_at),expires_at=VALUES(expires_at),attempts=0,used_at=NULL",
                    (digest, users[0]["id"], code_hash),
                )
                send_to = str(users[0]["email"])
    if send_to:
        try:
            _send_code(send_to, code)
        except Exception:
            # Do not disclose account existence through the public endpoint.
            logger.exception("EVA account recovery email delivery failed")
            with db_conn() as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM auth_password_reset_requests WHERE email_hash=%s AND code_hash=%s", (digest, code_hash))
    return _RESPONSE


def confirm_reset(email: str, code: str, new_password: str) -> None:
    from backend.auth import service

    normalized = _normalize_email(email)
    service.validate_password(new_password)
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[0-9A-F]{12}", code):
        raise ValueError("验证码无效或已过期")
    service.ensure_auth_schema()
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    error = "验证码无效或已过期"
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT r.user_id,r.code_hash,r.attempts,r.expires_at,r.used_at,u.status,u.deleted_at,u.email "
            "FROM auth_password_reset_requests r JOIN users u ON u.id=r.user_id "
            "WHERE r.email_hash=%s FOR UPDATE", (digest,),
        )
        row = cur.fetchone()
        if row and row["used_at"] is None and row["expires_at"] > datetime.now() and int(row["attempts"]) < 5:
            valid = (
                int(row["status"]) == 1 and row["deleted_at"] is None
                and str(row["email"]).lower() == normalized
                and secrets.compare_digest(str(row["code_hash"]), _code_hash(normalized, code))
            )
            if valid:
                uid = int(row["user_id"])
                cur.execute("UPDATE users SET password_hash=%s,password_change_required=0 WHERE id=%s",
                            (service.PASSWORD_HASH.hash(new_password), uid))
                cur.execute("UPDATE auth_sessions SET revoked_at=NOW(3) WHERE user_id=%s AND revoked_at IS NULL", (uid,))
                cur.execute("UPDATE auth_password_reset_requests SET used_at=NOW(3) WHERE email_hash=%s", (digest,))
                cur.execute("INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) "
                            "VALUES(NULL,%s,'password.email_reset',%s)", (uid, '{"all_sessions_revoked":true}'))
                error = ""
            else:
                cur.execute("UPDATE auth_password_reset_requests SET attempts=attempts+1 WHERE email_hash=%s", (digest,))
    if error:
        raise ValueError(error)
