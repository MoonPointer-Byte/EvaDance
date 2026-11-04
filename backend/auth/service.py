from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pwdlib import PasswordHash

from backend.db import db_conn
from backend.paths import PROJECT_ROOT

SESSION_COOKIE = "evadance_session"
PASSWORD_HASH = PasswordHash.recommended()
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
COMMON_PASSWORDS = {
    "password", "password123", "12345678", "123456789", "qwerty123",
    "admin123", "administrator", "letmein", "welcome123", "password123!",
}

PERMISSIONS = [
    ("tools.bi-scraper", "BI 数据抓取", "tools"),
    ("tools.feishu-scraper", "飞书数据抓取", "tools"),
    ("tools.csv-viewer", "CSV 预览器", "tools"),
    ("tools.data-analysis", "数据分析", "tools"),
    ("tools.subtitle-extract", "字幕提取", "tools"),
    ("tools.video-review", "视频审核", "tools"),
    ("tools.video-edit", "视频剪辑", "tools"),
    ("tools.xmp-creative", "XMP 创意视频", "tools"),
    ("automation.assignment", "优化师分配", "automation"),
    ("automation.native-allocation", "端原生剧目分配", "automation"),
    ("automation.auto-push", "自动推送", "automation"),
    ("automation.promo-highlight", "宣传片精彩集锦", "automation"),
    ("automation.scheduler", "定时调度", "automation"),
    ("agent.platform-agent", "平台智能助手", "agent"),
    ("resources.read", "资源中心", "resources"),
    ("eva.account.manage", "EVA 账号与权限管理", "admin"),
    ("drama.access", "短剧管理访问", "drama"),
    ("drama.rule.manage", "短剧规则库管理", "drama"),
    ("drama.user.manage", "短剧用户管理", "drama"),
]

# Only these capabilities may be granted to normal EVA users.  Administrator
# capabilities stay attached to the system administrator role and never appear
# in the user permission editor.
ADMIN_PERMISSIONS = {"eva.account.manage"}
USER_ASSIGNABLE_PERMISSIONS = {
    code for code, _, _ in PERMISSIONS
    if code not in ADMIN_PERMISSIONS | {"drama.rule.manage", "drama.user.manage"}
}

PATH_PERMISSIONS = (
    ("/api/drama/ui/rules-admin", "drama.access"),
    ("/api/drama/users", "drama.user.manage"),
    ("/api/drama/rules", "drama.access"),
    ("/api/drama/workbench/rule-libraries", "drama.access"),
    ("/api/drama", "drama.access"),
    ("/api/tools/xmp-creative", "tools.xmp-creative"),
    ("/api/tools/data-analysis", "tools.data-analysis"),
    ("/api/tools/subtitle-extract", "tools.subtitle-extract"),
    ("/api/tools/video-review", "tools.video-review"),
    ("/api/tools/video-edit", "tools.video-edit"),
    ("/api/tools/csv-viewer", "tools.csv-viewer"),
    ("/api/tools/feishu", "tools.feishu-scraper"),
    ("/api/tools/bi", "tools.bi-scraper"),
    ("/api/tools/settings", "tools.bi-scraper"),
    ("/api/automation/native-allocation", "automation.native-allocation"),
    ("/api/automation/auto-push", "automation.auto-push"),
    ("/api/automation/promo-highlight", "automation.promo-highlight"),
    ("/api/automation/scheduler", "automation.scheduler"),
    ("/api/assignment", "automation.assignment"),
    ("/api/agent", "agent.platform-agent"),
    ("/api/resources", "resources.read"),
    ("/api/files", "resources.read"),
)

_READY = False
_LOCAL_DEV_USER_ID = -1
_LOCAL_DEV_ADMIN_ID = -2
_LOCAL_DEV_SESSION_PREFIX = "eva_local_dev."
_LOCAL_DEV_SESSIONS: dict[str, tuple[datetime, str]] = {}
_LOCAL_DEV_SESSION_LOCK = threading.Lock()


