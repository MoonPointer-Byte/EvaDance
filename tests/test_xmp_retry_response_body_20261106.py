"""Bounded retries on vendor XMP read-response failures; never calls real API."""
import pytest

from backend.integrations.xmp_scraper.client import XmpApiError, XmpClient
import backend.integrations.xmp_scraper.client as xmp_module


def test_vendor_response_body_error_retries_even_with_vendor_4xx(monkeypatch):
    sleeps = []
    monkeypatch.setattr(xmp_module.time, "sleep", sleeps.append)
    client = XmpClient(client_id="TEST", client_secret="TEST")
    attempts = []

    def read_page():
        attempts.append(1)
        if len(attempts) < 3:
            raise XmpApiError("error params:read web api response body error", code=400001)
        return [{"material_id": 123}]

    assert client.read_retry(read_page) == [{"material_id": 123}]
    assert len(attempts) == 3
    assert sleeps == [1, 2]


def test_vendor_response_body_error_is_bounded(monkeypatch):
    sleeps = []
    monkeypatch.setattr(xmp_module.time, "sleep", sleeps.append)
    client = XmpClient(client_id="TEST", client_secret="TEST")
    attempts = []

    def fail_page():
        attempts.append(1)
        raise XmpApiError("error params:read web api response body error", code=400001)

    with pytest.raises(XmpApiError, match="read web api response body error"):
        client.read_retry(fail_page)
    assert len(attempts) == 3
    assert sleeps == [1, 2]


def test_unrelated_permission_failure_is_not_retried(monkeypatch):
    sleeps = []
    monkeypatch.setattr(xmp_module.time, "sleep", sleeps.append)
    client = XmpClient(client_id="TEST", client_secret="TEST")
    attempts = []
    def deny():
        attempts.append(1)
        raise XmpApiError("forbidden", code=403)
    with pytest.raises(XmpApiError, match="forbidden"):
        client.read_retry(deny)
    assert len(attempts) == 1
    assert not sleeps
