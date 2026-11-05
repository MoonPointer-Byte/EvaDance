"""Bounded format repair for violation-only model responses; no billable calls."""
import pytest

from backend.integrations.video_review import check_dramas as engine
from backend.integrations.video_review.api_errors import ModelAPIError


def test_violation_invalid_json_gets_one_strict_repair(monkeypatch):
    calls = []

    def fake_ask(prompt, frame, max_tokens=900):
        calls.append((prompt, frame, max_tokens))
        if len(calls) == 1:
            return "not a valid JSON response"
        return '{"viol": true, "severity": "medium", "categories": ["暴力"], "reason": "待复核"}'

    monkeypatch.setattr(engine, "ask_model", fake_ask)
    result = engine.ask_validated_frame("viol", "完整审核规则", "/tmp/frame.jpg")
    assert result["viol"] is True
    assert len(calls) == 2
    assert calls[0][2] == 900
    assert calls[1][2] >= 1800
    assert "完整审核规则" in calls[1][0]
    assert "输出格式纠正" in calls[1][0]


def test_valid_violation_response_never_retries(monkeypatch):
    called = []
    def fake_ask(*args, **kwargs):
        called.append(1)
        return '{"viol": false, "severity": "none", "categories": [], "reason": "无"}'
    monkeypatch.setattr(engine, "ask_model", fake_ask)
    assert engine.ask_validated_frame("viol", "rules", "/tmp/frame.jpg")["viol"] is False
    assert len(called) == 1


@pytest.mark.parametrize("kind", ["pip", "lang"])
def test_non_violation_invalid_response_not_retried(monkeypatch, kind):
    called = []
    def fake_ask(*args, **kwargs):
        called.append(1)
        return "invalid"
    monkeypatch.setattr(engine, "ask_model", fake_ask)
    with pytest.raises(ModelAPIError, match="invalid_response"):
        engine.ask_validated_frame(kind, "rules", "/tmp/frame.jpg")
    assert len(called) == 1


def test_timeout_never_gets_format_repair(monkeypatch):
    called = []
    def fake_ask(*args, **kwargs):
        called.append(1)
        raise ModelAPIError("timeout")
    monkeypatch.setattr(engine, "ask_model", fake_ask)
    with pytest.raises(ModelAPIError, match="timeout"):
        engine.ask_validated_frame("viol", "rules", "/tmp/frame.jpg")
    assert len(called) == 1


def test_second_invalid_response_remains_failed_not_assumed_safe(monkeypatch):
    called = []
    def fake_ask(*args, **kwargs):
        called.append(1)
        return "{}"
    monkeypatch.setattr(engine, "ask_model", fake_ask)
    with pytest.raises(ModelAPIError, match="invalid_response"):
        engine.ask_validated_frame("viol", "rules", "/tmp/frame.jpg")
    assert len(called) == 2