def _env_enabled(name: str) -> bool:
    return (os.getenv(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def local_dev_user(account_type: str = "user") -> dict[str, Any] | None:
    """Return an explicit, non-MySQL development identity when enabled.

    These accounts are deliberately unavailable in production. They exist so
    a developer can run the local UI and SQLite-backed Drama module while the
    shared LAN MySQL is unreachable.
    """
    if (os.getenv("EVA_ENV", "development") or "development").strip().lower() != "development":
        return None
    if not _env_enabled("EVA_LOCAL_DEV_AUTH"):
        return None
    is_admin = account_type == "admin"
    if account_type not in {"user", "admin"}:
        return None
    prefix = "EVA_LOCAL_DEV_ADMIN" if is_admin else "EVA_LOCAL_DEV"
    username = (os.getenv(f"{prefix}_USERNAME") or "").strip().lower()
    password = os.getenv(f"{prefix}_PASSWORD") or ""
    if not username or len(password) < 12:
        return None
    default_name = "本地测试管理员" if is_admin else "本地开发者"
    display_name = (os.getenv(f"{prefix}_DISPLAY_NAME") or default_name).strip() or default_name
    permissions = sorted(ADMIN_PERMISSIONS if is_admin else USER_ASSIGNABLE_PERMISSIONS)
    return {
        "id": _LOCAL_DEV_ADMIN_ID if is_admin else _LOCAL_DEV_USER_ID,
        "username": username,
        "display_name": display_name,
        "email": "",
        "avatar_text": display_name[0],
        "status": 1,
        "roles": ["admin" if is_admin else "user"],
        "permissions": permissions,
        "capabilities": permissions,
        "is_admin": is_admin,
        "access_level": 2 if is_admin else 1,
        "auth_source": "local_dev",
    }


def local_dev_request_allowed(client_host: str | None, origin: str | None) -> bool:
    """Limit the development identity to a browser/caller on this computer."""
    try:
        if not client_host or not ipaddress.ip_address(client_host).is_loopback:
            return False
    except ValueError:
        return False
    if not origin:
        return True
    try:
        origin_host = urlparse(origin).hostname
        return bool(origin_host and ipaddress.ip_address(origin_host).is_loopback)
    except ValueError:
        return origin_host == "localhost"


def _local_dev_session_user(token: str) -> dict[str, Any] | None:
    if not token.startswith(_LOCAL_DEV_SESSION_PREFIX):
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = datetime.now()
    with _LOCAL_DEV_SESSION_LOCK:
        session = _LOCAL_DEV_SESSIONS.get(digest)
        if session is None:
            return None
        expires_at, account_type = session
        if expires_at <= now:
            _LOCAL_DEV_SESSIONS.pop(digest, None)
            return None
    return local_dev_user(account_type)


def _run_sql_file(cur: Any, path: Path) -> None:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        lines.append(line)
    for statement in (part.strip() for part in "\n".join(lines).split(";")):
        upper = statement.upper()
        if statement and not upper.startswith("USE ") and not upper.startswith("CREATE DATABASE "):
            cur.execute(statement)


def ensure_auth_schema() -> None:
    global _READY
    if _READY:
        return
    with db_conn() as conn:
        with conn.cursor() as cur:
            _run_sql_file(cur, PROJECT_ROOT / "database" / "001_schema.sql")
            _run_sql_file(cur, PROJECT_ROOT / "database" / "015_auth_sessions.sql")
            _run_sql_file(cur, PROJECT_ROOT / "database" / "016_identity_links.sql")
            _run_sql_file(cur, PROJECT_ROOT / "database" / "017_password_recovery.sql")
            cur.execute(
                "SELECT COUNT(*) AS c FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                "AND TABLE_NAME='users' AND COLUMN_NAME='password_change_required'"
            )
            if int((cur.fetchone() or {}).get("c") or 0) == 0:
                cur.execute("ALTER TABLE users ADD COLUMN password_change_required TINYINT NOT NULL DEFAULT 0")
            cur.execute(
                "SELECT COUNT(*) AS c FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                "AND TABLE_NAME='users' AND COLUMN_NAME='access_level'"
            )
            if int((cur.fetchone() or {}).get("c") or 0) == 0:
                cur.execute("ALTER TABLE users ADD COLUMN access_level TINYINT NOT NULL DEFAULT 2 AFTER status")
            cur.executemany(
                "INSERT INTO permissions(code,name,description,category) VALUES(%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE name=VALUES(name),category=VALUES(category)",
                [(code, name, name, category) for code, name, category in PERMISSIONS],
            )
            cur.execute(
                "INSERT INTO roles(code,name,description,is_system,sort_order) VALUES"
                "('admin','EVA 管理员','用户权限管理',1,10),"
                "('user','EVA 用户','按用户单独授权',1,20),"
                "('drama_admin','旧短剧管理员','兼容身份，登录后合并为 EVA 管理员',1,30),"
                "('drama_user','短剧用户','短剧业务访问',1,40) "
                "ON DUPLICATE KEY UPDATE name=VALUES(name),description=VALUES(description)"
            )
            # EVA administrators only manage accounts and permission approvals.
            # Approved drama users manage their own business rule library.
            cur.execute(
                "DELETE rp FROM role_permissions rp JOIN roles r ON r.id=rp.role_id "
                "WHERE r.code IN ('admin','drama_admin')"
            )
            cur.execute(
                "INSERT IGNORE INTO role_permissions(role_id,permission_id) "
                "SELECT r.id,p.id FROM roles r JOIN permissions p "
                "ON p.code='eva.account.manage' "
                "WHERE r.code='admin'"
            )
            cur.execute(
                "INSERT IGNORE INTO role_permissions(role_id,permission_id) "
                "SELECT r.id,p.id FROM roles r JOIN permissions p ON "
                "r.code='drama_user' AND p.code='drama.access'"
            )
            # Existing legacy drama administrators become unified EVA
            # administrators.  This is idempotent and preserves their user id.
            cur.execute(
                "INSERT IGNORE INTO user_roles(user_id,role_id) "
                "SELECT ur.user_id,admin_role.id FROM user_roles ur "
                "JOIN roles legacy_role ON legacy_role.id=ur.role_id AND legacy_role.code='drama_admin' "
                "JOIN roles admin_role ON admin_role.code='admin'"
            )
            cur.execute(
                "DELETE ur FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
                "WHERE r.code='drama_admin'"
            )
            # Remove historical direct administrative grants and retired drama rule grants.
            # Drama rules now follow the approved drama.access module capability.
            cur.execute(
                "DELETE upo FROM user_permission_overrides upo "
                "JOIN permissions p ON p.id=upo.permission_id "
                "WHERE p.code IN ('eva.account.manage','drama.rule.manage','drama.user.manage')"
            )
    _READY = True
    bootstrap_admin()


def validate_username(username: str) -> str:
    value = username.strip().lower()
    if not USERNAME_RE.fullmatch(value):
        raise ValueError("账号需为 3–64 位字母、数字、点、横线或下划线")
    return value


def validate_password(password: str) -> None:
    if len(password) < 12:
        raise ValueError("密码至少需要 12 个字符")
    if len(password) > 128:
        raise ValueError("密码不能超过 128 个字符")
    if password.strip().lower() in COMMON_PASSWORDS:
        raise ValueError("该密码过于常见，请更换更安全的密码")


def validate_display_name(display_name: str) -> str:
    value = display_name.strip()
    if not value or len(value) > 128:
        raise ValueError("显示名不能为空且不能超过 128 个字符")
    return value


def bootstrap_admin() -> None:
    username = os.getenv("EVA_ADMIN_USERNAME", "admin").strip().lower()
    password = os.getenv("EVA_ADMIN_PASSWORD", "")
    if not password:
        return
    validate_password(password)
    email = os.getenv("EVA_ADMIN_EMAIL", "").strip().lower() or "admin@example.com"
    password_hash = PASSWORD_HASH.hash(password)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE username=%s", (username,))
            row = cur.fetchone()
            if row:
                user_id = int(row["id"])
                if os.getenv("EVA_ADMIN_RESET_PASSWORD", "0") == "1":
                    cur.execute("UPDATE users SET password_hash=%s WHERE id=%s", (password_hash, user_id))
                cur.execute("UPDATE users SET status=1,email=IF(email='',%s,email) WHERE id=%s", (email, user_id))
            else:
                cur.execute(
                    "INSERT INTO users(username,password_hash,status,employee_no,real_name,display_name,email,avatar_text) "
                    "VALUES(%s,%s,1,%s,%s,%s,%s,%s)",
                    (username, password_hash, f"ADMIN-{secrets.token_hex(4)}", "系统管理员", "系统管理员", email, "管"),
                )
                user_id = int(cur.lastrowid)
            cur.execute(
                "INSERT IGNORE INTO user_roles(user_id,role_id) SELECT %s,id FROM roles WHERE code='admin'",
                (user_id,),
            )


def _roles_and_permissions(cur: Any, user_id: int) -> tuple[list[str], list[str]]:
    cur.execute("SELECT r.code FROM roles r JOIN user_roles ur ON ur.role_id=r.id WHERE ur.user_id=%s", (user_id,))
    roles = [str(row["code"]) for row in cur.fetchall()]
    cur.execute(
        "SELECT DISTINCT p.code FROM permissions p WHERE ("
        "EXISTS (SELECT 1 FROM role_permissions rp JOIN user_roles ur ON ur.role_id=rp.role_id "
        "WHERE ur.user_id=%s AND rp.permission_id=p.id) OR "
        "EXISTS (SELECT 1 FROM user_permission_overrides a WHERE a.user_id=%s AND a.permission_id=p.id "
        "AND a.effect='allow' AND (a.expires_at IS NULL OR a.expires_at>NOW(3)))) "
        "AND NOT EXISTS (SELECT 1 FROM user_permission_overrides d WHERE d.user_id=%s AND d.permission_id=p.id "
        "AND d.effect='deny' AND (d.expires_at IS NULL OR d.expires_at>NOW(3)))",
        (user_id, user_id, user_id),
    )
    return roles, [str(row["code"]) for row in cur.fetchall()]


def public_user(cur: Any, row: dict[str, Any]) -> dict[str, Any]:
    roles, permissions = _roles_and_permissions(cur, int(row["id"]))
    access_level = int(row.get("access_level") or 2)
    if "admin" not in roles and access_level == 1:
        permissions = sorted(set(permissions) | USER_ASSIGNABLE_PERMISSIONS)
    return {
        "id": int(row["id"]), "username": row["username"], "display_name": row["display_name"],
        "email": row["email"], "avatar_text": row.get("avatar_text") or str(row["display_name"])[0],
        "status": int(row["status"]), "roles": roles, "permissions": permissions,
        "capabilities": permissions,
        "is_admin": "eva.account.manage" in permissions, "access_level": access_level,
        "password_change_required": bool(row.get("password_change_required") or 0),
    }


def register_user(username: str, password: str, display_name: str, email: str) -> dict[str, Any]:
    ensure_auth_schema()
    username = validate_username(username)
    validate_password(password)
    email = email.strip().lower()
    if "@" not in email or len(email) > 255:
        raise ValueError("请输入有效邮箱")
    name = validate_display_name(display_name)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE username=%s OR email=%s", (username, email))
            if cur.fetchone():
                raise ValueError("账号或邮箱已存在")
            cur.execute(
                "INSERT INTO users(username,password_hash,status,employee_no,real_name,display_name,email,avatar_text) "
                "VALUES(%s,%s,1,%s,%s,%s,%s,%s)",
                (username, PASSWORD_HASH.hash(password), f"USER-{secrets.token_hex(6)}", name, name, email, name[0]),
            )
            user_id = int(cur.lastrowid)
            cur.execute("INSERT INTO user_roles(user_id,role_id) SELECT %s,id FROM roles WHERE code='user'", (user_id,))
            cur.execute("SELECT * FROM users WHERE id=%s", (user_id,))
            return public_user(cur, cur.fetchone())


def authenticate(
    username: str,
    password: str,
    expected_role: str | None = None,
    *,
    allow_local_dev: bool = False,
) -> dict[str, Any] | None:
    if allow_local_dev:
        normalized = username.strip().lower()
        identities = [
            (account_type, identity)
            for account_type in ("user", "admin")
            if (identity := local_dev_user(account_type)) is not None
        ]
        matching = [(account_type, identity) for account_type, identity in identities if identity["username"] == normalized]
        if matching:
            wanted = expected_role or "user"
            selected = next((item for item in matching if item[0] == wanted), None)
            if selected is None:
                return None
            account_type, local_user = selected
            password_key = "EVA_LOCAL_DEV_ADMIN_PASSWORD" if account_type == "admin" else "EVA_LOCAL_DEV_PASSWORD"
            configured_password = os.getenv(password_key) or ""
            if not secrets.compare_digest(password, configured_password):
                return None
            if bool(local_user["is_admin"]) != (expected_role == "admin"):
                return None
            return local_user
    ensure_auth_schema()
    legacy_username = username.strip()
    username = legacy_username.lower()
    now = datetime.now()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT failed_count,locked_until FROM auth_login_state WHERE username=%s", (username,))
            state = cur.fetchone()
            if state and state.get("locked_until") and state["locked_until"] > now:
                return None
            cur.execute("SELECT * FROM users WHERE username=%s AND deleted_at IS NULL", (username,))
            row = cur.fetchone()
            try:
                password_valid = bool(row and PASSWORD_HASH.verify(password, row["password_hash"]))
            except Exception:
                password_valid = False
            credentials_valid = bool(row and int(row["status"]) == 1 and password_valid)
            user = public_user(cur, row) if credentials_valid else None
            if user:
                wants_admin = expected_role == "admin"
                if bool(user["is_admin"]) != wants_admin:
                    user = None
            elif not credentials_valid:
                from backend.plugins.drama_platform.identity import authenticate_legacy_and_link
                # Legacy short-drama usernames are case-sensitive. Keep the
                # submitted spelling for the adapter while EVA's native
                # account lookup and lockout key remain normalized.
                legacy_user = authenticate_legacy_and_link(cur, legacy_username, password)
                if legacy_user and bool(legacy_user["is_admin"]) == (expected_role == "admin"):
                    user = legacy_user
            valid = user is not None
            if not valid:
                failed = int((state or {}).get("failed_count") or 0) + 1
                locked = now + timedelta(minutes=15) if failed >= 5 else None
                cur.execute(
                    "INSERT INTO auth_login_state(username,failed_count,locked_until) VALUES(%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE failed_count=VALUES(failed_count),locked_until=VALUES(locked_until)",
                    (username, failed, locked),
                )
                return None
            cur.execute("DELETE FROM auth_login_state WHERE username=%s", (username,))
            cur.execute("UPDATE users SET last_login_at=NOW(3) WHERE id=%s", (user["id"],))
            return user


def create_session(user_id: int, user_agent: str | None, ip: str | None) -> str:
    token = secrets.token_urlsafe(48)
    hours = max(1, min(int(os.getenv("EVA_SESSION_HOURS", "12")), 168))
    local_account_type = {
        _LOCAL_DEV_USER_ID: "user",
        _LOCAL_DEV_ADMIN_ID: "admin",
    }.get(user_id)
    if local_account_type:
        token = f"{_LOCAL_DEV_SESSION_PREFIX}{token}"
        digest = hashlib.sha256(token.encode()).hexdigest()
        with _LOCAL_DEV_SESSION_LOCK:
            _LOCAL_DEV_SESSIONS[digest] = (datetime.now() + timedelta(hours=hours), local_account_type)
        return token
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO auth_sessions(user_id,token_hash,expires_at,user_agent,ip_address) "
                "VALUES(%s,%s,%s,%s,%s)",
                (user_id, hashlib.sha256(token.encode()).hexdigest(), datetime.now() + timedelta(hours=hours), (user_agent or "")[:512], ip),
            )
    return token


def user_from_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    if token.startswith(_LOCAL_DEV_SESSION_PREFIX):
        return _local_dev_session_user(token)
    ensure_auth_schema()
    digest = hashlib.sha256(token.encode()).hexdigest()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT u.* FROM auth_sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.token_hash=%s AND s.revoked_at IS NULL AND s.expires_at>NOW(3) "
                "AND u.status=1 AND u.deleted_at IS NULL", (digest,),
            )
            row = cur.fetchone()
            if not row:
                return None
            cur.execute("UPDATE auth_sessions SET last_seen_at=NOW(3) WHERE token_hash=%s", (digest,))
            return public_user(cur, row)


