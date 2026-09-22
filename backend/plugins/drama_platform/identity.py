from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from pathlib import Path
from typing import Any

from backend.auth import service
from backend.paths import PROJECT_ROOT
from backend.plugins.drama_platform.runtime import prepare_runtime


def legacy_auth_db_path() -> Path:
    explicit = os.getenv("DRAMA_AUTH_DB_PATH") or os.getenv("WORKBENCH_AUTH_DB_PATH")
    if explicit:
        return Path(explicit).expanduser()
    data_root = os.getenv("DRAMA_DATA_ROOT")
    if data_root:
        return Path(data_root).expanduser() / "auth" / "users.db"
    return PROJECT_ROOT / "data" / "drama" / "auth" / "users.db"


def authenticate_legacy_and_link(cur: Any, username: str, password: str) -> dict[str, Any] | None:
    """Verify the original PBKDF2 hash, then return an EVA session identity.

    No legacy password hash is copied or rewritten. Username/ID collisions are
    avoided with a namespaced EVA username and a durable identity-link row.
    """
    db_path = legacy_auth_db_path()
    if not db_path.is_file():
        return None
    prepare_runtime()
    from web.backend.auth import AuthStore

    try:
        legacy_user = AuthStore(db_path).authenticate(username, password)
    except (OSError, ValueError):
        return None
    if not legacy_user:
        return None

    subject = str(legacy_user["username"])
    cur.execute(
        "SELECT user_id FROM auth_identity_links WHERE source='drama' AND subject=%s",
        (subject,),
    )
    link = cur.fetchone()
    if link:
        user_id = int(link["user_id"])
    else:
        user_id = _create_linked_user(cur, subject, str(legacy_user.get("role") or "user"))

    _sync_drama_role(cur, user_id, str(legacy_user.get("role") or "user"))
    cur.execute("SELECT * FROM users WHERE id=%s AND deleted_at IS NULL", (user_id,))
    row = cur.fetchone()
    if not row or int(row.get("status") or 0) != 1:
        return None
    return service.public_user(cur, row)


def _create_linked_user(cur: Any, subject: str, legacy_role: str) -> int:
    canonical, suffix = _canonical_identity_username(subject)
    email = f"{suffix}@legacy.drama.invalid"
    cur.execute("SELECT id FROM users WHERE username=%s OR email=%s", (canonical, email))
    while cur.fetchone():
        collision = secrets.token_hex(3)
        canonical = f"{canonical[:57]}_{collision}"[:64]
        email = f"{suffix}.{collision}@legacy.drama.invalid"
        cur.execute("SELECT id FROM users WHERE username=%s OR email=%s", (canonical, email))
    cur.execute(
        "INSERT INTO users(username,password_hash,status,employee_no,real_name,display_name,email,avatar_text) "
        "VALUES(%s,%s,1,%s,%s,%s,%s,%s)",
        (
            canonical,
            service.PASSWORD_HASH.hash(secrets.token_urlsafe(48)),
            f"DRAMA-{suffix.upper()}-{secrets.token_hex(2).upper()}",
            subject,
            subject,
            email,
            subject[:1] or "剧",
        ),
    )
    user_id = int(cur.lastrowid)
    cur.execute(
        "INSERT INTO auth_identity_links(source,subject,user_id,metadata_json) VALUES('drama',%s,%s,%s)",
        (subject, user_id, json.dumps({"legacy_role": legacy_role}, ensure_ascii=False)),
    )
    return user_id


def _canonical_identity_username(subject: str) -> tuple[str, str]:
    slug = re.sub(r"[^a-z0-9_.-]+", "-", subject.lower()).strip("-._") or "user"
    suffix = hashlib.sha256(subject.encode("utf-8")).hexdigest()[:10]
    return f"drama__{slug[:44]}_{suffix}"[:64], suffix


def _sync_drama_role(cur: Any, user_id: int, legacy_role: str) -> None:
    # Legacy short-drama administrators are now the same control-plane
    # identity as EVA administrators.  Normal legacy users retain only access
    # to the short-drama business module.
    role_code = "admin" if legacy_role == "admin" else "drama_user"
    cur.execute(
        "DELETE ur FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
        "WHERE ur.user_id=%s AND r.code IN ('admin','drama_admin','drama_user')",
        (user_id,),
    )
    cur.execute(
        "INSERT INTO user_roles(user_id,role_id) SELECT %s,id FROM roles WHERE code=%s",
        (user_id, role_code),
    )
