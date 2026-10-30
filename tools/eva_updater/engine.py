from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import stat
import time
import uuid
from pathlib import Path

from .common import (UpdateError, object_hash, read_json, safe_path, sha256, sync_dir,
                     write_json)
from .database import inspect_database, validate_database, validate_approval
from .dependencies import dependency_plan, prepare_dependencies, probe_python
from .plugin import choose_extension
from .release import check_update
from .services import Services

PROTECT = ('.env', 'client.env', '.env.lan', 'config.yaml', 'data', 'config',
           'drama_runtime/config', 'reports', 'uploads')


@contextlib.contextmanager
def install_lock(root):
    directory = root / '.eva-updater'
    if directory.is_symlink():
        raise UpdateError('升级状态目录不允许符号链接')
    directory.mkdir(mode=0o700, exist_ok=True)
    os.chmod(directory, 0o700)
    path = safe_path(root, '.eva-updater/lock')
    with path.open('a') as stream:
        os.chmod(path, 0o600)
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UpdateError('另一个升级/恢复程序正在操作此安装') from exc
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def assert_plain_tree(path: Path):
    if path.is_symlink():
        raise UpdateError(f'受保护数据为外部链接，请管理员先安排备份：{path.name}')
    if path.is_dir():
        for child in path.rglob('*'):
            if child.is_symlink() or (not child.is_file() and not child.is_dir()):
                raise UpdateError('受保护数据含链接/特殊文件，请管理员先安排备份')


def tree_size(path: Path):
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file()) if path.is_dir() else 0


def copy_preserved(src: Path, dst: Path):
    assert_plain_tree(src)
    assert_plain_tree(dst)
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


