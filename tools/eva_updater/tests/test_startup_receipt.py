"""Synthetic proof fixtures only: never sign or install on real colleague computers."""
import copy
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from tools.eva_updater.common import UpdateError, object_hash, read_json, sha256, write_json
from tools.eva_updater.database import validate_approval, validate_startup_approval
from tools.eva_updater.tests.test_updater import MockEngine, FakeServices, legacy, release_fixture


class StartupReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eva-startup-TEST-')
        self.root = Path(self.temp.name).resolve()
        self.manifest = {'database': {'approval_format': 2, 'startup_receipt_format': 1}}
        self.fp = object_hash(self.manifest)
        self.inventory = {'schema_sha256': 'isolated-mock'}
        now = datetime.now(timezone.utc)
        self.checked = now - timedelta(days=2)
        evidence = {'fixture': 'UNIT TEST ONLY - no formal attestation', 'real_mysql': True,
                    'acceptance_passed': True, 'production_schema_match': True,
                    'release_fingerprint': self.fp, 'schema_sha256': 'isolated-mock',
                    'production_schema_sha256': 'isolated-mock'}
        write_json(self.root/'fixture.json', evidence)
        self.proof = dict(release_fingerprint=self.fp, schema_sha256='isolated-mock',
                          isolated_test_passed=True, administrator='UNIT TEST ONLY',
                          administrator_confirmed=True, evidence='fixture.json',
                          evidence_sha256=sha256(self.root/'fixture.json'),
                          issued_at=(now-timedelta(days=3)).isoformat(),
                          expires_at=(now-timedelta(days=1)).isoformat())
        write_json(self.root/'.eva-updater/db-validation.json', self.proof)
        self.receipt = dict(format=1, root=str(self.root), transaction_id='fixture-transaction',
                            release_fingerprint=self.fp, schema_sha256='isolated-mock',
                            approval_sha256=sha256(self.root/'.eva-updater/db-validation.json'),
                            validated_at=self.checked.isoformat())
        self.backup=self.root/'.eva-updater/backups/fixture-transaction'
        self.journal=dict(id='fixture-transaction', root=str(self.root), phase='committed',
                          started=self.checked.timestamp()-60)
        write_json(self.backup/'new-installed-release.json',dict(manifest=self.manifest,release_fingerprint=self.fp))
        self.save_receipt()

    def tearDown(self): self.temp.cleanup()

    def save_receipt(self):
        write_json(self.root/'.eva-updater/compatibility-receipt.json',self.receipt)
        self.journal['compatibility_receipt_sha256']=sha256(self.root/'.eva-updater/compatibility-receipt.json')
        write_json(self.backup/'transaction.json',self.journal)

    def startup(self): return validate_startup_approval(self.manifest,self.fp,self.root,self.inventory)
    def reject(self):
        with self.assertRaises(UpdateError): self.startup()

    def test_expired_committed_install_can_start(self): self.assertEqual(self.startup(),self.proof)
    def test_same_expired_proof_cannot_authorize_upgrade(self):
        with self.assertRaisesRegex(UpdateError,'过期'): validate_approval(self.manifest,self.fp,self.root,self.inventory)
    def test_missing_receipt_cannot_start_expired(self):
        (self.root/'.eva-updater/compatibility-receipt.json').unlink();self.reject()
    def test_uncommitted_failed_and_recovery_transactions_denied(self):
        for phase in ('health_check','rolled_back','recovery_required','switching'):
            self.journal['phase']=phase;self.save_receipt();self.reject()
    def test_schema_change_denied(self): self.inventory['schema_sha256']='other';self.reject()
    def test_release_change_denied(self): self.fp='other';self.reject()
    def test_original_proof_edit_denied(self):
        self.proof['administrator']='other';write_json(self.root/'.eva-updater/db-validation.json',self.proof);self.reject()
    def test_evidence_edit_denied(self): write_json(self.root/'fixture.json',{});self.reject()
    def test_receipt_digest_edit_denied(self):
        self.receipt['root']='other';write_json(self.root/'.eva-updater/compatibility-receipt.json',self.receipt);self.reject()
    def test_validation_outside_original_validity_denied(self):
        self.receipt['validated_at']=datetime.now(timezone.utc).isoformat();self.save_receipt();self.reject()
    def test_validation_before_transaction_denied(self):
        self.journal['started']=self.checked.timestamp()+60;self.save_receipt();self.reject()
    def test_transaction_traversal_denied(self): self.receipt['transaction_id']='../outside';self.save_receipt();self.reject()
    def test_other_machine_root_denied(self): self.receipt['root']='/other/install';self.save_receipt();self.reject()
    def test_unsigned_and_missing_admin_denied_even_with_updated_receipt(self):
        self.proof['administrator_confirmed']=False
        write_json(self.root/'.eva-updater/db-validation.json',self.proof)
        self.receipt['approval_sha256']=sha256(self.root/'.eva-updater/db-validation.json');self.save_receipt();self.reject()
    def test_legacy_policy_does_not_gain_expiry_exception(self):
        self.manifest['database'].pop('startup_receipt_format');self.reject()


class ReceiptTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='eva-transaction-TEST-');base=Path(self.temp.name)
        self.root=legacy(base/'old');self.release=release_fixture(base/'release')
        manifest=read_json(self.release.root/'manifest.json')
        manifest['database'].update(approval_format=2,startup_receipt_format=1)
        write_json(self.release.root/'manifest.json',manifest)
        from tools.eva_updater.release import Release
        self.release=Release(self.release.root)
        self.proof_path=self.root/'.eva-updater/db-validation.json'
        # VALID synthetic fixture, not a production approval.
        now=datetime.now(timezone.utc)
        self.evidence=dict(fixture='UNIT TEST ONLY',real_mysql=True,acceptance_passed=True,
                           production_schema_match=True,release_fingerprint=self.release.fingerprint,
                           schema_sha256='isolated-mock',production_schema_sha256='isolated-mock')
        write_json(self.root/'fixture.json',self.evidence)
        self.proof=dict(release_fingerprint=self.release.fingerprint,schema_sha256='isolated-mock',
                        isolated_test_passed=True,administrator='UNIT TEST ONLY',administrator_confirmed=True,
                        evidence='fixture.json',evidence_sha256=sha256(self.root/'fixture.json'),
                        issued_at=(now-timedelta(minutes=1)).isoformat(),expires_at=(now+timedelta(days=7)).isoformat())
        write_json(self.proof_path,self.proof)

    def tearDown(self): self.temp.cleanup()
    def run_engine(self, services=None):
        engine=MockEngine(self.release,self.root,services)
        result=engine.apply_update(engine.plan(),confirmed=True,allow_modified=True)
        return engine,result

    def test_success_writes_bound_receipt_and_later_expiry_starts(self):
        engine,result=self.run_engine()
        self.assertEqual(result['status'],'success')
        receipt=read_json(self.root/'.eva-updater/compatibility-receipt.json')
        self.assertEqual(receipt['approval_sha256'],sha256(self.proof_path))
        # Advance only the validator clock, never change the proof or system clock.
        class Future(datetime):
            @classmethod
            def now(cls,tz=None): return datetime.now(timezone.utc)+timedelta(days=8)
        with patch('datetime.datetime',Future):
            validate_startup_approval(self.release.manifest,self.release.fingerprint,self.root,{'schema_sha256':'isolated-mock'})
            with self.assertRaises(UpdateError): validate_approval(self.release.manifest,self.release.fingerprint,self.root,{'schema_sha256':'isolated-mock'})

    def test_health_failure_creates_no_receipt(self):
        with self.assertRaises(UpdateError): self.run_engine(FakeServices(self.root,health_ok=False))
        self.assertFalse((self.root/'.eva-updater/compatibility-receipt.json').exists())
    def test_rollback_restores_previous_receipt_bytes(self):
        path=self.root/'.eva-updater/compatibility-receipt.json';write_json(path,{'old':'receipt'})
        before=path.read_bytes();engine,_=self.run_engine();engine.rollback_update(stop_services=False)
        self.assertEqual(path.read_bytes(),before)
    def test_proof_changed_during_health_cannot_commit(self):
        services=FakeServices(self.root)
        old_health=services.health
        def health(release):
            value=old_health(release);self.proof['administrator_confirmed']=False;write_json(self.proof_path,self.proof);return value
        services.health=health
        with self.assertRaises(UpdateError): self.run_engine(services)
        self.assertFalse((self.root/'.eva-updater/compatibility-receipt.json').exists())
