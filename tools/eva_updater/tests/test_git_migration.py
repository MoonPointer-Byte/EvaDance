"""Real temporary Git repositories and filesystem migrations; SQL/services mocked."""
import json,os,subprocess,tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from tools.eva_updater import git_migration as gm
from tools.eva_updater.common import UpdateError,sha256,write_json,object_hash
from tools.eva_updater.pilot_materials import install,verify
from tools.eva_updater.tests.test_updater import legacy,release_fixture,put,MockEngine,FakeServices
from tools.eva_updater.plugin import choose_extension

class FS(FakeServices):
 def __init__(self,root,source,plan,control,health_ok=True):
  super().__init__(root,health_ok=health_ok);self.source=source;self.plan=plan;self.old_stopped=False;self.control=control
 def stop(self):
  if not self.old_stopped:gm.copy_data(self.plan,self.root);self.old_stopped=True
  self.stops+=1
 def restart_previous(self):return 'TEST no unsafe legacy startup'

class MigrationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='eva-GIT-TEST-');self.base=Path(self.temp.name);self.home=self.base/'HOME';(self.home/'Desktop').mkdir(parents=True)
  self.homepatch=patch('pathlib.Path.home',return_value=self.home);self.homepatch.start()
  self.source=legacy(self.home/'Desktop/EvaDance');put(self.source,'backend/plugins/tools_video_review/service.py','def report():return "OLD"\n');put(self.source,'backend/integrations/video_review/check_dramas.py','RETRY=3\n')
  self.g('init');self.g('config','user.email','test@example.invalid');self.g('config','user.name','TEST');self.g('add','.');self.g('commit','-m','TEST synthetic source')
  put(self.source,'backend/plugins/tools_video_review/service.py','def report():return "CUSTOM"\n');put(self.source,'backend/integrations/video_review/check_dramas.py','RETRY=7\n')
  put(self.source,'scripts/lan/local.sh','#!/bin/bash\n# TEST local script\n')
  self.release=release_fixture(self.base/'release','2026.10.13.3');self.release.manifest['database']['approval_format']=2;write_json(self.release.root/'manifest.json',self.release.manifest)
  self.destination=self.home/'Desktop/EvaDance-Client';self.migration=gm.Migration(self.release,self.source)
  self.ready=self.base/'ready.json';write_json(self.ready,dict(pilot_authorized=True,backup_ready=True,maintenance_plan_prepared=True))
  self.materials=self.base/'materials';self.proof(self.materials)
  self.before=gm.files_digest(self.source)
 def tearDown(self):self.release.close();self.homepatch.stop();self.temp.cleanup()
 def g(self,*args):
  r=subprocess.run(['git','-C',str(self.source),*args],capture_output=True);self.assertEqual(r.returncode,0,r.stderr);return r.stdout
 def proof(self,root,expired=False):
  evidence=root/'.eva-updater/compatibility/evidence.json';write_json(evidence,dict(fixture='TEST ONLY',real_mysql=True,acceptance_passed=True,production_schema_match=True,release_fingerprint=self.release.fingerprint,schema_sha256='isolated-mock',production_schema_sha256='isolated-mock',evidence_files={}))
  now=datetime.now(timezone.utc);write_json(root/'.eva-updater/db-validation.json',dict(fixture='TEST ONLY',administrator='TEST ONLY',administrator_confirmed=True,isolated_test_passed=True,release_fingerprint=self.release.fingerprint,schema_sha256='isolated-mock',evidence='.eva-updater/compatibility/evidence.json',evidence_sha256=sha256(evidence),issued_at=(now-timedelta(days=2)).isoformat(),expires_at=(now-timedelta(days=1) if expired else now+timedelta(days=5)).isoformat()))
  write_json(root/'release-contract.json',dict(manifest=self.release.manifest,release_fingerprint=self.release.fingerprint,archive_sha256='TEST fixture no real archive'))
 def approve(self):
  plan=self.migration.plan();write_json(self.migration.control/'review-approved.json',dict(fixture='TEST ONLY synthetic code review',administrator='TEST ONLY',administrator_confirmed=True,source=plan['source'],source_code_fingerprint=plan['source_code_fingerprint'],release_fingerprint=plan['release_fingerprint'],files={n:dict(v,decision='use_release',reason='TEST custom behavior reviewed against synthetic incoming') for n,v in plan['local_code'].items()}));return plan
 def prepare(self):install(self.materials,self.source,self.ready,confirmed=True,maintenance_confirmed=True)
 def unchanged(self):self.assertEqual(gm.files_digest(self.source),self.before)
 def run_mock(self,health=True):
  with patch.object(gm,'source_autostart'),patch.object(gm,'Engine',MockEngine),patch.object(gm,'MigrationServices',lambda *a:FS(*a,health_ok=health)),patch.object(gm.shutil,'disk_usage',return_value=type('D',(),dict(free=100*1024**3))()):
   return self.migration.run(confirmed=True)
 def test_readonly_actual_git_including_index_staging_untracked(self):
  self.g('add','backend/integrations/video_review/check_dramas.py');self.before=gm.files_digest(self.source)
  plan=self.migration.plan();self.assertIn('backend/integrations/video_review/check_dramas.py',plan['local_code']);self.assertIn('scripts/lan/local.sh',plan['local_code']);self.unchanged()
 def test_dirty_business_missing_review_blocks_before_service_or_destination(self):
  self.prepare()
  with self.assertRaisesRegex(UpdateError,'管理员审核'):self.migration.run(confirmed=True)
  self.assertFalse(self.destination.exists());self.unchanged()
 def test_review_wrong_release_rejected(self):
  p=self.approve();review=self.migration.control/'review-approved.json';r=json.loads(review.read_text());r['release_fingerprint']='wrong';write_json(review,r)
  with self.assertRaises(UpdateError):gm.validate_review(p,review)
 def test_review_source_modified_after_review_rejected(self):
  self.approve();put(self.source,'backend/plugins/tools_video_review/service.py','UNREVIEWED\n')
  with self.assertRaises(UpdateError):gm.validate_review(self.migration.plan(),self.migration.control/'review-approved.json')
 def test_review_full_scope_and_no_blind_legacy_copy(self):
  p=self.approve();review=self.migration.control/'review-approved.json';r=json.loads(review.read_text());r['files'].pop('scripts/lan/local.sh');write_json(review,r)
  with self.assertRaisesRegex(UpdateError,'全部'):gm.validate_review(p,review)
 def test_independent_success_real_files_git_untouched_new_code_only(self):
  self.prepare();self.approve();result=self.run_mock();self.assertEqual(result['status'],'success');self.unchanged()
  self.assertFalse((self.destination/'.git').exists());self.assertEqual((self.destination/'backend/main.py').read_bytes(),(self.release.package/'backend/main.py').read_bytes())
  self.assertFalse((self.destination/'backend/plugins/tools_video_review/service.py').exists());self.assertTrue((self.destination/'data/tools/video-review/reports/old.xlsx').is_file())
 def test_environment_report_and_material_bytes_preserved(self):
  self.prepare();self.approve();self.run_mock()
  for name in ('.env','client.env','config.yaml','data/tools/video-review/reports/old.xlsx','data/tools/video-review/uploads/片 段.mp4'):
   self.assertEqual((self.source/name).read_bytes(),(self.destination/name).read_bytes())
 def test_formal_materials_not_written_to_git_original(self):
  output=install(self.materials,self.source,self.ready,confirmed=True,maintenance_confirmed=True);self.assertEqual(output,self.migration.control/'validation-materials');self.unchanged();self.assertFalse((self.source/'.eva-updater').exists())
 def test_expired_proof_cannot_prepare_git_migration(self):
  self.proof(self.materials,expired=True)
  with self.assertRaisesRegex(UpdateError,'过期'):self.prepare()
  self.unchanged()
 def test_existing_target_cannot_merge_or_overwrite(self):
  self.prepare();self.approve();self.destination.mkdir();put(self.destination,'keep.txt','keep')
  with patch.object(gm,'source_autostart'),self.assertRaisesRegex(UpdateError,'已存在'):self.migration.run(confirmed=True)
  self.assertEqual((self.destination/'keep.txt').read_text(),'keep');self.unchanged()
 def test_nested_and_linked_destination_rejected(self):
  with self.assertRaises(UpdateError):gm.analyze(self.source,self.release,self.source/'new')
  self.destination.symlink_to(self.source,target_is_directory=True)
  with self.assertRaises(UpdateError):self.migration.plan()
 def test_local_external_storage_requires_plan(self):
  put(self.source,'.env','MYSQL_PASSWORD=MOCK\nVIDEO_REVIEW_REPORTS_DIR=/Volumes/EXTERNAL/reports\n')
  with self.assertRaisesRegex(UpdateError,'目录外'):self.migration.plan()
 def test_absolute_paths_rewritten_in_copies_only(self):
  put(self.source,'.env','MYSQL_PASSWORD=MOCK\nVIDEO_REVIEW_REPORTS_DIR="'+str(self.source/'reports')+'"\n');put(self.source,'reports/test.xlsx','TEST');self.before=gm.files_digest(self.source)
  self.prepare();self.approve();self.run_mock();self.unchanged();self.assertIn(str(self.destination/'reports'),(self.destination/'.env').read_text());self.assertEqual((self.destination/'reports/test.xlsx').read_text(),'TEST')
 def test_unregistered_path_reference_blocks_without_source_change(self):
  put(self.source,'client.env','UNKNOWN="'+str(self.source/'unknown')+'"\n');self.before=gm.files_digest(self.source)
  p=self.migration.plan();self.destination.mkdir()
  with self.assertRaisesRegex(UpdateError,'未登记'):gm.copy_data(p,self.destination)
  self.unchanged()
 def test_symlink_data_rejected(self):
  (self.source/'data/external').symlink_to(self.base,target_is_directory=True)
  with self.assertRaises(UpdateError):self.migration.plan()
 def test_failed_health_preserves_git_and_data_no_old_script_start(self):
  self.prepare();self.approve()
  with self.assertRaises(UpdateError):self.run_mock(health=False)
  self.unchanged();record=read_json(self.migration.control/'transaction.json');self.assertEqual(record['phase'],'recovery_required');self.assertTrue(record['old_stopped']);self.assertEqual((self.destination/'data/tools/video-review/reports/old.xlsx').read_bytes(),(self.source/'data/tools/video-review/reports/old.xlsx').read_bytes())
 def test_future_plugin_update_cannot_write_original_git_path(self):
  plugin=self.source/'extensions/evadance-video-review';from tools.eva_updater.tests.test_updater import extension;extension(plugin)
  self.destination.mkdir();write_json(self.destination/'.eva-updater/git-migration.json',dict(source=str(self.source)))
  with self.assertRaisesRegex(UpdateError,'原Git仓库'):choose_extension(self.destination,self.release,explicit=plugin,confirmed=True)
 def test_migration_paths_included_in_future_local_backup(self):
  put(self.source,'outputs/test.bin','TEST');put(self.source,'local_settings.json','{"theme":"TEST"}');self.before=gm.files_digest(self.source)
  self.prepare();self.approve();self.run_mock();protected=read_json(self.destination/'.eva-updater/protected-paths.json');self.assertIn('outputs',protected);self.assertIn('local_settings.json',protected);self.unchanged()
 def test_failed_migration_restore_retains_new_data_and_allows_fresh_directory(self):
  self.prepare();self.approve()
  with self.assertRaises(UpdateError):self.run_mock(health=False)
  with patch.object(gm,'Services',FakeServices),patch('tools.eva_updater.database.inspect_database',return_value={'active_tables':[]}):result=self.migration.restore()
  self.assertFalse(self.destination.exists());self.assertTrue((Path(result['preserved_new_directory'])/'data/tools/video-review/reports/old.xlsx').is_file());self.unchanged()
 def test_restore_cannot_stop_foreign_directory(self):
  self.prepare();self.approve();self.run_mock();write_json(self.destination/'.eva-updater/git-migration.json',dict(source='/TEST-unrelated',destination=str(self.destination)))
  with self.assertRaisesRegex(UpdateError,'本次迁移'):self.migration.restore()
 def test_restore_shared_active_tasks_block_before_stop(self):
  self.prepare();self.approve();self.run_mock()
  with patch.object(gm,'Services',FakeServices),patch('tools.eva_updater.database.inspect_database',return_value={'active_tables':['vr_jobs']}),self.assertRaisesRegex(UpdateError,'未完成任务'):self.migration.restore()
  self.assertTrue(self.destination.exists());self.unchanged()
 def test_private_git_diff_material_matches_local_code_and_incoming(self):
  p=self.migration.plan();f=self.migration.control/'review-diffs/backend/plugins/tools_video_review/service.py.patch';self.assertTrue(f.is_file());self.assertEqual(f.stat().st_mode&0o777,0o600);self.assertIn('CUSTOM',f.read_text());self.unchanged()
 def test_git_fsmonitor_hook_is_never_executed(self):
  hook=self.base/'TEST-monitor.sh';hook.write_text('#!/bin/bash\ntouch '+str(self.source/'monitor-was-executed')+'\n');hook.chmod(0o755);self.g('config','core.fsmonitor',str(hook));self.before=gm.files_digest(self.source)
  self.migration.plan();self.assertFalse((self.source/'monitor-was-executed').exists());self.unchanged()
 def test_engine_api_cannot_overwrite_git_even_when_confirmed(self):
  with self.assertRaisesRegex(UpdateError,'原地升级'):MockEngine(self.release,self.source).apply_update({},confirmed=True,allow_modified=True)
  with self.assertRaisesRegex(UpdateError,'恢复事务'):MockEngine(self.release,self.source).recover(self.base/'fake-backup')
  self.unchanged()
 def test_service_api_cannot_create_original_repository_state(self):
  from tools.eva_updater.cli import service
  from argparse import Namespace
  with self.assertRaisesRegex(UpdateError,'独立迁移'):service(Namespace(target=str(self.source),service_action='stop'))
  self.unchanged()

from tools.eva_updater.common import read_json
if __name__=='__main__':unittest.main()
