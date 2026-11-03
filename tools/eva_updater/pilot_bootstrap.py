"""Stdlib-only pilot entry: load code exclusively from the pinned, immutable ZIP.

The distribution builder pins the two constants below. No expanded updater cache
or local sibling module is used. Fresh extraction and the normal Release verifier
both remain strict; unknown files are not exempted, including caches in the ZIP.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
from pathlib import Path,PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
sys.dont_write_bytecode=True
PINNED_ZIP_SHA256 = None
PINNED_ZIP_NAME = None
MAX_TOTAL=512*1024*1024
MAX_FILES=12000

class BootstrapError(RuntimeError):pass

def sha(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def extracted(archive,digest,directory):
 if not digest or len(digest)!=64 or sha(archive)!=digest:raise BootstrapError('内置原始升级ZIP的SHA-256不匹配，未运行任何升级代码')
 directory=Path(directory)
 with zipfile.ZipFile(archive) as z:
  entries=z.infolist()
  if len(entries)>MAX_FILES or sum(e.file_size for e in entries)>MAX_TOTAL:raise BootstrapError('原始ZIP超过安全限制')
  seen=set()
  for e in entries:
   name=e.filename.rstrip('/');p=PurePosixPath(name)
   if not name or p.is_absolute() or '\\' in name or ':' in name or any(s in ('','.', '..') for s in name.split('/')):raise BootstrapError('ZIP含越界或非法路径')
   normalized=unicodedata.normalize('NFC',name).casefold()
   if normalized in seen:raise BootstrapError('ZIP路径重复')
   seen.add(normalized);kind=stat.S_IFMT(e.external_attr>>16)
   if kind not in (0,stat.S_IFREG,stat.S_IFDIR) or e.flag_bits&1:raise BootstrapError('ZIP含链接、特殊或加密文件')
   dest=directory.joinpath(*p.parts)
   if e.is_dir():dest.mkdir(parents=True,exist_ok=True)
   else:
    dest.parent.mkdir(parents=True,exist_ok=True)
    with z.open(e) as src,dest.open('xb') as out:shutil.copyfileobj(src,out)
    dest.chmod(0o755 if e.external_attr>>16&0o111 else 0o644)
 roots=list(directory.iterdir())
 if len(roots)!=1 or not roots[0].is_dir():raise BootstrapError('ZIP必须只有一个发布根目录')
 root=roots[0]
 manifest=json.loads((root/'manifest.json').read_text());checks=json.loads((root/'checksums.json').read_text())
 if manifest.get('product')!='EvaDance' or manifest.get('format')!=1 or sha(root/'checksums.json')!=manifest.get('checksums_sha256'):raise BootstrapError('发布manifest/校验清单不匹配')
 actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
 if actual!=set(checks)|{'manifest.json','checksums.json'}:raise BootstrapError('发布包含未登记文件或缺少文件')
 for name,digest_ in checks.items():
  path=PurePosixPath(name)
  if path.is_absolute() or any(s in ('','.', '..') for s in name.split('/')) or '\\' in name:raise BootstrapError('清单路径非法')
  if sha(root/name)!=digest_:raise BootstrapError('发布文件SHA-256校验失败：'+name)
 return root


def dispatch(action,archive,digest,extra=(),materials=None,readiness=None):
 if action not in ('prepare','check','upgrade','restore'):raise BootstrapError('未知操作')
 if any(arg=='--bundle' or arg.startswith('--bundle=') or arg=='--sha256' or arg.startswith('--sha256=') for arg in extra):raise BootstrapError('正式入口固定使用内置原始ZIP，不能覆盖可信发布源')
 with tempfile.TemporaryDirectory(prefix='eva-pinned-updater-') as temp:
  root=extracted(archive,digest,temp)
  if action=='prepare':
   if not materials or not readiness:raise BootstrapError('缺少正式材料/批准范围')
   entry=root/'updater/pilot_materials.py'
   command=[sys.executable,'-I','-B',str(entry),'--bundle',str(materials),'--readiness',str(readiness),*extra]
  else:
   entry=root/'updater/cli.py'
   command=[sys.executable,'-I','-B',str(entry),action,'--bundle',str(archive),'--sha256',digest,*extra]
  if not entry.is_file():raise BootstrapError('原始ZIP缺少操作入口')
  env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8')
  return subprocess.run(command,env=env).returncode


def verify_distribution(here,archive,digest):
 """Reject unknown outer files; tolerate only inert, narrowly named caches."""
 if sha(archive)!=digest:raise BootstrapError('内置原始升级ZIP的SHA-256不匹配')
 checks=json.loads((here/'delivery-checksums.json').read_text())
 python_sources={name for name in checks if name.endswith('.py')}
 with zipfile.ZipFile(archive) as z:
  legacy_modules={PurePosixPath(name).stem for name in z.namelist()
                  if '/updater/' in name and name.endswith('.py') and len(PurePosixPath(name).parts)==3}
 registered_dirs={''}
 for name in checks:
  registered_dirs.update(str(p) if str(p)!='.' else '' for p in PurePosixPath(name).parents)
 actual=set();cache_bytes=0;cache_count=0
 for path in here.rglob('*'):
  if path.is_symlink():raise BootstrapError('试点包不允许符号链接')
  if not path.is_file():continue
  name=path.relative_to(here).as_posix();parts=PurePosixPath(name).parts
  if name=='delivery-checksums.json':continue
  cache=False
  if len(parts)>=2 and parts[-2]=='__pycache__':
   match=re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)\.cpython-[0-9]{2,3}(?:\.opt-[12])?\.pyc',parts[-1])
   if match:
    source='/'.join((*parts[:-2],match[1]+'.py'))
    cache=source in python_sources or (parts[:-2]==('upgrade','updater') and match[1] in legacy_modules)
  parent=str(PurePosixPath(name).parent)
  metadata=path.name=='.DS_Store' and ('' if parent=='.' else parent) in registered_dirs
  if cache or metadata:
   cache_bytes+=path.stat().st_size;cache_count+=1
   if cache_bytes>8*1024*1024 or cache_count>1000:raise BootstrapError('缓存/系统元数据超过安全限制')
   continue
  actual.add(name)
 if actual!=set(checks):raise BootstrapError('试点包包含未登记文件或缺少文件')
 for name,digest_ in checks.items():
  p=PurePosixPath(name)
  if p.is_absolute() or any(s in ('','.', '..') for s in name.split('/')) or '\\' in name:raise BootstrapError('试点清单路径非法')
  if sha(here/name)!=digest_:raise BootstrapError('试点文件SHA-256校验失败：'+name)


def main(argv=None):
 p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','check','upgrade','restore'])
 p.add_argument('--archive',type=Path);p.add_argument('--sha256');p.add_argument('--materials',type=Path);p.add_argument('--readiness',type=Path)
 args,extra=p.parse_known_args(argv)
 here=Path(__file__).resolve().parent
 if PINNED_ZIP_SHA256 is not None:
  if args.archive or args.sha256:raise BootstrapError('正式入口不接受替换ZIP或摘要')
  archive=here/'release'/PINNED_ZIP_NAME;digest=PINNED_ZIP_SHA256
  verify_distribution(here,archive,digest)
 else:
  archive=args.archive;digest=args.sha256
  if not archive or not digest:raise BootstrapError('缺少管理员可信ZIP/摘要')
 return dispatch(args.action,archive.resolve(),digest,extra,args.materials,args.readiness)

if __name__=='__main__':
 try:raise SystemExit(main())
 except (BootstrapError,OSError,ValueError,KeyError,zipfile.BadZipFile) as exc:
  print('未执行升级：'+str(exc),file=sys.stderr);raise SystemExit(1)
