"""飞书开放平台 API 客户端。"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from backend.integrations.direct_session import direct_session

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


class FeishuClient:
    """飞书多维表格 API 客户端。"""

    def __init__(self, app_id: str, app_secret: str):
        self.app_id = app_id
        self.app_secret = app_secret
        self._token: str | None = None
        self._token_expire_at: float = 0
        self.session = direct_session()

    def _get_tenant_access_token(self, *, force_refresh: bool = False) -> str:
        if (
            not force_refresh
            and self._token
            and time.time() < self._token_expire_at - 60
        ):
            return self._token

        resp = self.session.post(
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            json={"app_id": self.app_id, "app_secret": self.app_secret},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"获取飞书 token 失败: {data.get('msg', data)}")

        self._token = data["tenant_access_token"]
        self._token_expire_at = time.time() + data.get("expire", 7200)
        logger.info("飞书 token 获取成功")
        return self._token

    def _invalidate_token(self) -> None:
        self._token = None
        self._token_expire_at = 0

    def _headers(self, *, force_refresh: bool = False) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._get_tenant_access_token(force_refresh=force_refresh)}",
            "Content-Type": "application/json; charset=utf-8",
        }

    def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        url = f"{FEISHU_API_BASE}{path}"
        force_refresh = False
        last_error: Exception | None = None
        for attempt in range(2):
            resp = self.session.request(
                method,
                url,
                headers=self._headers(force_refresh=force_refresh),
                timeout=60,
                **kwargs,
            )
            try:
                data = resp.json()
            except Exception:
                resp.raise_for_status()
                raise
            code = data.get("code")
            if code == 0:
                return data
            # token 失效：清缓存后重试一次（HTTP 仍可能是 200）
            if code == 99991663 and attempt == 0:
                self._invalidate_token()
                force_refresh = True
                last_error = RuntimeError(
                    f"飞书 API 错误: {data.get('msg', data)} (code={code})"
                )
                continue
            raise RuntimeError(f"飞书 API 错误: {data.get('msg', data)} (code={code})")
        raise last_error or RuntimeError("飞书 API 请求失败")

    def get_wiki_node(self, wiki_token: str) -> dict[str, Any]:
        data = self._request(
            "GET",
            "/wiki/v2/spaces/get_node",
            params={"token": wiki_token},
        )
        return data.get("data", {}).get("node", {})

    def list_tables(self, app_token: str) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/bitable/v1/apps/{app_token}/tables",
            params={"page_size": 100},
        )
        return data.get("data", {}).get("items", [])

    def resolve_wiki_to_bitable(self, wiki_token: str) -> dict[str, Any]:
        """将知识库节点解析为多维表格 app_token 和 table_id。"""
        node = self.get_wiki_node(wiki_token)
        obj_type = node.get("obj_type")
        obj_token = node.get("obj_token")
        if obj_type != "bitable" or not obj_token:
            raise RuntimeError(
                f"该知识库页面不是多维表格（obj_type={obj_type}）。"
                "请打开页面中的表格，复制浏览器地址栏里 /base/xxx?table=xxx 的链接。"
            )

        tables = self.list_tables(obj_token)
        if not tables:
            raise RuntimeError("多维表格中没有数据表")

        table_id = tables[0]["table_id"]
        logger.info(
            "知识库解析成功: %s -> app_token=%s, table=%s",
            node.get("title", wiki_token),
            obj_token,
            tables[0].get("name", table_id),
        )
        return {
            "app_token": obj_token,
            "table_id": table_id,
            "view_id": None,
            "wiki_title": node.get("title"),
            "table_name": tables[0].get("name"),
        }

    def list_fields(self, app_token: str, table_id: str) -> list[dict[str, Any]]:
        data = self._request(
            "GET",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/fields",
            params={"page_size": 500},
        )
        return data.get("data", {}).get("items", [])

    def list_records(
        self,
        app_token: str,
        table_id: str,
        view_id: str | None = None,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        """分页获取表格全部记录。"""
        all_records: list[dict[str, Any]] = []
        page_token: str | None = None

        while True:
            params: dict[str, Any] = {"page_size": page_size}
            if view_id:
                params["view_id"] = view_id
            if page_token:
                params["page_token"] = page_token

            data = self._request(
                "GET",
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
                params=params,
            )
            payload = data.get("data", {})
            items = payload.get("items", [])
            all_records.extend(items)

            if not payload.get("has_more"):
                break
            page_token = payload.get("page_token")
            if not page_token:
                break

        logger.info("共获取 %d 条飞书记录", len(all_records))
        return all_records

    def search_users(self, query: str, page_size: int = 20) -> list[dict[str, Any]]:
        """按姓名/邮箱/手机号搜索租户内用户（应用身份）。

        旧接口 ``/search/v1/user`` 只支持 user_access_token，用应用 token 会报 99991663。
        改为目录搜索 + 邮箱/手机 batch_get_id。
        """
        q = query.strip()
        if not q:
            return []

        if "@" in q or q.isdigit():
            try:
                users = self._batch_get_users_by_contact(q)
                if users:
                    return users
                return []
            except Exception as exc:
                raise RuntimeError(
                    f"按邮箱/手机搜索失败（{exc}）。"
                    "请在飞书开放平台为应用开通「通过手机号或邮箱获取用户 ID "
                    "contact:user.id:readonly」权限后重试。"
                ) from exc

        try:
            users = self._directory_search_employees(q, page_size=page_size)
            if users:
                return users
            return []
        except Exception as exc:
            logger.warning("目录搜索失败: %s", exc)
            raise RuntimeError(
                f"按姓名搜索失败（{exc}）。"
                "请在飞书开放平台为应用开通「搜索员工 directory:employee:search」权限；"
                "或改用公司邮箱/手机号搜索（需 contact:user.id:readonly）。"
            ) from exc

    def _batch_get_users_by_contact(self, query: str) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"include_resigned": False}
        if "@" in query:
            payload["emails"] = [query]
        elif query.isdigit():
            mobile = query if query.startswith("+") else f"+86{query}"
            payload["mobiles"] = [mobile]
        else:
            return []

        data = self._request(
            "POST",
            "/contact/v3/users/batch_get_id",
            params={"user_id_type": "open_id"},
            json=payload,
        )
        items = data.get("data", {}).get("user_list", []) or []
        result: list[dict[str, Any]] = []
        for u in items:
            open_id = u.get("user_id") or ""
            if not open_id:
                continue
            result.append(
                {
                    "open_id": open_id,
                    "name": u.get("email") or u.get("mobile") or open_id,
                    "email": u.get("email", ""),
                    "department": "",
                }
            )
        return result

    def _directory_search_employees(
        self, query: str, page_size: int = 20
    ) -> list[dict[str, Any]]:
        data = self._request(
            "POST",
            "/directory/v1/employees/search",
            params={"employee_id_type": "open_id"},
            json={
                "query": query,
                "page_request": {"page_size": min(page_size, 50), "page_token": ""},
                "required_fields": [
                    "base_info.employee_id",
                    "base_info.name.name",
                    "base_info.name.another_name",
                    "base_info.email",
                    "base_info.enterprise_email",
                    "base_info.mobile",
                ],
            },
        )
        employees = data.get("data", {}).get("employees", []) or []
        result: list[dict[str, Any]] = []
        for emp in employees:
            base = emp.get("base_info") or emp
            open_id = base.get("employee_id") or ""
            name_obj = base.get("name") or {}
            if isinstance(name_obj, dict):
                name_inner = name_obj.get("name") or {}
                if isinstance(name_inner, dict):
                    name = (
                        name_inner.get("default_value")
                        or (name_inner.get("i18n_value") or {}).get("zh_cn")
                        or name_obj.get("another_name")
                        or ""
                    )
                else:
                    name = str(name_inner or name_obj.get("another_name") or "")
            else:
                name = str(name_obj or "")
            if not open_id:
                continue
            result.append(
                {
                    "open_id": open_id,
                    "name": name or open_id,
                    "email": base.get("enterprise_email") or base.get("email") or "",
                    "department": "",
                }
            )
        return result

    def create_record(
        self,
        app_token: str,
        table_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        data = self._request(
            "POST",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records",
            json={"fields": fields},
        )
        return data.get("data", {}).get("record", {})

    def update_record(
        self,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        data = self._request(
            "PUT",
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}",
            json={"fields": fields},
        )
        return data.get("data", {}).get("record", {})

    def batch_create_records(
        self,
        app_token: str,
        table_id: str,
        records: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """批量新增记录，每次最多 500 条。"""
        created: list[dict[str, Any]] = []
        for i in range(0, len(records), 500):
            batch = records[i : i + 500]
            data = self._request(
                "POST",
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create",
                json={"records": [{"fields": r} for r in batch]},
            )
            created.extend(data.get("data", {}).get("records", []))
        return created

    def batch_update_records(
        self,
        app_token: str,
        table_id: str,
        records: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """批量更新记录，records 格式: [{record_id, fields}, ...]"""
        updated: list[dict[str, Any]] = []
        for i in range(0, len(records), 500):
            batch = records[i : i + 500]
            data = self._request(
                "POST",
                f"/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_update",
                json={"records": batch},
            )
            updated.extend(data.get("data", {}).get("records", []))
        return updated

    def send_text_message(
        self,
        receive_id: str,
        text: str,
        *,
        receive_id_type: str = "open_id",
    ) -> dict[str, Any]:
        """发送飞书单聊/群文本消息。receive_id_type: open_id | user_id | chat_id | email。"""
        import json as _json

        data = self._request(
            "POST",
            f"/im/v1/messages?receive_id_type={receive_id_type}",
            json={
                "receive_id": receive_id,
                "msg_type": "text",
                "content": _json.dumps({"text": text}, ensure_ascii=False),
            },
        )
        return data.get("data") or {}

    def send_post_message(
        self,
        receive_id: str,
        title: str,
        lines: list[str],
        *,
        receive_id_type: str = "open_id",
    ) -> dict[str, Any]:
        """发送飞书富文本帖子（蓝标题 + 逐行正文，ROI0 加粗）。"""
        import json as _json

        def _row(line: str) -> list[dict[str, Any]]:
            text = line if line is not None else ""
            if not text:
                # 空行用于拉开行距
                return [{"tag": "text", "text": "\n"}]
            if "ROI0" not in text:
                return [{"tag": "text", "text": text}]
            before, after = text.split("ROI0", 1)
            parts: list[dict[str, Any]] = []
            if before:
                parts.append({"tag": "text", "text": before})
            parts.append({"tag": "text", "text": "ROI0", "style": ["bold"]})
            if after:
                parts.append({"tag": "text", "text": after})
            return parts

        # 数据行之间插入空行，拉开间距
        content_rows: list[list[dict[str, Any]]] = []
        for line in lines or ["（空消息）"]:
            content_rows.append(_row(line))
            if line and not line.startswith("区间") and not line.startswith("生成") and not line.startswith("样本") and not line.startswith("—"):
                content_rows.append([{"tag": "text", "text": " "}])

        content = {
            "zh_cn": {
                "title": title or "EvaDance 数据推送",
                "content": content_rows or [[{"tag": "text", "text": " "}]],
            }
        }
        data = self._request(
            "POST",
            f"/im/v1/messages?receive_id_type={receive_id_type}",
            json={
                "receive_id": receive_id,
                "msg_type": "post",
                "content": _json.dumps(content, ensure_ascii=False),
            },
        )
        return data.get("data") or {}

    def send_interactive_card(
        self,
        receive_id: str,
        card: dict[str, Any],
        *,
        receive_id_type: str = "open_id",
    ) -> dict[str, Any]:
        """发送飞书消息卡片（表格对齐、Markdown 加粗）。"""
        import json as _json

        data = self._request(
            "POST",
            f"/im/v1/messages?receive_id_type={receive_id_type}",
            json={
                "receive_id": receive_id,
                "msg_type": "interactive",
                "content": _json.dumps(card, ensure_ascii=False),
            },
        )
        return data.get("data") or {}
