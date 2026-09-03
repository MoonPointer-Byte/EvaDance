"""Satori BI API 客户端"""

from __future__ import annotations

import logging
from typing import Any

import requests

from backend.integrations.direct_session import direct_session

logger = logging.getLogger(__name__)


class SatoriClient:
    """封装 Satori BI 平台的 HTTP 接口。"""

    def __init__(self, base_url: str, session_cookie: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.session = direct_session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
            }
        )
        if session_cookie:
            self.session.cookies.set("session", session_cookie)

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _init_csrf(self) -> None:
        """访问登录页以获取 CSRF token。"""
        self.session.get(self._url("/login"), timeout=30)
        csrf = self.session.cookies.get("csrf_token")
        if csrf:
            self.session.headers["X-CSRF-TOKEN"] = csrf

    def login(self, email: str, password: str) -> bool:
        """使用邮箱密码登录，成功返回 True。"""
        self._init_csrf()
        resp = self.session.post(
            self._url("/api/login"),
            json={"email": email, "password": password},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0:
            logger.info("登录成功")
            return True
        raise RuntimeError(f"登录失败: {data.get('msg', data)}")

    def verify_session(self) -> bool:
        """验证当前 session 是否有效。"""
        self._init_csrf()
        resp = self.session.get(self._url("/api/user/"), timeout=30)
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and data.get("id"):
                logger.info("Session 有效，用户: %s", data.get("name", data.get("email")))
                return True
        return False

    def get_dashboard(self, dashboard_id: int) -> dict[str, Any]:
        """获取仪表盘详情（含 widgets）。"""
        resp = self.session.get(
            self._url(f"/api/dashboards/{dashboard_id}"),
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()

    def get_page_parameters(self, dashboard_id: int) -> list[dict[str, Any]]:
        """获取仪表盘筛选参数定义。"""
        resp = self.session.get(
            self._url(f"/api/page/{dashboard_id}/parameter"),
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        return data if isinstance(data, list) else []

    def get_dashboard_group(self, group_id: int) -> dict[str, Any]:
        """获取仪表盘组详情。"""
        resp = self.session.get(
            self._url(f"/api/dashboard_group_detail/{group_id}"),
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()

    def execute_query(
        self,
        query_id: int,
        parameters: dict[str, Any] | None = None,
        max_age: int = 0,
    ) -> dict[str, Any]:
        """同步执行查询并直接返回结果（推荐）。"""
        payload = {
            "parameters": parameters or {},
            "max_age": max_age,
        }
        resp = self.session.post(
            self._url(f"/api/queries/{query_id}/sync_results"),
            json=payload,
            timeout=300,
        )
        resp.raise_for_status()
        return resp.json()

    def batch_query_results(
        self,
        queries: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """批量执行查询。"""
        resp = self.session.post(
            self._url("/api/batch_query_results"),
            json={"queries": queries},
            timeout=300,
        )
        resp.raise_for_status()
        return resp.json()

    def fetch_widget_data(
        self,
        query_id: int,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """同步执行查询并返回 widget 数据。"""
        try:
            return self.execute_query(query_id, parameters)
        except requests.HTTPError as exc:
            detail = ""
            if exc.response is not None:
                try:
                    detail = exc.response.json()
                except Exception:
                    detail = exc.response.text
            logger.warning("查询 %s 失败: %s", query_id, detail)
            return None
