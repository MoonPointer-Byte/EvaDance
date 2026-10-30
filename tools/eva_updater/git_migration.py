"""Independent Git client migration. The source is always read-only.

No Git writes, old startup scripts, source state files or Chrome edits. Local
code differences must be reviewed against the exact incoming fingerprint.
"""
from __future__ import annotations
import json,os,shutil,subprocess,time,uuid
from pathlib import Path
from .common import UpdateError,object_hash,read_json,safe_path,sha256,write_json
from .engine import Engine,install_lock,assert_plain_tree,copy_preserved,tree_size
from .services import Services,instance_processes,listeners
from .discovery import is_install,state_dir,remember

EXTRA=('outputs','local_settings.json','drama_runtime/config','cache')
PATH_KEYS={'DRAMA_DATA_ROOT','DRAMA_OUTPUT_ROOT','DRAMA_INPUT_ROOT','DRAMA_CONFIG_ROOT',
 'DRAMA_RULES_ROOT','DRAMA_JOB_DB_PATH','DRAMA_AUTH_DB_PATH','DRAMA_STORAGE_ROOT',
 'WORKBENCH_STORAGE_ROOT','WORKBENCH_OUTPUTS_ROOT','VIDEO_REVIEW_REPORTS_DIR'}

def control_for(source):return safe_path(state_dir(),'git-migrations/'+object_hash(str(source.resolve()))[:24])

def git(source,*args):
 env=dict(os.environ,GIT_OPTIONAL_LOCKS='0',GIT_TERMINAL_PROMPT='0',PYTHONDONTWRITEBYTECODE='1')
 for key in ('GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE','GIT_COMMON_DIR','GIT_OBJECT_DIRECTORY','GIT_ALTERNATE_OBJECT_DIRECTORIES'):env.pop(key,None)
 r=subprocess.run(['git','--no-pager','-c','core.fsmonitor=false','-c','core.untrackedCache=false','-C',str(source),*args],env=env,capture_output=True,timeout=30)
 if r.returncode:raise UpdateError('无法只读核实Git身份/差异；未修改原仓库')
 return r.stdout

def files_digest(root):
 assert_plain_tree(root)
 return {p.relative_to(root).as_posix():sha256(p) for p in sorted(root.rglob('*')) if p.is_file()} if root.is_dir() else {}

def code_snapshot(source):
 gitdir=Path(os.fsdecode(git(source,'rev-parse','--absolute-git-dir')).strip())
 tracked=[os.fsdecode(n) for n in git(source,'ls-files','-z').split(b'\0') if n]
 dirty=git(source,'status','--porcelain=v1','-z','--untracked-files=all')
 # Hash raw porcelain rather than parsing its quoting or exposing config contents.
 return dict(head=os.fsdecode(git(source,'rev-parse','HEAD')).strip(),git_dir_sha256=object_hash(files_digest(gitdir)),
             tracked={n:sha256(safe_path(source,n)) if (source/n).is_file() else None for n in tracked},
             status_sha256=object_hash(dirty.hex()))

def changed_runtime(source,release):
 names=set(os.fsdecode(n) for n in git(source,'diff','--no-ext-diff','--no-textconv','--name-only','-z','HEAD').split(b'\0') if n)
 names.update(os.fsdecode(n) for n in git(source,'ls-files','--others','--exclude-standard','-z').split(b'\0') if n)
 result={}
 for name in sorted(names):
  safe_path(source,name)
  runtime=(name.startswith(('backend/','frontend/src/','drama_runtime/','scripts/')) or name in ('project_env.py','drama_runtime_config.py','start.sh')) and Path(name).suffix in ('.py','.js','.ts','.tsx','.sh','.command','.json','.yaml','.yml')
  # Scripts are retained in the Git source; reviewed entry replacement is explicit.
  if not runtime:continue
  path=source/name
  result[name]={'source_sha256':sha256(path) if path.is_file() else None,
                'incoming_sha256':release.manifest['files'].get(name,{}).get('sha256'),
                'requires_review':True}
 return result

