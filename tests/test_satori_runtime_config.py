from __future__ import annotations

import pytest

from backend.integrations.satori_scraper import config_manager
from backend.integrations.satori_scraper.client import (
    SATORI_BASE_URL,
    normalize_satori_base_url,
)
from backend.integrations.satori_scraper.scraper import (
    map_business_fields,
    parse_query_result,
)
from backend.services import cred_settings_store


@pytest.mark.parametrize(
    "value",
    [
        "https://xmp.mobvista.com",
        "https://xmp.mobvista.com/creative/manage",
        "https://satori-bi.shortswave.com/login",
        "https://satori-bi.shortswave.com/api/login",
        "https://satori-bi.shortswave.com/dashboard_group/11/135",
        "https://satori-bi.example.com",
    ],
)
def test_satori_base_url_rejects_non_api_roots(value: str) -> None:
    with pytest.raises(ValueError, match="当前 Satori Base URL 配置无效"):
        normalize_satori_base_url(value)


def test_satori_base_url_accepts_only_the_service_root() -> None:
    assert normalize_satori_base_url(SATORI_BASE_URL) == SATORI_BASE_URL
    assert normalize_satori_base_url(f"{SATORI_BASE_URL}/") == SATORI_BASE_URL


def test_td_runtime_settings_do_not_inherit_another_modules_process_env(monkeypatch) -> None:
    monkeypatch.setenv("SATORI_BASE_URL", "https://xmp.mobvista.com/creative/manage")
    monkeypatch.setattr(
        cred_settings_store,
        "ensure_row",
        lambda table: {
            "satori_base_url": SATORI_BASE_URL if table == "td_settings" else "",
            "satori_email": "td@example.invalid",
            "satori_password": "secret",
            "satori_session_cookie": "cookie",
        },
    )

    runtime = cred_settings_store.resolve_satori_runtime("td_settings")

    assert runtime.base_url == SATORI_BASE_URL
    assert runtime.source_table == "td_settings"


def test_request_runtime_config_wins_over_shared_config(monkeypatch) -> None:
    monkeypatch.setattr(
        config_manager,
        "load_config",
        lambda _path: {
            "base_url": "https://xmp.mobvista.com/creative/manage",
            "dashboard_id": 116,
        },
    )

    effective = config_manager.get_effective_config(
        "unused.yaml",
        runtime_config={"base_url": SATORI_BASE_URL, "email": "td@example.invalid"},
    )

    assert effective["base_url"] == SATORI_BASE_URL
    assert effective["email"] == "td@example.invalid"


class _FakeClient:
    verify_result = True
    login_error: Exception | None = None
    instances: list["_FakeClient"] = []

    def __init__(self, base_url: str, session_cookie: str | None = None):
        self.base_url = base_url
        self.session_cookie = session_cookie
        self.login_calls: list[tuple[str, str]] = []
        self.__class__.instances.append(self)

    def verify_session(self, dashboard_id: int | None = None) -> bool:
        return self.verify_result

    def login(self, email: str, password: str) -> bool:
        self.login_calls.append((email, password))
        if self.login_error:
            raise self.login_error
        return True


@pytest.fixture(autouse=True)
def _reset_fake_client() -> None:
    _FakeClient.instances.clear()
    _FakeClient.verify_result = True
    _FakeClient.login_error = None


def _auth_config() -> dict[str, str]:
    return {
        "base_url": SATORI_BASE_URL,
        "email": "person@example.invalid",
        "password": "secret",
        "session_cookie": "cookie",
    }


def test_valid_cookie_skips_password_login(monkeypatch) -> None:
    monkeypatch.setattr(config_manager, "SatoriClient", _FakeClient)

    client = config_manager.create_client(_auth_config())

    assert client.login_calls == []


def test_invalid_cookie_falls_back_to_password_login(monkeypatch) -> None:
    monkeypatch.setattr(config_manager, "SatoriClient", _FakeClient)
    _FakeClient.verify_result = False

    client = config_manager.create_client(_auth_config())

    assert client.login_calls == [("person@example.invalid", "secret")]


def test_authentication_failure_is_explicit(monkeypatch) -> None:
    monkeypatch.setattr(config_manager, "SatoriClient", _FakeClient)
    _FakeClient.verify_result = False
    _FakeClient.login_error = RuntimeError("login rejected")

    with pytest.raises(RuntimeError, match="session_cookie 无效，且邮箱密码登录失败"):
        config_manager.create_client(_auth_config())


def test_json_response_preserves_business_fields_for_mapping() -> None:
    raw = {
        "query_result": {
            "data": {
                "columns": [
                    {"name": "spend", "friendly_name": "消耗"},
                    {"name": "roi", "friendly_name": "ROI"},
                    {"name": "ipu", "friendly_name": "IPU"},
                    {"name": "episode_no", "friendly_name": "集数"},
                    {"name": "first_spend_date", "friendly_name": "最早投放日期"},
                ],
                "rows": [
                    {
                        "spend": 100,
                        "roi": 1.25,
                        "ipu": 3.5,
                        "episode_no": 8,
                        "first_spend_date": "2026-09-01",
                    }
                ],
            }
        }
    }

    df = parse_query_result(raw, ["*"])

    assert list(df.columns) == ["消耗", "ROI", "IPU", "集数", "最早投放日期"]
    assert df.iloc[0].to_dict() == {
        "消耗": 100,
        "ROI": 1.25,
        "IPU": 3.5,
        "集数": 8,
        "最早投放日期": "2026-09-01",
    }


def test_actual_dashboard_116_columns_only_map_spend_and_roi() -> None:
    mapped = map_business_fields(["日期", "优化师", "rn", "消耗", "首日收入", "GP1", "ROI0"])

    assert mapped == {
        "spend": "消耗",
        "roi": "ROI0",
        "ipu": None,
        "ipu_episode": None,
        "first_delivery_date": None,
        "delivery_days": None,
    }
