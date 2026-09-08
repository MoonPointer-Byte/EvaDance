"""Satori BI API 客户端"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import requests

from backend.integrations.direct_session import direct_session

logger = logging.getLogger(__name__)


class SatoriClient:
    """封装 Satori BI 平台的 HTTP 接口。"""

    def __init__(self, base_url: str, session_cookie: str | None = None):
        self.base_url = base_url.rstrip("/")
        self._host = (urlparse(self.base_url).hostname or "").strip().lower()
        self._session_cookie = (session_cookie or "").strip() or None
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
        self._apply_session_cookie()

    def _clear_named_cookies(self, name: str) -> None:
        """删掉 jar 里所有同名 cookie，避免 get() 抛 multiple cookies。"""
        jar = self.session.cookies
        for cookie in list(jar):
            if cookie.name != name:
                continue
            try:
                jar.clear(cookie.domain, cookie.path, cookie.name)
            except KeyError:
                pass

    def _get_cookie(self, name: str) -> str | None:
        """按域名优先取同名 cookie；无冲突时返回唯一值。"""
        matches = [c for c in self.session.cookies if c.name == name and c.value]
        if not matches:
            return None
        if len(matches) == 1:
            return str(matches[0].value)
        host = self._host
        for c in matches:
            domain = (c.domain or "").lstrip(".").lower()
            if host and (domain == host or host.endswith(domain)):
                return str(c.value)
        return str(matches[-1].value)

    def _apply_session_cookie(self) -> None:
        """写入 / 恢复 session，避免访问 /login 后被匿名 cookie 覆盖。"""
        if not self._session_cookie:
            return
        self._clear_named_cookies("session")
        # 显式带上域名，后续响应不会再堆出多个无域名的 session
        kwargs: dict[str, Any] = {"path": "/"}
        if self._host:
            kwargs["domain"] = self._host
        self.session.cookies.set("session", self._session_cookie, **kwargs)

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _init_csrf(self) -> None:
        """访问登录页以获取 CSRF token（仅邮箱密码登录需要）。"""
        self.session.get(self._url("/login"), timeout=30)
        csrf = self._get_cookie("csrf_token")
        if csrf:
            self.session.headers["X-CSRF-TOKEN"] = csrf
        # /login 可能下发匿名 session，若已有业务 cookie 则写回
        self._apply_session_cookie()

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
            # 登录成功后以服务端下发的 session 为准
            new_sess = self._get_cookie("session")
            if new_sess:
                self._session_cookie = new_sess
                self._apply_session_cookie()
            logger.info("登录成功")
            return True
        raise RuntimeError(f"登录失败: {data.get('msg', data)}")

    def verify_session(self) -> bool:
        """验证当前 session 是否有效（不走 /login，避免冲掉 cookie）。"""
        self._apply_session_cookie()
        resp = self.session.get(self._url("/api/user/"), timeout=30)
        if resp.status_code != 200:
            logger.warning("Session 校验失败 HTTP %s", resp.status_code)
            return False
        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            logger.warning("Session 校验返回非 JSON（可能未登录或 cookie 失效）")
            return False
        if isinstance(data, dict) and data.get("id"):
            logger.info("Session 有效，用户: %s", data.get("name", data.get("email")))
            return True
        return False

    def _raise_for_api(self, resp: requests.Response, *, what: str) -> None:
        if resp.status_code == 403:
            raise RuntimeError(
                f"{what} 返回 403：当前账号对该资源无 API 权限。"
                "浏览器能打开不代表 API Cookie 可用，请换有权限账号重新复制 session。"
            )
        if resp.status_code in (401, 302):
            raise RuntimeError(f"{what} 未登录或 session 已失效，请重新从 Chrome 复制 session Cookie")
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            snippet = (resp.text or "")[:180].replace("\n", " ")
            raise RuntimeError(f"{what} HTTP {resp.status_code}: {snippet}") from exc
        ctype = (resp.headers.get("content-type") or "").lower()
        text = (resp.text or "").lstrip()
        if "json" not in ctype and text and not text.startswith(("{", "[")):
            raise RuntimeError(
                f"{what} 返回非 JSON（多为登录页 HTML），请更新 Satori Session Cookie 后重试"
            )

    def get_dashboard(self, dashboard_id: int) -> dict[str, Any]:
        """获取仪表盘详情（含 widgets）。"""
        self._apply_session_cookie()
        resp = self.session.get(
            self._url(f"/api/dashboards/{dashboard_id}"),
            timeout=60,
        )
        self._raise_for_api(resp, what=f"GET /api/dashboards/{dashboard_id}")
        try:
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                f"看板 {dashboard_id} 响应无法解析为 JSON，请检查登录 Cookie 是否有效"
            ) from exc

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
        self._apply_session_cookie()
        payload = {
            "parameters": parameters or {},
            "max_age": max_age,
        }
        resp = self.session.post(
            self._url(f"/api/queries/{query_id}/sync_results"),
            json=payload,
            timeout=300,
        )
        self._raise_for_api(resp, what=f"POST /api/queries/{query_id}/sync_results")
        try:
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"查询 {query_id} 响应无法解析为 JSON，请检查登录 Cookie") from exc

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
