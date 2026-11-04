"""Offline regression for 45-second start timeout and read-only Local ID report hints."""
from __future__ import annotations

import json
import time

import pytest
from fastapi import HTTPException

from backend.plugins.tools_video_review import catalog_candidates, service


USER = {"id": 17, "permissions": ["tools.xmp-creative", "tools.video-review"]}
U = "https://xmp-material-cns.mobvista.com/video/aa/" + "1" * 32 + ".mp4"
HINT = {"local_id": "42502770", "original_filename": "测试素材.mp4", "video_url": U}


def mock_lookup(local_ids):
    assert local_ids == ["42502770"]
    return {"items": [{**HINT, "identity_verified": False}],
            "ambiguous": [], "not_found": []}


def test_catalog_candidates_are_labeled_but_never_official():
    result = catalog_candidates.validate_catalog_candidates(
        [HINT], [U], USER, lookup=mock_lookup)
    assert len(result) == 1
    r = result[0]
    assert r["local_id"] == HINT["local_id"]
    assert r["original_filename"] == HINT["original_filename"]
    assert r["metadata_source"] == "central_catalog"
    assert r["identity_status"] == "candidate_unverified"
    assert r["identity_verified"] is False
    assert r["metadata_scope"] is None and r["md5_file_id"] is None
    assert r["asset_key"].startswith("url:")
    from backend.plugins.tools_video_review import review_registry
    assert review_registry.official(r) is False


@pytest.mark.parametrize("candidate,urls,response,code", [
    ({**HINT, "video_url": "https://different.example/video.mp4"}, [U], None, 409),
    ({**HINT, "local_id": "42502771"}, [U], None, 409),
    (HINT, [U], {"items":[],"not_found":["42502770"],"ambiguous":[]}, 409),
    (HINT, [U], {"items":[],"not_found":[],"ambiguous":["42502770"]}, 409),
])
def test_catalog_mismatch_rejected_before_payment(candidate, urls, response, code):
    with pytest.raises(HTTPException) as e:
        catalog_candidates.validate_catalog_candidates(
            [candidate], urls, USER,
            lookup=lambda ids: response if response is not None else {**mock_lookup(["42502770"]), "items": [HINT]})
    assert e.value.status_code == code


def test_catalog_requires_company_module_permission():
    with pytest.raises(HTTPException) as e:
        catalog_candidates.validate_catalog_candidates(
            [HINT], [U], {"id":17,"permissions":["tools.video-review"]},
            lookup=mock_lookup)
    assert e.value.status_code == 403


def test_report_preserves_unverified_local_id_without_model(tmp_path, monkeypatch):
    from backend.integrations.video_review import check_dramas
    key = "vr2:" + "c" * 64
    candidate = catalog_candidates.validate_catalog_candidates(
        [HINT], [U], USER, lookup=mock_lookup)[0]
    binding = tmp_path / "materials.json"
    binding.write_text(json.dumps([{**candidate,"input_path":U}]),encoding="utf-8")
    monkeypatch.setenv("DRAMA_MATERIALS_FILE",str(binding))
    result = {"path":U, "file":"cdn.mp4", "status":"正常",
              "review_status":"completed","review_version":key,
              "pip_found":False,"pip_corner":"", "continued_found":True,
              "continued_text":"","error":""}
    report=tmp_path/"report.xlsx"
    check_dramas.write_excel([result],str(report))
    from openpyxl import load_workbook
    book=load_workbook(report,read_only=True)
    try:
        rows=list(book.active.values)
        col={k:i for i,k in enumerate(rows[0])}
        record=rows[1]
        assert record[col["Local ID"]] == HINT["local_id"]
        assert record[col["原始文件名"]] == HINT["original_filename"]
        assert record[col["元数据来源"]] == "central_catalog"
        assert record[col["身份核验"]] == "candidate_unverified"
        assert record[col["素材键"]].startswith("url:")
        assert record[col["审核状态"]] == "已完成"
    finally: book.close()


