from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
DRAMA_ENV_NAMES = (
    "DRAMA_DATA_ROOT", "DRAMA_INPUT_ROOT", "DRAMA_OUTPUT_ROOT", "DRAMA_CONFIG_ROOT",
    "DRAMA_AUTH_DB_PATH", "DRAMA_JOB_DB_PATH", "DRAMA_RULES_ROOT",
    "DRAMA_RUNTIME_LOG_PATH", "DRAMA_RUNTIME_CONTRACT_PATH", "DRAMA_DISABLE_LEGACY_BOOTSTRAP",
)


@pytest.fixture(autouse=True)
def _preserve_process_drama_environment():
    original = {name: os.environ.get(name) for name in DRAMA_ENV_NAMES}
    yield
    for name, value in original.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (OSError, ProcessLookupError):
        return False
    return True


def _wait_until(predicate, *, timeout: float = 20, interval: float = 0.1) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("condition did not become true before timeout")


def _isolated_runtime_env(tmp_path: Path) -> dict[str, str]:
    data_root = tmp_path / "drama"
    config_root = data_root / "config"
    shutil.copytree(ROOT / "drama_runtime" / "config", config_root)
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    return {
        **os.environ,
        "EVA_ENV_FILE": str(env_file),
        "MYSQL_HOST": "127.0.0.1",
        "MYSQL_PORT": "1",
        "MYSQL_USER": "unavailable",
        "MYSQL_PASSWORD": "unavailable",
        "MYSQL_DATABASE": "unavailable",
        "EVA_MYSQL_CONNECT_TIMEOUT_SECONDS": "1",
        "EVA_MYSQL_READ_TIMEOUT_SECONDS": "1",
        "EVA_MYSQL_WRITE_TIMEOUT_SECONDS": "1",
        "DRAMA_DATA_ROOT": str(data_root),
        "DRAMA_INPUT_ROOT": str(data_root / "input"),
        "DRAMA_OUTPUT_ROOT": str(data_root / "outputs"),
        "DRAMA_CONFIG_ROOT": str(config_root),
        "DRAMA_RULES_ROOT": str(config_root / "rules"),
        "DRAMA_AUTH_DB_PATH": str(data_root / "auth" / "users.db"),
        "DRAMA_JOB_DB_PATH": str(data_root / "auth" / "users.db"),
        "DRAMA_RUNTIME_CONTRACT_PATH": str(tmp_path / "runtime-contract.json"),
        "PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "drama_runtime"))),
    }


def test_liveness_is_fast_when_mysql_is_unavailable(monkeypatch):
    import backend.runtime_health as health
    from backend.main import app

    monkeypatch.setattr(health, "mysql_component", lambda: {"status": "unavailable", "error": "offline"})
    started = time.monotonic()
    response = TestClient(app).get("/api/health/live")

    assert response.status_code == 200
    assert response.json() == {"alive": True, "service": "EvaDance"}
    assert time.monotonic() - started < 0.25


def test_readiness_reports_mysql_and_worker_components(monkeypatch):
    import backend.runtime_health as health
    from backend.main import app

    monkeypatch.setattr(health, "mysql_component", lambda: {"status": "unavailable", "error": "offline"})
    monkeypatch.setattr(health, "drama_runtime_component", lambda: {"status": "ok"})
    monkeypatch.setattr(health, "drama_db_component", lambda: {"status": "ok", "jobs": {"queued": 2}})
    monkeypatch.setattr(health, "drama_worker_component", lambda: {"status": "stale", "stale": True})

    response = TestClient(app).get("/api/health/ready")

    assert response.status_code == 503
    payload = response.json()
    assert payload["ready"] is False
    assert payload["components"]["backend"]["status"] == "ok"
    assert payload["components"]["mysql"]["status"] == "unavailable"
    assert payload["components"]["drama_db"]["jobs"]["queued"] == 2
    assert payload["components"]["drama_worker"]["status"] == "stale"


def test_lifespan_does_not_wait_for_slow_initialization(monkeypatch):
    import backend.main as main

    finished = False

    def slow_initialization():
        nonlocal finished
        time.sleep(0.6)
        finished = True

    monkeypatch.setattr(main, "run_startup_initialization", slow_initialization)
    started = time.monotonic()
    with TestClient(main.app) as client:
        assert client.get("/api/health/live").status_code == 200
        assert time.monotonic() - started < 0.3
        assert finished is False


