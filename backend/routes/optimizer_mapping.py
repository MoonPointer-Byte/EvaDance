"""优化师缩写 ↔ 飞书人员映射 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.assignment_agent.optimizer_mapping import (
    load_optimizer_mappings,
    save_optimizer_mappings,
)
from backend.paths import CONFIG_PATH
from backend.integrations.feishu_scraper.client import FeishuClient
from backend.integrations.feishu_scraper.scraper import get_feishu_config
from backend.integrations.feishu_scraper.settings import load_config

router = APIRouter()


class OptimizerMappingItem(BaseModel):
    display_name: str = ""
    open_id: str = ""


class OptimizerMappingsSaveRequest(BaseModel):
    mappings: dict[str, OptimizerMappingItem] = Field(default_factory=dict)


@router.get("")
def get_optimizer_mappings():
    try:
        mappings = load_optimizer_mappings(CONFIG_PATH)
        return {"mappings": mappings}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("")
def save_optimizer_mappings_route(req: OptimizerMappingsSaveRequest):
    try:
        payload = {
            code: {"display_name": info.display_name, "open_id": info.open_id}
            for code, info in req.mappings.items()
            if str(code).strip()
        }
        save_optimizer_mappings(CONFIG_PATH, payload)
        return {"ok": True, "mappings": payload, "message": "映射已保存"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/search-users")
def search_feishu_users(q: str = Query("", min_length=0)):
    try:
        if not q.strip():
            return {"users": []}
        config = load_config(CONFIG_PATH)
        feishu_cfg = get_feishu_config(config)
        client = FeishuClient(feishu_cfg["app_id"], feishu_cfg["app_secret"])
        users = client.search_users(q.strip())
        return {"users": users}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/bi-codes")
def list_bi_optimizer_codes():
    """从最近一次 BI 数据或配置分组中提取常见缩写。"""
    try:
        config = load_config(CONFIG_PATH)
        assignment = config.get("assignment", {})
        codes: set[str] = set()
        for members in (assignment.get("groups") or {}).values():
            for m in members:
                if str(m).strip():
                    codes.add(str(m).strip())
        for code in (assignment.get("optimizer_mappings") or {}).keys():
            if str(code).strip():
                codes.add(str(code).strip())
        return {"codes": sorted(codes)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
