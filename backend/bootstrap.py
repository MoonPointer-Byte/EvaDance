"""Explicit process bootstrap that must run before plugin discovery."""

from __future__ import annotations

import os
from pathlib import Path

from project_env import load_dotenv


def bootstrap_environment(env_path: str | Path | None = None) -> None:
    selected = env_path or os.getenv("EVA_ENV_FILE")
    load_dotenv(selected)

