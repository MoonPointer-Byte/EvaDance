"""Per-backend, per-device video-review report export folder.

Never written to the company MySQL settings table. Reports remain in EVA's
internal archival directory; optional copies go into the chosen YYYY-MM-DD
folder. A missing external disk must not destroy the archive.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from backend.services.module_settings import module_data_dir

_config_lock = threading.RLock()
_OUTPUT_FILE = "report-output.json"


def config_path() -> Path:
    return module_data_dir("tools", "video-review", "config") / _OUTPUT_FILE


def get_output_config() -> dict:
    path = config_path()
    try:
        row = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, TypeError):
        row = {}
    target = str(row.get("directory") or "").strip()
    folder = Path(target) if target else None
    return {
        "ok": True,
        "directory": target,
        "configured": bool(target),
        "available": bool(folder and folder.is_dir() and os.access(folder, os.W_OK)),
        "date_folder": datetime.now().strftime("%Y-%m-%d"),
        "scope": "this_backend_only",
    }


def validate_output_folder(directory: str) -> Path:
    text = str(directory or "").strip()
    if not text or "\x00" in text:
        raise ValueError("请先选择一个报告输出文件夹")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("请选择本机的绝对目录，不支持相对路径")
    path = path.resolve(strict=True)
    if not path.is_dir() or path == Path("/"):
        raise ValueError("请选择有效文件夹，不能使用磁盘根目录")
    if not os.access(path, os.W_OK | os.X_OK):
        raise ValueError("此文件夹不可写，请选择其他位置")
    return path


def save_output_folder(directory: str) -> dict:
    folder = validate_output_folder(directory)
    target = config_path()
    with _config_lock:
        # Write atomically: settings never point to a half-written path.
        fd, temporary = tempfile.mkstemp(prefix=".output-", suffix=".json", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"directory": str(folder)}, handle, ensure_ascii=False, indent=2)
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return get_output_config()


def choose_output_folder_macos() -> dict:
    if sys.platform != "darwin":
        raise RuntimeError("系统文件夹选择器目前仅适用于 macOS EVA 后端")
    script = (
        'POSIX path of (choose folder with prompt "选择 EVA 审核报告输出文件夹")'
    )
    try:
        res = subprocess.run(["osascript", "-e", script], text=True,
                             capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError("系统文件夹选择窗口超时，请在本机桌面检查弹窗")
    if res.returncode:
        if "-128" in res.stderr or "User canceled" in res.stderr:
            return {"ok": True, "cancelled": True}
        raise RuntimeError("无法打开系统文件夹选择窗口，请确认 EVA 后端在当前 Mac 登录桌面运行")
    chosen = validate_output_folder(res.stdout.strip())
    return {"ok": True, "cancelled": False, "directory": str(chosen)}


def copy_to_custom_folder(source: Path, *, day: str | None = None) -> str | None:
    """Mirror an already-persisted XLSX. Never move/delete the canonical report."""
    target = get_output_config()["directory"]
    if not target:
        return None
    root = Path(target)
    if not root.is_dir() or not os.access(root, os.W_OK):
        raise OSError("指定报告目录已断开或不可写，EVA 内部原件仍保留")
    label = day or datetime.now().strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", label):
        raise ValueError("无效的日期子文件夹")
    dest_dir = root / label
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / source.name
    if dest.resolve() == source.resolve():
        return str(dest)
    # Identical files can be retried without writing duplicates.
    if dest.exists():
        if dest.is_file() and dest.stat().st_size == source.stat().st_size:
            import hashlib
            def digest(p: Path) -> str:
                h = hashlib.sha256()
                with p.open("rb") as inp:
                    for block in iter(lambda: inp.read(1024 * 1024), b""):
                        h.update(block)
                return h.hexdigest()
            if digest(source) == digest(dest):
                return str(dest)
        idx = 2
        while True:
            candidate = dest.with_name(f"{dest.stem}_{idx}{dest.suffix}")
            if not candidate.exists():
                dest = candidate
                break
            idx += 1
    shutil.copy2(source, dest)
    return str(dest)
