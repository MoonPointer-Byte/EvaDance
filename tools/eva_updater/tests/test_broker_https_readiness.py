"""Fail-closed HTTPS client gate; fixtures never open a real network socket."""
from tools.eva_updater.acceptance.broker_https_readiness import assess_client, probe_https
import pytest


def good():
    return {
        "XMP_SERVICE_MODE": "client",
        "EVA_XMP_CENTRAL_SYNC_OWNER": "0",
        "XMP_METADATA_BROKER_URL": "https://xmp.approved.example.test:18443",
        "XMP_CENTRAL_SYNC_BASE_URL": "https://xmp.approved.example.test:18443",
        "XMP_BROKER_CA_FILE": "/TEST/pinned-ca.pem",
    }


def resolve(host, port, *, type):
    assert host == "xmp.approved.example.test" and port == 18443
    return [(2, 1, 6, "", ("192.0.2.17", port))]


def test_complete_client_profile_passes_only_pure_environment_stage():
    assert assess_client(good(), resolver=resolve, cert_exists=lambda p: True) == []


def test_old_unconfigured_macmini_is_blocked():
    failures = assess_client({}, resolver=resolve, cert_exists=lambda p: False)
    assert any("main backend" in f for f in failures)
    assert any("same trusted Broker" in f for f in failures)


def test_eva_backend_cannot_be_xmp_broker_owner():
    env = good()
    env["XMP_SERVICE_MODE"] = "broker"
    env["EVA_XMP_CENTRAL_SYNC_OWNER"] = "1"
    failures = assess_client(env, resolver=resolve, cert_exists=lambda p: True)
    assert len(failures) >= 2


def test_dhcp_ip_url_is_not_an_approved_production_endpoint():
    env = good()
    env["XMP_METADATA_BROKER_URL"] = env["XMP_CENTRAL_SYNC_BASE_URL"] = "https://172.16.196.112:18443"
    assert any("numeric IP" in f for f in assess_client(env, cert_exists=lambda p: True))


def test_unresolvable_mdns_is_a_blocker():
    def no_dns(*args, **kwargs):
        raise OSError("TEST: unresolvable")
    failures = assess_client(good(), resolver=no_dns, cert_exists=lambda p: True)
    assert any("does not resolve" in f for f in failures)


@pytest.mark.parametrize("invalid", [
    "http://xmp.approved.example.test:18443",
    "https://user:pass@xmp.approved.example.test:18443",
    "https://xmp.approved.example.test:18443/unexpected",
    "https://xmp.approved.example.test",
])
def test_disallow_insecure_or_ambiguous_urls(invalid):
    env = good()
    env["XMP_METADATA_BROKER_URL"] = env["XMP_CENTRAL_SYNC_BASE_URL"] = invalid
    assert assess_client(env, resolver=resolve, cert_exists=lambda p: True)


def test_missing_private_ca_is_rejected():
    failures = assess_client(good(), resolver=resolve, cert_exists=lambda p: False)
    assert any("CA certificate" in f for f in failures)


def test_pilot_must_not_be_reported_as_live_broker(monkeypatch):
    import tools.eva_updater.acceptance.broker_https_readiness as gate
    class FakeResponse:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, *args): return b'{"service":"eva-tls-transport-pilot","ready":false}'
    class FakeOpener:
        def open(self, *args, **kwargs): return FakeResponse()
    monkeypatch.setattr(gate, "build_opener", lambda *args: FakeOpener())
    with pytest.raises(RuntimeError, match="approved ready"):
        probe_https("https://xmp.approved.example.test:18443")