def test_bounded_parallel_url_precheck_preserves_input_order(tmp_path, monkeypatch):
    import os
    monkeypatch.delenv("VIDEO_REVIEW_FORCE_DOWNLOAD",raising=False)
    values=["https://cdn.example/video/%s.mp4"%i for i in range(24)]
    def fake_probe(url,headers=None):
        time.sleep(0.01)
        if url.endswith("/5.mp4"):raise RuntimeError("simulated unreachable")
    monkeypatch.setattr(service,"_probe_remote_url",fake_probe)
    mapping={}
    started=time.monotonic()
    ok,bad=service.materialize_inputs(values,inbox=tmp_path,
        input_bindings=mapping)
    elapsed=time.monotonic()-started
    assert elapsed < 0.21, elapsed # sequential baseline ~0.24s; 8-way should be ~0.04s
    assert ok == [u for u in values if not u.endswith("/5.mp4")]
    assert len(bad)==1 and "5.mp4" in bad[0]
    assert len(mapping)==23


def test_post_start_receives_catalog_hints_and_never_promotes_to_official(monkeypatch):
    from types import SimpleNamespace
    from backend.plugins.tools_video_review import routes
    from backend.plugins.tools_xmp_creative import catalog_read
    monkeypatch.setattr(catalog_read, "lookup_by_local_ids", mock_lookup)
    from backend.plugins.tools_xmp_creative import materials
    monkeypatch.setattr(materials, "request_query", lambda _request, ids, force: {
        "items": [{"local_id": lid, "url_status": "ready", "original_filename": HINT["original_filename"], "video_url": U} for lid in ids]
    })
    called = []
    monkeypatch.setattr(routes.svc, "start_job",
                        lambda payload: called.append(payload) or {"job_id":"test-only"})
    request = SimpleNamespace(state=SimpleNamespace(user=USER), headers={}, cookies={})
    body = routes.StartRequest(urls=[U], catalog_candidates=[HINT])
    result = routes.start(body, request)
    assert result["job_id"] == "test-only"
    assert len(called) == 1
    assert called[0]["materials"][0]["local_id"] == "42502770"
    assert called[0]["materials"][0]["identity_status"] == "candidate_unverified"
    assert not called[0].get("catalog_candidates")


def test_post_start_rejects_changed_candidate_without_running_model(monkeypatch):
    from types import SimpleNamespace
    from backend.plugins.tools_video_review import routes
    from backend.plugins.tools_xmp_creative import catalog_read
    monkeypatch.setattr(catalog_read,"lookup_by_local_ids",
                        lambda ids: {"items":[],"not_found":ids,"ambiguous":[]})
    calls = []
    monkeypatch.setattr(routes.svc, "start_job",lambda payload: calls.append(payload))
    request = SimpleNamespace(state=SimpleNamespace(user=USER), headers={}, cookies={})
    with pytest.raises(HTTPException) as e:
        routes.start(routes.StartRequest(urls=[U],catalog_candidates=[HINT]),request)
    assert e.value.status_code == 409
    assert not calls


def test_live_deleted_xmp_candidate_blocks_paid_submission():
    with pytest.raises(HTTPException, match="已从XMP删除"):
        catalog_candidates.validate_catalog_candidates(
            [HINT], [U], USER, lookup=mock_lookup,
            live_lookup=lambda ids: {"items": [
                {"local_id": ids[0], "url_status": "missing", "video_url": None}
            ]},
        )


def test_live_xmp_candidate_name_or_url_changed_blocks_paid_submission():
    with pytest.raises(HTTPException, match="名称或视频链接已更新"):
        catalog_candidates.validate_catalog_candidates(
            [HINT], [U], USER, lookup=mock_lookup,
            live_lookup=lambda ids: {"items": [
                {"local_id": ids[0], "url_status": "ready",
                 "original_filename": HINT["original_filename"],
                 "video_url": "https://example.invalid/new-video.mp4"}
            ]},
        )


def test_live_xmp_candidate_exact_match_can_still_be_report_hint():
    rows = catalog_candidates.validate_catalog_candidates(
        [HINT], [U], USER, lookup=mock_lookup,
        live_lookup=lambda ids: {"items": [
            {"local_id": ids[0], "url_status": "ready",
             "original_filename": HINT["original_filename"], "video_url": U}
        ]},
    )
    assert len(rows) == 1 and rows[0]["identity_verified"] is False
