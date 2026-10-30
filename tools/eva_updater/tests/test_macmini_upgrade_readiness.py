"""Safety gate tests never connect to the production MySQL server."""
from tools.eva_updater.acceptance.macmini_upgrade_readiness import assess_environment


def base():
    return {
        "XMP_SERVICE_MODE": "broker",
        "EVA_XMP_CENTRAL_SYNC_OWNER": "1",
        "XMP_SYNC_SCHEDULE_ENABLED": "1",
        "XMP_SERVICE_NODE_ID": "macmini-approved",
        "XMP_SYNC_MYSQL_USER": "eva_sync_writer",
        "XMP_SYNC_MYSQL_PASSWORD": "TEST-only-fake",
        "MYSQL_USER": "eva_app",
        "XMP_BROKER_DATA_DIR": "/TEST/approved/xmp",
    }


def test_legacy_production_config_fail_closed():
    old = {}
    failures = assess_environment(old, "macmini.local", data_exists=lambda p: False)
    assert len(failures) >= 5
    assert any("07:00" in f for f in failures)
    assert any("broker" in f for f in failures)


def test_explicit_controlled_owner_config_passes_environment_stage():
    assert assess_environment(base(), "macmini.local", data_exists=lambda p: True) == []


def test_regular_db_account_cannot_be_reused_as_writer():
    env = base()
    env["XMP_SYNC_MYSQL_USER"] = env["MYSQL_USER"]
    assert any("differ" in f for f in assess_environment(env, "macmini.local", data_exists=lambda p: True))


def test_no_schedule_or_missing_data_root_is_never_ready():
    env = base()
    env["XMP_SYNC_SCHEDULE_ENABLED"] = "0"
    assert any("07:00" in f for f in assess_environment(env, "macmini.local", data_exists=lambda p: True))
    env = base()
    assert any("does not exist" in f for f in assess_environment(env, "macmini.local", data_exists=lambda p: False))


def test_never_disclose_password_values_in_diagnostic():
    env = base()
    env["XMP_SYNC_MYSQL_PASSWORD"] = "TEST-super-secret-should-stay-private"
    output = " ".join(assess_environment(env, "macmini.local", data_exists=lambda p: True))
    assert "TEST-super-secret" not in output
