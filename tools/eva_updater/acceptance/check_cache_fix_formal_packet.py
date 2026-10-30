"""Postassembly actual formal packet checks; TEST target only, no DB or services."""
import importlib.util,json,os,py_compile,shlex,shutil,subprocess,tempfile,zipfile
from pathlib import Path
from tools.eva_updater.common import sha256,write_json
from tools.eva_updater.pilot_materials import verify
from tools.eva_updater.release import prepare_update
from tools.eva_updater.tests.test_updater import legacy

WORK=Path.cwd()/'dist/acceptance/2026-10-13/cache-fix'
def load(path):
 s=importlib.util.spec_from_file_location('formal_packet_bootstrap',path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m

def main():
 receipt=json.loads((WORK/'final-distribution.json').read_text());archive=Path(receipt['path']);assert sha256(archive)==receipt['sha256']
 checks={};extraction=WORK/'FORMAL-real-extraction';assert not extraction.exists();extraction.mkdir()
 with zipfile.ZipFile(archive) as z:
  assert z.testzip() is None
  assert not any('/.env' in n and not n.endswith('.env.example') or n.endswith(('.pickle','.cnf','.sql.gz')) or 'private-client' in n or 'private-connection' in n for n in z.namelist())
  z.extractall(extraction)
 packet=next(extraction.iterdir());bootstrap=load(packet/'pilot_bootstrap.py');inner=packet/'release'/bootstrap.PINNED_ZIP_NAME
 bootstrap.verify_distribution(packet,inner,bootstrap.PINNED_ZIP_SHA256);checks['all_outer_and_inner_sha_and_manifest']=True
 contract,proof=verify(packet/'validation-materials',formal=True)
 assert contract['release_fingerprint']==receipt['release_fingerprint'] and proof['administrator']=='段传成'
 checks['current_formal_proof_and_relative_evidence']=True
 release=prepare_update(inner,expected_sha256=receipt['upgrade_sha256'])
 try:
  with tempfile.TemporaryDirectory(prefix='eva-formal-test-') as temp:
   base=Path(temp);target=legacy(base/'TEST-original/EvaDance');target2=legacy(base/'第二目录/EvaDance')
   stub=base/'stubs';stub.mkdir();osa=stub/'osascript';osa.write_text('#!/bin/bash\ncase "$*" in *"choose folder"*) printf "%s\\n" "$TEST_ORIGINAL";; *) exit 1;; esac\n');osa.chmod(0o755)
   home=base/'TEST-home';home.mkdir()
   env=dict(os.environ,HOME=str(home),PATH=str(stub)+':'+os.environ['PATH'],TEST_ORIGINAL=str(target),PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8')
   before={n:sha256(target/n) for n in ('.env','client.env','backend/main.py','data/tools/video-review/reports/old.xlsx')}
   def command(label,args=(),stdin='\n',expected=0):
    result=subprocess.run(['/bin/bash',str(packet/label),*args],input=stdin,text=True,encoding='utf-8',errors='replace',capture_output=True,env=env,cwd=packet,timeout=45)
    assert result.returncode==expected,(label,result.returncode,(result.stdout+result.stderr)[-1800:])
    return result.stdout+result.stderr
   for file in packet.glob('*.command'):subprocess.run(['/bin/bash','-n',str(file)],check=True)
   command('「试点准备助手」.command',stdin='READY\n\n');command('「试点准备助手」.command',stdin='READY\n\n')
   assert sha256(target/'.eva-updater/db-validation.json')==sha256(packet/'validation-materials/.eva-updater/db-validation.json')
   env['TEST_ORIGINAL']=str(target2);command('「试点准备助手」.command',stdin='READY\n\n');env['TEST_ORIGINAL']=str(target)
   checks['actual_signed_material_relocation_two_roots_and_repeat']=True
   for _ in range(3):
    out=command('「检查EVA版本」.command',('--target',str(target)));assert '2026.10.13.2' in out and str(target) in out
   checks['first_second_repeated_actual_shell_check']=True
   assert not (packet/'__pycache__').exists()
   cache=packet/'upgrade/updater/__pycache__';cache.mkdir(parents=True)
   for src in sorted((release.root/'updater').glob('*.py'))[:9]:py_compile.compile(str(src),cfile=str(cache/(src.stem+'.cpython-312.pyc')),doraise=True)
   command('「检查EVA版本」.command',('--target',str(target)))
   checks['nine_actual_generated_caches_are_inert']=True
   out=command('「恢复旧版本」.command',('--target',str(target)),expected=1);assert '没有找到恢复点' in out
   checks['restore_entry_safely_rejects_no_backup']=True
   for name in ('evil.txt','upgrade/updater/__pycache__/unregistered.cpython-312.pyc','upgrade/updater/__pycache__/cli.pyc'):
    bad=packet/name;bad.parent.mkdir(parents=True,exist_ok=True);bad.write_bytes(b'TEST-evil')
    out=command('「检查EVA版本」.command',('--target',str(target)),expected=1);assert '未登记文件' in out;bad.unlink()
   link=packet/'unregistered-link';link.symlink_to(target/'backend/main.py');out=command('「检查EVA版本」.command',('--target',str(target)),expected=1);assert '符号链接' in out;link.unlink()
   checks['actual_outer_unknown_fake_cache_and_symlink_rejected']=True
   body=(packet/'pilot-readiness.json').read_bytes();(packet/'pilot-readiness.json').write_bytes(body+b' ')
   out=command('「检查EVA版本」.command',('--target',str(target)),expected=1);assert 'SHA-256' in out;(packet/'pilot-readiness.json').write_bytes(body)
   checks['actual_outer_registered_tamper_rejected']=True
   with zipfile.ZipFile(inner) as original:
    entries=[(info,original.read(info)) for info in original.infolist()]
    business=next(info.filename for info,_ in entries if info.filename.endswith('/package/backend/main.py'))
    for mutation in ('missing','tampered','unknown'):
     mutated=base/(mutation+'.zip')
     with zipfile.ZipFile(mutated,'w',zipfile.ZIP_DEFLATED) as z:
      for info,content in entries:
       if mutation=='missing' and info.filename==business:continue
       if mutation=='tampered' and info.filename==business:content+=b'\n# TEST altered\n'
       z.writestr(info,content)
      if mutation=='unknown':z.writestr(business.rsplit('/package/',1)[0]+'/updater/__pycache__/evil.cpython-312.pyc',b'evil')
     dest=base/(mutation+'-fresh');dest.mkdir()
     try:bootstrap.extracted(mutated,sha256(mutated),dest)
     except bootstrap.BootstrapError:pass
     else:raise AssertionError('Manifest must reject '+mutation)
   checks['actual_zip_business_missing_tampered_unknown_cache_rejected']=True
   assert all(sha256(target/n)==h for n,h in before.items())
   checks['all_failed_checks_original_code_config_reports_unchanged']=True
   bootstrap.verify_distribution(packet,inner,bootstrap.PINNED_ZIP_SHA256)
   assert sha256(archive)==receipt['sha256']
   checks['frozen_original_archives_untouched']=True
 finally:release.close()
 report=dict(formal_distribution_sha256=receipt['sha256'],release_fingerprint=receipt['release_fingerprint'],checks=checks,passed=len(checks),gui_dialogs_mocked=True,production_database_access=False,production_service_signals=False,real_colleague_upgrade_executed=False,scope='Actual final signed distribution extracted, real macOS Bash/Python launch, synthetic original projects; targeted real MySQL precheck independently in signed current2 evidence')
 write_json(WORK/'formal-packet-regression.json',report);print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
