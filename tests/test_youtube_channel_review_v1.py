"""YouTube channel-upload V1.0 risk checks; offline, no model calls or DB writes."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.integrations.video_review import check_dramas as engine
from backend.integrations.video_review.review_contract import policy_version
from backend.plugins.tools_video_review import service


def test_youtube_profile_is_separate_from_legacy_prompt():
    youtube = engine.build_viol_prompt("youtube_channel")
    general = engine.build_viol_prompt("general")
    assert youtube != general
    assert "YouTube 频道" in youtube
    assert "Google Ads" in youtube
    for keyword in ("胸部丰满", "乳沟", "武器交锋", "虐待儿童", "虐待动物",
                    "虐待孕妇", "自伤", "自杀", "露骨色情", "high", "medium", "low"):
        assert keyword in youtube, keyword
    assert "YouTube 频道" not in general
    assert '\"viol\"' in youtube
    assert r"\n" not in youtube  # actual lines, not escaped backslash-n


@pytest.mark.parametrize("category,reason", [
    ("虐童", "动漫角色严重虐待儿童，伴有战斗行为"),
    ("虐待动物", "角色用武器持续故意折磨宠物"),
    ("虐待孕妇", "对已经确认怀孕的成年角色实施严重暴力"),
    ("露骨色情", "明确露骨色情画面"),
    ("自残自杀", "明显鼓励自残自杀行为"),
])
def test_high_risk_findings_cannot_be_silently_downgraded(category, reason):
    data = {"viol": True, "severity": "high", "categories": [category], "reason": reason}
    out = engine.apply_violation_profile(data, "youtube_channel")
    assert out["viol"] is True
    assert out["severity"] == "high"
    assert out["categories"] == [category]
    assert data == {"viol": True, "severity": "high", "categories": [category], "reason": reason}


def test_low_risk_is_note_only_and_uncertain_risk_requires_manual_review():
    low = engine.apply_violation_profile({
        "viol": False, "severity": "low", "categories": ["潜在敏感元素"],
        "reason": "普通露肤、没有刻意性化镜头"
    }, "youtube_channel")
    assert low["viol"] is False and low["severity"] == "low"
    medium = engine.apply_violation_profile({
        "viol": False, "severity": "medium", "categories": ["暴力"],
        "reason": "严重程度不明，人工复核"
    }, "youtube_channel")
    assert medium["viol"] is True and medium["severity"] == "medium"
    inconsistent = engine.apply_violation_profile({
        "viol": True, "severity": "low", "categories": ["虐待动物"],
        "reason": "疑似持续故意施虐"
    }, "youtube_channel")
    assert inconsistent["viol"] is True and inconsistent["severity"] == "medium"


def test_non_youtube_profiles_still_use_legacy_false_positive_handler():
    raw = {"viol": True, "severity": "low", "categories": ["性暗示"],
           "reason": "病号服穿着正常，没有任何挑逗行为"}
    expected = engine._soften_viol_result(raw)
    assert engine.apply_violation_profile(raw, "general") == expected
    assert engine.apply_violation_profile(raw, "low") == expected


def test_backend_build_cmd_selects_new_profile_without_running_model():
    payload = {"inputs": ["/tmp/nonexistent.mp4"], "mode": "fast",
               "violcheck": True, "viol_region": "youtube_channel"}
    cmd = service._build_cmd(payload, output="/tmp/nonexistent-report.xlsx")
    assert "--viol-region" in cmd
    assert cmd[cmd.index("--viol-region") + 1] == "youtube_channel"
    assert "--no-violcheck" not in cmd


def test_new_profile_distinct_review_version():
    config = {"model": "mock", "api_base": "https://example.test/v1", "default_mode": "fast"}
    script = Path(engine.__file__)
    youtube = policy_version(config, {"mode": "fast", "viol_region": "youtube_channel"}, script)
    general = policy_version(config, {"mode": "fast", "viol_region": "general"}, script)
    assert youtube != general and youtube.startswith("vr2:") and general.startswith("vr2:")


def test_backend_capability_exposed_without_starting_job(monkeypatch):
    monkeypatch.setattr(service, "get_vr_settings_public", lambda: {"ok": True, "model_name": "mock"})
    monkeypatch.setattr(service, "list_running_job_ids", lambda: [])
    monkeypatch.setattr(service, "max_concurrent_jobs", lambda: 3)
    monkeypatch.setattr(service, "list_jobs", lambda **kwargs: [])
    meta = service.meta(owner_user_id=1)
    assert "youtube_channel" in meta["supported_viol_regions"]
    assert meta["protocol_version"] == 2



@pytest.mark.parametrize("severity,is_violation,expected_label,expected_overall", [
    ("low", False, "低风险提示", "OK"),
    ("medium", True, "需人工复核", "异常"),
    ("high", True, "高风险", "异常"),
])
def test_report_preserves_youtube_triage_without_paid_model(
    tmp_path, monkeypatch, severity, is_violation, expected_label, expected_overall
):
    import openpyxl
    from backend.integrations.video_review.review_contract import report_outcome
    monkeypatch.setattr(engine, "VIOL_REGION", "youtube_channel")
    monkeypatch.delenv("DRAMA_MATERIALS_FILE", raising=False)
    row = {
        "file": "episode.mp4", "status": expected_overall,
        "review_status": "completed", "review_version": "vr2:" + "a" * 64,
        "pip_found": False, "pip_corner": "无", "continued_found": True,
        "continued_text": "待续", "error": "",
        "viol_found": is_violation, "viol_severity": severity,
        "viol_categories": "潜在敏感元素" if severity == "low" else "暴力",
        "viol_detail": "低风险提示" if severity == "low" else "视频画面需人工复核",
        "viol_time": "00:05",
        "checks": {},
    }
    path = tmp_path / "youtube-report.xlsx"
    engine.write_excel([row], str(path))
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb["质检结果"]
        heads = [cell.value for cell in ws[1]]
        index = {v: i + 1 for i, v in enumerate(heads)}
        assert expected_label in ws.cell(row=2, column=index["违规素材"]).value
        assert ws.cell(row=2, column=index["违规等级"]).value == {
            "low": "低", "medium": "中", "high": "高"
        }[severity]
        assert ws.cell(row=2, column=index["总体判定"]).value == expected_overall
        assert ws.cell(row=2, column=index["审核版本"]).value == "vr2:" + "a" * 64
    finally:
        wb.close()
    outcome = report_outcome([path], expected_count=1, expected_version="vr2:" + "a" * 64)
    assert outcome["status"] == "success", outcome
