"""XMP Open API 客户端（素材库 / Creative Library）。

鉴权：sign = md5(client_secret + timestamp)，timestamp 有效期约 30s
协议：https://help-xmp.mobvista.com/en/docs/4oMxJW
素材库：https://help-xmp.mobvista.com/docs/material_library_api
英文：https://help-xmp.mobvista.com/en/docs/tCVCTB
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from backend.integrations.direct_session import direct_session

logger = logging.getLogger(__name__)

DEFAULT_BASE = "https://xmp-open.mobvista.com"
# 当前中文官方素材文档：全部素材接口共享40 QPM。
MIN_INTERVAL_SEC = 1.6


class XmpApiError(RuntimeError):
    def __init__(self, message: str, *, code: int | None = None, raw: Any = None):
        super().__init__(message)
        self.code = code
        self.raw = raw


class XmpClient:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        base_url: str = DEFAULT_BASE,
        timeout: float = 45.0,
        min_interval_sec: float | None = None,
    ) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.timeout = timeout
        self.min_interval_sec = (
            float(min_interval_sec) if min_interval_sec is not None else MIN_INTERVAL_SEC
        )
        self._session = direct_session()
        self._last_call = 0.0
        if not self.client_id or not self.client_secret:
            raise XmpApiError("缺少 client_id 或 client_secret")

    def _throttle(self) -> None:
        from .rate_limit import reserve
        reserve(self.base_url,self.client_id,self.min_interval_sec)

    def _sign_payload(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        # 协议：每次请求现算 timestamp；超时约 30s 会返回 time out / 400001
        ts = int(time.time())
        sign = hashlib.md5(f"{self.client_secret}{ts}".encode("utf-8")).hexdigest()
        body: dict[str, Any] = {
            "client_id": self.client_id,
            "timestamp": ts,
            "sign": sign,
        }
        if extra:
            body.update(extra)
        return body

    def post(self, path: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        from backend.plugins.tools_xmp_creative.sync_lease import CURRENT
        lease=CURRENT.get()
        if lease is not None:lease.assert_valid()
        self._throttle()
        if lease is not None:lease.assert_valid()
        url = f"{self.base_url}{path}"
        payload = self._sign_payload(extra)
        try:
            resp = self._session.post(url, json=payload, timeout=(10.0, self.timeout))
        except Exception as exc:  # noqa: BLE001
            self._last_call = time.monotonic()
            name = type(exc).__name__
            msg = str(exc)
            if "timed out" in msg.lower() or "Timeout" in name:
                raise XmpApiError(
                    "连接 XMP Open API 超时（请求已发出但长时间无响应）。"
                    "企业素材库 folder/list 全量拉取易卡住；请改用按日期的 material/list。"
                    "若仍超时：开 VPN / 勾选「使用系统代理」/ 换热点。"
                    f" 详情: {name}"
                ) from exc
            raise XmpApiError(f"请求 XMP 失败: {name}") from exc
        finally:
            self._last_call = time.monotonic()
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise XmpApiError(
                f"XMP 响应非 JSON HTTP {resp.status_code}: {resp.text[:300]}",
            ) from exc
        if not isinstance(data,dict):raise XmpApiError("XMP响应格式无效")
        code = data.get("code")
        if resp.status_code >= 400 or (code is not None and int(code) != 0):
            msg = str(data.get("msg") or data.get("message") or resp.text[:300] or "请求失败")
            raise XmpApiError(
                msg,
                code=resp.status_code if resp.status_code>=400 else int(code),
                raw=data,
            )
        return data if isinstance(data, dict) else {"code": 0, "data": data}

    def read_retry(self,call,*,retry_rate_limit=False,**kwargs):
        for attempt in range(3):
            try:return call(**kwargs)
            except XmpApiError as exc:
                limited=exc.code==429 or '频繁' in str(exc) or 'frequent' in str(exc).lower()
                # Vendor intermittently fails to READ the API response body.
                # Only retry read-only calls; never retry auth/permission errors.
                body_read_failed='read web api response body error' in str(exc).lower()
                forbidden=exc.code in (401,403)
                retryable=(retry_rate_limit if limited else
                    (not forbidden and (body_read_failed or exc.code is None
                                        or exc.code in (500,502,503,504))))
                if attempt==2 or not retryable:raise
                time.sleep(60 if limited else 2**attempt)

    def list_tags(self, *, page: int = 1, page_size: int = 10) -> list[dict[str, Any]]:
        """POST /v1/media/tag/list — 轻量接口，适合连通性探测。"""
        raw = self.post(
            "/v1/media/tag/list",
            {"page": int(page), "page_size": min(max(int(page_size), 1), 1000)},
        )
        rows = raw.get("data") or []
        return rows if isinstance(rows, list) else []

    def list_folders(
        self,
        *,
        folder_type: int = 2,
        parent_folder_id: list[int] | int | None = None,
        user_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """POST /v1/media/folder/list

        注意：企业库 folder_type=2 全量树在部分账号上会长时间无响应；
        优先用 material/list 按日期拉取并读返回里的 folder_name。
        """
        extra: dict[str, Any] = {"folder_type": int(folder_type)}
        if parent_folder_id is not None:
            if isinstance(parent_folder_id, list):
                extra["parent_folder_id"] = [int(x) for x in parent_folder_id]
            else:
                # 英文文档示例有时写成单个 int；中文为数组。两者都尝试数组更稳。
                extra["parent_folder_id"] = [int(parent_folder_id)]
        if user_id is not None:
            extra["user_id"] = int(user_id)
        raw = self.post("/v1/media/folder/list", extra)
        rows = raw.get("data") or []
        return rows if isinstance(rows, list) else []

    def list_materials_page(
        self,
        *,
        page: int = 1,
        page_size: int = 100,
        is_deleted: int = 0,
        folder_id: list[int] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        start_date_up: str | None = None,
        end_date_up: str | None = None,
        user_material_id: list[Any] | None = None,
        md5_file_id: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """POST /v2/media/material/list（v1 已弃用）

        除 is_deleted / page / page_size 外至少传一个过滤条件。
        创建日跨度最长 30 天；大跨度 + 大 page_size 易超时，建议按天/小页拉取。
        """
        extra: dict[str, Any] = {
            "page": int(page),
            "page_size": min(max(int(page_size), 1), 1000),
            "is_deleted": int(is_deleted),
        }
        if folder_id:
            extra["folder_id"] = [int(x) for x in folder_id]
        if start_date and end_date:
            extra["start_date"] = start_date
            extra["end_date"] = end_date
        if start_date_up and end_date_up:
            extra["start_date_up"] = start_date_up
            extra["end_date_up"] = end_date_up
        if user_material_id:
            # XMP documents local IDs as a JSON array, but the live Go API
            # expects each element to be int64, not a numeric string.
            # Using strings makes all forced identity checks fail with a
            # BindAndValid unmarshal error and blocks safe deletion checking.
            ids = []
            for value in user_material_id:
                text = str(value)
                if not text.isascii() or not text.isdecimal() or not 0 < int(text) <= 2**63 - 1:
                    raise XmpApiError("Local ID必须是正整数（int64）")
                ids.append(int(text))
            extra["user_material_id"] = ids
        if md5_file_id:
            extra["md5_file_id"] = list(md5_file_id)

        filters = {k for k in extra if k not in {"page", "page_size", "is_deleted"}}
        if not filters:
            raise XmpApiError("素材列表需至少提供 folder_id 或日期等过滤条件")

        raw = self.post("/v2/media/material/list", extra)
        rows = raw.get("data") or []
        return rows if isinstance(rows, list) else []
