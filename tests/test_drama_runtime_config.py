from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _clean_drama_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DRAMA_DATA_ROOT",
        "DRAMA_INPUT_ROOT",
        "DRAMA_OUTPUT_ROOT",
        "DRAMA_CONFIG_ROOT",
        "DRAMA_AUTH_DB_PATH",
        "DRAMA_JOB_DB_PATH",
        "DRAMA_RULES_ROOT",
        "DRAMA_RUNTIME_LOG_PATH",
        "WORKBENCH_STORAGE_ROOT",
        "WORKBENCH_INPUT_ROOT",
        "WORKBENCH_OUTPUTS_ROOT",
        "WORKBENCH_AUTH_DB_PATH",
    ):
        monkeypatch.delenv(name, raising=False)


def test_custom_data_root_resolves_identically_for_api_and_worker(tmp_path, monkeypatch):
    _clean_drama_env(monkeypatch)
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.worker import resolve_worker_paths

    data_root = tmp_path / "configured-drama"
    monkeypatch.setenv("DRAMA_DATA_ROOT", str(data_root))

    api_paths = resolve_drama_runtime_paths(project_root=PROJECT_ROOT)
    worker_paths = resolve_worker_paths(project_root=PROJECT_ROOT)

    assert api_paths == worker_paths
    assert api_paths.data_root == data_root.resolve()
    assert api_paths.input_root == (data_root / "input").resolve()
    assert api_paths.output_root == (data_root / "outputs").resolve()
    assert api_paths.config_root == (data_root / "config").resolve()
    assert api_paths.auth_db == (data_root / "auth" / "users.db").resolve()
    assert api_paths.job_db == api_paths.auth_db
    assert api_paths.rules_root == (data_root / "config" / "rules").resolve()


def test_api_and_worker_use_the_same_explicit_paths(tmp_path, monkeypatch):
    _clean_drama_env(monkeypatch)
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.worker import resolve_worker_paths

    configured = {
        "DRAMA_DATA_ROOT": tmp_path / "data",
        "DRAMA_INPUT_ROOT": tmp_path / "incoming",
        "DRAMA_OUTPUT_ROOT": tmp_path / "rendered",
        "DRAMA_CONFIG_ROOT": tmp_path / "runtime-config",
        "DRAMA_AUTH_DB_PATH": tmp_path / "local" / "users.db",
        "DRAMA_JOB_DB_PATH": tmp_path / "local" / "users.db",
        "DRAMA_RULES_ROOT": tmp_path / "rules",
    }
    for name, value in configured.items():
        monkeypatch.setenv(name, str(value))

    api_paths = resolve_drama_runtime_paths(project_root=PROJECT_ROOT)
    worker_paths = resolve_worker_paths(project_root=PROJECT_ROOT)

    assert worker_paths.auth_db == api_paths.auth_db == configured["DRAMA_AUTH_DB_PATH"].resolve()
    assert worker_paths.job_db == api_paths.job_db == configured["DRAMA_JOB_DB_PATH"].resolve()
    assert worker_paths.input_root == api_paths.input_root == configured["DRAMA_INPUT_ROOT"].resolve()
    assert worker_paths.output_root == api_paths.output_root == configured["DRAMA_OUTPUT_ROOT"].resolve()
    assert worker_paths.config_root == api_paths.config_root == configured["DRAMA_CONFIG_ROOT"].resolve()

    from web.backend.storage_paths import drama_config_path

    assert drama_config_path("rules/hook_rules.yaml") == configured["DRAMA_RULES_ROOT"] / "hook_rules.yaml"


def test_worker_rejects_api_path_mismatch(tmp_path, monkeypatch):
    _clean_drama_env(monkeypatch)
    from drama_runtime_config import (
        RuntimePathMismatch,
        resolve_drama_runtime_paths,
        write_api_runtime_contract,
    )
    from web.backend.worker import validate_worker_paths

    api_paths = resolve_drama_runtime_paths(
        project_root=PROJECT_ROOT,
        overrides={"data_root": tmp_path / "api"},
    )
    worker_paths = resolve_drama_runtime_paths(
        project_root=PROJECT_ROOT,
        overrides={"data_root": tmp_path / "worker"},
    )
    contract = tmp_path / "runtime-contract.json"
    write_api_runtime_contract(api_paths, contract_path=contract)

    with pytest.raises(RuntimePathMismatch, match="Worker paths do not match EVA API"):
        validate_worker_paths(worker_paths, contract_path=contract)


def test_worker_process_exits_before_opening_mismatched_database(tmp_path, monkeypatch):
    _clean_drama_env(monkeypatch)
    from drama_runtime_config import resolve_drama_runtime_paths, write_api_runtime_contract

    contract = tmp_path / "runtime-contract.json"
    api_paths = resolve_drama_runtime_paths(
        project_root=PROJECT_ROOT,
        overrides={"data_root": tmp_path / "api", "contract_path": contract},
    )
    write_api_runtime_contract(api_paths, contract_path=contract)
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")
    worker_root = tmp_path / "worker"
    env = {
        **os.environ,
        "EVA_ENV_FILE": str(empty_env),
        "DRAMA_DATA_ROOT": str(worker_root),
        "DRAMA_RUNTIME_CONTRACT_PATH": str(contract),
        "PYTHONPATH": os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "drama_runtime"))),
    }

    completed = subprocess.run(
        [sys.executable, "-m", "web.backend.worker"],
        cwd=PROJECT_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
    )

    assert completed.returncode != 0
    assert "Worker paths do not match EVA API; refusing to start" in completed.stderr
    assert not (worker_root / "auth" / "users.db").exists()