def revoke_session(token: str | None) -> None:
    if not token:
        return
    if token.startswith(_LOCAL_DEV_SESSION_PREFIX):
        digest = hashlib.sha256(token.encode()).hexdigest()
        with _LOCAL_DEV_SESSION_LOCK:
            _LOCAL_DEV_SESSIONS.pop(digest, None)
        return
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE auth_sessions SET revoked_at=NOW(3) WHERE token_hash=%s", (hashlib.sha256(token.encode()).hexdigest(),))


def update_profile(user_id: int, display_name: str) -> dict[str, Any]:
    name = validate_display_name(display_name)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE id=%s AND deleted_at IS NULL", (user_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("用户不存在")
            old_name = str(row["display_name"])
            cur.execute(
                "UPDATE users SET display_name=%s,avatar_text=%s WHERE id=%s",
                (name, name[0], user_id),
            )
            cur.execute(
                "INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) "
                "VALUES(%s,%s,'profile.update',%s)",
                (user_id, user_id, json.dumps({"old_display_name": old_name, "display_name": name}, ensure_ascii=False)),
            )
            cur.execute("SELECT * FROM users WHERE id=%s", (user_id,))
            return public_user(cur, cur.fetchone())


def change_password(user_id: int, current_password: str, new_password: str) -> None:
    validate_password(new_password)
    if current_password == new_password:
        raise ValueError("新密码不能与当前密码相同")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT password_hash FROM users WHERE id=%s AND deleted_at IS NULL", (user_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("用户不存在")
            try:
                valid = PASSWORD_HASH.verify(current_password, row["password_hash"])
            except Exception:
                valid = False
            if not valid:
                raise ValueError("当前密码不正确")
            cur.execute("UPDATE users SET password_hash=%s,password_change_required=0 WHERE id=%s", (PASSWORD_HASH.hash(new_password), user_id))
            cur.execute("UPDATE auth_sessions SET revoked_at=NOW(3) WHERE user_id=%s AND revoked_at IS NULL", (user_id,))
            cur.execute(
                "INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) "
                "VALUES(%s,%s,'password.change',%s)",
                (user_id, user_id, json.dumps({"all_sessions_revoked": True})),
            )


