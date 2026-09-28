from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _clean_runtime_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DRAMA_DATA_ROOT",
        "DRAMA_INPUT_ROOT",
        "DRAMA_OUTPUT_ROOT",
        "DRAMA_CONFIG_ROOT",
        "DRAMA_AUTH_DB_PATH",
        "DRAMA_JOB_DB_PATH",
        "DRAMA_RULES_ROOT",
        "WORKBENCH_STORAGE_ROOT",
        "WORKBENCH_INPUT_ROOT",
        "WORKBENCH_OUTPUTS_ROOT",
        "WORKBENCH_AUTH_DB_PATH",
    ):
        monkeypatch.delenv(name, raising=False)


def _write_rule_library(path: Path, *, breakpoint_keyword: str = "the truth") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "libraries": [
                    {
                        "id": "rule_1",
                        "slot": 1,
                        "name": "default",
                        "hook": {"5": ["danger"]},
                        "breakpoint": {"4": [breakpoint_keyword]},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )


def test_rule_module_import_performs_no_runtime_file_io(tmp_path: Path) -> None:
    config_root = tmp_path / "runtime-config"
    probe = """
import json
from pathlib import Path
import web.backend.rule_repository
import web.backend.services
import web.backend.tasks
print(json.dumps({'exists': Path(__import__('os').environ['DRAMA_CONFIG_ROOT']).exists()}))
"""
    env = {
        **os.environ,
        "DRAMA_CONFIG_ROOT": str(config_root),
        "DRAMA_RULES_ROOT": str(config_root / "rules"),
        "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "drama_runtime"))),
    }

    completed = subprocess.run(
        [sys.executable, "-c", probe], cwd=tmp_path, env=env, text=True, capture_output=True, check=True
    )

    assert json.loads(completed.stdout.strip())["exists"] is False


def test_env_bootstrap_precedes_api_rule_repository_initialization(tmp_path: Path) -> None:
    data_root = tmp_path / "env-runtime"
    library_path = data_root / "config" / "rule_libraries.json"
    _write_rule_library(library_path, breakpoint_keyword="from-env-bootstrap")
    env_file = tmp_path / ".env"
    env_file.write_text(f"DRAMA_DATA_ROOT={data_root}\n", encoding="utf-8")
    probe = """
import json
import backend.main
from backend.plugins.drama_platform.runtime import legacy_app
from web.backend.rule_repository import resolve_rule_repository
app = legacy_app()
repository = resolve_rule_repository(app.state.drama_runtime_paths)
print(json.dumps({
    'library_path': str(repository.library_path),
    'keyword': repository.load()['libraries'][0]['breakpoint']['4'][0],
}))
"""
    inherited = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("DRAMA_") and not name.startswith("WORKBENCH_")
    }
    env = {
        **inherited,
        "EVA_ENV_FILE": str(env_file),
        "DRAMA_RUNTIME_CONTRACT_PATH": str(tmp_path / "runtime-contract.json"),
        "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "drama_runtime"))),
    }

    completed = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    payload = json.loads(completed.stdout.strip().splitlines()[-1])

    assert Path(payload["library_path"]) == library_path.resolve()
    assert payload["keyword"] == "from-env-bootstrap"


def test_api_and_worker_resolve_identical_rule_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.rule_repository import resolve_rule_repository
    from web.backend.worker import resolve_worker_paths

    _clean_runtime_env(monkeypatch)
    monkeypatch.setenv("DRAMA_DATA_ROOT", str(tmp_path / "drama-data"))
    api_paths = resolve_drama_runtime_paths(project_root=PROJECT_ROOT)
    worker_paths = resolve_worker_paths(project_root=PROJECT_ROOT)

    assert resolve_rule_repository(api_paths) == resolve_rule_repository(worker_paths)
    assert resolve_rule_repository(api_paths).library_path == api_paths.config_root / "rule_libraries.json"
    assert resolve_rule_repository(api_paths).rules_root == api_paths.rules_root
    assert resolve_rule_repository(worker_paths).rules_root == api_paths.rules_root


