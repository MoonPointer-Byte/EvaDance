"""Publish a COMPLETE XMP result into the EXISTING company MySQL catalog.

Called *inside the legacy owner's xc_jobs completion transaction*, after
the complete paginated fetch. No extra service, no new catalog table, no
deleting missing rows: absence on a filtered day is NOT proof of deletion.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import logging

logger = logging.getLogger(__name__)


def _time(raw, name: str, local_id: str, *, mandatory: bool):
    if raw in (None, ""):
        if mandatory:
            raise ValueError(f"XMP 素材 {local_id} 缺少 {name}，禁止发布不完整索引")
        return None
    if isinstance(raw, datetime):
        return raw
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"XMP 素材 {local_id} 的 {name} 无效") from exc


def _text(raw, limit: int, name: str, lid: str):
    value = str(raw if raw is not None else "")
    if len(value) > limit:
        raise ValueError(f"XMP 素材 {lid} 的 {name} 超过数据库长度限制")
    return value


def publish_in_transaction(cur, items: list[dict], *, folder_type: int) -> int:
    """Insert/update current video metadata before the xc_jobs DONE commit.

    The caller owns the transaction and rolls it back on any error. Preserve
    material_key for matching existing local IDs (legacy imported rows use
    their own deterministic keys). Distinct uploads have distinct Local IDs.
    """
    if int(folder_type) != 2:
        # Private/personal folders do not belong in the company material list.
        return 0
    normalized = {}
    timestamp = datetime.now()
    for raw in items:
        if str(raw.get("material_type") or "") != "video":
            continue
        lid = str(raw.get("local_id") or "").strip()
        if not lid.isascii() or not lid.isdecimal() or int(lid or 0) <= 0:
            raise ValueError("XMP 视频 Local ID 无效，拒绝发布不完整中央索引")
        if lid in normalized:
            raise ValueError(f"XMP 视频 Local ID 重复：{lid}，拒绝入库")
        name = _text(raw.get("name"),512,"name",lid)
        material_id = _text(raw.get("id"),64,"material_id",lid)
        if not name or not material_id:
            raise ValueError(f"XMP 素材 {lid} 缺少名称或 material_id")
        ft = raw.get("folder_id")
        try:
            folder_id = int(ft) if ft not in (None,"") else None
        except (TypeError,ValueError) as exc:
            raise ValueError(f"XMP 素材 {lid} 的 folder_id 无效") from exc
        created = _time(raw.get("created_time"),"created_time",lid,mandatory=True)
        updated = _time(raw.get("updated_time"),"updated_time",lid,mandatory=False)
        normalized[lid] = (
            material_id,lid,name,folder_id,
            _text(raw.get("folder_name"),512,"folder_name",lid),
            _text(raw.get("designer"),255,"designer",lid),
            _text(raw.get("tags"),512,"tags",lid),
            str(raw.get("video_url") or ""),
            _text(raw.get("media_ref_kind") or "empty",32,"media_ref_kind",lid),
            "video", created, updated, int(raw.get("is_deleted") or 0),timestamp,
        )
    if not normalized:
        return 0
    # Resolve old material_key by indexed Local ID, not by guessing the legacy
    # hash. If multiple historical rows claim the same ID, fail closed.
    old_keys: dict[str,str] = {}
    newer_existing: set[str] = set()
    ids = list(normalized)
    for offset in range(0,len(ids),300):
        part=ids[offset:offset+300]
        cur.execute(
            "SELECT material_key,local_id,updated_time FROM xc_material_catalog "
            "WHERE folder_type=2 AND local_id IN (" + ",".join(["%s"]*len(part)) + ")",
            part,
        )
        for r in cur.fetchall():
            lid=str(r["local_id"])
            if lid in old_keys and old_keys[lid] != r["material_key"]:
                raise ValueError(f"中央素材库 Local ID {lid} 对应多个材料主键，拒绝覆盖")
            old_keys[lid] = r["material_key"]
            source_updated = normalized[lid][11] or normalized[lid][10]
            if r["updated_time"] is not None and r["updated_time"] > source_updated:
                # A later day's sync already published this Local ID.
                # Never overwrite newer metadata with an older backfill.
                newer_existing.add(lid)
    columns = (
        "material_key,folder_type,material_id,local_id,name,folder_id,"
        "folder_name,designer,tags,video_url,media_ref_kind,material_type,"
        "created_time,updated_time,is_deleted,snapshot_at"
    )
    updatable = (
        "material_id,name,folder_id,folder_name,designer,tags,video_url,"
        "media_ref_kind,material_type,created_time,updated_time,is_deleted,snapshot_at"
    )
    query = (
        f"INSERT INTO xc_material_catalog ({columns}) VALUES ("
        + ",".join(["%s"]*16) + ") ON DUPLICATE KEY UPDATE "
        + ",".join(f"{c}=VALUES({c})" for c in updatable.split(","))
    )
    for offset in range(0,len(ids),300):
        args=[]
        for lid in ids[offset:offset+300]:
            if lid in newer_existing:
                continue
            key=old_keys.get(lid) or hashlib.sha256(
                ("xmp:company:local_id:"+lid).encode("utf-8")).hexdigest()
            args.append((key,2,*normalized[lid]))
        if args:
            cur.executemany(query,args)
    logger.info("xmp catalog candidates=%s applied=%s skipped_newer=%s",
                len(ids),len(ids)-len(newer_existing),len(newer_existing))
    return len(ids)
