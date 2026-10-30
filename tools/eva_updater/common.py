from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path, PurePosixPath

from . import UPDATER_VERSION


class UpdateError(RuntimeError):
    """Safe, user-facing failure; never wrap raw subprocess/DB output."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def object_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise UpdateError(f'无法读取有效清单：{path.name}') from exc


def write_json(path: Path, value, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.eva-write-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def sync_dir(path: Path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def relative_path(name: str) -> str:
    if not isinstance(name, str) or not name or '\\' in name or '\x00' in name:
        raise UpdateError('非法文件路径')
    p = PurePosixPath(name)
    if p.is_absolute() or any(s in ('', '.', '..') for s in name.split('/')) or ':' in name:
        raise UpdateError('非法文件路径')
    return name


def safe_path(root: Path, name: str) -> Path:
    relative_path(name)
    path = root / name
    for item in (path, *path.parents):
        if item == root.parent:
            break
        if item.is_symlink():
            raise UpdateError(f'目标路径含符号链接，拒绝写入：{name}')
    if not path.resolve().is_relative_to(root.resolve()):
        raise UpdateError('文件路径越界')
    return path


PROTECTED_PARTS = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', '.pytest_cache',
                   '.eva-updater', 'data', 'uploads', 'reports', 'outputs', 'logs', 'dist',
                   '.vite', '.DS_Store', 'tests', '.mypy_cache', '.ruff_cache'}
PROTECTED_NAMES = {'.env', '.env.lan', 'client.env', 'config.yaml', 'local_settings.json'}
BANNED_SUFFIXES = {'.pyc', '.pyo', '.log', '.pid', '.db', '.sqlite', '.sqlite3', '.xlsx',
                   '.xls', '.csv', '.mp4', '.mov', '.mkv', '.key', '.pem', '.zip', '.tsbuildinfo'}


def protected(name: str) -> bool:
    p = PurePosixPath(name)
    parts = [part.casefold() for part in p.parts]
    filename = p.name.casefold()
    return (any(part in {v.casefold() for v in PROTECTED_PARTS} for part in parts)
            or (parts and parts[0] == 'config') or filename in PROTECTED_NAMES
            or (filename.startswith('.env.') and filename != '.env.example')
            or p.suffix.lower() in BANNED_SUFFIXES or filename.endswith('.local')
            or 'credentials' in filename or '.bak' in filename)


def version_tuple(value: str):
    if not re.fullmatch(r'\d+(?:\.\d+){1,4}', value):
        raise UpdateError('版本必须是数字点分格式，例如 2026.10.12.1')
    return tuple(int(x) for x in value.split('.'))


def compatible(manifest, system: str, architecture: str):
    arch = {'aarch64': 'arm64', 'AMD64': 'x86_64'}.get(architecture, architecture)
    if system.lower() != manifest['platform'] or arch not in manifest['architectures']:
        raise UpdateError('此发布包只支持 macOS Apple Silicon / Intel')
    if version_tuple(UPDATER_VERSION) < version_tuple(manifest['minimum_updater_version']):
        raise UpdateError('请使用新版本升级助手')


def regular_file(path: Path):
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        raise UpdateError(f'发布来源不是普通文件：{path.name}')
