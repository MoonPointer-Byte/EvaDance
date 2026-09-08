"""从本机 Google Chrome 读取指定站点的 Cookie（仅 macOS）。

用于把浏览器里已登录的 Satori `session` 导入到工具配置，避免反复手工复制。
后端须与 Chrome 跑在同一台 Mac 上；首次读取可能弹出钥匙串授权。

Chrome 在 macOS 上使用 Keychain + AES-128-CBC（前缀 v10）；
Cookies DB meta.version >= 24（Chrome 130+）时，明文前另有 32 字节域名 SHA256。
"""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import tempfile
from hashlib import pbkdf2_hmac
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

CHROME_ROOT = Path.home() / "Library/Application Support/Google/Chrome"


def host_from_base_url(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").strip().lower()
    if not host:
        raise RuntimeError(f"无法从 URL 解析域名: {base_url!r}")
    return host


def _chrome_profiles() -> list[Path]:
    if not CHROME_ROOT.is_dir():
        return []
    profiles: list[Path] = []
    default = CHROME_ROOT / "Default"
    if (default / "Cookies").is_file():
        profiles.append(default)
    for p in sorted(CHROME_ROOT.glob("Profile *")):
        if (p / "Cookies").is_file():
            profiles.append(p)
    return profiles


def _chrome_safe_storage_key() -> bytes:
    try:
        password = subprocess.check_output(
            [
                "security",
                "find-generic-password",
                "-w",
                "-s",
                "Chrome Safe Storage",
                "-a",
                "Chrome",
            ],
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            "无法读取 Chrome 钥匙串（Chrome Safe Storage）。"
            "请在弹窗中允许终端/Python 访问，或在「钥匙串访问」中授权后重试。"
        ) from exc
    return pbkdf2_hmac("sha1", password.strip(), b"saltysalt", 1003, dklen=16)


def _copy_cookies_db(src: Path, dst: Path) -> None:
    """用 SQLite backup 合并 WAL，避免拷贝到半截库。"""
    src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        dst_conn = sqlite3.connect(dst)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def _db_schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if not row:
            return 0
        ver = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        return int(ver[0]) if ver else 0
    except (sqlite3.Error, TypeError, ValueError):
        return 0


def _decrypt_chrome_value(encrypted: bytes, key: bytes, *, db_version: int = 0) -> str:
    if not encrypted:
        return ""
    if not (encrypted.startswith(b"v10") or encrypted.startswith(b"v11")):
        raise RuntimeError("不支持的 Chrome Cookie 加密格式（非 v10/v11）")

    body = encrypted[3:]
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as exc:
        raise RuntimeError("缺少 cryptography 依赖，请 pip install cryptography") from exc

    # macOS Chrome：AES-128-CBC，IV 为 16 个空格（不是 AES-GCM）
    decryptor = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    plain = decryptor.update(body) + decryptor.finalize()
    if not plain:
        return ""
    pad = plain[-1]
    if isinstance(pad, int) and 1 <= pad <= 16 and plain.endswith(bytes([pad]) * pad):
        plain = plain[:-pad]

    # Chrome 130+ / schema >= 24：明文前缀 32 字节 domain sha256
    if db_version >= 24 and len(plain) > 32:
        plain = plain[32:]

    return plain.decode("utf-8", errors="replace")


def _host_candidates(host: str) -> list[str]:
    host = host.lower().lstrip(".")
    parts = host.split(".")
    cands = [host, f".{host}"]
    if len(parts) >= 2:
        root = ".".join(parts[-2:])
        cands.extend([root, f".{root}"])
    seen: set[str] = set()
    out: list[str] = []
    for h in cands:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def read_chrome_cookie(
    *,
    host: str,
    name: str = "session",
) -> str | None:
    """从本机 Chrome 各 Profile 读取 cookie；找不到返回 None。"""
    profiles = _chrome_profiles()
    if not profiles:
        raise RuntimeError(
            f"未找到本机 Chrome Cookie 库（期望路径: {CHROME_ROOT}）。"
            "请确认已安装 Google Chrome，且后端跑在同一台 Mac 上。"
        )

    key = _chrome_safe_storage_key()
    hosts = _host_candidates(host)
    decrypt_errors: list[str] = []

    for profile in profiles:
        db_src = profile / "Cookies"
        with tempfile.TemporaryDirectory(prefix="chrome-cookies-") as tmp:
            db_copy = Path(tmp) / "Cookies"
            try:
                _copy_cookies_db(db_src, db_copy)
            except OSError as exc:
                logger.warning("复制 Chrome Cookies 失败 (%s): %s", profile.name, exc)
                continue

            try:
                conn = sqlite3.connect(f"file:{db_copy}?mode=ro", uri=True)
            except sqlite3.Error as exc:
                logger.warning("打开 Cookies DB 失败 (%s): %s", profile.name, exc)
                continue
            try:
                db_version = _db_schema_version(conn)
                placeholders = ",".join("?" for _ in hosts)
                rows = conn.execute(
                    f"""
                    SELECT host_key, name, encrypted_value, value
                    FROM cookies
                    WHERE name = ?
                      AND (
                        host_key IN ({placeholders})
                        OR host_key LIKE ?
                      )
                    ORDER BY LENGTH(host_key) DESC, last_update_utc DESC
                    """,
                    (name, *hosts, f"%{host.split('.', 1)[-1]}%"),
                ).fetchall()
            except sqlite3.Error as exc:
                logger.warning("查询 Cookies 失败 (%s): %s", profile.name, exc)
                conn.close()
                continue
            conn.close()

            for host_key, _name, enc, plain in rows:
                raw = plain if isinstance(plain, str) and plain else ""
                if not raw and isinstance(enc, (bytes, memoryview)):
                    try:
                        raw = _decrypt_chrome_value(bytes(enc), key, db_version=db_version)
                    except Exception as exc:  # noqa: BLE001
                        msg = f"{profile.name}/{host_key}: {exc}"
                        decrypt_errors.append(msg)
                        logger.warning("解密 Cookie 失败 (%s)", msg)
                        continue
                raw = (raw or "").strip()
                if raw:
                    logger.info(
                        "已从 Chrome Profile「%s」读取 %s@%s",
                        profile.name,
                        name,
                        host_key,
                    )
                    return raw

    if decrypt_errors:
        raise RuntimeError(
            "Chrome 中找到了 session Cookie，但解密失败。"
            "请确认已允许本程序访问「Chrome Safe Storage」钥匙串后重试。"
            f" 详情: {decrypt_errors[0]}"
        )
    return None


def read_satori_session_from_chrome(base_url: str) -> str:
    """读取 Satori session；找不到或失败时抛错。"""
    host = host_from_base_url(base_url)
    cookie = read_chrome_cookie(host=host, name="session")
    if not cookie:
        raise RuntimeError(
            f"Chrome 中未找到 {host} 的 session Cookie。"
            "请先在 Chrome 打开并登录该 BI 站点，再重试导入。"
        )
    return cookie