def admin_reset_password(actor_id: int, user_id: int, new_password: str) -> None:
    """Administrative recovery for ordinary users only; never reveal stored hashes."""
    validate_password(new_password)
    if actor_id == user_id:
        raise ValueError("请通过个人中心修改自己的密码")
    ensure_auth_schema()
    with db_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
            "WHERE ur.user_id=%s AND r.code='admin' LIMIT 1", (actor_id,),
        )
        if not cur.fetchone():
            raise PermissionError("仅系统管理员可重置密码")
        cur.execute("SELECT id FROM users WHERE id=%s AND deleted_at IS NULL", (user_id,))
        if not cur.fetchone():
            raise LookupError("用户不存在")
        cur.execute(
            "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
            "WHERE ur.user_id=%s AND r.code='admin' LIMIT 1", (user_id,),
        )
        if cur.fetchone():
            raise ValueError("不能通过用户管理修改管理员密码")
        cur.execute("UPDATE users SET password_hash=%s,password_change_required=1 WHERE id=%s",
                    (PASSWORD_HASH.hash(new_password), user_id))
        cur.execute("UPDATE auth_sessions SET revoked_at=NOW(3) WHERE user_id=%s AND revoked_at IS NULL", (user_id,))
        cur.execute(
            "DELETE r FROM auth_password_reset_requests r WHERE r.user_id=%s", (user_id,),
        )
        cur.execute(
            "INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) "
            "VALUES(%s,%s,'password.admin_reset',%s)",
            (actor_id, user_id, json.dumps({"all_sessions_revoked": True, "change_required": True})),
        )