def preserved_paths(source,release):
 names=Engine(release,source).protected_paths()+list(EXTRA)
 # protected-paths and environment references are read; old state is not activated.
 selected=[]
 for name in sorted(set(names),key=lambda n:(len(Path(n).parts),n)):
  path=safe_path(source,name);assert_plain_tree(path)
  if path.exists() and not any(path.is_relative_to(source/p) for p in selected):selected.append(name)
 for name in selected:
  path=source/name
  if path.is_file() and (path.name.startswith('.env') or path.name=='client.env'):
   for line in path.read_text(encoding='utf-8').splitlines():
    if line.lstrip().startswith('#') or '=' not in line:continue
    key,raw=line.split('=',1);v=raw.strip().strip('"').strip("'")
    if key.strip() in PATH_KEYS and v:
     value=Path(v).expanduser();resolved=(source/value).resolve() if not value.is_absolute() else value.resolve()
     if not resolved.is_relative_to(source):raise UpdateError('业务数据路径位于原目录外，需要管理员先安排备份/迁移：'+key.strip())
 return selected

def analyze(source,release,destination=None):
 source=Path(source).expanduser().resolve()
 if not is_install(source) or not (source/'.git').exists():raise UpdateError('不是可识别的Git旧客户端')
 if (source/'.gitmodules').exists():raise UpdateError('Git子模块需单独兼容性审核，不自动迁移')
 if Path(os.fsdecode(git(source,'rev-parse','--show-toplevel')).strip()).resolve()!=source:
  raise UpdateError('Git实际工作树根目录与所选安装目录不一致')
 destination=Path(destination or Path.home()/'Desktop/EvaDance-Client').expanduser().absolute()
 if destination.is_symlink():raise UpdateError('正式客户端不能是目录链接')
 destination=destination.resolve()
 if destination==source or destination.is_relative_to(source) or source.is_relative_to(destination):
  raise UpdateError('正式客户端必须使用与原仓库独立的普通目录')
 paths=preserved_paths(source,release)
 if not (source/'.env').is_file():raise UpdateError('原客户端缺少.env；不会重新生成或猜测数据库配置')
 code=changed_runtime(source,release);identity=code_snapshot(source)
 # Never move a currently loaded extension, or write into its Git source.
 old_plugin=source/'extensions/evadance-video-review/manifest.json'
 if old_plugin.is_file() and read_json(old_plugin).get('key')!=read_json(release.package/'extensions/evadance-video-review/manifest.json').get('key'):
  raise UpdateError('原插件身份与发布插件不同，必须先制定保持原扩展ID的方案')
 return dict(format=1,source=str(source),destination=str(destination),release_fingerprint=release.fingerprint,
             source_code_fingerprint=object_hash(identity),identity=identity,local_code=code,
             preserved=paths,preserved_bytes=sum(tree_size(source/n) for n in paths),
             plugin_policy='Keep original Chrome extension loading path/ID/profile/storage. Do not update any Git plugin path.',
             review_required=bool(code),absolute_path_policy='Remap source-contained config paths in copies only; external/ambiguous paths require administrator plan')

def validate_review(plan,path):
 if not plan['local_code']:return
 r=read_json(Path(path))
 if (r.get('administrator_confirmed') is not True or not r.get('administrator')
     or r.get('source_code_fingerprint')!=plan['source_code_fingerprint'] or r.get('release_fingerprint')!=plan['release_fingerprint']
     or r.get('source')!=plan['source']):raise UpdateError('本地业务差异未经过匹配本仓库/新发布的管理员审核；原项目未切换')
 if set(r.get('files',{}))!=set(plan['local_code']):raise UpdateError('本地业务差异审核未覆盖全部修改/新增运行文件')
 for name,expected in plan['local_code'].items():
  item=r['files'][name]
  if any(item.get(k)!=expected[k] for k in ('source_sha256','incoming_sha256')) or item.get('decision')!='use_release' or not item.get('reason'):
   raise UpdateError('存在尚需保留或移植的本地业务逻辑；不能直接用旧代码覆盖新版本')

def source_autostart(source):
 import plistlib
 for path in (Path.home()/'Library/LaunchAgents').glob('*.plist'):
  try:doc=plistlib.loads(path.read_bytes())
  except (ValueError,OSError):continue
  if str(source) in json.dumps(doc,default=str):raise UpdateError('原客户端存在登录/自动启动配置，需管理员先安排停止自动拉起；不会修改该配置')
 r=subprocess.run(['crontab','-l'],capture_output=True,timeout=5)
 if str(source).encode() in r.stdout:raise UpdateError('原客户端存在系统定时启动，需管理员先安排维护')

