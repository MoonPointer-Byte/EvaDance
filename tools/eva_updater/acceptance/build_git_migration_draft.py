"""Assemble exact tested Git migration candidate materials; never sign/deploy."""
from pathlib import Path
import json,shutil
from ..common import object_hash,sha256,write_json
from ..build_release import source_files
from ..release import prepare_update
from .create_pilot_bundle import build

def main():
 root=Path.cwd();w=root/'dist/acceptance/2026-10-13/git-migration';meta=json.loads((w/'guarded-release.json').read_text())
 r=prepare_update(Path(meta['path']),expected_sha256=meta['sha256']);prior=root/'dist/acceptance/2026-10-13/EVA-Pilot-Approval-FORMAL-2026.10.13.2'
 try:
  names,_=source_files(root);assert object_hash({n:sha256(root/n) for n in names})==r.manifest['source_snapshot_sha256']
  current=json.loads((w/'guarded-real-mysql/real-integration.json').read_text());assert current['passed']==10 and current['mysql_stopped'] and current['release_fingerprint']==r.fingerprint
  assert 'Ran 213 tests' in (w/'guarded-python-regression.log').read_text() and '\nOK\n' in (w/'guarded-python-regression.log').read_text()
  sim=json.loads((w/'guarded-simulation/simulation.json').read_text());assert sim['release_fingerprint']==r.fingerprint and all(sim['checks'].values())
  cut=json.loads((w/'final-real-synthetic-cutover/cutover.json').read_text());assert cut['passed'] and cut['test_children_stopped']
  old=prepare_update(root/'dist/releases/EvaDance-Upgrade-V1-2026.10.13.2-0564eda032d4.zip')
  try:
   changes=[n for n in sorted(set(r.manifest['files'])|set(old.manifest['files'])) if r.manifest['files'].get(n,{}).get('sha256')!=old.manifest['files'].get(n,{}).get('sha256')]
   assert not any(n.startswith(('backend/','extensions/','database/')) for n in changes)
   write_json(w/'guarded-release-diff.json',dict(changed=changes,source_snapshot_matches=True,business_plugin_sql_unchanged=True,old_archive_sha256=sha256(root/'dist/releases/EvaDance-Upgrade-V1-2026.10.13.2-0564eda032d4.zip'),new_archive_sha256=meta['sha256']))
  finally:old.close()
  stage=root/'dist/acceptance/2026-10-13/EVA-Pilot-Approval-DRAFT-2026.10.13.3-2848c42da596';assert not stage.exists();stage.mkdir()
  files=stage/'.eva-updater/compatibility/files';shutil.copytree(prior/'.eva-updater/compatibility/files',files)
  shutil.copy2(prior/'.eva-updater/compatibility/evidence.json',files/'prior-2026.10.13.2-evidence.json')
  selected={'current3-python-regression.log':w/'guarded-python-regression.log','current3-real-mysql.json':w/'guarded-real-mysql/real-integration.json','current3-mysql-shutdown.json':w/'guarded-real-mysql/shutdown.json','current3-new-sql-audit.json':w/'guarded-real-mysql/new-sql-audit.json','current3-old-sql-audit.json':w/'guarded-real-mysql/old-sql-audit.json','current3-real-mysql.log':w/'guarded-real-mysql.log','current3-simulation.json':w/'guarded-simulation/simulation.json','current3-cutover.json':w/'final-real-synthetic-cutover/cutover.json','current3-release-diff.json':w/'guarded-release-diff.json'}
  for name,path in selected.items():shutil.copy2(path,files/name)
  report=json.loads((prior/'.eva-updater/compatibility/evidence.json').read_text())
  report.update(platform_version='2026.10.13.3',updater_version='1.0.8',release_fingerprint=r.fingerprint,archive_sha256=meta['sha256'],administrator_confirmed=False,formal_production_attestation=False,production_writes=0,production_business_queries=0,production_metadata_refreshed_this_run=False,production_metadata_scope='Previously accepted metadata only; no production connection this run',current_tests=dict(python=213,new_git_cases=25,real_mysql_targeted=10,simulation_checks=9,real_synthetic_process_assertions=6),git_independent_migration_passed=True,git_local_colleague_business_review_passed=False,git_automatic_legacy_service_restart_implemented=False,legacy_compatibility_scope='Known historical old adapters and TEST fixtures, not unknown colleague modifications',inherited_acceptance=dict(evidence='files/prior-2026.10.13.2-evidence.json',release_fingerprint=json.loads((prior/'release-contract.json').read_text())['release_fingerprint'],reason='Business/plugin/SQL hashes unchanged; past results retained with original fingerprints, not relabeled.'),scope='Generic Git independent migration; current exact metadata-clone MySQL tests with synthetic rows. Dependencies and migration health mocked; actual synthetic signals separately verified. No real colleague upgrade.',evidence_files={p.relative_to(files.parent).as_posix():sha256(p) for p in sorted(files.rglob('*')) if p.is_file()})
  ep=files.parent/'evidence.json';write_json(ep,report)
  write_json(stage/'release-contract.json',dict(manifest=r.manifest,release_fingerprint=r.fingerprint,archive_sha256=meta['sha256']))
  write_json(stage/'.eva-updater/db-validation.DRAFT.json',dict(release_fingerprint=r.fingerprint,schema_sha256=current['schema_sha256'],administrator='',administrator_confirmed=False,isolated_test_passed=False,issued_at='',expires_at='',formal_production_attestation=False,evidence='.eva-updater/compatibility/evidence.json',evidence_sha256=sha256(ep),isolated_test_result='Actual final C10 and updater213 passed; pending real administrator signing and colleague local code review.'))
  for name in ('EVA Git旧客户端安全迁移说明.md','EVA Git旧客户端迁移测试报告.md','EVA第一台同事电脑试点操作说明.md','EVA升级包最终部署验收报告.md','EVA证明有效期与启动验证报告.md','EVA生产数据库备份与恢复验证方案.md'):shutil.copy2(root/'docs'/name,stage/name)
  (stage/'README.md').write_text('13.3最终2848构建待签材料。真实同事本地业务差异未取得；未填写管理员姓名或签发时间，不伪造正式证明。需要审核本地差异/安全恢复约束，并签发本构建新证明，旧13.2证明不可复用。\n')
  ready=w/'guarded-readiness.DRAFT.json';write_json(ready,dict(version='2026.10.13.3',pilot_authorized=False,backup_ready=True,backup_scope='Previous verified private backup; no reread in this run and no payload in archive',maintenance_plan_prepared=True,ready_to_distribute_for_upgrade=False,administrator_signing_pending=True,git_local_business_review_pending=True,real_colleague_upgrade_executed=False,target_path=''))
  receipt=build(stage,Path(meta['path']),ready,root/'dist/pilot/2026-10-13/git-migration-2848c42da596',formal=False);write_json(w/'guarded-draft-delivery.json',receipt)
  p=Path(receipt['path']);Path(str(p)+'.sha256').write_text(receipt['sha256']+'  '+p.name+'\n');print(json.dumps(receipt,ensure_ascii=False,indent=2))
 finally:r.close()

if __name__=='__main__':main()
