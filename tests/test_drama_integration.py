from __future__ import annotations

import asyncio
from contextlib import contextmanager
import threading
import time
from pathlib import Path

import yaml

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import service
from backend.auth.middleware import AuthenticationMiddleware
from backend.plugins.drama_platform import pages
from backend.plugins.drama_platform.identity import _canonical_identity_username
from backend.plugins.drama_platform.runtime import _namespaced_endpoint, merge_runtime_config_defaults


def _guarded_client(monkeypatch, permissions: list[str], *, is_admin: bool = False) -> TestClient:
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 1,
        "username": "test-user",
        "is_admin": is_admin,
        "permissions": permissions,
    })
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)

    @app.get("/api/drama/projects")
    def projects():
        return {"ok": True}

    @app.put("/api/drama/workbench/rule-libraries/rule_1")
    def rules():
        return {"ok": True}

    @app.post("/api/drama/users")
    def users():
        return {"ok": True}

    return TestClient(app)


def test_scenario_a_eva_admin_manages_rules_without_business_access(monkeypatch):
    client = _guarded_client(monkeypatch, ["eva.account.manage", "drama.rule.manage"], is_admin=True)
    assert client.get("/api/drama/projects").status_code == 403
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 200
    assert client.post("/api/drama/users").status_code == 403


def test_scenario_b_rule_management_does_not_unlock_the_workbench(monkeypatch):
    capabilities = ["drama.rule.manage"]
    client = _guarded_client(monkeypatch, capabilities, is_admin=True)
    assert client.get("/api/drama/projects").status_code == 403
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 200


def test_scenario_c_drama_user_cannot_manage_rules_or_users(monkeypatch):
    client = _guarded_client(monkeypatch, ["drama.access"])
    assert client.get("/api/drama/projects").status_code == 200
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 403
    assert client.post("/api/drama/users").status_code == 403


def test_scenario_d_dual_admin_has_business_rules_and_user_management(monkeypatch):
    client = _guarded_client(
        monkeypatch,
        ["drama.access", "drama.rule.manage", "drama.user.manage", "eva.account.manage"],
        is_admin=True,
    )
    assert client.get("/api/drama/projects").status_code == 200
    assert client.put("/api/drama/workbench/rule-libraries/rule_1").status_code == 200
    assert client.post("/api/drama/users").status_code == 200


def test_scenario_e_unauthorized_user_is_rejected_from_api(monkeypatch):
    client = _guarded_client(monkeypatch, [])
    assert client.get("/api/drama/projects").status_code == 403


def test_direct_drama_management_page_requires_rule_capability(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 2, "permissions": ["drama.access"], "is_admin": False,
    })
    app = FastAPI()
    app.include_router(pages.router)
    assert TestClient(app).get("/ui/rules-admin").status_code == 403


def test_direct_drama_management_page_allows_rule_administrator(monkeypatch):
    monkeypatch.setattr(service, "user_from_token", lambda _token: {
        "id": 1, "permissions": ["drama.rule.manage"], "is_admin": True,
    })
    app = FastAPI()
    app.include_router(pages.router)
    assert TestClient(app).get("/ui/rules-admin").status_code == 200


def test_permission_prefixes_choose_the_narrow_management_capability():
    assert service.required_permission("/api/drama/projects") == "drama.access"
    assert service.required_permission("/api/drama/ui/rules-admin") == "drama.rule.manage"
    assert service.required_permission("/api/drama/ui/static/rules_admin.js") is None
    assert service.required_permission("/api/drama/auth/me") is None
    assert service.required_permission("/api/drama/users") == "drama.user.manage"
    assert service.required_permission("/api/drama/workbench/rule-libraries") == "drama.rule.manage"


def test_namespaced_sync_endpoint_runs_off_the_event_loop():
    event_loop_thread = threading.get_ident()

    def slow_sync_endpoint():
        return {"thread": threading.get_ident(), "url": "/api/projects"}

    payload = asyncio.run(_namespaced_endpoint(slow_sync_endpoint)())

    assert payload["thread"] != event_loop_thread
    assert payload["url"] == "/api/drama/projects"


def test_authentication_lookup_does_not_block_public_health(monkeypatch):
    lookup_started = threading.Event()

    def slow_lookup(_token):
        lookup_started.set()
        time.sleep(0.2)
        return {"id": 1, "permissions": [], "is_admin": False}

    monkeypatch.setattr(service, "user_from_token", slow_lookup)
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/private")
    def private():
        return {"ok": True}

    with TestClient(app) as client:
        private_thread = threading.Thread(target=lambda: client.get("/api/private"))
        private_thread.start()
        assert lookup_started.wait(1)
        started = time.monotonic()
        assert client.get("/api/health").status_code == 200
        assert time.monotonic() - started < 0.15
        private_thread.join()


def test_role_capability_projection_separates_eva_and_drama(monkeypatch):
    row = {
        "id": 8, "username": "role-test", "display_name": "角色测试", "email": "r@example.com",
        "avatar_text": "角", "status": 1, "access_level": 2,
    }
    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _id: (
        ["admin"], ["eva.account.manage", "drama.rule.manage"],
    ))
    eva_admin = service.public_user(object(), row)
    assert eva_admin["is_admin"] is True
    assert set(eva_admin["permissions"]) == {"eva.account.manage", "drama.rule.manage"}

    monkeypatch.setattr(service, "_roles_and_permissions", lambda _cur, _id: (
        ["drama_user"], ["drama.access"],
    ))
    drama_user = service.public_user(object(), row)
    assert drama_user["is_admin"] is False
    assert drama_user["permissions"] == ["drama.access"]


