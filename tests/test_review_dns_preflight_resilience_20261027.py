"""Offline DNS/network video URL preflight resilience, no real CDN or Gemini calls."""
from contextlib import nullcontext

import pytest
import requests

from backend.plugins.tools_video_review import service

URL = "https://xmp-material-cns.mobvista.com/video/42/myasset.mp4"


class FakeResponse:
    def __init__(self, code=206, content=b"abcd"):
        self.status_code = code
        self.headers = {"Content-Type": "video/mp4"}
        self.content = content

    def __enter__(self): return self
    def __exit__(self, *_): return False
    def iter_content(self, chunk_size=1024): yield self.content


class FakeSession:
    def __init__(self, calls, fail_count=0, error=None, status_code=206, data=b"video-bytes"):
        self.calls = calls
        self.fail_count = fail_count
        self.error = error
        self.code = status_code
        self.data = data

    def __enter__(self): return self
    def __exit__(self, *_): return False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if len(self.calls) <= self.fail_count:
            raise self.error or requests.exceptions.ConnectionError("NameResolutionError: Failed to resolve")
        return FakeResponse(self.code, self.data)


@pytest.mark.parametrize("fail_count", [1, 2])
def test_transient_dns_resolves_on_retry(monkeypatch, fail_count):
    from backend.integrations import direct_session
    calls = []
    session = FakeSession(calls, fail_count=fail_count)
    monkeypatch.setattr(direct_session, "direct_session", lambda: session)
    monkeypatch.setattr("time.sleep", lambda _: None)
    service._probe_remote_url(URL)
    assert len(calls) == fail_count + 1
    assert all(call[1]["stream"] for call in calls)
    assert all(call[1]["headers"]["Range"] == "bytes=0-1023" for call in calls)
    assert all(call[1]["timeout"] == (4, 7) for call in calls)


def test_transient_timeout_resolves_on_retry(monkeypatch):
    from backend.integrations import direct_session
    calls = []
    session = FakeSession(calls, fail_count=1, error=requests.exceptions.Timeout("temporary"))
    monkeypatch.setattr(direct_session, "direct_session", lambda: session)
    monkeypatch.setattr("time.sleep", lambda _: None)
    service._probe_remote_url(URL)
    assert len(calls) == 2


@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_http_error_never_retried_or_passed_to_model(monkeypatch, status):
    from backend.integrations import direct_session
    calls = []
    monkeypatch.setattr(direct_session, "direct_session", lambda: FakeSession(calls, status_code=status))
    with pytest.raises(RuntimeError, match="HTTP"):
        service._probe_remote_url(URL)
    assert len(calls) == 1


def test_permanent_dns_failure_is_human_readable_and_no_raw_url(monkeypatch, tmp_path):
    from backend.integrations import direct_session
    calls = []
    session = FakeSession(calls, fail_count=100, error=requests.exceptions.ConnectionError("NameResolutionError: Failed to resolve"))
    monkeypatch.setattr(direct_session, "direct_session", lambda: session)
    monkeypatch.setattr("time.sleep", lambda _: None)
    good, bad = service.materialize_inputs(
        [URL], inbox=tmp_path, url_names={URL: "设计师切片-1.mp4"})
    assert good == []
    assert len(calls) == 3
    assert len(bad) == 1
    assert "设计师切片-1.mp4" in bad[0]
    assert "域名解析暂时失败" in bad[0]
    assert "未启动审核" in bad[0]
    assert "https://" not in bad[0]


def test_invalid_content_does_not_become_retryable(monkeypatch):
    from backend.integrations import direct_session
    calls = []
    monkeypatch.setattr(direct_session, "direct_session", lambda: FakeSession(calls, data=b"<html>login"))
    with pytest.raises(RuntimeError, match="没有返回视频数据"):
        service._probe_remote_url(URL)
    assert len(calls) == 1