def test_auth_dependency_failure_returns_503(monkeypatch):
    from backend.auth import service
    from backend.main import app

    monkeypatch.setattr(service, "user_from_token", lambda _token: (_ for _ in ()).throw(ConnectionError("mysql down")))
    response = TestClient(app).get("/api/catalog")

    assert response.status_code == 503
    assert response.json()["dependency"] == "mysql"


def test_watchdog_uses_liveness_and_never_uses_broad_process_kills():
    watchdog = (ROOT / "scripts" / "backend-watchdog.sh").read_text(encoding="utf-8")
    starter = (ROOT / "scripts" / "start-backend.sh").read_text(encoding="utf-8")
    stopper = (ROOT / "scripts" / "stop-backend.sh").read_text(encoding="utf-8")

    assert "/api/health/live" in watchdog
    assert "/api/health/live" in starter
    assert "pkill" not in watchdog
    assert "pkill" not in starter
    assert "pkill" not in stopper
    assert "kill_port_listeners" not in watchdog
    assert "TERM_GRACE" in watchdog
    assert "pid=" in watchdog and "ppid=" in watchdog and "pgid=" in watchdog


def test_frontend_exit_is_decoupled_from_backend_and_worker():
    root_start = (ROOT / "start.sh").read_text(encoding="utf-8")

    assert "start-services.sh\" local" in root_start
    assert "trap cleanup EXIT" not in root_start
    assert "stop-drama-worker.sh" not in root_start
    assert "stop-backend.sh" not in root_start


def test_all_modes_use_the_unified_service_launcher():
    expected = {
        "start.sh": "local",
        "scripts/lan/host-start.sh": "lan-host",
        "scripts/lan/client-start.sh": "client",
        "scripts/start-public.sh": "public",
    }
    for relative, mode in expected.items():
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert f'start-services.sh\" {mode}' in text

    launcher = (ROOT / "scripts" / "start-services.sh").read_text(encoding="utf-8")
    assert "local|lan-host|public" in launcher
    assert "client)" in launcher
    assert "start-drama-worker.sh" in launcher


def test_local_and_lan_host_include_worker_but_client_is_explicitly_backend_only():
    launcher = (ROOT / "scripts" / "start-services.sh").read_text(encoding="utf-8")

    assert 'START_WORKER="1"' in launcher
    assert 'START_WORKER="0"' in launcher
    assert "Client mode: Drama Worker is not started" in launcher


def test_worker_readiness_detects_stale_heartbeat(tmp_path):
    from backend.runtime_health import worker_status_path, drama_worker_component
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.auth import AuthStore
    from web.backend.job_store import JobStore

    data_root = tmp_path / "drama"
    paths = resolve_drama_runtime_paths(
        project_root=ROOT,
        overrides={
            "data_root": data_root,
            "input_root": data_root / "input",
            "output_root": data_root / "outputs",
            "config_root": data_root / "config",
            "rules_root": data_root / "config" / "rules",
            "auth_db": data_root / "auth" / "users.db",
            "job_db": data_root / "auth" / "users.db",
        },
    )
    AuthStore(paths.auth_db)
    JobStore(paths.job_db)
    status_path = worker_status_path(paths)
    status_path.write_text(
        json.dumps({
            "service": "drama-worker",
            "worker_pid": os.getpid(),
            "supervisor_pid": os.getpid(),
            "heartbeat_at": time.time() - 120,
            "project_root": str(ROOT),
        }),
        encoding="utf-8",
    )

    status = drama_worker_component(paths=paths, stale_after=30, verify_processes=False)

    assert status["status"] == "stale"
    assert status["stale"] is True
    assert status["heartbeat_age_seconds"] >= 119
    assert status["jobs"] == {}