class Engine:
    """Transaction backend; future signed LAN downloads reuse this class unchanged.

    Tests inject dependencies/services. No production 'skip safety' or simulation flag.
    """
    def __init__(self, release, root: Path, services=None):
        self.release = release
        self.root = root.resolve()
        self.services = services or Services(self.root)
        self.journal = None
        self.backup = None

    def dependencies(self):
        return dependency_plan(self.root, self.release.package)

    def database(self, plan):
        # Use an existing venv for the read-only probe, or compatible system interpreter.
        inventory = inspect_database(self.root, probe_python(self.root, plan['dependencies']))
        validate_database(self.release, self.root, inventory)
        return inventory

    def prepare_env(self, plan, transaction_id):
        return prepare_dependencies(self.root, self.release.package, plan, transaction_id)

    def protected_paths(self):
        names = list(PROTECT)
        names.extend(p.name for p in self.root.glob('.env.*') if p.name != '.env.example' and p.is_file())
        extra = self.root / '.eva-updater/protected-paths.json'
        if extra.is_file():
            names.extend(read_json(extra))
        # External Drama storage requires an explicit administrator plan; never assume backups cover it.
        env = self.root / '.env'
        if env.is_file():
            for line in env.read_text(encoding='utf-8').splitlines():
                if '=' in line and not line.strip().startswith('#'):
                    key, value = line.split('=', 1)
                    value = value.strip().strip('"').strip("'")
                    if key.strip() in {'DRAMA_DATA_ROOT', 'DRAMA_OUTPUT_ROOT', 'DRAMA_INPUT_ROOT',
                                      'DRAMA_CONFIG_ROOT', 'DRAMA_RULES_ROOT', 'DRAMA_JOB_DB_PATH',
                                      'DRAMA_AUTH_DB_PATH', 'DRAMA_STORAGE_ROOT', 'VIDEO_REVIEW_REPORTS_DIR'} and value:
                        p = Path(value).expanduser()
                        p = (self.root / p).resolve() if not p.is_absolute() else p.resolve()
                        if not p.is_relative_to(self.root):
                            raise UpdateError('发现安装目录外的业务数据路径，V1 需要管理员先安排兼容性和备份')
                        names.append(p.relative_to(self.root).as_posix())
        selected = []
        for name in sorted(set(names), key=lambda n: (len(Path(n).parts), n)):
            path = safe_path(self.root, name)
            assert_plain_tree(path)
            if not any(path.is_relative_to(self.root / chosen) for chosen in selected):
                selected.append(name)
        return selected

    def plan(self, *, extension_path=None, extension_confirmed=False):
        self.release.verify()
        result = check_update(self.release, self.root)
        result['dependencies'] = self.dependencies()
        result['extension'] = choose_extension(self.root, self.release, explicit=extension_path,
                                              confirmed=extension_confirmed)
        result['protected'] = self.protected_paths()
        required = sum(tree_size(self.root / name) for name in result['protected'])
        required += sum(record.get('size', 0) for record in self.release.manifest['files'].values()) * 3
        required += (4 * 1024**3 if result['dependencies']['python'] else 0)
        required += (1024**3 if result['dependencies']['npm'] else 0)
        if shutil.disk_usage(self.root).free < required + 128 * 1024**2:
            raise UpdateError('磁盘空间不足，无法安全备份及准备依赖')
        result['required_bytes'] = required
        return result

    def precheck(self, plan):
        self.services.precheck()
        return self.database(plan)

    def save(self, phase=None):
        if phase:
            self.journal['phase'] = phase
        write_json(self.backup / 'transaction.json', self.journal)
        write_json(self.root / '.eva-updater/active.json', {'backup': str(self.backup),
                                                         'phase': self.journal['phase']})

    def event(self, name):
        path = self.root / '.eva-updater/logs' / (self.journal['id'] + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        # Only structured identifiers; no SQL, env values, raw subprocess output, or exception text.
        import json
        with path.open('a', encoding='utf-8') as stream:
            os.chmod(path, 0o600)
            stream.write(json.dumps({'time': time.time(), 'event': name,
                                     'id': self.journal['id'], 'version': self.release.manifest['version']}) + '\n')

    def backup_file(self, base: Path, name: str, label: str):
        dest = safe_path(base, name)
        if dest.exists() and not dest.is_file():
            raise UpdateError(f'不能以普通文件覆盖目录：{name}')
        old = dest.is_file()
        snapshot = self.backup / 'files' / label / name
        if old:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, snapshot)
            with snapshot.open('rb') as stream:
                os.fsync(stream.fileno())
            sync_dir(snapshot.parent)
            if sha256(snapshot) != sha256(dest):
                raise UpdateError('备份校验失败')
        return {'name': name, 'label': label, 'existed': old,
                'old_sha256': sha256(snapshot) if old else None}

    def replace_file(self, source: Path, base: Path, record, mode=0o644, expected_sha256=None):
        dest = safe_path(base, record['name'])
        record['new_sha256'] = sha256(source)
        if expected_sha256 and record['new_sha256'] != expected_sha256:
            raise UpdateError('暂存程序 SHA-256 不匹配，拒绝切换')
        self.journal['operations'].append(record)
        self.save()  # Write-ahead: restore even if process dies between replace and phase update.
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_name('.eva-new-' + self.journal['id'])
        shutil.copy2(source, temp)
        temp.chmod(mode)
        with temp.open('rb') as stream:
            os.fsync(stream.fileno())
        os.replace(temp, dest)
        sync_dir(dest.parent)

    def switch_environment(self, name, prepared):
        target = self.root / name
        # .venv may be our own prior stable link. Arbitrary external links are refused.
        if target.is_symlink() and not target.resolve().is_relative_to(self.root / '.eva-updater/environments'):
            raise UpdateError('原运行环境为外部链接，拒绝切换')
        snapshot = self.backup / 'environments' / ('python' if name == '.venv' else 'node')
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists() or target.is_symlink()
        old_identity = {'device': target.lstat().st_dev, 'inode': target.lstat().st_ino} if existed else None
        op = {'name': name, 'label': 'environment', 'existed': existed, 'old_identity': old_identity,
              'snapshot': str(snapshot), 'prepared': prepared}
        self.journal['operations'].append(op)
        self.save()
        if op['existed']:
            os.replace(target, snapshot)
        if name == '.venv':
            target.symlink_to(prepared, target_is_directory=True)
        else:
            os.replace(prepared, target)
        sync_dir(target.parent)

    def apply_update(self, plan, *, confirmed=False, allow_modified=False, allow_downgrade=False, failpoint=None):
        if (self.root/'.git').exists():
            raise UpdateError('Git项目不允许原地升级，请使用独立迁移流程')
        if not confirmed:
            raise UpdateError('预检查后必须确认升级')
        if plan['downgrade'] and not allow_downgrade:
            raise UpdateError('默认阻止降级；需单独确认降级')
        if plan['diff']['modified'] and not allow_modified:
            raise UpdateError('检测到本地修改，需单独确认备份后覆盖')
        if plan['legacy'] and not allow_modified:
            raise UpdateError('Legacy 无可靠旧哈希，需单独确认未知代码会备份后更新')
        with install_lock(self.root):
            self.ensure_no_interrupted()
            # Refresh hashes and dependency decisions after acquiring the lock/confirmation.
            fresh = self.plan(extension_path=plan['extension']['path'],
                              extension_confirmed=bool(plan['extension']['path']))
            if fresh != plan:
                raise UpdateError('预检查后安装内容/依赖发生变化，请重新检查并确认')
            changed = plan['diff']['added'] + plan['diff']['missing'] + plan['diff']['changed']
            deps = plan['dependencies']
            if not changed and not deps['python'] and not deps['npm'] and not plan['extension']['needs_update']:
                return {'status': 'noop', 'version': plan['target'], 'message': '程序文件与依赖已完整，无需重复安装'}
            self.precheck(plan)
            transaction_id = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
            self.backup = safe_path(self.root, '.eva-updater/backups/' + transaction_id)
            self.backup.mkdir(parents=True, mode=0o700)
            self.journal = {'id': transaction_id, 'root': str(self.root), 'phase': 'preparing',
                            'previous': plan['previous'], 'target': plan['target'], 'operations': [],
                            'protected': plan['protected'], 'protected_checksums': {},
                            'plugin_root': plan['extension']['path'], 'started': time.time(),
                            'previous_running': bool(self.services.previous_processes), 'backup_complete': False}
            self.save(); self.event('preparing')
            stopped = False
            try:
                # Prepare dependencies before touching running program files.
                prepared = self.prepare_env(deps, transaction_id)
                self.release.verify()
                stage = self.backup / 'stage'
                shutil.copytree(self.release.package, stage)
                for name, record in self.release.manifest['files'].items():
                    staged = safe_path(stage, name)
                    if not staged.is_file() or sha256(staged) != record['sha256']:
                        raise UpdateError('暂存发布包校验失败，旧程序未切换')
                # Permanent runtime is independent of the code files that rollback may remove.
                runtime = safe_path(self.root, '.eva-updater/runtime')
                runtime.mkdir(exist_ok=True)
                for src in Path(__file__).parent.glob('*.py'):
                    shutil.copy2(src, runtime / src.name)
                # Block managed HTTP ingress, then recheck tasks; legacy requires no active connections.
                (self.root / '.eva-updater/maintenance').touch(mode=0o600)
                validated_inventory = self.precheck(plan)
                self.journal['previous_running'] = bool(self.services.previous_processes)
                self.save('stopping')
                stopped = True
                self.services.stop()
                # Coherent local-data snapshot now that all target services are stopped.
                for name in plan['protected']:
                    src = self.root / name
                    copy_preserved(src, self.backup / 'protected' / name)
                    if src.is_file():
                        self.journal['protected_checksums'][name] = sha256(src)
                    elif src.is_dir():
                        for path in src.rglob('*'):
                            if path.is_file():
                                self.journal['protected_checksums'][path.relative_to(self.root).as_posix()] = sha256(path)
                for name, digest in self.journal['protected_checksums'].items():
                    with (self.backup / 'protected' / name).open('rb') as stream:
                        os.fsync(stream.fileno())
                    sync_dir((self.backup / 'protected' / name).parent)
                    if sha256(self.backup / 'protected' / name) != digest:
                        raise UpdateError('用户数据备份校验失败')
                self.journal['backup_complete'] = True
                self.save('switching'); self.event('backup_complete')
                for name in sorted(changed):
                    src = stage / name
                    record = self.backup_file(self.root, name, 'root')
                    self.replace_file(src, self.root, record, self.release.manifest['files'][name]['mode'],
                                      expected_sha256=self.release.manifest['files'][name]['sha256'])
                    if failpoint:
                        failpoint(name)
                for name, path in prepared.items():
                    self.switch_environment(name, path)
                extension = plan['extension']
                if extension['needs_update'] and extension['path'] and Path(extension['path']) != self.root / 'extensions/evadance-video-review':
                    base = Path(extension['path'])
                    prefix = 'extensions/evadance-video-review/'
                    for name, info in self.release.manifest['files'].items():
                        if name.startswith(prefix):
                            local = name[len(prefix):]
                            record = self.backup_file(base, local, 'plugin')
                            self.replace_file(stage / name, base, record, info['mode'], expected_sha256=info['sha256'])
                metadata = self.backup / 'new-installed-files.json'
                write_json(metadata, self.release.manifest['files'])
                record = self.backup_file(self.root, '.eva-updater/installed-files.json', 'root')
                self.replace_file(metadata, self.root, record, 0o600)
                identity = self.backup / 'new-installed-release.json'
                write_json(identity, {'manifest': self.release.manifest, 'release_fingerprint': self.release.fingerprint})
                record = self.backup_file(self.root, '.eva-updater/installed-release.json', 'root')
                self.replace_file(identity, self.root, record, 0o600)
                self.save('health_check'); self.event('starting_new')
                self.services.start(self.release)
                health = self.services.health(self.release)
                self.verify_preserved_bytes()
                if extension['path']:
                    if read_json(Path(extension['path']) / 'manifest.json')['version'] != extension['version']:
                        raise UpdateError('原目录插件版本校验失败')
                    write_json(self.root / '.eva-updater/extension.json',
                               {'path': extension['path'], 'confirmed_loading_path': True})
                if self.release.manifest.get('database', {}).get('startup_receipt_format') == 1:
                    from datetime import datetime, timezone
                    proof = read_json(self.root / '.eva-updater/db-validation.json')
                    validated_at = datetime.now(timezone.utc)
                    validate_approval(self.release.manifest, self.release.fingerprint, self.root,
                                      validated_inventory, _checked_at=validated_at)
                    receipt = self.backup / 'new-compatibility-receipt.json'
                    write_json(receipt, {'format': 1, 'root': str(self.root),
                               'transaction_id': transaction_id,
                               'release_fingerprint': self.release.fingerprint,
                               'schema_sha256': proof['schema_sha256'],
                               'approval_sha256': sha256(self.root / '.eva-updater/db-validation.json'),
                               'validated_at': validated_at.isoformat()})
                    record = self.backup_file(self.root, '.eva-updater/compatibility-receipt.json', 'root')
                    self.replace_file(receipt, self.root, record, 0o600)
                    self.journal['compatibility_receipt_sha256'] = sha256(receipt)
                self.save('committed'); self.event('committed')
                (self.root / '.eva-updater/maintenance').unlink(missing_ok=True)
                return {'status': 'success', 'previous': plan['previous']['version'], 'version': plan['target'],
                        'backup': str(self.backup), 'root': str(self.root), 'health': health,
                        'seconds': round(time.time() - self.journal['started'], 1), 'extension': extension}
            except BaseException as exc:
                self.event('failed_' + type(exc).__name__)
                try:
                    self.rollback_update(restore_data=True, stop_services=stopped)
                    result = self.services.restart_previous() if stopped else '旧服务未切换'
                    self.journal['recovery_result'] = result
                    self.save('rolled_back'); self.event('rolled_back')
                except BaseException:
                    self.save('recovery_required'); self.event('recovery_required')
                    raise UpdateError(f'升级失败且自动恢复未完成；请双击「恢复旧版本」并选恢复点：{self.backup}') from exc
                reason = str(exc) if isinstance(exc, UpdateError) else type(exc).__name__
                raise UpdateError(f'升级失败：{reason}；本机文件已恢复。{result}。恢复点：{self.backup}') from exc

    def verify_preserved_bytes(self):
        for name, digest in self.journal['protected_checksums'].items():
            # SQLite is allowed to migrate locally under backup; configs/materials/reports must stay exact.
            path = self.root / name
            if path.suffix in {'.db', '.sqlite', '.sqlite3'} or path.name.endswith(('-wal', '-shm', '-journal')):
                continue
            if not path.is_file() or sha256(path) != digest:
                raise UpdateError(f'健康检查发现受保护配置/报告/素材发生变化：{name}')

    def ensure_no_interrupted(self):
        record = self.root / '.eva-updater/active.json'
        if record.is_file():
            data = read_json(record)
            if data['phase'] not in ('committed', 'rolled_back'):
                raise UpdateError('上次升级意外中断；请先双击「恢复旧版本」，不能继续叠加升级')

    def rollback_update(self, *, restore_data=True, stop_services=True):
        if self.journal['root'] != str(self.root):
            raise UpdateError('恢复点属于另一安装实例')
        if stop_services:
            self.services.stop()
        for op in reversed(self.journal['operations']):
            if op['label'] == 'environment':
                if op['name'] not in ('.venv', 'frontend/node_modules'):
                    raise UpdateError('恢复日志含非法运行环境路径')
                target = self.root / op['name']
                snapshot = self.backup / 'environments' / ('python' if op['name'] == '.venv' else 'node')
                # If interruption happened before the old environment moved, do not touch it.
                if not snapshot.exists() and not snapshot.is_symlink() and op['existed']:
                    identity = {'device': target.lstat().st_dev, 'inode': target.lstat().st_ino} if target.exists() or target.is_symlink() else None
                    if identity == op.get('old_identity'):
                        continue  # Old environment was never moved, or already restored after an interruption.
                    raise UpdateError('原运行环境备份缺失，不能声称已恢复')
                if op['existed']:
                    identity = {'device': snapshot.lstat().st_dev, 'inode': snapshot.lstat().st_ino}
                    if identity != op.get('old_identity'):
                        raise UpdateError('原运行环境恢复点身份不匹配')
                if target.is_symlink():
                    target.unlink()
                elif target.exists():
                    recovery_env = self.backup / ('failed-' + ('python' if op['name'] == '.venv' else 'node'))
                    if recovery_env.exists():
                        shutil.rmtree(recovery_env)
                    os.replace(target, recovery_env)
                if op['existed']:
                    os.replace(snapshot, target)
                continue
            if op['label'] not in ('root', 'plugin'):
                raise UpdateError('恢复日志含未知操作类型')
            base = self.root if op['label'] == 'root' else Path(self.journal['plugin_root'])
            dest = safe_path(base, op['name'])
            snapshot = self.backup / 'files' / op['label'] / op['name']
            if op['existed']:
                if not snapshot.is_file() or sha256(snapshot) != op['old_sha256']:
                    raise UpdateError('恢复点文件缺失或损坏，拒绝部分伪恢复')
                dest.parent.mkdir(parents=True, exist_ok=True)
                temp = dest.with_name('.eva-restore-' + self.journal['id'])
                shutil.copy2(snapshot, temp)
                os.replace(temp, dest)
            elif dest.exists():
                if dest.is_file():
                    dest.unlink()
                else:
                    raise UpdateError('新增程序文件已成为目录，需管理员恢复')
        if restore_data and self.journal.get('backup_complete'):
            for name, digest in self.journal['protected_checksums'].items():
                snapshot = safe_path(self.backup, 'protected/' + name)
                if not snapshot.is_file() or sha256(snapshot) != digest:
                    raise UpdateError('受保护数据恢复点损坏，拒绝恢复')
            for name in self.journal['protected']:
                copy_preserved(self.backup / 'protected' / name, safe_path(self.root, name))
        (self.root / '.eva-updater/maintenance').unlink(missing_ok=True)
        self.save('rolled_back')

    def recovery_tasks(self):
        if self.services.previous_processes:
            inventory = inspect_database(self.root, str(self.root / '.venv/bin/python'))
            if inventory['active_tables']:
                raise UpdateError('检测到审核/后台任务正在运行，请等待完成后恢复')

    def recover(self, backup: Path, *, restore_data=False):
        if (self.root/'.git').exists():
            raise UpdateError('Git项目不允许写入恢复事务，请使用独立迁移恢复流程')
        with install_lock(self.root):
            backup = backup.resolve()
            migration=self.root/'.eva-updater/git-migration.json'
            if migration.is_file() and read_json(migration).get('initial_transaction_backup')==str(backup):
                raise UpdateError('此恢复点是Git独立迁移初始事务；请在升级包恢复入口选择原Git项目进行安全切回，不自动启动临时安装骨架')
            if not backup.is_relative_to(self.root / '.eva-updater/backups') or backup.is_symlink():
                raise UpdateError('恢复点必须属于此安装的备份目录')
            self.backup = backup
            self.journal = read_json(backup / 'transaction.json')
            self.services.precheck()
            self.recovery_tasks()
            (self.root / '.eva-updater/maintenance').touch(mode=0o600)
            try:
                self.rollback_update(restore_data=restore_data)
            except BaseException:
                self.save('recovery_required')
                raise
            return {'status': 'restored', 'backup': str(backup), 'version': self.journal['previous']['version'],
                    'data_restored': restore_data, 'startup': self.services.restart_previous()}