def required_permission(path: str) -> str | None:
    # Both the normal workbench and the administrator rule editor use the
    # compatibility runtime's shared static assets and session projection.
    # Page/data endpoints remain capability-gated separately.
    if path.startswith("/api/drama/ui/static/") or path.startswith("/api/drama/auth/"):
        return None
    for prefix, permission in PATH_PERMISSIONS:
        if path.startswith(prefix):
            return permission
    return None


def list_users() -> list[dict[str, Any]]:
    ensure_auth_schema()
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE deleted_at IS NULL ORDER BY created_at DESC")
            return [public_user(cur, row) for row in cur.fetchall()]


def set_user_access(actor_id: int, user_id: int, status: int, permissions: list[str], access_level: int = 2) -> dict[str, Any]:
    allowed = USER_ASSIGNABLE_PERMISSIONS
    level = 1 if access_level == 1 else 2
    selected = [] if level == 1 else sorted(set(permissions) & allowed)
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM users WHERE id=%s AND deleted_at IS NULL", (user_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("用户不存在")
            roles, _ = _roles_and_permissions(cur, user_id)
            if "admin" in roles:
                raise ValueError("不能通过此界面修改管理员权限")
            cur.execute("UPDATE users SET status=%s,access_level=%s WHERE id=%s", (1 if status else 0, level, user_id))
            cur.execute("DELETE FROM user_permission_overrides WHERE user_id=%s", (user_id,))
            if selected:
                cur.execute("SELECT id,code FROM permissions WHERE code IN (%s)" % ",".join(["%s"] * len(selected)), selected)
                ids = [(user_id, int(p["id"]), "allow", actor_id) for p in cur.fetchall()]
                cur.executemany("INSERT INTO user_permission_overrides(user_id,permission_id,effect,granted_by) VALUES(%s,%s,%s,%s)", ids)
            cur.execute("INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) VALUES(%s,%s,'permissions.update',%s)", (actor_id, user_id, json.dumps({"status": status, "access_level": level, "permissions": selected}, ensure_ascii=False)))
            cur.execute("SELECT * FROM users WHERE id=%s", (user_id,))
            return public_user(cur, cur.fetchone())


