"""One-time authorized .13.2 evidence assembly; no production operations."""
from pathlib import Path
import json,shutil
from tools.eva_updater.common import sha256,object_hash,write_json
from tools.eva_updater.build_release import source_files
from tools.eva_updater.release import prepare_update
from tools.eva_updater.acceptance.finalize_approval import finalize
from tools.eva_updater.acceptance.create_pilot_bundle import build
from tools.eva_updater.pilot_materials import verify

ROOT=Path.cwd();WORK=ROOT/'dist/acceptance/2026-10-13/cache-fix'
NEW=ROOT/'dist/releases/EvaDance-Upgrade-V1-2026.10.13.2-0564eda032d4.zip'
OLD=ROOT/'dist/releases/EvaDance-Upgrade-V1-2026.10.13.1-ac7ac693b981.zip'
PRIOR=ROOT/'dist/acceptance/2026-10-13/EVA-Pilot-Approval-FORMAL-2026.10.13.1'
STAGE=ROOT/'dist/acceptance/2026-10-13/EVA-Pilot-Approval-FORMAL-2026.10.13.2'

def main():
 assert not STAGE.exists(), 'Never overwrite signed history'
 r=prepare_update(NEW,expected_sha256='950fd45eb586614a4d56a4558cfdd3388377b5cd057c4eaf626ecce7da0346bb');old=prepare_update(OLD)
 try:
  names,_=source_files(ROOT);digests={n:sha256(ROOT/n) for n in names}
  assert object_hash(digests)==r.manifest['source_snapshot_sha256']
  changed=[n for n in sorted(set(r.manifest['files'])|set(old.manifest['files'])) if r.manifest['files'].get(n,{}).get('sha256')!=old.manifest['files'].get(n,{}).get('sha256')]
  assert not any(n.startswith(('backend/','database/','extensions/')) for n in changed)
  assert not any(n.startswith('frontend/') and n!='frontend/public/version.json' for n in changed)
  diff=dict(old_archive_sha256=sha256(OLD),new_archive_sha256=sha256(NEW),release_fingerprint=r.fingerprint,changed_package_files=changed,business_plugin_sql_unchanged=True,source_snapshot_matches=True,source_file_count=len(names),plugin_files_checked=sum(n.startswith('extensions/') for n in r.manifest['files']),inherited_plugin_tests=67)
  write_json(WORK/'final-release-diff.json',diff)
  current=json.loads((WORK/'final-build-certified/real-integration.json').read_text());assert current['passed']==9 and current['release_fingerprint']==r.fingerprint and current['mysql_stopped']
  sim=json.loads((WORK/'final-package-simulation/simulation.json').read_text());assert sim['release_fingerprint']==r.fingerprint and all(sim['checks'].values())
  crash=json.loads((WORK/'final-zip-interruption/interruption-report.json').read_text());assert crash['release_fingerprint']==r.fingerprint and crash['byte_accurate_restore_passed']
  assert 'Ran 188 tests' in (WORK/'final-updater-regression.log').read_text()
  cut=json.loads((WORK/'cutover-isolated/cutover-probe.json').read_text());assert cut['passed'] and cut['probe_children_stopped']
  state=json.loads((WORK/'final-precheck-public.json').read_text());repair=json.loads((WORK/'repair-result-public.json').read_text());assert state['schema_sha256']==current['schema_sha256'] and state['shared_queue_clear'] and repair['committed'] and repair['affected_rows']==12
  backup=json.loads((ROOT/'dist/acceptance/2026-10-13/production-backup-restore-public.json').read_text());assert backup['restore_passed'] and backup['test_mysql_stopped']
  docs={
   'EVA第一台同事电脑试点操作说明.md':'''# EVA 2026.10.13.2 单台试点操作说明

管理员段传成批准单台受控试点。使用本次新包，保留13.1但不要继续用旧包；解压到新文件夹，不与旧升级目录合并。不要解压里面release目录的ZIP，不需要终端Python命令。

1. 等管理员确认共享任务结束及约30分钟维护窗口落实。生产旧监督需另行批准暂停；本助手不会暂停它。其他旧客户端窗口内不重启、不改团队配置，避开生产定时同步时段。
2. 双击「试点准备助手」.command，选择此电脑原EVA根目录（第一台为/Users/apple/Desktop/EvaDance），核对窗口提示后输入READY。助手自动创建隐藏.eva-updater并复制正式证明与全部相对证据。13.1失败且尚未成功安装时，旧材料自动保存在material-history；重复准备幂等。已有成功安装身份的跨版本材料切换交管理员处理。
3. 双击「检查EVA版本」.command，核对目标路径和候选2026.10.13.2；有未完成任务先等待。所有入口固定校验并使用内置原始ZIP，不依赖旧upgrade目录或Python缓存。
4. 双击「一键升级EVA」.command，按升级器确认提示操作。它只识别和停止目标项目本机进程；不停止共享MySQL。目录、进程归属、备份或验证异常时停止，不手动杀端口。
5. 打开原项目「同事」启动入口，使用现有账号登录；查看本机http://127.0.0.1:5173、XMP共享配置状态及视频审核默认设置。管理员监督下一条小样本审核，核对本机任务执行/报告，不自动调用大量付费接口。
6. Chrome仅在原扩展卡片重新加载并核对原ID及版本1.13.0，保留原加载目录、Chrome用户资料、历史及下载设置；不要移除重装。已配置正确地址不改，首次本机默认127.0.0.1:5173。
7. 失败按提示使用「恢复旧版本」.command，保留.eva-updater/backups、日志及事务材料；未完成事务先恢复，不重复替换证明。恢复只处理本机代码和进程，不回滚公司数据库。

macOS阻止下载脚本时按公司策略右键“打开”；不要全局关闭安全检查。证明对新升级有效7天；成功安装版本在严格匹配提交记录、结构和原证明的条件下可继续启动，过期不能授权新升级。超期未升级请管理员重新签发。

本包不含生产数据库备份、真实密码或API密钥。真实同事电脑尚未由本轮自动升级。
''',
   'EVA旧版客户端安全切换方案.md':'''# 生产旧监督维护与同事本机安全切换

2026-10-13重新核实：生产Mac mini监督75139（PPID1，UID501，启动2026-10-10 18:33:03），命令/bin/bash /Volumes/1T移动硬盘/Project0901/EvaDance/scripts/backend-watchdog.sh；cwd同根，脚本SHA256 88fa73ab7d9950508f152bd7895179bb2c3ae9875f79183c9fafe986f6de54cc。后端75159为其子进程，前端18802、MySQL1824保持原身份。健康接口正常。本轮未发送任何生产服务信号或改生产源码。

实际脚本INT/TERM有清理及广泛端口/pkill逻辑，不能直接TERM监督并假定无副作用。原生后端重启可能初始化权限、DDL及共享任务；需约30分钟受控窗口避免旧版自动重启干扰。真正暂停必须等管理员单独确认。

获批后仅对再次核实PID/UID/命令/开始时间/cwd及父子关系一致的监督shell发SIGSTOP，保留后端、前端、MySQL和现有调度运行。不递归停进程组。风险是窗口内该后端失去自动故障重启；这并不暂停后端Cron，应避开计划任务时段。窗口结束时原后端仍健康且任务结束才SIGCONT；若后端退出，不盲目恢复监督或运行旧启动脚本，先报告安排安全启动。

12条指定历史同步记录已按授权仅改failed、结束时间和原因；最新共享非终态队列计数全部为0。瞬时检查不承诺窗口内始终为0，实际升级前仍实时拦截真实运行任务，不自动判断/终止僵尸任务。

同事本机停止采用现有归属验证：只对目标项目已识别监督先STOP复核再终止监督以免trap；业务进程TERM并等待，Worker/未知端口/活动任务拒绝。四项真实POSIX演练只在合成进程完成，外部进程不受影响；不能称生产切换已完成。本轮未操作同事电脑。
''',
   'EVA升级器缓存与双击入口修复报告.md':'''# 13.2 Python缓存与双击入口修复验收

13.1原始ZIP正确；在展开的upgrade/updater运行Python留下9个pyc，严格Release.verify随后拒绝未登记文件。13.2四个正式入口统一-I -B及PYTHONDONTWRITEBYTECODE，启动代码仅从SHA256固定的内置原始ZIP安全新解压，先逐文件/manifest检查再执行。Release.verify保持原有严格校验，原始ZIP内的任何未知文件（包括pyc）、缺失和篡改仍拒绝。

外层分发目录只容忍登记Python源对应的__pycache__/已知模块.cpython-两或三位版本[.opt-1/2].pyc，以及旧upgrade/updater下原始ZIP登记模块的同类缓存；缓存始终不执行，总量上限8MiB/1000项。任意陌生模块、伪缓存、链接或未知业务文件均拒绝；登记目录Finder元数据同样受限。未无差别忽略未知文件。

最终固定ZIP：188项升级器回归通过（145原有+19成功安装有效期+9材料保护+15启动安全）；9项真实MySQL26.7.0精确生产结构克隆针对性测试通过；9项模拟升级检查通过；4项合成进程真实信号演练通过；1次实际固定ZIP替换文件后进程硬中断，原代码/配置/报告字节恢复通过。各组不同测试性质，不混称真实业务升级。插件源码全部与13.1一致，67项既有插件结果沿用，未无意义重跑全业务。

真实解压目录测试四.command对应的macOS Bash启动方式：首次及第二/多次检查、9个真实pyc后的检查与真实隔离MySQL升级预检查、内部原始ZIP、正式材料放置、原目标识别、原配置不变、无备份恢复入口安全失败。GUI目录选择/交互以受控输入替身，不称实际同事Finder升级。缺少业务文件、SHA篡改、恶意未知文件/伪缓存/链接在负例测试拒绝；原始包仍严格校验。插件ID/历史/下载数据保护由未变源码及本机模拟保留验证，未卸载真实Chrome扩展。

准备助手另修复macOS Bash变量与中文标点粘连及旧失败13.1证明更新：加锁、阻止未完成事务，未成功安装时先保存旧材料再原子更新，失败还原；已经成功安装身份拒绝自动切换证明，重复准备不覆盖。全部正式入口不要求终端Python操作。旧ZIP不覆盖。
''',
   'EVA生产历史同步任务修复记录.md':'''# 指定12条历史同步任务维护记录

管理员段传成授权，生产Mac mini/tool_platform。ID60、61、62、135、136、137、150、151、152、159、160、161；来源satori_dash_135/116/117。

核实管理员来源与异常中断确认、现后端10月10日起晚于全部记录、内存调度不恢复旧ID、无独立同步进程、完整记录多次稳定、三张事实表sync_run_id关联均0、旧后端退出记录。无逐任务origin_host/PID字段，未伪称存在每条任务日志映射。无新活动证据。

修改前完整恢复快照保存在Mac mini受控私有目录/Users/apple/.eva-admin-backups/repair12-20261013T064627Z，目录700、文件600，未上传业务快照。前快照SHA256 0e1ad2cc86f346185c2d4ad282bc52defcf4a677979c3ecd588cd682c03151dd。

事务SELECT指定ID FOR UPDATE，逐条完整比对，UPDATE精确ID、status=running及原started_at/其他原条件，各影响1行，共12。提交前复查进程/事实活动；只修改status=failed、finished_at=2026-10-13 14:55:37.917000、message人工终止原因/管理员/实际时间，其他字段全部保持。不改da_sources、事实表、其他任务或结构，不伪造success。后快照SHA256 9a9c29428dfdd20e390a5727949d0f2915860a6e811b686929964072241f054d。

提交后只读复核12条均failed，da_sync_runs非终态0；最新所有升级器检查的九类共享任务计数0，结构指纹未变。原生产备份已同版本隔离恢复验证；该备份在修复前，12条修复另有完整前后快照，不称原备份包含本次修改。
''',
   'EVA升级包最终部署验收报告.md':'''# EVA 2026.10.13.2 正式单台试点验收

最终发布构建0564eda032d4；升级ZIP SHA256 950fd45eb586614a4d56a4558cfdd3388377b5cd057c4eaf626ecce7da0346bb；指纹5ca96e523790b105845f194b842c218c4c72b6630e2af38b955f9e4be7da3fad。升级器1.0.7，插件1.13.0。旧13.1 ZIP/证明保留，不用于新构建。

当前针对性结果：188升级器回归、9真实MySQL26.7.0测试、9模拟检查、4合成进程切换断言、1硬中断文件恢复均通过。真实MySQL采用生产精确结构克隆及虚构数据，实例停止；生产业务/插件/SQL源码与13.1逐文件一致，既有业务与67插件测试继承且有历史证据。真实解压四.command已验证；没有自动升级真实同事电脑。

生产结构指纹74d40d27ea2787d1d51b5235bef1eb0d3034d745e4d6f46729707f5eab5862ec未变。12指定历史任务事务修复为failed，最新共享队列无未完成任务，未修改结构/其他业务配置。生产26.7.0备份及隔离恢复仍有效，真实备份不进分发包。

管理员段传成依据本轮明确授权与实际证据签发匹配本构建的新证明，实际UTC执行时间，7天有效；以validation-materials/.eva-updater/db-validation.json为准。未沿用旧发布指纹，材料相对路径与全部SHA受验证。源码静态、模拟、真实MySQL、生产只读元数据、管理员批准分别记录。升级仍禁止自动DDL和未知进程操作。

文件可以发送第一位同事。实际升级前仍需管理员确认并落实约30分钟生产旧监督暂停窗口；只暂停75139监督shell、后端/前端/MySQL继续，故障自动恢复暂时受限，结束核实安全后恢复。本轮未暂停生产监督。共享任务/进程身份需现场再查，其他旧客户端不重启/改团队配置。
'''
  }
  for name,text in docs.items():(ROOT/'docs'/name).write_text(text,encoding='utf-8')
  shutil.copytree(PRIOR,STAGE)
  p=STAGE/'.eva-updater/db-validation.json';priorproof=json.loads(p.read_text());p.unlink()
  evidence=STAGE/'.eva-updater/compatibility/evidence.json';prior_report=json.loads(evidence.read_text());files=evidence.parent/'files'
  shutil.copy2(PRIOR/'.eva-updater/compatibility/evidence.json',files/'prior-2026.10.13.1-evidence.json')
  additions={
   'current2-real-integration.json':WORK/'final-build-certified/real-integration.json',
   'current2-mysql-instance.json':WORK/'final-build-certified/instance.json',
   'current2-mysql-shutdown.json':WORK/'final-build-certified/shutdown.json',
   'current2-old-sql-audit.json':WORK/'final-build-certified/old-sql-audit.json',
   'current2-new-sql-audit.json':WORK/'final-build-certified/new-sql-audit.json',
   'current2-python-regression.log':WORK/'final-updater-regression.log',
   'current2-real-integration.log':WORK/'final-build-certified.log',
   'current2-simulation.json':WORK/'final-package-simulation/simulation.json',
   'current2-interruption.json':WORK/'final-zip-interruption/interruption-report.json',
   'current2-cutover.json':WORK/'cutover-isolated/cutover-probe.json',
   'current2-release-diff.json':WORK/'final-release-diff.json',
   'current2-repair-public.json':WORK/'repair-result-public.json',
   'current2-precheck-public.json':WORK/'final-precheck-public.json',
   'current2-backup-restore-public.json':ROOT/'dist/acceptance/2026-10-13/production-backup-restore-public.json'}
  for name,path in additions.items():shutil.copy2(path,files/name)
  report=dict(prior_report,platform_version='2026.10.13.2',updater_version='1.0.7',release_fingerprint=r.fingerprint,archive_sha256=sha256(NEW),administrator_confirmed=True,formal_production_attestation=True,backup_verified=True,production_writes=12,production_write_scope='Only authorized historical da_sync_runs12 rows, status/finished_at/message; separate public operation audit',production_business_queries='Only authorized specified12/task activity counts; backup previously authorized',current_tests=dict(python=188,real_mysql_targeted=9,simulation_checks=9,synthetic_process_assertions=4,actual_process_interruption_recovery=1,formal_distribution_postassembly='independent postassembly receipt alongside archive; no production upgrade'),scope='Current2 updater/cache/material fixes tested on actual final ZIP; production-schema clone tests synthetic users/providers; unchanged business/plugin source inherited. Separate production authorized12 repair audit.',colleague_upgrade_executed=False,inherited_acceptance=dict(evidence='files/prior-2026.10.13.1-evidence.json',release_fingerprint=priorproof['release_fingerprint'],reason='Business/plugin/SQL hashes unchanged; previous acceptance including original238 retained as historical evidence, not relabeled as rerun.'),current_real_mysql_evidence='files/current2-real-integration.json',cutover_probe_passed=True,actual_production_source_safe_adapter_passed=True,actual_production_source_safe_adapter_provenance='Inherited unchanged .13.1/.7 safe adapter audit; current old/new startup/auth/permissions/MySQL checks also passed',evidence_files={p.relative_to(evidence.parent).as_posix():sha256(p) for p in sorted(files.rglob('*')) if p.is_file()})
  write_json(evidence,report)
  write_json(STAGE/'release-contract.json',dict(manifest=r.manifest,release_fingerprint=r.fingerprint,archive_sha256=sha256(NEW)))
  draft=dict(release_fingerprint=r.fingerprint,schema_sha256=current['schema_sha256'],administrator='',administrator_confirmed=False,isolated_test_passed=False,issued_at='',expires_at='',formal_production_attestation=False,evidence='.eva-updater/compatibility/evidence.json',evidence_sha256=sha256(evidence),isolated_test_result='Final2 actual archive targeted MySQL9, updater188, simulation9, synthetic process4, interruption1 passed; signing only after authorized administrator review')
  write_json(STAGE/'.eva-updater/db-validation.DRAFT.json',draft)
  for name in docs:shutil.copy2(ROOT/'docs'/name,STAGE/name)
  op=STAGE/'operational-evidence';shutil.copy2(WORK/'repair-result-public.json',op/'repair12-public.json');shutil.copy2(WORK/'final-precheck-public.json',op/'maintenance-precheck-public.json')
  (STAGE/'README.md').write_text('2026.10.13.2正式材料，管理员段传成本轮明确授权签发；当前主证明仅绑定最终0564构建。compatibility/files保留旧版证据为历史来源，不得当作当前重新执行结果。真实生产备份及记录快照不在本包。尚需批准并落实生产监督维护窗口后实际升级。\n')
  proof=finalize(STAGE,'段传成',confirmed=True,days=7)
  (STAGE/'.eva-updater/db-validation.DRAFT.json').unlink()
  verify(STAGE,formal=True)
  signed=json.loads(proof.read_text());write_json(WORK/'formal-issuance.json',dict(administrator='段传成',human_authority='Latest direct user request for new version formal material after actual tests, controlled single colleague only; production supervisor signals require separate approval',issued_at=signed['issued_at'],expires_at=signed['expires_at'],release_fingerprint=r.fingerprint,proof_sha256=sha256(proof)))
  readiness=dict(version='2026.10.13.2',backup_ready=True,pilot_authorized=True,maintenance_plan_prepared=True,maintenance_constraints_confirmed=False,ready_to_distribute=True,ready_to_execute_now=False,production_supervisor_pause_authorized=False,production_supervisor_pause_executed=False,remaining_requirement='Administrator confirm ~30min production supervision-only pause window; recheck active tasks and identities',target_path='',intended_first_colleague='AppledeMac-mini-97',first_colleague_original_path='/Users/apple/Desktop/EvaDance',historical12_repaired=True,shared_queue_clear_at=state['checked_at'],paid_model_calls=False,real_colleague_upgrade_executed=False)
  write_json(WORK/'formal-readiness.json',readiness)
  receipt=build(STAGE,NEW,WORK/'formal-readiness.json',ROOT/'dist/pilot/2026-10-13',formal=True)
  write_json(WORK/'final-distribution.json',receipt);print(json.dumps(receipt,ensure_ascii=False,indent=2));print(json.dumps(signed,ensure_ascii=False,indent=2))
 finally:r.close();old.close()

if __name__=='__main__':main()