def test_mysql_unavailable_does_not_stop_live_drama_worker(tmp_path, monkeypatch):
    import backend.runtime_health as health
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend.job_store import JobStore
    from web.backend.worker import Worker

    data_root = tmp_path / "drama"
    paths = resolve_drama_runtime_paths(
        project_root=ROOT,
        overrides={
            "data_root": data_root,
            "input_root": data_root / "input",
            "output_root": data_root / "outputs",
            "config_root": data_root / "config",
            "rules_root": data_root / "config" / "rules",
            "auth_db": data_root / "auth" / "users.db",
            "job_db": data_root / "auth" / "users.db",
        },
    )
    for directory in (paths.input_root, paths.output_root, paths.config_root, paths.rules_root):
        directory.mkdir(parents=True, exist_ok=True)
    worker = Worker(
        JobStore(paths.job_db),
        outputs_root=paths.output_root,
        input_root=paths.input_root,
        heartbeat=.03,
    )
    thread = threading.Thread(target=worker.run)
    thread.start()
    try:
        _wait_until(lambda: health.worker_status_path(paths).is_file(), timeout=5)
        monkeypatch.setattr(health, "_paths", lambda: paths)
        monkeypatch.setattr(
            health,
            "mysql_component",
            lambda: {"status": "unavailable", "error": "network unreachable"},
        )
        monkeypatch.setattr(health, "_process_matches", lambda *_args: True)

        payload = health.readiness_snapshot()

        assert payload["components"]["mysql"]["status"] == "unavailable"
        assert payload["components"]["drama_worker"]["status"] == "ok"
        assert thread.is_alive()
    finally:
        worker.stop_event.set()
        thread.join(5)
    assert not thread.is_alive()


def test_worker_supervisor_records_child_and_shutdown_protocol():
    worker = (ROOT / "drama_runtime" / "web" / "backend" / "worker.py").read_text(encoding="utf-8")
    stopper = (ROOT / "scripts" / "stop-drama-worker.sh").read_text(encoding="utf-8")

    assert "WORKBENCH_WORKER_CHILD_PID_FILE" in worker
    assert "shutdown_reason" in worker
    assert "child.wait" in worker
    assert "DRAMA_WORKER_STOP_GRACE" in stopper
    assert "worker-child" in stopper
    assert "kill -9" in stopper


