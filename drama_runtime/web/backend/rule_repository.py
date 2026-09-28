"""Explicit, cwd-independent access to the active Drama rule configuration."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path

from drama_runtime_config import DramaRuntimePaths, resolve_drama_runtime_paths
from web.backend.storage_paths import EVA_PROJECT_ROOT


log = logging.getLogger(__name__)


class RuleConfigurationError(ValueError):
    """The configured rule repository is missing or invalid."""


@dataclass(frozen=True)
class RuleRepository:
    config_root: Path
    library_path: Path
    rules_root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "config_root", Path(self.config_root).expanduser().resolve())
        object.__setattr__(self, "library_path", Path(self.library_path).expanduser().resolve())
        object.__setattr__(self, "rules_root", Path(self.rules_root).expanduser().resolve())

    def load(self) -> dict:
        try:
            raw = self.library_path.read_bytes()
        except FileNotFoundError as exc:
            raise RuleConfigurationError(f"Rule library does not exist: {self.library_path}") from exc
        except OSError as exc:
            raise RuleConfigurationError(f"Cannot read rule library {self.library_path}: {exc}") from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuleConfigurationError(f"Invalid rule library JSON at {self.library_path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise RuleConfigurationError(f"Rule library must be an object: {self.library_path}")
        libraries = payload.get("libraries")
        if not isinstance(libraries, list) or not libraries:
            raise RuleConfigurationError(f"Rule library has no configured libraries: {self.library_path}")
        if any(not isinstance(item, dict) for item in libraries):
            raise RuleConfigurationError(f"Rule library contains invalid entries: {self.library_path}")
        return payload

    def diagnostics(self) -> dict[str, object]:
        payload = self.load()
        try:
            raw = self.library_path.read_bytes()
            stat = self.library_path.stat()
        except OSError as exc:
            raise RuleConfigurationError(
                f"Cannot fingerprint rule library {self.library_path}: {exc}"
            ) from exc
        return {
            "config_root": str(self.config_root),
            "library_path": str(self.library_path),
            "rules_root": str(self.rules_root),
            "library_count": len(payload["libraries"]),
            "fingerprint": f"sha256:{hashlib.sha256(raw).hexdigest()[:16]}",
            "size": stat.st_size,
            "mtime": stat.st_mtime,
        }


def resolve_rule_repository(
    paths: DramaRuntimePaths | None = None,
    *,
    library_path: Path | None = None,
    rules_root: Path | None = None,
) -> RuleRepository:
    paths = paths or resolve_drama_runtime_paths(project_root=EVA_PROJECT_ROOT)
    selected_library = Path(library_path).expanduser().resolve() if library_path is not None else paths.config_root / "rule_libraries.json"
    selected_rules = Path(rules_root).expanduser().resolve() if rules_root is not None else paths.rules_root
    return RuleRepository(
        config_root=paths.config_root,
        library_path=selected_library,
        rules_root=selected_rules,
    )


def log_rule_repository_diagnostics(paths: DramaRuntimePaths, *, role: str) -> dict[str, object]:
    diagnostics = resolve_rule_repository(paths).diagnostics()
    target = logging.getLogger("uvicorn.error") if role == "API" else log
    target.info(
        "Drama Rule Repository [%s] config_root=%s library_path=%s rules_root=%s "
        "library_count=%s fingerprint=%s size=%s mtime=%s",
        role,
        diagnostics["config_root"],
        diagnostics["library_path"],
        diagnostics["rules_root"],
        diagnostics["library_count"],
        diagnostics["fingerprint"],
        diagnostics["size"],
        diagnostics["mtime"],
    )
    return diagnostics
