"""Local-only index inventory, consistent backup and administrator-approved import.

Approval is an operator-maintained allowlist, not a forged API provenance proof.
Never infer an artifact from xc_jobs success or import arbitrary client folders.
"""
from pathlib import Path
import hashlib,json,os,sqlite3
from backend.plugins.tools_xmp_creative.materials import Index


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def backup(root,destination):
    index=Index(root);destination=Path(destination)
    if destination.exists() or destination.is_symlink():raise ValueError('备份目标已存在，拒绝覆盖')
    destination.parent.mkdir(parents=True,exist_ok=True)
    with index.db() as source:
        if source.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('索引损坏，不能声明备份有效')
        with sqlite3.connect(destination) as target:source.backup(target)
    destination.chmod(0o600)
    with sqlite3.connect(destination) as restored:
        if restored.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('备份校验失败')
    return {'sha256':digest(destination),'bytes':destination.stat().st_size}


def import_approved(root,source_dir,approval_file):
    approval_file=Path(approval_file)
    if approval_file.is_symlink() or approval_file.stat().st_mode & 0o077:raise ValueError('导入批准文件必须为受控私有文件0600')
    plan=json.loads(approval_file.read_text())
    if not plan.get('administrator') or not plan.get('source_node_id') or plan.get('provenance_confirmed') is not True or plan.get('complete_confirmed') is not True:raise ValueError('需要管理员确认来源、完整性与真实凭证命名空间')
    scope=plan.get('credential_scope','')
    if len(scope)!=64 or any(c not in '0123456789abcdef' for c in scope):raise ValueError('凭证命名空间无效')
    base=Path(source_dir).resolve();prepared=[]
    for record in plan.get('files',[]):
        raw=base/record['path'];path=raw.resolve()
        if raw.is_symlink() or not path.is_relative_to(base) or path.stat().st_size>32*1024**2:raise ValueError('拒绝不安全文件路径/大小')
        if digest(path)!=record['sha256']:raise ValueError('文件完整性不匹配')
        doc=json.loads(path.read_text())
        if doc.get('partial') is True or doc.get('complete') is False:raise ValueError('不能将部分同步当完整来源')
        if doc.get('credential_scope') not in (None,scope):raise ValueError('公司凭证命名空间不一致')
        rows=doc.get('items')
        if not isinstance(rows,list):raise ValueError('不是素材产物')
        prepared.extend(rows)
    # History is never a fresh URL cache; first use must revalidate official metadata.
    index=Index(root);index.put(scope,prepared,stamp=0)
    return {'imported_records':len(prepared),'fresh_url_cache':False,'source_node_id':plan['source_node_id']}