def test_legacy_identity_uses_a_stable_namespace_instead_of_raw_username():
    first, first_suffix = _canonical_identity_username("Admin")
    second, second_suffix = _canonical_identity_username("Admin")
    assert first == second
    assert first.startswith("drama__admin_")
    assert first_suffix == second_suffix
    assert first != "admin"
    assert len(first) <= 64


def test_unified_login_preserves_legacy_username_case(monkeypatch):
    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def execute(self, *_args):
            return None

        def fetchone(self):
            return None

    class Connection:
        def cursor(self):
            return Cursor()

    @contextmanager
    def fake_connection():
        yield Connection()

    submitted: list[str] = []

    def fake_legacy_login(_cur, username: str, _password: str):
        submitted.append(username)
        return {"id": 99, "is_admin": False, "permissions": ["drama.access"]}

    monkeypatch.setattr(service, "ensure_auth_schema", lambda: None)
    monkeypatch.setattr(service, "db_conn", fake_connection)
    monkeypatch.setattr(
        "backend.plugins.drama_platform.identity.authenticate_legacy_and_link",
        fake_legacy_login,
    )

    assert service.authenticate("  LW  ", "123456", expected_role="user")["id"] == 99
    assert submitted == ["LW"]


def test_runtime_config_default_merge_preserves_user_values_and_adds_new_fields(tmp_path: Path):
    template = tmp_path / "template.yaml"
    runtime = tmp_path / "runtime.yaml"
    template.write_text(
        yaml.safe_dump(
            {
                "config_schema_version": 2,
                "preprocess": {"preset": "slow", "ffmpeg_execution_timeout_sec": 1800},
                "render": {"ffmpeg_execution_timeout_sec": 7200},
            }
        ),
        encoding="utf-8",
    )
    runtime.write_text(
        yaml.safe_dump({"config_schema_version": 1, "preprocess": {"preset": "user-fast"}}),
        encoding="utf-8",
    )

    changed = merge_runtime_config_defaults(template, runtime)
    merged = yaml.safe_load(runtime.read_text(encoding="utf-8"))

    assert changed is True
    assert merged["config_schema_version"] == 2
    assert merged["preprocess"]["preset"] == "user-fast"
    assert merged["preprocess"]["ffmpeg_execution_timeout_sec"] == 1800
    assert merged["render"]["ffmpeg_execution_timeout_sec"] == 7200


def test_eva_drama_plugin_job_db_worker_complete_chain(tmp_path: Path, monkeypatch):
    """Real router/store/Worker chain with a lightweight handler, not a mocked queue."""
    from backend.plugins.drama_platform import runtime
    from drama_runtime_config import resolve_drama_runtime_paths
    from web.backend import services
    from web.backend.worker import Worker

    data_root = tmp_path / "drama"
    paths = resolve_drama_runtime_paths(
        project_root=Path(__file__).resolve().parents[1],
        overrides={
            "data_root": data_root,
            "input_root": data_root / "input",
            "output_root": data_root / "outputs",
            "config_root": data_root / "config",
            "rules_root": data_root / "config" / "rules",
            "auth_db": data_root / "auth" / "users.db",
            "job_db": data_root / "auth" / "users.db",
            "runtime_contract": data_root / "runtime-contract.json",
        },
    )
    for name, value in {
        "DRAMA_DATA_ROOT": paths.data_root,
        "DRAMA_INPUT_ROOT": paths.input_root,
        "DRAMA_OUTPUT_ROOT": paths.output_root,
        "DRAMA_CONFIG_ROOT": paths.config_root,
        "DRAMA_AUTH_DB_PATH": paths.auth_db,
        "DRAMA_JOB_DB_PATH": paths.job_db,
        "DRAMA_RULES_ROOT": paths.rules_root,
        "DRAMA_RUNTIME_LOG_PATH": paths.runtime_log,
        "DRAMA_RUNTIME_CONTRACT_PATH": paths.contract_path,
        "DRAMA_DISABLE_LEGACY_BOOTSTRAP": "1",
    }.items():
        monkeypatch.setenv(name, str(value))
    runtime.legacy_app.cache_clear()
    monkeypatch.setattr(runtime, "runtime_paths", lambda: paths)
    monkeypatch.setattr(
        service,
        "user_from_token",
        lambda _token: {
            "id": 7,
            "username": "integration-user",
            "is_admin": False,
            "permissions": ["drama.access"],
        },
    )
    project_id = services.create_project(
        name="integration",
        outputs_root=paths.output_root,
        input_root=paths.input_root,
    )["id"]
    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)
    app.include_router(runtime.api_router(), prefix="/api/drama")
    client = TestClient(app)
    client.cookies.set("eva_session", "integration-token")

    response = client.post(
        f"/api/drama/projects/{project_id}/process",
        json={"stage": "preprocess"},
    )
    assert response.status_code == 200, response.text
    submitted = response.json()
    store = runtime.legacy_app().state.job_store
    assert store.path.resolve() == paths.job_db.resolve()
    assert store.get(submitted["job_id"])["status"] == "queued"

    worker = Worker(
        store,
        outputs_root=paths.output_root,
        input_root=paths.input_root,
        handler=lambda *_args: {"validation_status": "stage_completed"},
    )
    worker.acquire()
    try:
        item = worker.tick()
        assert item["job_id"] == submitted["job_id"]
        worker.execute(item)
    finally:
        worker.close()
        runtime.legacy_app.cache_clear()

    completed = client.get(f"/api/drama/jobs/{submitted['job_id']}")
    assert completed.status_code == 200, completed.text
    assert completed.json()["job"]["status"] == "completed"