def rewrite_copy(path,source,destination):
 """Do not touch credentials/URLs; adjust only an exact old root path prefix."""
 old=str(source);new=str(destination)
 if not path.is_file() or path.suffix.lower() in ('.db','.sqlite','.sqlite3','.xlsx','.mp4'):return
 try:text=path.read_text(encoding='utf-8')
 except (UnicodeError,OSError):return
 def value(v):
  if isinstance(v,str):
   if v.startswith('/'):
    resolved=Path(v).resolve()
    if resolved.is_relative_to(source):return str(destination/resolved.relative_to(source))
   if old in v:raise UpdateError('配置含无法安全重定位的原目录引用；需管理员检查，未显示配置值')
   return v
  if isinstance(v,dict):return {k:value(x) for k,x in v.items()}
  if isinstance(v,list):return [value(x) for x in v]
  return v
 if path.name.startswith('.env') or path.name=='client.env':
  lines=[];changed=False
  for line in text.splitlines(keepends=True):
   if '=' in line and not line.lstrip().startswith('#'):
    key,raw=line.split('=',1);v=raw.strip();quote=v[:1] if v[:1] in ('"',"'") else ''
    bare=v.strip(quote) if quote else v
    adjusted=value(bare)
    if adjusted!=bare:
     if key.strip() not in PATH_KEYS:raise UpdateError('未登记环境配置包含原目录绝对路径，需管理员审核：'+key.strip())
     changed=True;line=key+'='+quote+adjusted+quote+ ('\r\n' if line.endswith('\r\n') else '\n' if line.endswith('\n') else '')
   lines.append(line)
  if changed:path.write_bytes(''.join(lines).encode('utf-8'))
 elif path.suffix=='.json':
  obj=json.loads(text);adjusted=value(obj)
  if adjusted!=obj:path.write_text(json.dumps(adjusted,ensure_ascii=False,indent=2)+'\n')
 elif path.suffix in ('.yaml','.yml'):
  # Bootstrap stays stdlib-only. Handle simple scalar path settings, fail closed
  # on complex/inline YAML containing an old-root reference rather than guess.
  lines=[];changed=False
  for line in text.splitlines(keepends=True):
   if ':' in line and not line.lstrip().startswith('#'):
    prefix,raw=line.split(':',1);v=raw.strip();quote=v[:1] if v[:1] in ('"',"'") else ''
    bare=v[1:-1] if quote and v[-1:]==quote else v
    if bare.startswith('/'):
     adjusted=value(bare)
     if adjusted!=bare:
      if '#' in bare or any(x in bare for x in ('{','}','[',']')):raise UpdateError('复杂YAML路径需要管理员审核')
      line=prefix+': '+quote+adjusted+quote+ ('\r\n' if line.endswith('\r\n') else '\n' if line.endswith('\n') else '');changed=True
    elif old in line:raise UpdateError('复杂YAML旧路径需要管理员审核')
   lines.append(line)
  if changed:path.write_bytes(''.join(lines).encode('utf-8'))
 elif old in text:raise UpdateError('配置文件含原目录绝对路径，需管理员审核：'+path.name)

def copy_data(plan,root):
 source=Path(plan['source']);digests={}
 for name in plan['preserved']:
  src=safe_path(source,name);dst=safe_path(root,name)
  if dst.is_dir():shutil.rmtree(dst)
  elif dst.is_file():dst.unlink()
  copy_preserved(src,dst)
  files=[src] if src.is_file() else [p for p in src.rglob('*') if p.is_file()]
  for p in files:
   relative=p.relative_to(source).as_posix();out=root/relative
   if sha256(p)!=sha256(out):raise UpdateError('迁移数据复制校验失败；原数据未修改')
   if Path(relative).name.startswith('.env') or Path(relative).name in ('client.env','config.yaml','local_settings.json'):out.chmod(0o600)
   digests[relative]=sha256(p)
 # Only configurations may be rewritten. Report/video bytes are never edited.
 configs=[root/n for n in plan['preserved'] if (root/n).is_file()]
 for dirname in ('config','drama_runtime/config'):
  if (root/dirname).is_dir():configs.extend(p for p in (root/dirname).rglob('*') if p.is_file() and p.suffix in ('.json','.yaml','.yml'))
 for p in configs:rewrite_copy(p,source,root)
 return dict(source_sha256=digests,destination_sha256={n:sha256(root/n) for n in digests})