def test_rule_repository_is_independent_of_cwd_and_ignores_root_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.rule_repository import resolve_rule_repository

    data_root = tmp_path / "data-root"
    correct = data_root / "config" / "rule_libraries.json"
    wrong = tmp_path / "other-cwd" / "config" / "rule_libraries.json"
    _write_rule_library(correct, breakpoint_keyword="correct-breakpoint")
    _write_rule_library(wrong, breakpoint_keyword="wrong-breakpoint")
    monkeypatch.chdir(wrong.parents[1])

    paths = resolve_drama_runtime_paths(
        project_root=PROJECT_ROOT,
        environ={"DRAMA_DATA_ROOT": str(data_root)},
    )
    repository = resolve_rule_repository(paths)

    assert repository.library_path == correct.resolve()
    assert repository.load()["libraries"][0]["breakpoint"]["4"] == ["correct-breakpoint"]


def test_missing_rule_library_fails_with_exact_runtime_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.rule_repository import RuleConfigurationError, resolve_rule_repository

    monkeypatch.chdir(tmp_path)
    repository = resolve_rule_repository(
        resolve_drama_runtime_paths(
            project_root=PROJECT_ROOT,
            environ={"DRAMA_DATA_ROOT": str(tmp_path / "missing")},
        )
    )

    with pytest.raises(RuleConfigurationError, match=str(repository.library_path)):
        repository.load()
    assert not repository.library_path.exists()
    assert not (tmp_path / "config" / "rule_libraries.json").exists()


@pytest.mark.parametrize("payload", ["{", "{}", '{"libraries": []}'])
def test_invalid_or_empty_rule_library_never_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.rule_repository import RuleConfigurationError, resolve_rule_repository

    data_root = tmp_path / "runtime"
    configured = data_root / "config" / "rule_libraries.json"
    configured.parent.mkdir(parents=True)
    configured.write_text(payload, encoding="utf-8")
    _write_rule_library(tmp_path / "config" / "rule_libraries.json", breakpoint_keyword="wrong-fallback")
    monkeypatch.chdir(tmp_path)

    repository = resolve_rule_repository(
        resolve_drama_runtime_paths(
            project_root=PROJECT_ROOT,
            environ={"DRAMA_DATA_ROOT": str(data_root)},
        )
    )
    with pytest.raises(RuleConfigurationError, match=str(configured.resolve())):
        repository.load()


def test_worker_materializes_the_same_valid_rule_seen_by_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.rule_repository import resolve_rule_repository
    from web.backend.services import materialize_workbench_rule_library

    data_root = tmp_path / "runtime"
    library_path = data_root / "config" / "rule_libraries.json"
    _write_rule_library(library_path, breakpoint_keyword="shared-breakpoint")
    (data_root / "config" / "rules").mkdir(parents=True)
    paths = resolve_drama_runtime_paths(
        project_root=PROJECT_ROOT,
        environ={"DRAMA_DATA_ROOT": str(data_root)},
    )
    repository = resolve_rule_repository(paths)

    result = materialize_workbench_rule_library(
        library_id="rule_1", output_dir=tmp_path / "project-rules", repository=repository
    )

    assert repository.load()["libraries"][0]["breakpoint"]["4"] == ["shared-breakpoint"]
    assert "shared-breakpoint" in Path(result["breakpoint_rules_path"]).read_text(encoding="utf-8")


def test_rule_diagnostics_fingerprint_changes_with_file_content(tmp_path: Path) -> None:
    from web.backend.rule_repository import RuleRepository

    library_path = tmp_path / "config" / "rule_libraries.json"
    rules_root = tmp_path / "config" / "rules"
    _write_rule_library(library_path, breakpoint_keyword="one")
    repository = RuleRepository(config_root=library_path.parent, library_path=library_path, rules_root=rules_root)
    first = repository.diagnostics()
    _write_rule_library(library_path, breakpoint_keyword="two")
    second = repository.diagnostics()

    assert first["library_count"] == second["library_count"] == 1
    assert first["fingerprint"] != second["fingerprint"]
