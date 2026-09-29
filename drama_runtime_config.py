"""Single source of truth for EVA's embedded Drama runtime paths."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Mapping


log = logging.getLogger(__name__)


class DramaRuntimeConfigurationError(RuntimeError):
    """Raised when Drama storage settings would create an unsafe split runtime."""


class RuntimePathMismatch(DramaRuntimeConfigurationError):
    """Raised when a Worker does not use the API's resolved path contract."""


@dataclass(frozen=True)
class DramaRuntimePaths:
    project_root: Path
    runtime_root: Path
    data_root: Path
    input_root: Path
    output_root: Path
    config_root: Path
    auth_db: Path
    job_db: Path
    rules_root: Path
    runtime_log: Path
    contract_path: Path

    def contract_values(self) -> dict[str, str]:
        return {
            name: str(getattr(self, name))
            for name in (
                "data_root",
                "input_root",
                "output_root",
                "config_root",
                "auth_db",
                "job_db",
                "rules_root",
            )
        }


def resolve_drama_runtime_paths(
    *,
    project_root: Path,
    environ: Mapping[str, str] | None = None,
    overrides: Mapping[str, str | Path | None] | None = None,
) -> DramaRuntimePaths:
    """Resolve all Drama paths with one precedence table for API and Worker.

    Explicit call overrides win, followed by DRAMA_* variables, legacy
    WORKBENCH_* compatibility variables, and finally EVA project defaults.
    Every result is absolute and independent of the process current directory.
    """
    env = os.environ if environ is None else environ
    override = dict(overrides or {})
    root = Path(project_root).expanduser().resolve()

    def absolute(value: str | Path) -> Path:
        path = Path(value).expanduser()
        return (path if path.is_absolute() else root / path).resolve()

    def selected(name: str, *env_names: str, default: str | Path) -> Path:
        value = override.get(name)
        if value is None:
            value = next((env.get(key) for key in env_names if env.get(key)), None)
        return absolute(default if value is None else value)

    data_root = selected("data_root", "DRAMA_DATA_ROOT", default=root / "data" / "drama")
    storage_root_raw = env.get("WORKBENCH_STORAGE_ROOT")
    storage_root = absolute(storage_root_raw) if storage_root_raw else None
    output_root = selected(
        "output_root",
        "DRAMA_OUTPUT_ROOT",
        "WORKBENCH_OUTPUTS_ROOT",
        default=(storage_root / "outputs" if storage_root else data_root / "outputs"),
    )
    input_root = selected(
        "input_root",
        "DRAMA_INPUT_ROOT",
        "WORKBENCH_INPUT_ROOT",
        default=(storage_root / "data" / "input" if storage_root else data_root / "input"),
    )
    config_root = selected("config_root", "DRAMA_CONFIG_ROOT", default=data_root / "config")

    explicit_io = override.get("output_root") is not None or override.get("input_root") is not None
    compatibility_auth_default = output_root.parent / "auth" / "users.db" if explicit_io else data_root / "auth" / "users.db"
    if storage_root and not explicit_io:
        compatibility_auth_default = storage_root / "data" / "auth" / "users.db"
    auth_db = selected(
        "auth_db",
        "DRAMA_AUTH_DB_PATH",
        "WORKBENCH_AUTH_DB_PATH",
        default=compatibility_auth_default,
    )
    job_default = auth_db
    job_db = selected("job_db", "DRAMA_JOB_DB_PATH", default=job_default)
    if auth_db != job_db:
        raise DramaRuntimeConfigurationError(
            "DRAMA_AUTH_DB_PATH and DRAMA_JOB_DB_PATH must resolve to the same SQLite database; "
            f"auth={auth_db}, job={job_db}"
        )

    rules_root = selected("rules_root", "DRAMA_RULES_ROOT", default=config_root / "rules")
    runtime_log = selected(
        "runtime_log",
        "DRAMA_RUNTIME_LOG_PATH",
        "EVA_BACKEND_LOG",
        default=Path("/tmp/evadance-backend.log"),
    )
    contract_default = Path("/tmp") / (
        "evadance-drama-runtime-" + hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:12] + ".json"
    )
    contract_path = selected("contract_path", "DRAMA_RUNTIME_CONTRACT_PATH", default=contract_default)

    return DramaRuntimePaths(
        project_root=root,
        runtime_root=(root / "drama_runtime").resolve(),
        data_root=data_root,
        input_root=input_root,
        output_root=output_root,
        config_root=config_root,
        auth_db=auth_db,
        job_db=job_db,
        rules_root=rules_root,
        runtime_log=runtime_log,
        contract_path=contract_path,
    )


