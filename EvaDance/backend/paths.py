"""路径与配置约定。"""

from __future__ import annotations

from pathlib import Path

# Project0901 根目录
PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = str(PROJECT_ROOT / "config.yaml")
