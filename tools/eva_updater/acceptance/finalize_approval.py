"""Future administrator action: sign a reviewed staging bundle, never deploy it.

Not invoked during acceptance. No database connection, service signal, environment
read or installation target is accepted. Existing V1 validation is reused intact.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timedelta,timezone
from pathlib import Path
from ..common import UpdateError,read_json,write_json,sha256,object_hash
from ..database import validate_approval


def finalize(bundle,administrator,confirmed=False,days=7):
    if not confirmed or not administrator.strip() or not 1<=days<=30:
        raise UpdateError('必须由真实管理员审核确认，填写真实身份，有效期1至30天')
    bundle=bundle.resolve();output=bundle/'.eva-updater/db-validation.json'
    if output.exists():raise UpdateError('已签发文件存在；拒绝覆盖历史证明')
    contract=read_json(bundle/'release-contract.json')
    if object_hash(contract['manifest'])!=contract['release_fingerprint']:raise UpdateError('发布契约摘要不匹配')
    draft=read_json(bundle/'.eva-updater/db-validation.DRAFT.json')
    evidence_path=(bundle/draft['evidence']).resolve()
    if not evidence_path.is_relative_to(bundle):raise UpdateError('证据必须随包使用相对路径')
    report=read_json(evidence_path)
    if sha256(evidence_path)!=draft['evidence_sha256']:raise UpdateError('证据摘要不匹配')
    for name,digest in report['evidence_files'].items():
        path=(evidence_path.parent/name).resolve()
        if not path.is_relative_to(evidence_path.parent) or sha256(path)!=digest:
            raise UpdateError('证据附件缺失或被更改')
    if not (report.get('engine_version_match') and report.get('cutover_probe_passed')
            and report.get('actual_production_source_safe_adapter_passed')
            and report.get('shared_cron_replication_blocked')):
        raise UpdateError('最终技术证据尚未完成')
    now=datetime.now(timezone.utc)
    proof=dict(draft,administrator=administrator.strip(),administrator_confirmed=True,
               isolated_test_passed=True,issued_at=now.isoformat(),
               expires_at=(now+timedelta(days=days)).isoformat(),formal_production_attestation=True)
    write_json(output,proof,0o600)
    try:validate_approval(contract['manifest'],contract['release_fingerprint'],bundle,
                         {'schema_sha256':report['schema_sha256']})
    except Exception:
        output.unlink();raise
    return output


if __name__=='__main__':
    p=argparse.ArgumentParser(description='仅在真实管理员确认后签发材料；不升级电脑、不连接数据库')
    p.add_argument('--bundle',type=Path,required=True);p.add_argument('--administrator',required=True)
    p.add_argument('--confirm-reviewed',action='store_true');p.add_argument('--valid-days',type=int,default=7);a=p.parse_args()
    try:print(finalize(a.bundle,a.administrator,a.confirm_reviewed,a.valid_days))
    except UpdateError as e:p.exit(1,str(e)+'\n')
