"""Build a draft/formal distribution archive; never sign, connect DB or upgrade."""
import argparse
import shutil
import tempfile
import zipfile
from pathlib import Path
from tools.eva_updater.common import UpdateError, read_json, sha256, write_json
from tools.eva_updater.release import prepare_update
from tools.eva_updater.acceptance.pilot_materials import verify

SOURCE=Path(__file__).resolve().parents[3]


def build(materials,release_zip,readiness,output,formal=False):
    materials=Path(materials).resolve();release_zip=Path(release_zip).resolve();output=Path(output).resolve()
    contract,_=verify(materials,formal=formal);ready=read_json(readiness)
    if sha256(release_zip)!=contract['archive_sha256']:raise UpdateError('升级ZIP摘要不符')
    if formal and not (ready.get('backup_ready') is True and ready.get('pilot_authorized') is True
                       and ready.get('maintenance_plan_prepared') is True):
        raise UpdateError('正式分发须有可恢复备份和最终单台试点批准')
    release=prepare_update(release_zip,expected_sha256=contract['archive_sha256'])
    try:
        if release.fingerprint!=contract['release_fingerprint']:raise UpdateError('发布契约不符')
        version=release.manifest['version']
    finally:release.close()
    name='EVA-First-Colleague-Pilot-'+('FORMAL-' if formal else 'DRAFT-')+version
    output.mkdir(parents=True,exist_ok=True);archive=output/(name+'.zip')
    if archive.exists():raise UpdateError('固定分发快照已存在，拒绝覆盖')
    with tempfile.TemporaryDirectory(prefix='eva-delivery-') as temp:
        root=Path(temp)/name;root.mkdir()
        shutil.copytree(materials,root/'validation-materials')
        (root/'release').mkdir();shutil.copy2(release_zip,root/'release'/release_zip.name)
        # Every entry loads executable code from a fresh extraction of the pinned ZIP.
        bootstrap=(SOURCE/'tools/eva_updater/pilot_bootstrap.py').read_text()
        bootstrap=bootstrap.replace('PINNED_ZIP_SHA256 = None', 'PINNED_ZIP_SHA256 = '+repr(contract['archive_sha256']))
        bootstrap=bootstrap.replace('PINNED_ZIP_NAME = None', 'PINNED_ZIP_NAME = '+repr(release_zip.name))
        (root/'pilot_bootstrap.py').write_text(bootstrap)
        for label,action in (('「检查EVA版本」.command','check'),('「一键升级EVA」.command','upgrade'),('「恢复旧版本」.command','restore')):
            wrapper=root/label
            wrapper.write_text('''#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=utf-8
PY=""
for candidate in python3.12 python3.11 python3; do
 if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -I -B -c 'import sys;sys.exit(0 if sys.version_info>=(3,9) else 1)'; then PY="$candidate";break;fi
done
if [ -z "$PY" ]; then echo "未找到Python3.9+，请管理员协助。";read -r -p "按回车关闭..." answer;exit 1;fi
"$PY" -I -B "$HERE/pilot_bootstrap.py" ACTION "$@"
status=$?
read -r -p "按回车关闭..." answer
exit "$status"
'''.replace('ACTION',action))
            wrapper.chmod(0o755)
        write_json(root/'pilot-readiness.json',ready,0o644)
        for doc in ('EVA第一台同事电脑试点操作说明.md','EVA升级包最终部署验收报告.md','EVA证明有效期与启动验证报告.md','EVA生产数据库备份与恢复验证方案.md'):
            shutil.copy2(SOURCE/'docs'/doc,root/doc)
        text='''#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export PYTHONIOENCODING=utf-8
export PYTHONDONTWRITEBYTECODE=1
cd "$HERE" || exit 1
PY=""
for candidate in python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -I -B -c 'import sys;sys.exit(0 if sys.version_info>=(3,9) else 1)'; then PY="$candidate";break;fi
done
if [ -z "$PY" ]; then echo "未找到Python3.9+，请管理员协助。";exit 1;fi
"$PY" -I -B -c 'import json,sys;from pathlib import Path;r=json.loads(Path("pilot-readiness.json").read_text());sys.exit(0 if r.get("pilot_authorized") is True and r.get("backup_ready") is True and Path("validation-materials/.eva-updater/db-validation.json").is_file() else "当前仅待签材料/尚未完成备份和试点批准，不能放置正式证明。")'
if [ $? -ne 0 ]; then read -r -p "按回车关闭..." answer;exit 1;fi
TARGET="$(osascript -e 'POSIX path of (choose folder with prompt "选择此电脑原 EVA 安装根目录；不要选升级包目录")')" || exit 1
echo "仅复制已批准的正式验证材料到：${TARGET}，不启停EVA或连接数据库。"
echo "请管理员现场确认：共享任务已结束、其他旧客户端不重启/不改共享配置，必要旧监督维护已获批准并落实。"
echo "未完成这些条件请关闭窗口。本助手不会暂停监督或其他电脑服务。"
read -r -p "核对目录及维护条件后输入 READY ：" answer
if [ "$answer" != "READY" ]; then exit 1;fi
"$PY" -I -B "$HERE/pilot_bootstrap.py" prepare --materials "$HERE/validation-materials" --readiness "$HERE/pilot-readiness.json" --target "$TARGET" --confirm-copy --confirm-maintenance
status=$?
read -r -p "按回车关闭..." answer
exit "$status"
'''
        helper=root/'「试点准备助手」.command';helper.write_text(text);helper.chmod(0o755)
        (root/'请先阅读.md').write_text(('正式分发包：可发送，真实升级须先落实现场维护条件' if formal else '**待签DRAFT：不能用于真实升级**')+'\n\n本包只解压一次。运行试点准备助手、检查EVA版本、一键升级；四入口自动校验并使用release内原始ZIP，每次从新的临时目录加载升级器，禁止写Python缓存，不使用旧upgrade目录。不需要手动终端命令或再次解压内部ZIP。助手自动在原安装根创建隐藏.eva-updater并放置正式证明及全部相对证据；不连接数据库或启停服务。不包含生产数据备份或密钥。\n')
        checks={p.relative_to(root).as_posix():sha256(p) for p in sorted(root.rglob('*')) if p.is_file()}
        write_json(root/'delivery-checksums.json',checks,0o644)
        with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for p in sorted(root.rglob('*')):
                if p.is_file():z.write(p,name+'/'+p.relative_to(root).as_posix())
    receipt=dict(path=str(archive),sha256=sha256(archive),formal=formal,release_fingerprint=contract['release_fingerprint'],upgrade_sha256=contract['archive_sha256'])
    write_json(output/(name+'.receipt.json'),receipt,0o644)
    return receipt


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--materials',type=Path,required=True);p.add_argument('--release',type=Path,required=True)
    p.add_argument('--readiness',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--formal',action='store_true');a=p.parse_args()
    import json
    try:print(json.dumps(build(a.materials,a.release,a.readiness,a.output,a.formal),ensure_ascii=False,indent=2))
    except UpdateError as exc:p.exit(1,str(exc)+'\n')