def prepare_materials(bundle,source,readiness):
 from .pilot_materials import verify
 contract,_=verify(bundle,formal=True)
 # Full plan is deferred until the pinned release ZIP is loaded by check/upgrade.
 control=control_for(source)
 if control.is_symlink():raise UpdateError('迁移材料目录不得为链接')
 control.mkdir(parents=True,mode=0o700,exist_ok=True);control.chmod(0o700)
 output=control/'validation-materials'
 if output.exists():
  prior,_=verify(output,formal=True)
  if prior['release_fingerprint']==contract['release_fingerprint']:return output
  raise UpdateError('已有另一发布的迁移材料，管理员需保留并审核后重新准备')
 shutil.copytree(bundle,output);shutil.copy2(readiness,control/'readiness.json')
 write_json(control/'prepared.json',dict(source=str(Path(source).resolve()),release_fingerprint=contract['release_fingerprint'],materials=str(output)))
 return output

class MigrationServices(Services):
 def __init__(self,root,source,plan,control):
  super().__init__(root);self.old=Services(source);self.plan=plan;self.control=control;self.old_stopped=False
 def precheck(self):
  self.old.precheck()
  if self.old_stopped:return super().precheck()
  self.previous_processes=[] # No old startup script or old repository state writes on rollback.
  return []
 def stop(self):
  if not self.old_stopped:
   self.old.precheck();self.old.stop();self.old_stopped=True
   write_json(self.control/'cutover.json',dict(source=str(self.old.root),destination=str(self.root),old_stopped=True,phase='old_stopped',started=time.time()))
   if object_hash(code_snapshot(self.old.root))!=self.plan['source_code_fingerprint']:raise UpdateError('停止前后原Git身份/代码发生变化，拒绝继续迁移')
   copy_data(self.plan,self.root)
  return super().stop()
 def restart_previous(self):return '原Git项目完整保留；为避免旧初始化/DDL，不自动运行旧脚本。服务保持停止，请管理员按迁移恢复说明确认安全启动'