def test_start_scripts_validate_pid_identity_not_only_kill_zero():
    for relative in ("scripts/start-backend.sh", "scripts/start-drama-worker.sh"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "service_pid_matches" in text
        assert "service_pid_start_time" in text

    common = (ROOT / "scripts" / "service-common.sh").read_text(encoding="utf-8")
    assert '[ -f "$meta_file" ] || return 1' in common


def test_mysql_connection_defaults_are_bounded(monkeypatch):
    from backend import db

    monkeypatch.setenv("EVA_MYSQL_CONNECT_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("EVA_MYSQL_READ_TIMEOUT_SECONDS", "4")
    monkeypatch.setenv("EVA_MYSQL_WRITE_TIMEOUT_SECONDS", "4")
    assert db.connection_timeouts() == {"connect": 2, "read": 4, "write": 4}


def test_real_watchdog_does_not_restart_live_backend_when_mysql_is_down(tmp_path):
    port = _free_port()
    env = _isolated_runtime_env(tmp_path)
    env.update({
        "EVA_BACKEND_HOST": "127.0.0.1",
        "EVA_BACKEND_PORT": str(port),
        "EVA_BACKEND_LIVE_URL": f"http://127.0.0.1:{port}/api/health/live",
        "EVA_BACKEND_CHECK_INTERVAL": "1",
        "EVA_BACKEND_FAIL_THRESHOLD": "2",
        "EVA_BACKEND_STARTUP_GRACE": "20",
        "EVA_BACKEND_TERM_GRACE": "5",
        "EVA_BACKEND_RESTART_BACKOFF": "1",
        "EVA_BACKEND_MAX_BACKOFF": "2",
        "EVA_BACKEND_PIDFILE": str(tmp_path / "backend.pid"),
        "EVA_BACKEND_WATCHDOG_PIDFILE": str(tmp_path / "watchdog.pid"),
        "EVA_BACKEND_STOP_FLAG": str(tmp_path / "watchdog.stop"),
        "EVA_BACKEND_LOG": str(tmp_path / "backend.log"),
        "EVA_BACKEND_WATCHDOG_LOG": str(tmp_path / "watchdog.log"),
        "DRAMA_WORKER_STATUS_PATH": str(tmp_path / "missing-worker.json"),
    })
    watchdog = subprocess.Popen(
        [str(ROOT / "scripts" / "backend-watchdog.sh")],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    backend_pid = 0
    try:
        live_url = f"http://127.0.0.1:{port}/api/health/live"
        _wait_until(lambda: _url_status(live_url) == 200, timeout=30)
        backend_pid = int((tmp_path / "backend.pid").read_text().strip())

        with pytest.raises(HTTPError) as unavailable:
            urlopen(f"http://127.0.0.1:{port}/api/health/ready", timeout=5)
        assert unavailable.value.code == 503
        readiness = json.loads(unavailable.value.read().decode("utf-8"))
        assert readiness["components"]["mysql"]["status"] == "unavailable"

        duplicate = subprocess.run(
            [str(ROOT / "scripts" / "start-backend.sh")],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
        )
        assert duplicate.returncode == 0
        assert "already running" in duplicate.stdout
        time.sleep(4)
        assert int((tmp_path / "backend.pid").read_text().strip()) == backend_pid
        assert _process_alive(backend_pid)
    finally:
        subprocess.run(
            [str(ROOT / "scripts" / "stop-backend.sh")],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=15,
        )
        try:
            watchdog.wait(timeout=10)
        except subprocess.TimeoutExpired:
            watchdog.kill()
            watchdog.wait(timeout=5)

    assert backend_pid and not _process_alive(backend_pid)


def _url_status(url: str) -> int | None:
    try:
        with urlopen(url, timeout=1) as response:
            return response.status
    except Exception:  # noqa: BLE001 - polling helper.
        return None


def test_worker_supervisor_is_singleton_and_stop_leaves_no_orphan(tmp_path):
    from drama_runtime_config import resolve_drama_runtime_paths, write_api_runtime_contract

    env = _isolated_runtime_env(tmp_path)
    paths = resolve_drama_runtime_paths(project_root=ROOT, environ=env)
    write_api_runtime_contract(paths)
    env.update({
        "DRAMA_WORKER_PID_FILE": str(tmp_path / "supervisor.pid"),
        "DRAMA_WORKER_CHILD_PID_FILE": str(tmp_path / "worker.pid"),
        "DRAMA_WORKER_LOG": str(tmp_path / "worker.log"),
        "DRAMA_WORKER_STOP_GRACE": "5",
        "DRAMA_WORKER_CHILD_TERM_GRACE": "3",
    })
    start = [str(ROOT / "scripts" / "start-drama-worker.sh")]
    stop = [str(ROOT / "scripts" / "stop-drama-worker.sh")]
    supervisor_pid = child_pid = 0
    try:
        first = subprocess.run(start, cwd=ROOT, env=env, text=True, capture_output=True, timeout=20)
        assert first.returncode == 0, first.stdout + first.stderr
        _wait_until(lambda: (tmp_path / "worker.pid").is_file(), timeout=10)
        supervisor_pid = int((tmp_path / "supervisor.pid").read_text().strip())
        child_pid = int((tmp_path / "worker.pid").read_text().strip())

        second = subprocess.run(start, cwd=ROOT, env=env, text=True, capture_output=True, timeout=10)
        assert second.returncode == 0
        assert "already running" in second.stdout
        assert int((tmp_path / "supervisor.pid").read_text().strip()) == supervisor_pid
        assert _process_alive(supervisor_pid) and _process_alive(child_pid)

        stopped = subprocess.run(stop, cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        _wait_until(lambda: not _process_alive(supervisor_pid) and not _process_alive(child_pid), timeout=10)
    finally:
        subprocess.run(stop, cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)
        for pid in (child_pid, supervisor_pid):
            if pid and _process_alive(pid):
                os.kill(pid, 9)


def test_worker_close_invokes_whisper_and_ocr_shutdown(tmp_path, monkeypatch):
    from slicer.subtitle_gen import ocr_process, whisper_process
    from web.backend.job_store import JobStore
    from web.backend.worker import Worker

    calls: list[str] = []
    monkeypatch.setattr(whisper_process, "shutdown_whisper_process_service", lambda: calls.append("whisper"))
    monkeypatch.setattr(ocr_process, "shutdown_ocr_process_service", lambda: calls.append("ocr"))
    worker = Worker(JobStore(tmp_path / "users.db"), outputs_root=tmp_path / "out", input_root=tmp_path / "in")

    worker.close()

    assert calls == ["whisper", "ocr"]
