"""数据文件存储与删除管理（按爬取次数分目录）。"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

RUN_DIR_PATTERN = re.compile(r"第(\d+)次")


def build_date_subdir(
    start_date: date | str | None = None,
    end_date: date | str | None = None,
) -> str:
    """根据数据日期范围生成子文件夹名（兼容旧模式）。"""
    if isinstance(start_date, str):
        start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
    if isinstance(end_date, str):
        end_date = datetime.strptime(end_date, "%Y-%m-%d").date()

    if start_date and end_date:
        if start_date == end_date:
            return start_date.strftime("%Y-%m-%d")
        return f"{start_date.strftime('%Y-%m-%d')}_{end_date.strftime('%Y-%m-%d')}"

    return datetime.now().strftime("%Y-%m-%d")


def next_run_index(base_dir: Path) -> int:
    """扫描已有目录，返回下一次爬取/分配的序号。"""
    if not base_dir.exists():
        return 1
    max_no = 0
    for child in base_dir.iterdir():
        if not child.is_dir():
            continue
        match = RUN_DIR_PATTERN.match(child.name)
        if match:
            max_no = max(max_no, int(match.group(1)))
    return max_no + 1


def create_run_directory(base_dir: str, action: str = "爬取") -> tuple[Path, int]:
    """
    创建按次数命名的运行目录，例如：
    第003次爬取_20260902_103045/
    """
    base = Path(base_dir)
    base.mkdir(parents=True, exist_ok=True)
    run_no = next_run_index(base)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder_name = f"第{run_no:03d}次{action}_{ts}"
    run_dir = base / folder_name
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir, run_no


def save_run_metadata(run_dir: Path, meta: dict[str, Any]) -> Path:
    path = run_dir / "meta.json"
    payload = {
        **meta,
        "saved_at": datetime.now().isoformat(),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
    return path


def load_run_metadata(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "meta.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_output_dir(base_dir: str, date_subdir: str | None = None, group_by_date: bool = True) -> Path:
    out_dir = Path(base_dir)
    if group_by_date and date_subdir:
        out_dir = out_dir / date_subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def save_dataframe(
    df: pd.DataFrame,
    output_dir: str,
    filename_prefix: str,
    fmt: str = "csv",
    date_subdir: str | None = None,
    group_by_date: bool = False,
    group_by_run: bool = True,
    run_action: str = "爬取",
    run_meta: dict[str, Any] | None = None,
) -> Path:
    """保存 DataFrame；默认按爬取次数建立子目录。"""
    run_no = None
    if group_by_run:
        out_dir, run_no = create_run_directory(output_dir, run_action)
    elif group_by_date and date_subdir:
        out_dir = resolve_output_dir(output_dir, date_subdir, group_by_date=True)
    else:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "csv":
        path = out_dir / f"{filename_prefix}_{timestamp}.csv"
        df.to_csv(path, index=False, encoding="utf-8-sig")
    else:
        path = out_dir / f"{filename_prefix}_{timestamp}.xlsx"
        df.to_excel(path, index=False, engine="openpyxl")

    meta = {
        "run_no": run_no,
        "action": run_action,
        "filename": path.name,
        "rows": len(df),
        "columns": list(df.columns),
        **(run_meta or {}),
    }
    if group_by_run:
        save_run_metadata(out_dir, meta)

    logger.info("数据已保存: %s", path)
    return path


def list_output_files(
    output_dir: str,
    filename_prefix: str = "satori_bi",
    limit: int = 20,
) -> list[Path]:
    """列出所有爬取文件（含运行子目录）。"""
    base = Path(output_dir)
    if not base.exists():
        return []

    patterns = [f"**/{filename_prefix}_*", f"{filename_prefix}_*"]
    files: list[Path] = []
    for pattern in patterns:
        files.extend(base.glob(pattern))

    unique_files = sorted({f.resolve() for f in files if f.is_file()}, key=lambda p: p.stat().st_mtime, reverse=True)
    return unique_files[:limit]


def delete_output_file(file_path: Path | str) -> bool:
    """删除单个爬取文件。"""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return False
    run_dir = path.parent
    path.unlink()
    logger.info("已删除文件: %s", path)

    if run_dir.exists() and run_dir.is_dir() and not any(run_dir.iterdir()):
        run_dir.rmdir()
        logger.info("已删除空目录: %s", run_dir)
    return True


def delete_output_files(file_paths: list[Path | str]) -> int:
    count = 0
    for file_path in file_paths:
        if delete_output_file(file_path):
            count += 1
    return count


def delete_files_by_date(output_dir: str, folder_name: str) -> int:
    """删除某个运行/日期子目录下的所有文件。"""
    folder = Path(output_dir) / folder_name
    if not folder.exists():
        return 0
    count = 0
    for file_path in folder.iterdir():
        if file_path.is_file():
            file_path.unlink()
            count += 1
    if folder.exists() and not any(folder.iterdir()):
        folder.rmdir()
    return count


def delete_all_output_files(output_dir: str, filename_prefix: str = "satori_bi") -> int:
    files = list_output_files(output_dir, filename_prefix, limit=10000)
    return delete_output_files(files)


def _folder_sort_key(folder_name: str) -> tuple[int, str]:
    match = RUN_DIR_PATTERN.match(folder_name)
    if match:
        return int(match.group(1)), folder_name
    return 0, folder_name


def get_output_summary(output_dir: str, filename_prefix: str = "satori_bi") -> list[dict[str, Any]]:
    """按爬取/run 子目录汇总文件信息。"""
    base = Path(output_dir)
    if not base.exists():
        return []

    summary: dict[str, list[Path]] = {}
    for file_path in list_output_files(output_dir, filename_prefix, limit=1000):
        folder = "根目录" if file_path.parent == base else file_path.parent.name
        summary.setdefault(folder, []).append(file_path)

    result = []
    for folder, files in summary.items():
        files = sorted(files, key=lambda p: p.name, reverse=True)
        folder_path = base / folder if folder != "根目录" else base
        meta = load_run_metadata(folder_path) if folder != "根目录" else {}
        run_no = meta.get("run_no")
        label = folder
        if run_no:
            label = f"第{int(run_no):03d}次{meta.get('action', '爬取')}"
            if meta.get("saved_at"):
                label += f" · {meta['saved_at'][:19].replace('T', ' ')}"
        result.append({
            "folder": folder,
            "label": label,
            "run_no": run_no,
            "count": len(files),
            "files": [str(f) for f in files],
            "total_size_kb": sum(f.stat().st_size for f in files) // 1024,
            "meta": meta,
        })

    result.sort(key=lambda item: _folder_sort_key(item["folder"]), reverse=True)
    return result