def export_drama_runtime_paths(paths: DramaRuntimePaths) -> None:
    """Publish the canonical resolved values for legacy modules without re-resolution."""
    values = {
        "DRAMA_DATA_ROOT": paths.data_root,
        "DRAMA_INPUT_ROOT": paths.input_root,
        "DRAMA_OUTPUT_ROOT": paths.output_root,
        "DRAMA_CONFIG_ROOT": paths.config_root,
        "DRAMA_AUTH_DB_PATH": paths.auth_db,
        "DRAMA_JOB_DB_PATH": paths.job_db,
        "DRAMA_RULES_ROOT": paths.rules_root,
        "DRAMA_RUNTIME_LOG_PATH": paths.runtime_log,
        "DRAMA_RUNTIME_CONTRACT_PATH": paths.contract_path,
    }
    for name, value in values.items():
        os.environ[name] = str(value)
    os.environ["DRAMA_DISABLE_LEGACY_BOOTSTRAP"] = "1"


def format_drama_path_table(paths: DramaRuntimePaths, *, role: str) -> str:
    home = str(Path.home())

    def safe(path: Path) -> str:
        value = str(path)
        return "~" + value[len(home):] if value == home or value.startswith(home + os.sep) else value

    rows = (
        ("Data Root", paths.data_root),
        ("Input Root", paths.input_root),
        ("Output Root", paths.output_root),
        ("Config Root", paths.config_root),
        ("Auth DB", paths.auth_db),
        ("Job DB", paths.job_db),
        ("Rules", paths.rules_root),
        ("Runtime Log", paths.runtime_log),
    )
    width = max(len(label) for label, _ in rows)
    body = "\n".join(f"  {label:<{width}} : {safe(path)}" for label, path in rows)
    return f"Drama Runtime Path Table [{role}]\n{body}"


def log_drama_path_table(paths: DramaRuntimePaths, *, role: str) -> None:
    target = logging.getLogger("uvicorn.error") if role == "API" else log
    target.info("\n%s", format_drama_path_table(paths, role=role))


def write_api_runtime_contract(
    paths: DramaRuntimePaths,
    *,
    contract_path: Path | None = None,
) -> Path:
    target = Path(contract_path or paths.contract_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": 1,
        "owner": "eva-api",
        "project_root": str(paths.project_root),
        "paths": paths.contract_values(),
    }
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return target


def validate_worker_runtime_contract(
    paths: DramaRuntimePaths,
    *,
    contract_path: Path | None = None,
) -> None:
    target = Path(contract_path or paths.contract_path)
    if not target.is_file():
        raise RuntimePathMismatch(
            f"EVA API Drama path contract is missing: {target}. Start the EVA API before the Drama Worker."
        )
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimePathMismatch(f"Cannot read EVA API Drama path contract: {target}: {exc}") from exc
    expected = payload.get("paths") if isinstance(payload, dict) else None
    actual = paths.contract_values()
    mismatches = {
        name: {"api": expected.get(name), "worker": value}
        for name, value in actual.items()
        if not isinstance(expected, dict) or expected.get(name) != value
    }
    if mismatches:
        details = "; ".join(
            f"{name}: api={values['api'] if isinstance(values, dict) else None}, worker={values['worker']}"
            for name, values in mismatches.items()
        )
        raise RuntimePathMismatch(f"Worker paths do not match EVA API; refusing to start. {details}")


def unexpected_database_paths(paths: DramaRuntimePaths) -> list[Path]:
    candidates = {
        paths.runtime_root / "data" / "drama" / "auth" / "users.db",
        paths.project_root.parent / "2-1-2-whisper-ocr dcc" / "data" / "auth" / "users.db",
    }
    return sorted(
        (candidate.resolve() for candidate in candidates if candidate.is_file() and candidate.resolve() != paths.auth_db),
        key=str,
    )


def log_unexpected_databases(paths: DramaRuntimePaths) -> None:
    for candidate in unexpected_database_paths(paths):
        log.warning(
            "Non-configured Drama database detected and ignored: %s (configured database: %s)",
            candidate,
            paths.auth_db,
        )
