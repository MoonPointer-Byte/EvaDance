"""Portable formal-material tests on temporary synthetic installations only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime,timedelta,timezone
from tools.eva_updater.common import read_json,sha256,write_json,UpdateError,object_hash
from tools.eva_updater.acceptance.pilot_materials import install,verify
from tools.eva_updater.tests.test_updater import legacy

class PilotMaterialTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='eva-pilot-copy-TEST-')
  self.base=Path(self.temp.name);self.target=legacy(self.base/'原 EVA 目录')
  self.readiness=self.base/'fixture-readiness.json'
  write_json(self.readiness,{'pilot_authorized':True,'backup_ready':True,'maintenance_plan_prepared':True,'fixture':'TEST COPY ONLY'})
  self.env_before=sha256(self.target/'.env')
  self.formal=self.base/'synthetic-materials'
  manifest={'database':{'approval_format':2}};fp=object_hash(manifest)
  evidence=self.formal/'.eva-updater/compatibility/evidence.json'
  report=dict(fixture='UNIT TEST ONLY - synthetic evidence',real_mysql=True,acceptance_passed=True,
              production_schema_match=True,release_fingerprint=fp,schema_sha256='TEST-schema',
              production_schema_sha256='TEST-schema',evidence_files={})
  write_json(evidence,report)
  now=datetime.now(timezone.utc)
  proof=dict(administrator='UNIT TEST ONLY',administrator_confirmed=True,isolated_test_passed=True,
             release_fingerprint=fp,schema_sha256='TEST-schema',evidence='.eva-updater/compatibility/evidence.json',
             evidence_sha256=sha256(evidence),issued_at=(now-timedelta(minutes=1)).isoformat(),
             expires_at=(now+timedelta(days=7)).isoformat())
  write_json(self.formal/'.eva-updater/db-validation.json',proof)
  write_json(self.formal/'release-contract.json',{'manifest':manifest,'release_fingerprint':fp})
 def tearDown(self):self.temp.cleanup()
 def test_formal_copy_creates_hidden_directory_and_preserves_environment(self):
  with patch('socket.socket.connect',side_effect=AssertionError('Material copy must not use network')):
   install(self.formal,self.target,self.readiness,confirmed=True,maintenance_confirmed=True)
  proof=read_json(self.target/'.eva-updater/db-validation.json')
  self.assertEqual(proof['administrator'],'UNIT TEST ONLY')
  self.assertEqual(sha256(self.target/'.env'),self.env_before)
  self.assertEqual(sha256(self.target/'.eva-updater/db-validation.json'),sha256(self.formal/'.eva-updater/db-validation.json'))
  from tools.eva_updater.database import validate_approval
  contract=read_json(self.formal/'release-contract.json')
  validate_approval(contract['manifest'],contract['release_fingerprint'],self.target,{'schema_sha256':proof['schema_sha256']})
 def test_missing_onsite_maintenance_confirmation_rejected_without_writes(self):
  with self.assertRaises(UpdateError):install(self.formal,self.target,self.readiness,confirmed=True)
  self.assertFalse((self.target/'.eva-updater').exists())
 def test_missing_backup_rejected_without_writes(self):
  ready=read_json(self.readiness);ready['backup_ready']=False;write_json(self.readiness,ready)
  with self.assertRaises(UpdateError):install(self.formal,self.target,self.readiness,True,True)
  self.assertFalse((self.target/'.eva-updater').exists())
 def test_existing_proof_never_overwritten(self):
  install(self.formal,self.target,self.readiness,True,True)
  before=sha256(self.target/'.eva-updater/db-validation.json')
  install(self.formal,self.target,self.readiness,True,True)
  self.assertEqual(sha256(self.target/'.eva-updater/db-validation.json'),before)
 def test_external_state_link_rejected(self):
  outside=self.base/'external';outside.mkdir();(self.target/'.eva-updater').symlink_to(outside)
  with self.assertRaises(UpdateError):install(self.formal,self.target,self.readiness,True,True)
  self.assertEqual(list(outside.iterdir()),[])
 def test_wrong_original_target_rejected(self):
  other=self.base/'upgrade-bundle';other.mkdir()
  with self.assertRaises(UpdateError):install(self.formal,other,self.readiness,True,True)
  self.assertEqual(list(other.iterdir()),[])

 def test_old_prepared_materials_preserved_then_new_proof_installed(self):
  state=self.target/'.eva-updater';write_json(state/'db-validation.json',{'previous':'TEST older approval'})
  write_json(state/'compatibility/evidence.json',{'old':'TEST evidence'})
  before=sha256(state/'db-validation.json')
  install(self.formal,self.target,self.readiness,True,True)
  histories=list((state/'material-history').iterdir());self.assertEqual(len(histories),1)
  self.assertEqual(sha256(histories[0]/'db-validation.json'),before)
  self.assertEqual(sha256(state/'db-validation.json'),sha256(self.formal/'.eva-updater/db-validation.json'))
 def test_installed_identity_prevents_automatic_proof_replacement(self):
  state=self.target/'.eva-updater';write_json(state/'db-validation.json',{'old':'TEST'})
  write_json(state/'installed-release.json',{'old':'installed identity'})
  before=sha256(state/'db-validation.json')
  with self.assertRaises(UpdateError):install(self.formal,self.target,self.readiness,True,True)
  self.assertEqual(sha256(state/'db-validation.json'),before)
 def test_failed_new_material_validation_restores_previous_bytes(self):
  state=self.target/'.eva-updater';write_json(state/'db-validation.json',{'old':'TEST'})
  write_json(state/'compatibility/evidence.json',{'old':'TEST evidence'})
  before=sha256(state/'db-validation.json')
  from tools.eva_updater.database import validate_approval
  with patch('tools.eva_updater.pilot_materials.validate_approval',side_effect=[{},UpdateError('TEST final validation failure')]):
   with self.assertRaises(UpdateError):install(self.formal,self.target,self.readiness,True,True)
  self.assertEqual(sha256(state/'db-validation.json'),before)
  self.assertEqual(read_json(state/'compatibility/evidence.json'),{'old':'TEST evidence'})
