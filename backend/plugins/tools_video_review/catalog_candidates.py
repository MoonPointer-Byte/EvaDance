"""Read-only central-catalog hints. Keep these separate from official XMP evidence.

A hint may label a job/report, but MUST NOT claim official identity or grant
cross-device deduplication. Reject outdated/conflicting candidate rows before
starting any paid work.
"""
from __future__ import annotations
import hashlib
import re

from fastapi import HTTPException
from backend.integrations.video_review.material_identity import canonical_url


def validate_catalog_candidates(raw, submitted_urls, user, *, lookup=None, live_lookup=None):
    if not raw:
        return []
    from backend.plugins.tools_xmp_creative.materials import check_user
    check_user(user)
    if len(raw) > 100:
        raise HTTPException(422, "一次最多核对100条中央索引候选素材")
    submitted = {canonical_url(url) for url in submitted_urls}
    hints = {}
    urls = set()
    for item in raw:
        lid = str(item.get("local_id") or "")
        name = str(item.get("original_filename") or "")
        url = canonical_url(item.get("video_url"))
        if not re.fullmatch(r"[1-9][0-9]{0,19}", lid) or not 0 < len(name) <= 220:
            raise HTTPException(422, "中央候选素材的Local ID或名称无效")
        if not url or not url.startswith("https://") or url not in submitted:
            raise HTTPException(409, "候选素材URL与实际提交链接不一致，未启动模型")
        if lid in hints or url in urls:
            raise HTTPException(409, "候选素材重复或身份冲突，未启动模型")
        hints[lid] = (name, url)
        urls.add(url)
    if lookup is None:
        from backend.plugins.tools_xmp_creative.catalog_read import lookup_by_local_ids
        lookup = lookup_by_local_ids
    result = lookup(list(hints))
    if result.get("ambiguous") or result.get("not_found"):
        raise HTTPException(409, "中央素材已变更或身份不唯一，请从EVA重新导入")
    by_id = {str(item.get("local_id")): item for item in result.get("items") or []}
    # Candidate rows in the shared MySQL index are historical snapshots, not
    # evidence that the material still exists in XMP.  When accepting a paid
    # submission, the caller MUST supply a forced official lookup; an API
    # outage must fail closed rather than charge for a deleted asset.
    current_official = {}
    if live_lookup is not None:
        verified = live_lookup(list(hints))
        if not isinstance(verified, dict) or not isinstance(verified.get("items"), list):
            raise HTTPException(503, "XMP实时复核无效，未启动审核模型")
        current_official = {str(r.get("local_id")): r for r in verified["items"]}
    out = []
    for lid, (name, url) in hints.items():
        current = by_id.get(lid)
        if not current or str(current.get("original_filename") or "") != name or canonical_url(current.get("video_url")) != url:
            raise HTTPException(409, "中央素材名称或链接发生变化，请重新导出；未启动模型")
        if live_lookup is not None:
            official = current_official.get(lid)
            if not official or official.get("url_status") != "ready":
                raise HTTPException(409, "素材已从XMP删除、无权限或无法实时确认；未启动审核模型，请重新同步核对")
            if str(official.get("original_filename") or "") != name or canonical_url(official.get("video_url")) != url:
                raise HTTPException(409, "XMP实时名称或视频链接已更新；请重新查询导出，未启动审核模型")
        out.append({
            "platform": "xmp", "local_id": lid, "original_filename": name,
            "video_url": url, "url_status": "unverified",
            "metadata_source": "central_catalog", "identity_status": "candidate_unverified",
            "identity_verified": False, "md5_file_id": None, "material_id": None,
            "metadata_scope": None,
            "asset_key": "url:" + hashlib.sha256(url.encode("utf-8")).hexdigest(),
        })
    return out