class Migration:
 def __init__(self,release,source,destination=None):
  self.release=release;self.source=Path(source).resolve();self.destination=Path(destination or Path.home()/'Desktop/EvaDance-Client').absolute();self.control=control_for(self.source)
 def plan(self):
  p=analyze(self.source,self.release,self.destination);self.control.mkdir(parents=True,mode=0o700,exist_ok=True)
  write_json(self.control/'migration-plan.json',p)
  # Private source/incoming diff material only; never include in a release ZIP.
  import difflib
  for name in p['local_code']:
   before=self.source/name;incoming=self.release.package/name
   left=before.read_text(encoding='utf-8',errors='replace').splitlines(keepends=True) if before.is_file() else []
   right=incoming.read_text(encoding='utf-8',errors='replace').splitlines(keepends=True) if incoming.is_file() else []
   output=safe_path(self.control,'review-diffs/'+name+'.patch');output.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
   output.write_text(''.join(difflib.unified_diff(left,right,fromfile='local/'+name,tofile='incoming/'+name)),encoding='utf-8');output.chmod(0o600)
  write_json(self.control/'review-request.json',dict(administrator='',administrator_confirmed=False,source=p['source'],release_fingerprint=p['release_fingerprint'],source_code_fingerprint=p['source_code_fingerprint'],files={n:dict(v,decision='PENDING',reason='') for n,v in p['local_code'].items()}))
  return p
 def run(self,confirmed=False):
  with install_lock(self.control):return self._run(confirmed)
 def _run(self,confirmed=False):
  if not confirmed:raise UpdateError('Git独立迁移须明确确认新目录和原仓库保留范围')
  p=self.plan();self.destination=Path(p['destination']);review=self.control/'review-approved.json'
  if p['review_required'] and not review.is_file():raise UpdateError('检测到本地业务修改，已生成迁移差异清单；管理员审核前不停止原客户端或创建正式目录')
  validate_review(p,review);source_autostart(self.source)
  from .pilot_materials import verify,install
  materials=self.control/'validation-materials';contract,_=verify(materials,formal=True)
  if contract['release_fingerprint']!=self.release.fingerprint:raise UpdateError('Git迁移材料与当前发布不符，需要新版本正式证明')
  if self.destination.exists():raise UpdateError('正式目标目录已存在，不合并或覆盖；检查上次迁移事务')
  if shutil.disk_usage(self.destination.parent).free < p['preserved_bytes']*3+6*1024**3:raise UpdateError('独立迁移及依赖/本地备份空间不足')
  self.destination.mkdir(mode=0o700)
  # Seed only trusted incoming core files, never old business code.
  for n in ('backend/main.py','requirements.txt','frontend/package.json','frontend/package-lock.json'):
   out=safe_path(self.destination,n);out.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(self.release.package/n,out)
  (self.destination/'scripts').mkdir()
  service=MigrationServices(self.destination,self.source,p,self.control)
  record=dict(source=str(self.source),destination=str(self.destination),release_fingerprint=self.release.fingerprint,phase='preparing',source_code_fingerprint=p['source_code_fingerprint'])
  write_json(self.control/'transaction.json',record)
  try:
   source_copy=copy_data(p,self.destination)
   install(materials,self.destination,self.control/'readiness.json',confirmed=True,maintenance_confirmed=True)
   write_json(self.destination/'.eva-updater/protected-paths.json',p['preserved'])
   # Ignore an original path constraint only by refusing it, never rewriting proof/readiness.
   write_json(self.destination/'.eva-updater/git-migration.json',dict(record,original_plugin_must_remain=True))
   engine=Engine(self.release,self.destination,services=service);plan=engine.plan();engine.precheck(plan)
   result=engine.apply_update(plan,confirmed=True,allow_modified=True)
   unchanged=object_hash(code_snapshot(self.source))==p['source_code_fingerprint']
   record.update(phase='committed',result=result,source_data_checksums=source_copy,initial_transaction_backup=result.get('backup'),source_identity_still_matches=unchanged)
   write_json(self.control/'transaction.json',record);write_json(self.destination/'.eva-updater/git-migration.json',record)
   remember(self.destination)
   return result
  except BaseException:
   record.update(phase='recovery_required' if service.old_stopped else 'preparation_failed',old_stopped=service.old_stopped)
   write_json(self.control/'transaction.json',record)
   raise
 def restore(self):
  with install_lock(self.control):return self._restore()
 def _restore(self):
  record=read_json(self.control/'transaction.json')
  if record.get('source')!=str(self.source) or record.get('destination')!=str(self.destination):raise UpdateError('迁移恢复点实例不匹配')
  if self.destination.exists():
   marker=read_json(self.destination/'.eva-updater/git-migration.json')
   if marker.get('source')!=str(self.source) or marker.get('destination')!=str(self.destination):raise UpdateError('目标目录不是本次迁移创建的实例，拒绝停止或移动')
   services=Services(self.destination);services.precheck()
   if (self.destination/'.eva-updater/db-validation.json').exists():
    from .database import inspect_database
    inventory=inspect_database(self.destination,str(self.destination/'.venv/bin/python'))
    if inventory.get('active_tables'):raise UpdateError('共享数据库有未完成任务，拒绝切回')
   services.stop()
   archive=self.destination.with_name(self.destination.name+'.migration-preserved-'+str(int(time.time()))+'-'+uuid.uuid4().hex[:6])
   os.replace(self.destination,archive)
  else:archive=None
  write_json(self.control/'transaction.json',dict(record,phase='stopped_for_recovery',automatic_legacy_start=False,preserved_new_directory=str(archive) if archive else None))
  return dict(source=str(self.source),destination=str(self.destination),source_unchanged=True,new_data_retained=True,
              preserved_new_directory=str(archive) if archive else None,message='新客户端已安全停止，新数据目录改名保留，原Git项目未改。不会运行旧初始化脚本；管理员需核对旧版安全启动及新增数据后恢复使用。')
