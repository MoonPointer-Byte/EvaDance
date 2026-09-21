from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal


Role = Literal["admin", "user"]
PASSWORD_ALGORITHM = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 220_000
BOOTSTRAP_ADMIN_USERNAME = "LW"
BOOTSTRAP_ADMIN_PASSWORD = "123456"


@dataclass(frozen=True)
class AuthUser:
    id: int
    username: str
    role: Role
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "role": self.role,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class AuthStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        if os.getenv("DRAMA_DISABLE_LEGACY_BOOTSTRAP", "0").strip().lower() not in {"1", "true", "yes", "on"}:
            self._bootstrap_default_admin()

    def list_users(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "select id, username, role, created_at, updated_at from users order by id"
            ).fetchall()
        return [_row_to_user(row).to_dict() for row in rows]

    def get_user(self, username: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "select id, username, role, created_at, updated_at from users where username = ?",
                (_clean_username(username),),
            ).fetchone()
        return _row_to_user(row).to_dict() if row else None

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        clean_username = _clean_username(username)
        with self._connect() as conn:
            row = conn.execute(
                "select id, username, password_hash, role, created_at, updated_at from users where username = ?",
                (clean_username,),
            ).fetchone()
        if not row or not _verify_password(password, str(row["password_hash"])):
            return None
        return _row_to_user(row).to_dict()

    def create_user(self, *, username: str, password: str, role: str = "user") -> dict[str, Any]:
        clean_username = _clean_username(username)
        clean_role = _clean_role(role)
        _validate_password(password)
        now = _utc_now()
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    insert into users (username, password_hash, role, created_at, updated_at)
                    values (?, ?, ?, ?, ?)
                    """,
                    (clean_username, _hash_password(password), clean_role, now, now),
                )
                user_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ValueError("User already exists") from exc
        return {
            "id": user_id,
            "username": clean_username,
            "role": clean_role,
            "created_at": now,
            "updated_at": now,
        }

    def update_password(self, *, username: str, password: str) -> dict[str, Any]:
        clean_username = _clean_username(username)
        _validate_password(password)
        now = _utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                "update users set password_hash = ?, updated_at = ? where username = ?",
                (_hash_password(password), now, clean_username),
            )
            if cursor.rowcount == 0:
                raise ValueError("User not found")
        user = self.get_user(clean_username)
        if user is None:
            raise ValueError("User not found")
        return user

    def delete_user(self, *, username: str, actor_username: str) -> dict[str, Any]:
        clean_username = _clean_username(username)
        actor = _clean_username(actor_username)
        if clean_username == actor:
            raise ValueError("Cannot delete current user")
        target = self.get_user(clean_username)
        if target is None:
            raise ValueError("User not found")
        if target["role"] == "admin" and self._admin_count() <= 1:
            raise ValueError("Cannot delete last admin")
        with self._connect() as conn:
            conn.execute("delete from users where username = ?", (clean_username,))
        return {"username": clean_username, "deleted": True}

    def password_hash_for_test(self, username: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "select password_hash from users where username = ?",
                (_clean_username(username),),
            ).fetchone()
        return str(row["password_hash"]) if row else None

    def _admin_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("select count(*) as count from users where role = 'admin'").fetchone()
        return int(row["count"] or 0)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.execute("PRAGMA busy_timeout=15000")
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                create table if not exists users (
                  id integer primary key autoincrement,
                  username text not null unique,
                  password_hash text not null,
                  role text not null check (role in ('admin', 'user')),
                  created_at text not null,
                  updated_at text not null
                )
                """
            )
            conn.execute("create index if not exists idx_users_username on users(username)")

    def _bootstrap_default_admin(self) -> None:
        with self._connect() as conn:
            row = conn.execute("select count(*) as count from users").fetchone()
        if int(row["count"] or 0) == 0:
            self.create_user(
                username=BOOTSTRAP_ADMIN_USERNAME,
                password=BOOTSTRAP_ADMIN_PASSWORD,
                role="admin",
            )


def _row_to_user(row: sqlite3.Row) -> AuthUser:
    return AuthUser(
        id=int(row["id"]),
        username=str(row["username"]),
        role=_clean_role(str(row["role"])),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _clean_username(username: str) -> str:
    clean = str(username or "").strip()
    if not clean:
        raise ValueError("Username cannot be empty")
    if len(clean) > 64:
        raise ValueError("Username is too long")
    if "/" in clean or "\\" in clean or "|" in clean:
        raise ValueError("Invalid username")
    return clean


def _clean_role(role: str) -> Role:
    clean = str(role or "user").strip()
    if clean not in {"admin", "user"}:
        raise ValueError("Invalid user role")
    return clean  # type: ignore[return-value]


def _validate_password(password: str) -> None:
    if len(str(password or "")) < 6:
        raise ValueError("Password must be at least 6 characters")


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"{PASSWORD_ALGORITHM}${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, raw_iterations, raw_salt, raw_digest = stored_hash.split("$", 3)
        iterations = int(raw_iterations)
        salt = bytes.fromhex(raw_salt)
        expected = bytes.fromhex(raw_digest)
    except (TypeError, ValueError):
        return False
    if algorithm != PASSWORD_ALGORITHM:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
