from __future__ import annotations
import os
from pathlib import Path
import sys

DRAMA_RUNTIME_ROOT = Path(__file__).resolve().parents[2]
EVA_PROJECT_ROOT = DRAMA_RUNTIME_ROOT.parent
if str(EVA_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(EVA_PROJECT_ROOT))
from drama_runtime_config import resolve_drama_runtime_paths


def drama_config_path(relative: str = "settings.yaml") -> Path:
    """Resolve config only through the canonical absolute Drama runtime paths."""
    paths = _paths()
    if relative == "rules" or relative.startswith("rules/"):
        suffix = relative.removeprefix("rules").lstrip("/")
        return paths.rules_root / suffix
    return paths.config_root / relative


def drama_runtime_log_path() -> Path:
    """Return EVA's backend log instead of the legacy standalone log path."""
    return (
        _env_path("DRAMA_RUNTIME_LOG_PATH")
        or _env_path("EVA_BACKEND_LOG")
        or Path("/tmp/evadance-backend.log")
    )


def _default_auth_db_path(outputs_root: Path, input_root: Path, explicit: Path | None) -> Path:
    if explicit is not None:
        return Path(explicit).expanduser().resolve()
    return _paths(overrides={"output_root": outputs_root, "input_root": input_root}).auth_db


def _resolve_storage_roots(*, outputs_root: Path | None, input_root: Path | None) -> tuple[Path, Path]:
    paths = _paths(overrides={"output_root": outputs_root, "input_root": input_root})
    return paths.output_root, paths.input_root


def _resolve_auth_db_path(explicit: Path | None) -> Path | None:
    return Path(explicit).expanduser().resolve() if explicit is not None else _paths().auth_db


def _env_path(name: str) -> Path | None:
    value = os.getenv(name)
    if not value:
        return None
    return Path(value).expanduser()


def _paths(*, overrides=None):
    return resolve_drama_runtime_paths(project_root=EVA_PROJECT_ROOT, overrides=overrides)
