"""Portable material check/copy only. No database, environment, service or upgrade calls."""
from pathlib import Path
import sys
sys.dont_write_bytecode = True
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = Path(__file__).resolve().parent.name
import argparse
import os
import shutil
import tempfile
import uuid
from datetime import datetime,timezone
from .common import UpdateError, object_hash, read_json, sha256, write_json
from .database import validate_approval


def verify(bundle, formal=False):
    bundle=Path(bundle).resolve()
    contract=read_json(bundle/'release-contract.json')
    if object_hash(contract['manifest'])!=contract['release_fingerprint']:
        raise UpdateError('发布契约摘要不符')
    name='db-validation.json' if formal else 'db-validation.DRAFT.json'
    proof=read_json(bundle/'.eva-updater'/name)
    if proof.get('release_fingerprint')!=contract['release_fingerprint']:
        raise UpdateError('证明版本不符')
    evidence=(bundle/proof['evidence']).resolve()
    if not evidence.is_relative_to(bundle) or sha256(evidence)!=proof['evidence_sha256']:
        raise UpdateError('相对证据路径或摘要不符')
    report=read_json(evidence)
    for name,digest in report['evidence_files'].items():
        path=(evidence.parent/name).resolve()
        if not path.is_relative_to(evidence.parent) or sha256(path)!=digest:
            raise UpdateError('证据附件摘要不符')
    if formal:
        validate_approval(contract['manifest'],contract['release_fingerprint'],bundle,{'schema_sha256':report['schema_sha256']})
    elif proof.get('administrator') or proof.get('administrator_confirmed') or proof.get('isolated_test_passed'):
        raise UpdateError('草稿不得冒充真实管理员批准')
    return contract,proof


def install(bundle,target,readiness,confirmed=False,maintenance_confirmed=False):
    """Copies formal evidence atomically; never starts or stops any EVA process."""
    bundle=Path(bundle).resolve();target=Path(target).expanduser().resolve()
    ready=read_json(readiness)
    if (not confirmed or not maintenance_confirmed or ready.get('pilot_authorized') is not True
        or ready.get('backup_ready') is not True or ready.get('maintenance_plan_prepared') is not True):
        raise UpdateError('尚未取得真实试点/备份确认，拒绝安装材料')
    if ready.get('target_path') and target!=Path(ready['target_path']).expanduser().resolve():
        raise UpdateError('目标必须是管理员批准的同事原安装路径')
    if not (target/'backend/main.py').is_file() or not (target/'frontend/package.json').is_file():
        raise UpdateError('目标不是原EVA安装目录')
    contract,proof=verify(bundle,formal=True)
    if (target/'.git').exists():
        # The Git source is read-only: even proof preparation must not write its state.
        from .git_migration import prepare_materials
        output=prepare_materials(bundle,target,readiness)
        print('检测到Git旧客户端：材料已保存在仓库外，未改原项目。双击检查入口获取业务差异清单；正式切换前必须审核。')
        return output
    state=target/'.eva-updater'
    if state.is_symlink() or (state/'compatibility').is_symlink():raise UpdateError('目标状态目录不得为外部链接')
    from .engine import install_lock
    with install_lock(target):
        active=state/'active.json'
        if active.is_file() and read_json(active).get('phase') not in ('committed','rolled_back'):
            raise UpdateError('存在未完成升级事务，先使用恢复入口；不替换其验证材料')
        proof_target=state/'db-validation.json';evidence_target=state/'compatibility'
        if proof_target.is_symlink():raise UpdateError('正式证明不得是外部链接')
        if proof_target.exists() and sha256(proof_target)==sha256(bundle/'.eva-updater/db-validation.json'):
            report=read_json(bundle/'.eva-updater/compatibility/evidence.json')
            same=evidence_target.is_dir() and sha256(evidence_target/'evidence.json')==proof['evidence_sha256']
            if same:
                same=all((evidence_target/name).is_file() and sha256(evidence_target/name)==digest for name,digest in report['evidence_files'].items())
            if same:
                validate_approval(contract['manifest'],contract['release_fingerprint'],target,{'schema_sha256':proof['schema_sha256']})
                return target  # Repeated preparation keeps the original proof bytes.
        existing=proof_target.exists() or evidence_target.exists()
        if existing and (state/'installed-release.json').exists():
            raise UpdateError('此项目已有成功安装身份；新旧版本证明切换需要管理员规划，不自动覆盖')
        history=None;moved=[];published_evidence=False;published_proof=False
        with tempfile.TemporaryDirectory(prefix='eva-proof-',dir=state) as temp:
            staging=Path(temp)/'compatibility';shutil.copytree(bundle/'.eva-updater/compatibility',staging)
            try:
                if existing:
                    base=state/'material-history'
                    if base.is_symlink():raise UpdateError('历史材料目录不得为外部链接')
                    base.mkdir(mode=0o700,exist_ok=True)
                    history=base/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]);history.mkdir(mode=0o700)
                    for old in (proof_target,evidence_target):
                        if old.exists():os.replace(old,history/old.name);moved.append(old.name)
                    write_json(history/'history.json',{'reason':'准备未成功升级的旧安装，保留原验证材料后放置当前正式材料','root':str(target),'new_release_fingerprint':contract['release_fingerprint'],'moved':moved})
                os.replace(staging,evidence_target);published_evidence=True
                with proof_target.open('xb') as output:output.write((bundle/'.eva-updater/db-validation.json').read_bytes())
                published_proof=True;proof_target.chmod(0o600)
                validate_approval(contract['manifest'],contract['release_fingerprint'],target,{'schema_sha256':proof['schema_sha256']})
            except BaseException:
                if published_proof:proof_target.unlink(missing_ok=True)
                if published_evidence:shutil.rmtree(evidence_target)
                if history:
                    for name in moved:os.replace(history/name,state/name)
                raise

    return target


if __name__=='__main__':
    p=argparse.ArgumentParser(description='只验证/放置已批准的验证材料，不连接数据库或启停服务')
    p.add_argument('--bundle',type=Path,required=True);p.add_argument('--target',type=Path)
    p.add_argument('--readiness',type=Path);p.add_argument('--confirm-copy',action='store_true')
    p.add_argument('--confirm-maintenance',action='store_true',help='管理员现场确认受控维护窗口及旧客户端/队列约束已落实');a=p.parse_args()
    try:
        if a.target:
            if not a.readiness:raise UpdateError('缺少批准范围文件')
            print(install(a.bundle,a.target,a.readiness,a.confirm_copy,a.confirm_maintenance))
        else:
            verify(a.bundle);print('待签材料完整；尚未获得正式升级授权')
    except (UpdateError,OSError,KeyError,ValueError) as exc:p.exit(1,str(exc)+'\n')
