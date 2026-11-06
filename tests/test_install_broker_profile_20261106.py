"""No production DNS, DB, cookies, or network used by these tests."""
import hashlib
import json
from pathlib import Path

import pytest

from tools.eva_updater.acceptance import install_broker_profile as mod


def setup_client(tmp_path):
    (tmp_path / "config").mkdir()
    ca = tmp_path / "config" / "xmp-company-ca.pem"
    ca.write_text("TEST_PUBLIC_CA_NOT_A_REAL_CERT")
    profile = {
        "broker_url": "https://xmp.approved.example.test:18443",
        "ca_cert": "config/xmp-company-ca.pem",
        "ca_sha256": hashlib.sha256(ca.read_bytes()).hexdigest(),
    }
    (tmp_path / "broker-profile.json").write_text(json.dumps(profile))
    original = 'MYSQL_HOST="172.16.196.112"\nMYSQL_PASSWORD="KEEP_PRIVATE"\nXMP_CENTRAL_SYNC_BASE_URL="https://stale.invalid"\n'
    (tmp_path / ".env").write_text(original)
    return profile, original


def good_readiness(monkeypatch):
    monkeypatch.setattr(mod, "assess_client", lambda env: [])


def test_two_urls_are_installed_only_after_verified_tls(tmp_path, monkeypatch):
    setup_client(tmp_path)
    good_readiness(monkeypatch)
    calls = []
    def probe(url, ca):
        calls.append((url, ca))
        return {"service": "xmp-broker", "ready": True}
    settings = mod.install(tmp_path, check=probe)
    payload = (tmp_path / ".env").read_text()
    assert len(calls) == 1
    assert settings["XMP_CENTRAL_SYNC_BASE_URL"] == settings["XMP_METADATA_BROKER_URL"]
    assert 'MYSQL_PASSWORD="KEEP_PRIVATE"' in payload
    assert payload.count("XMP_CENTRAL_SYNC_BASE_URL=") == 1
    assert 'XMP_SERVICE_MODE="client"' in payload
    assert 'EVA_XMP_CENTRAL_SYNC_OWNER="0"' in payload
    assert 'XMP_SYNC_SCHEDULE_ENABLED="0"' in payload
    assert (tmp_path / ".env").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("bad", [
    "http://xmp.approved.example.test:18443",
    "https://172.16.196.112:18443",
    "https://user:password@xmp.approved.example.test:18443",
    "https://xmp.approved.example.test:18443/unexpected",
])
def test_insecure_urls_rejected_without_edit(tmp_path, monkeypatch, bad):
    profile, original = setup_client(tmp_path)
    good_readiness(monkeypatch)
    profile["broker_url"] = bad
    (tmp_path / "broker-profile.json").write_text(json.dumps(profile))
    with pytest.raises(ValueError):
        mod.install(tmp_path, check=lambda *_: pytest.fail("Must not probe unsafe URL"))
    assert (tmp_path / ".env").read_text() == original


def test_ca_tamper_rejected_without_network(tmp_path, monkeypatch):
    setup_client(tmp_path)
    good_readiness(monkeypatch)
    (tmp_path / "config" / "xmp-company-ca.pem").write_text("ATTACKER_CA")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        mod.install(tmp_path, check=lambda *_: pytest.fail("Must not connect"))
    assert "XMP_METADATA_BROKER_URL" not in (tmp_path / ".env").read_text()


def test_broker_not_ready_rejected_without_edit(tmp_path, monkeypatch):
    _, original = setup_client(tmp_path)
    good_readiness(monkeypatch)
    with pytest.raises(ValueError, match="not ready"):
        mod.install(tmp_path, check=lambda *_: {"service": "xmp-broker", "ready": False})
    assert (tmp_path / ".env").read_text() == original


def test_missing_profile_cannot_mutate_credentials(tmp_path):
    (tmp_path / ".env").write_text("MYSQL_PASSWORD=private\n")
    with pytest.raises(FileNotFoundError):
        mod.install(tmp_path)
    assert (tmp_path / ".env").read_text() == "MYSQL_PASSWORD=private\n"
