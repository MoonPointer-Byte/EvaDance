"""路径与配置约定。"""

from __future__ import annotations

from pathlib import Path

# EvaDance 项目根目录（本仓库根）
PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = str(PROJECT_ROOT / "config.yaml")