def permission_catalog() -> list[dict[str, str]]:
    return [
        {"code": code, "name": name, "category": category}
        for code, name, category in PERMISSIONS
        if code in USER_ASSIGNABLE_PERMISSIONS
    ]


def create_permission_request(user: dict[str, Any], permission_code: str, reason: str) -> dict[str, Any]:
    valid = USER_ASSIGNABLE_PERMISSIONS
    if permission_code not in valid:
        raise ValueError("权限不存在或不可申请")
    if user["is_admin"] or permission_code in user["permissions"]:
        raise ValueError("当前账号已经拥有该权限")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM auth_permission_requests WHERE user_id=%s AND permission_code=%s AND status='pending'", (user["id"], permission_code))
            if cur.fetchone():
                raise ValueError("该权限已有待处理申请")
            cur.execute("INSERT INTO auth_permission_requests(user_id,permission_code,reason) VALUES(%s,%s,%s)", (user["id"], permission_code, reason.strip()[:500] or None))
            return {"id": int(cur.lastrowid), "permission_code": permission_code, "status": "pending", "reason": reason.strip()[:500]}


def list_permission_requests(user: dict[str, Any]) -> list[dict[str, Any]]:
    with db_conn() as conn:
        with conn.cursor() as cur:
            sql = (
                "SELECT pr.id,pr.user_id,pr.permission_code,pr.reason,pr.status,pr.created_at,pr.reviewed_at,"
                "u.username,u.display_name FROM auth_permission_requests pr JOIN users u ON u.id=pr.user_id"
            )
            params: tuple[Any, ...] = ()
            if not user["is_admin"]:
                sql += " WHERE pr.user_id=%s"
                params = (user["id"],)
            sql += " ORDER BY (pr.status='pending') DESC,pr.created_at DESC"
            cur.execute(sql, params)
            names = {code: (name, category) for code, name, category in PERMISSIONS}
            items = []
            for raw in cur.fetchall():
                item = dict(raw)
                name, category = names.get(str(item["permission_code"]), ("未知功能", "other"))
                item["permission_name"] = name
                item["permission_category"] = category
                items.append(item)
            return items


