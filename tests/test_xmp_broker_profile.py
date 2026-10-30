"""Private launcher profiles never inherit DSNs, root credentials or sync enablement."""
import os
import pytest
from tools.xmp_broker.run import configure

def profile():return {'EVA_ENV':'production','EVA_COOKIE_SECURE':'1','MYSQL_HOST':'127.0.0.1','MYSQL_PORT':'3306','MYSQL_DATABASE':'tool_platform','MYSQL_USER':'TEST-reader','MYSQL_PASSWORD':'TEST-password','XMP_SYNC_MYSQL_USER':'TEST-writer','XMP_SYNC_MYSQL_PASSWORD':'TEST-service','XMP_SERVICE_NODE_ID':'TEST-mini','XMP_BROKER_DATA_DIR':'/TEST/private/data'}
@pytest.fixture(autouse=True)
def restore_env(monkeypatch):
    for key in [*profile(),'MYSQL_DSN','EVA_MYSQL_DSN','XMP_METADATA_BROKER_URL','EVA_UPDATER_ROOT','XMP_SERVICE_MODE','XMP_SYNC_SCHEDULE_ENABLED','XMP_CLIENT_ID','XMP_CLIENT_SECRET']:monkeypatch.setenv(key,os.environ.get(key,''))
def test_inherited_dsns_and_old_client_role_cannot_override_private_profile(monkeypatch):
    monkeypatch.setenv('MYSQL_DSN','mysql://TEST:TEST@wrong.example/wrong');monkeypatch.setenv('EVA_MYSQL_DSN','TEST')
    monkeypatch.setenv('XMP_METADATA_BROKER_URL','https://wrong.example');monkeypatch.setenv('EVA_UPDATER_ROOT','/TEST/old')
    monkeypatch.setenv('XMP_CLIENT_SECRET','TEST-ambient-secret')
    configure(profile());assert not any(k in os.environ for k in ('MYSQL_DSN','EVA_MYSQL_DSN','XMP_METADATA_BROKER_URL','EVA_UPDATER_ROOT','XMP_CLIENT_SECRET'))
    assert os.environ['MYSQL_USER']=='TEST-reader'
def test_missing_private_password_is_rejected():
    p=profile();p['MYSQL_PASSWORD']=''
    with pytest.raises(ValueError):configure(p)
def test_shared_or_root_database_identity_is_rejected():
    p=profile();p['MYSQL_USER']='root'
    with pytest.raises(ValueError):configure(p)
    p=profile();p['XMP_SYNC_MYSQL_USER']=p['MYSQL_USER']
    with pytest.raises(ValueError):configure(p)
def test_inherited_schedule_cannot_start_company_sync(monkeypatch):
    monkeypatch.setenv('XMP_SYNC_SCHEDULE_ENABLED','1');configure(profile())
    assert os.environ['XMP_SYNC_SCHEDULE_ENABLED']=='0'
