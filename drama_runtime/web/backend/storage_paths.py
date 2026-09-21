from __future__ import annotations
import os
from pathlib import Path


DRAMA_RUNTIME_ROOT = Path(__file__).resolve().parents[2]


def drama_config_path(relative: str = "settings.yaml") -> Path:
    """Return an isolated drama configuration path without changing cwd."""
    root = _env_path("DRAMA_CONFIG_ROOT") or Path("config")
    return root / relative

def _default_auth_db_path(outputs_root: Path, input_root: Path, explicit: Path | None) -> Path:
    if explicit is not None:
        return Path(explicit)
    drama_data = _env_path("DRAMA_DATA_ROOT")
    if drama_data is not None:
        return drama_data / "auth" / "users.db"
    if outputs_root == Path("outputs") and input_root == Path("data/input"):
        return Path("data/drama/auth/users.db")
    storage_root = _env_path("WORKBENCH_STORAGE_ROOT")
    if storage_root is not None:
        return storage_root / "data" / "auth" / "users.db"
    return Path(outputs_root).parent / "auth" / "users.db"


def _resolve_storage_roots(*, outputs_root: Path | None, input_root: Path | None) -> tuple[Path, Path]:
    storage_root = _env_path("WORKBENCH_STORAGE_ROOT")
    drama_data = _env_path("DRAMA_DATA_ROOT")
    env_outputs = _env_path("DRAMA_OUTPUT_ROOT") or _env_path("WORKBENCH_OUTPUTS_ROOT")
    env_input = _env_path("DRAMA_INPUT_ROOT") or _env_path("WORKBENCH_INPUT_ROOT")
    if outputs_root is None:
        outputs_root = env_outputs or (storage_root / "outputs" if storage_root is not None else None)
        outputs_root = outputs_root or (drama_data / "outputs" if drama_data is not None else Path("data/drama/outputs"))
    if input_root is None:
        input_root = env_input or (storage_root / "data" / "input" if storage_root is not None else None)
        input_root = input_root or (drama_data / "input" if drama_data is not None else Path("data/drama/input"))
    return Path(outputs_root), Path(input_root)


def _resolve_auth_db_path(explicit: Path | None) -> Path | None:
    return explicit or _env_path("DRAMA_AUTH_DB_PATH") or _env_path("WORKBENCH_AUTH_DB_PATH")


def _env_path(name: str) -> Path | None:
    value = os.getenv(name)
    if not value:
        return None
    return Path(value).expanduser()