def review_permission_request(actor_id: int, request_id: int, decision: str) -> dict[str, Any]:
    if decision not in {"approved", "rejected"}:
        raise ValueError("审批结果仅支持 approved 或 rejected")
    with db_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM auth_permission_requests WHERE id=%s FOR UPDATE", (request_id,))
            row = cur.fetchone()
            if not row:
                raise LookupError("权限申请不存在")
            if row["status"] != "pending":
                raise ValueError("该申请已经处理")
            if decision == "approved":
                if str(row["permission_code"]) not in USER_ASSIGNABLE_PERMISSIONS:
                    raise ValueError("该权限不能授予普通用户")
                cur.execute("SELECT id FROM permissions WHERE code=%s", (row["permission_code"],))
                permission = cur.fetchone()
                if not permission:
                    raise ValueError("权限配置不存在")
                cur.execute(
                    "INSERT INTO user_permission_overrides(user_id,permission_id,effect,granted_by) VALUES(%s,%s,'allow',%s) "
                    "ON DUPLICATE KEY UPDATE effect='allow',granted_by=VALUES(granted_by),expires_at=NULL",
                    (row["user_id"], permission["id"], actor_id),
                )
            cur.execute("UPDATE auth_permission_requests SET status=%s,reviewed_by=%s,reviewed_at=NOW(3) WHERE id=%s", (decision, actor_id, request_id))
            cur.execute("INSERT INTO auth_audit_logs(actor_user_id,target_user_id,action,detail_json) VALUES(%s,%s,'permission_request.review',%s)", (actor_id, row["user_id"], json.dumps({"request_id": request_id, "permission": row["permission_code"], "decision": decision}, ensure_ascii=False)))
            return {"id": request_id, "status": decision, "user_id": int(row["user_id"]), "permission_code": row["permission_code"]}