def test_env_is_loaded_before_drama_plugin_constructs_stores(tmp_path):
    data_root = tmp_path / "env-selected-data"
    env_file = tmp_path / ".env"
    env_file.write_text(f"DRAMA_DATA_ROOT={data_root}\n", encoding="utf-8")
    probe = """
import json
import backend.main
from backend.plugins.drama_platform.runtime import legacy_app
app = legacy_app()
paths = app.state.drama_runtime_paths
print(json.dumps({
    'data_root': str(paths.data_root),
    'auth_db': str(app.state.auth_store.db_path),
    'job_db': str(app.state.job_store.path),
}))
"""
    env = os.environ.copy()
    env["EVA_ENV_FILE"] = str(env_file)
    env["DRAMA_RUNTIME_CONTRACT_PATH"] = str(tmp_path / "runtime-contract.json")
    env["PYTHONPATH"] = os.pathsep.join((str(PROJECT_ROOT), str(PROJECT_ROOT / "drama_runtime")))
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    payload = json.loads(completed.stdout.strip().splitlines()[-1])

    assert Path(payload["data_root"]) == data_root.resolve()
    assert Path(payload["auth_db"]) == (data_root / "auth" / "users.db").resolve()
    assert payload["job_db"] == payload["auth_db"]
    assert list(tmp_path.rglob("users.db")) == [data_root / "auth" / "users.db"]


def test_legacy_app_is_constructed_once_per_process():
    from backend.plugins.drama_platform.runtime import legacy_app

    first = legacy_app()
    second = legacy_app()

    assert first is second
    assert legacy_app.cache_info().misses == 1


def test_separate_auth_and_job_databases_are_rejected(tmp_path, monkeypatch):
    _clean_drama_env(monkeypatch)
    from drama_runtime_config import DramaRuntimeConfigurationError, resolve_drama_runtime_paths

    monkeypatch.setenv("DRAMA_AUTH_DB_PATH", str(tmp_path / "auth.db"))
    monkeypatch.setenv("DRAMA_JOB_DB_PATH", str(tmp_path / "jobs.db"))

    with pytest.raises(DramaRuntimeConfigurationError, match="same SQLite database"):
        resolve_drama_runtime_paths(project_root=PROJECT_ROOT)


def test_eva_startup_chain_does_not_launch_port_8080():
    startup_files = [
        PROJECT_ROOT / "start.sh",
        PROJECT_ROOT / "backend" / "start.sh",
        *sorted((PROJECT_ROOT / "scripts").glob("start*.sh")),
        *sorted((PROJECT_ROOT / "scripts" / "lan").glob("*start.sh")),
    ]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in startup_files)

    assert "--port 8080" not in combined
    assert "0.0.0.0:8080" not in combined
    assert "run-lan-server.command" not in combined


def test_backend_startup_has_legacy_8080_bypass_guard():
    for relative in ("scripts/start-backend.sh", "scripts/backend-watchdog.sh", "backend/start.sh"):
        startup = (PROJECT_ROOT / relative).read_text(encoding="utf-8")
        assert "assert-no-legacy-drama.sh" in startup


def test_legacy_8080_bypass_guard_rejects_old_drama_listener(tmp_path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    lsof = fake_bin / "lsof"
    ps = fake_bin / "ps"
    lsof.write_text("#!/bin/sh\necho 4242\n", encoding="utf-8")
    ps.write_text(
        "#!/bin/sh\necho '/old/2-1-2-whisper-ocr dcc/.venv/bin/python -m uvicorn web.backend.app:create_app --port 8080'\n",
        encoding="utf-8",
    )
    lsof.chmod(0o755)
    ps.chmod(0o755)
    env = {**os.environ, "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", "")}

    completed = subprocess.run(
        [str(PROJECT_ROOT / "scripts" / "assert-no-legacy-drama.sh")],
        env=env,
        text=True,
        capture_output=True,
    )

    assert completed.returncode == 1
    assert "Refusing to start EVA" in completed.stderr


def test_retained_legacy_launchers_are_disabled_and_loopback_only_by_default():
    legacy_root = PROJECT_ROOT.parent / "2-1-2-whisper-ocr dcc"
    launcher = legacy_root / "run-lan-server.command"
    docker_compose = legacy_root / "docker-compose.yml"

    launcher_text = launcher.read_text(encoding="utf-8")
    assert "DEPRECATED / LEGACY" in launcher_text
    assert "ALLOW_LEGACY_DRAMA_STANDALONE" in launcher_text
    assert "LEGACY_DRAMA_HOST:-127.0.0.1" in launcher_text
    assert "LEGACY_DRAMA_PORT:-18080" in launcher_text
    assert "--host 0.0.0.0 --port 8080" not in launcher_text
    assert '127.0.0.1:${APP_PORT:-18080}:8080' in docker_compose.read_text(encoding="utf-8")

    env = os.environ.copy()
    env.pop("ALLOW_LEGACY_DRAMA_STANDALONE", None)
    completed = subprocess.run([str(launcher)], env=env, text=True, capture_output=True)
    assert completed.returncode == 64
    assert "EVA Session/RBAC" in completed.stderr
