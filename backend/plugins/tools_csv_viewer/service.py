"""CSV 在线预览：上传 / 选本地 data 文件 → 表头 + 行预览。"""

from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.db import ensure_schema, execute, fetchone
from backend.paths import PROJECT_ROOT
from backend.services.module_settings import module_data_dir, write_json

logger = logging.getLogger(__name__)

DEFAULT_MAX_ROWS = 200
DEFAULT_ENCODING = "utf-8-sig"
_DATA_ROOT = PROJECT_ROOT / "data"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ensure_tables() -> None:
    ensure_schema()
    execute(
        """
        CREATE TABLE IF NOT EXISTS cv_settings (
          id TINYINT NOT NULL PRIMARY KEY,
          max_preview_rows INT NOT NULL DEFAULT 200,
          default_encoding VARCHAR(32) NOT NULL DEFAULT 'utf-8-sig',
          updated_at DATETIME NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    row = fetchone("SELECT id FROM cv_settings WHERE id = 1")
    if not row:
        execute(
            "INSERT INTO cv_settings (id, max_preview_rows, default_encoding, updated_at) VALUES (1, %s, %s, %s)",
            (DEFAULT_MAX_ROWS, DEFAULT_ENCODING, _now()),
        )


def ensure_cv_settings() -> dict[str, Any]:
    try:
        _ensure_tables()
        row = fetchone("SELECT * FROM cv_settings WHERE id = 1") or {}
        return {
            "max_preview_rows": int(row.get("max_preview_rows") or DEFAULT_MAX_ROWS),
            "default_encoding": str(row.get("default_encoding") or DEFAULT_ENCODING),
            "updated_at": str(row.get("updated_at") or "") or None,
        }
    except Exception:  # noqa: BLE001
        logger.exception("cv_settings unavailable, using defaults")
        return {
            "max_preview_rows": DEFAULT_MAX_ROWS,
            "default_encoding": DEFAULT_ENCODING,
            "updated_at": None,
        }


def get_cv_settings_public() -> dict[str, Any]:
    return {"ok": True, **ensure_cv_settings()}


def update_cv_settings(
    *,
    max_preview_rows: int | None = None,
    default_encoding: str | None = None,
) -> dict[str, Any]:
    _ensure_tables()
    row = ensure_cv_settings()
    max_rows = row["max_preview_rows"]
    enc = row["default_encoding"]
    if max_preview_rows is not None:
        max_rows = max(10, min(2000, int(max_preview_rows)))
    if default_encoding is not None:
        enc = (default_encoding or DEFAULT_ENCODING).strip() or DEFAULT_ENCODING
    execute(
        "UPDATE cv_settings SET max_preview_rows=%s, default_encoding=%s, updated_at=%s WHERE id=1",
        (max_rows, enc, _now()),
    )
    return ensure_cv_settings()


def _decode_bytes(raw: bytes, encoding: str) -> str:
    tried = [encoding, "utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"]
    seen: set[str] = set()
    for enc in tried:
        if enc in seen:
            continue
        seen.add(enc)
        try:
            return raw.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_text(text: str, *, max_rows: int) -> dict[str, Any]:
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except Exception:  # noqa: BLE001
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows_raw = list(reader)
    if not rows_raw:
        return {
            "ok": True,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "truncated": False,
            "delimiter": getattr(dialect, "delimiter", ","),
        }
    header = [str(c or f"col_{i+1}") for i, c in enumerate(rows_raw[0])]
    body = rows_raw[1:]
    truncated = len(body) > max_rows
    body = body[:max_rows]
    rows = []
    for line in body:
        item: dict[str, Any] = {}
        for i, col in enumerate(header):
            item[col] = line[i] if i < len(line) else ""
        rows.append(item)
    return {
        "ok": True,
        "columns": header,
        "rows": rows,
        "row_count": len(rows_raw) - 1,
        "preview_count": len(rows),
        "truncated": truncated,
        "delimiter": getattr(dialect, "delimiter", ","),
    }


def _safe_data_path(rel_or_abs: str) -> Path:
    text = (rel_or_abs or "").strip()
    if not text:
        raise RuntimeError("路径为空")
    path = Path(text)
    if not path.is_absolute():
        path = (_DATA_ROOT / text).resolve()
    else:
        path = path.resolve()
    root = _DATA_ROOT.resolve()
    if root not in path.parents and path != root:
        raise RuntimeError("仅允许预览 data/ 目录下的文件")
    if not path.is_file():
        raise RuntimeError(f"文件不存在: {path}")
    if path.suffix.lower() not in {".csv", ".tsv", ".txt"}:
        raise RuntimeError("仅支持 .csv / .tsv / .txt")
    return path


def preview_bytes(
    raw: bytes,
    *,
    filename: str = "upload.csv",
    encoding: str | None = None,
    max_rows: int | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    settings = ensure_cv_settings()
    enc = encoding or settings["default_encoding"]
    limit = max_rows or settings["max_preview_rows"]
    text = _decode_bytes(raw, enc)
    parsed = _parse_text(text, max_rows=limit)
    parsed["filename"] = filename
    parsed["encoding"] = enc
    if persist:
        try:
            day = datetime.now().strftime("%Y-%m-%d")
            stamp = datetime.now().strftime("%H%M%S")
            safe_name = re.sub(r"[^\w.\-]+", "_", filename)[:80] or "upload.csv"
            folder = module_data_dir("tools", "csv-viewer", day, f"preview_{stamp}")
            (folder / safe_name).write_bytes(raw)
            write_json(
                folder / "meta.json",
                {
                    "filename": filename,
                    "encoding": enc,
                    "row_count": parsed.get("row_count"),
                    "preview_count": parsed.get("preview_count"),
                    "columns": parsed.get("columns"),
                    "created_at": _now(),
                },
            )
            parsed["artifact_dir"] = str(folder.relative_to(PROJECT_ROOT))
        except Exception:  # noqa: BLE001
            logger.exception("persist csv preview failed")
    return parsed


def preview_path(
    path: str,
    *,
    encoding: str | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    file_path = _safe_data_path(path)
    raw = file_path.read_bytes()
    return preview_bytes(
        raw,
        filename=file_path.name,
        encoding=encoding,
        max_rows=max_rows,
        persist=False,
    )


def list_data_csvs(*, limit: int = 40) -> list[dict[str, Any]]:
    if not _DATA_ROOT.exists():
        return []
    files: list[Path] = []
    for pattern in ("**/*.csv", "**/*.tsv"):
        files.extend(_DATA_ROOT.glob(pattern))
    files = sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[: max(1, min(200, limit))]
    out = []
    for p in files:
        try:
            rel = str(p.relative_to(_DATA_ROOT))
            st = p.stat()
            out.append(
                {
                    "path": rel,
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    return out
