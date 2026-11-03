from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import platform
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools.eva_updater.common import (UpdateError, compatible, object_hash, protected,
                                      read_json, safe_path, sha256, write_json)
from tools.eva_updater.database import PROBE, sql_action, validate_database
from tools.eva_updater.dependencies import (dependency_plan, prepare_dependencies,
                                            python_info, valid_python)
from tools.eva_updater.discovery import discover, is_install, remember, select_install
from tools.eva_updater.engine import Engine, install_lock
from tools.eva_updater.plugin import choose_extension, chrome_hints
from tools.eva_updater.release import Release, check_update, prepare_update
from tools.eva_updater.services import Services, assert_no_local_jobs

SOURCE = Path(__file__).resolve().parents[3]


def put(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else value.encode())
    return path


def extension(root):
    manifest = {'manifest_version': 3, 'name': 'EvaDance 视频审核', 'version': '1.13.0',
                'background': {'service_worker': 'background.js'}, 'options_ui': {'page': 'options.html'},
                'icons': {'16': 'icons/icon16.png'}}
    write_json(root / 'manifest.json', manifest)
    for name in ('background.js', 'options.html', 'options.js', 'panel.html', 'panel.js', 'panel.css',
                 'review-cache.js', 'report-body.js', 'report-downloads.js', 'report-offscreen.html',
                 'report-offscreen.js', 'icons/icon16.png'):
        put(root, name, 'fixture-' + name)


def release_fixture(path, version='2026.10.12.1'):
    package = path / 'package'
    put(package, 'backend/main.py', 'NEW CODE\n')
    put(package, 'requirements.txt', 'pymysql>=1.1.1\n')
    put(package, 'frontend/package.json', '{"name":"evadance-frontend"}')
    put(package, 'frontend/package-lock.json', '{"lockfileVersion":3}')
    put(package, 'frontend/index.html', '<title>EvaDance</title>')
    put(package, 'scripts/start-services.sh', '#!/bin/bash\n# client\n')
    put(package, 'project_env.py', '# runtime config\n')
    put(package, 'drama_runtime/config/settings.yaml', 'template: new\n')
    put(package, '「同事」启动EvaDance.command', '#!/bin/bash\n')
    extension(package / 'extensions/evadance-video-review')
    meta = {'product': 'EvaDance', 'version': version, 'build_id': version + '-test',
            'build_time': '2026-10-12T12:00:00+08:00', 'platform': 'darwin',
            'architectures': ['arm64', 'x86_64'], 'minimum_updater_version': '1.0.0',
            'extension_version': '1.13.0', 'files_manifest': '.eva-updater/installed-files.json'}
    write_json(package / 'version.json', meta)
    write_json(package / 'frontend/public/version.json', meta)
    files = {p.relative_to(package).as_posix(): {'sha256': sha256(p), 'size': p.stat().st_size,
             'mode': 0o644, 'policy': 'seed' if '/config/' in p.as_posix() else 'replace'}
             for p in package.rglob('*') if p.is_file()}
    put(path, 'updater/entry.py', '# standalone\n')
    checksums = {p.relative_to(path).as_posix(): sha256(p) for p in path.rglob('*') if p.is_file()}
    write_json(path / 'checksums.json', checksums)
    manifest = dict(meta, format=1, files=files, checksums_sha256=sha256(path / 'checksums.json'),
                    database={'mode': 'administrator_validated_no_ddl'})
    write_json(path / 'manifest.json', manifest)
    return Release(path)


def legacy(root):
    put(root, 'backend/main.py', 'OLD CODE\n')
    put(root, 'requirements.txt', 'pymysql>=1.1.1\n')
    put(root, 'frontend/package.json', '{"name":"evadance-frontend"}')
    put(root, 'frontend/package-lock.json', '{"lockfileVersion":3}')
    put(root, 'scripts/start-backend.sh', '#!/bin/bash\n# old watchdog\n')
    put(root, '「同事」启动EvaDance.command', '#!/bin/bash\n# legacy start-backend\n')
    put(root, '.env', 'MYSQL_PASSWORD=MOCK-password-never-live\nEXTRA=保留\n')
    put(root, 'client.env', b'MYSQL_PASSWORD=MOCK-client-password\r\n')
    put(root, 'config.yaml', 'operator: 原配置\n')
    put(root, 'data/tools/video-review/reports/old.xlsx', b'old-excel-report')
    put(root, 'data/tools/video-review/uploads/片 段.mp4', b'private-video-bytes')
    put(root, 'drama_runtime/config/settings.yaml', 'operator: custom\n')
    put(root, 'config/rule_libraries.json', '{"operator_rules":true}')
    put(root, 'unknown/extra.txt', 'leave me alone')
    return root


class FakeServices:
    def __init__(self, root, *, health_ok=True, active=False, foreign=False, running=False):
        self.root = root
        self.health_ok, self.active, self.foreign = health_ok, active, foreign
        self.previous_processes = [1] if running else []
        self.stops = self.starts = 0

    def precheck(self):
        if self.active:
            raise UpdateError('检测到当前有审核任务正在运行，请等待完成后升级')
        if self.foreign:
            raise UpdateError('端口被其他程序占用')
        return self.previous_processes

    def stop(self):
        self.stops += 1

    def start(self, release=None):
        self.starts += 1

    def health(self, release):
        if not self.health_ok:
            raise UpdateError('模拟新版健康检查失败')
        return {'ready': True, 'build_id': read_json(self.root / 'version.json')['build_id']}

    def restart_previous(self):
        return '模拟旧服务恢复成功'


class MockEngine(Engine):
    """Only used in tests, never shipped. No connections to real MySQL or npm/pip."""
    def __init__(self, release, root, services=None, *, py=False, npm=False, dependency_failure=False):
        super().__init__(release, root, services or FakeServices(root))
        self.py, self.npm, self.dependency_failure = py, npm, dependency_failure

    def dependencies(self):
        return {'python': self.py, 'npm': self.npm, 'python_executable': 'mock-python', 'npm_executable': 'mock-npm'}

    def database(self, plan):
        return {'schema_sha256': 'isolated-mock', 'active_tables': []}

    def recovery_tasks(self):
        self.services.precheck()

    def prepare_env(self, plan, transaction_id):
        if self.dependency_failure:
            raise UpdateError('模拟新依赖安装失败')
        result = {}
        if self.py:
            env = self.root / '.eva-updater/environments' / transaction_id / 'python'
            put(env, 'bin/python', 'mock NEW python')
            result['.venv'] = str(env)
        if self.npm:
            node = self.root / '.eva-updater/environments' / transaction_id / 'frontend/node_modules'
            put(node, '.bin/vite', 'mock NEW vite')
            result['frontend/node_modules'] = str(node)
        return result


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eva-updater-test-')
        self.base = Path(self.temp.name).resolve()
        self.release = release_fixture(self.base / 'bundle')
        self.root = legacy(self.base / '同事 目录 [A] $x')

    def tearDown(self):
        self.temp.cleanup()

    def upgrade(self, **kwargs):
        engine = MockEngine(self.release, self.root, **kwargs)
        plan = engine.plan()
        result = engine.apply_update(plan, confirmed=True, allow_modified=True)
        return engine, result


class DiscoveryTests(Base):
    def test_not_found(self):
        self.assertEqual(discover(self.base / 'empty'), [])

    def test_auto_find_legacy(self):
        home = self.base / 'home'
        old = legacy(home / 'Desktop/custom group/NotNamedEva')
        self.assertEqual(discover(home), [old])

    def test_multiple_installs_not_hidden_by_record(self):
        home = self.base / 'home'
        first = legacy(home / 'Desktop/EvaDance')
        second = legacy(home / 'Downloads/EVA Dance')
        remember(first, home)
        found = discover(home)
        self.assertEqual(set(found), {first, second})
        self.assertEqual(select_install(found, lambda candidates: second, lambda: None), second)

    def test_manual_custom_path(self):
        self.assertEqual(select_install([], lambda _: None, lambda: self.root), self.root)

    def test_stale_remembered_path(self):
        home = self.base / 'home'
        remember(self.base / 'missing', home)
        found = legacy(home / 'Documents/中文 空格/EVA')
        self.assertEqual(discover(home), [found])

    def test_ordinary_same_name_rejected(self):
        ordinary = self.base / 'EvaDance'; ordinary.mkdir()
        self.assertFalse(is_install(ordinary))
        with self.assertRaises(UpdateError):
            select_install([], lambda _: None, lambda: ordinary)

    def test_generic_fullstack_folder_is_not_eva(self):
        generic = legacy(self.base / 'generic')
        put(generic, 'frontend/package.json', '{"name":"generic-frontend"}')
        self.assertFalse(is_install(generic))

    def test_modern_missing_requirements_still_discovered_for_repair(self):
        self.upgrade()
        (self.root / 'requirements.txt').unlink()
        self.assertTrue(is_install(self.root))

    def test_bounded_search(self):
        home = self.base / 'home'
        legacy(home / 'Desktop/a/b/c/d/e/EVA')
        self.assertEqual(discover(home), [])

    def test_no_system_or_symlink_traversal(self):
        home = self.base / 'home'; (home / 'Desktop').mkdir(parents=True)
        (home / 'Desktop/linked').symlink_to(self.root, target_is_directory=True)
        self.assertEqual(discover(home), [])

    def test_cancel_selection(self):
        with self.assertRaises(UpdateError):
            select_install([], lambda _: None, lambda: None)


class ReleaseTests(Base):
    def test_legacy_no_version_record(self):
        self.assertTrue(check_update(self.release, self.root)['legacy'])

    def test_same_version_check_no_diff(self):
        self.upgrade()
        plan = check_update(self.release, self.root)
        self.assertFalse(plan['legacy'])
        self.assertFalse(plan['diff']['changed'])
        self.assertFalse(plan['diff']['missing'])

    def test_missing_file_is_repair(self):
        self.upgrade()
        (self.root / 'backend/main.py').unlink()
        self.assertIn('backend/main.py', check_update(self.release, self.root)['diff']['missing'])

    def test_local_edit_detected(self):
        self.upgrade()
        put(self.root, 'backend/main.py', 'LOCAL EDIT')
        self.assertIn('backend/main.py', check_update(self.release, self.root)['diff']['modified'])

    def test_corrupted_payload_refused(self):
        put(self.release.package, 'backend/main.py', 'CORRUPTED')
        with self.assertRaisesRegex(UpdateError, 'SHA-256'):
            self.release.verify()

    def test_corrupted_checksums_refused(self):
        put(self.release.root, 'checksums.json', '{}')
        with self.assertRaisesRegex(UpdateError, '清单损坏'):
            Release(self.release.root)

    def test_unlisted_payload_refused(self):
        put(self.release.package, 'injected.py', 'malicious')
        with self.assertRaisesRegex(UpdateError, '未登记'):
            self.release.verify()

    def test_zip_path_traversal(self):
        path = self.base / 'bad.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('../escape.txt', 'no')
        with self.assertRaises(UpdateError):
            prepare_update(path)
        self.assertFalse((self.base / 'escape.txt').exists())

    def test_zip_absolute_path(self):
        path = self.base / 'bad.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('/tmp/eva-escape.txt', 'no')
        with self.assertRaises(UpdateError):
            prepare_update(path)

    def test_zip_symlink(self):
        path = self.base / 'bad.zip'
        info = zipfile.ZipInfo('bundle/evil'); info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr(info, '/tmp')
        with self.assertRaises(UpdateError):
            prepare_update(path)

    def test_zip_case_collision(self):
        path = self.base / 'bad.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('bundle/FILE', 'one'); z.writestr('bundle/file', 'two')
        with self.assertRaises(UpdateError):
            prepare_update(path)

    def test_broken_zip(self):
        path = put(self.base, 'bad.zip', 'not a zip')
        with self.assertRaises(UpdateError):
            prepare_update(path)

    def test_trusted_hash_mismatch(self):
        with self.assertRaisesRegex(UpdateError, '可信 SHA-256'):
            prepare_update(put(self.base, 'bad.zip', 'bad'), expected_sha256='0' * 64)

    def test_lan_requires_independent_trust(self):
        with self.assertRaisesRegex(UpdateError, '可信渠道'):
            prepare_update(self.release.root, origin='lan')

    def test_target_symlink_refused(self):
        outside = put(self.base, 'outside.py', 'private')
        (self.root / 'backend/main.py').unlink()
        (self.root / 'backend/main.py').symlink_to(outside)
        with self.assertRaises(UpdateError):
            check_update(self.release, self.root)
        self.assertEqual(outside.read_text(), 'private')

    def test_architectures_intel_and_apple(self):
        for architecture in ('arm64', 'x86_64'):
            compatible(self.release.manifest, 'darwin', architecture)
        for system, architecture in (('linux', 'arm64'), ('darwin', 'riscv64')):
            with self.assertRaises(UpdateError):
                compatible(self.release.manifest, system, architecture)

    def test_plugin_required_files_complete(self):
        for name in ('review-cache.js', 'report-body.js', 'report-downloads.js', 'report-offscreen.html', 'report-offscreen.js'):
            self.assertIn('extensions/evadance-video-review/' + name, self.release.manifest['files'])
        (self.release.package / 'extensions/evadance-video-review/report-downloads.js').unlink()
        with self.assertRaises(UpdateError):
            self.release.verify()

    def test_protected_filters(self):
        for name in ('.env', '.env.lan', 'client.env', 'config.yaml', 'data/report.xlsx',
                     '.git/index', '.venv/bin/python', 'frontend/node_modules/react/package.json',
                     'backend/__pycache__/main.pyc', 'logs/run.log', 'credentials-prod.json', 'key.pem', '.ENV', 'DATA/report.xlsx', 'Config/local.yaml'):
            self.assertTrue(protected(name), name)
        self.assertFalse(protected('.env.example'))


class TransactionTests(Base):
    def test_complete_legacy_upgrade_and_new_version(self):
        _, result = self.upgrade()
        self.assertEqual(result['status'], 'success')
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'NEW CODE\n')
        self.assertEqual(read_json(self.root / 'version.json')['version'], '2026.10.12.1')
        self.assertTrue(Path(result['backup']).is_dir())

    def test_configs_materials_excel_exactly_preserved(self):
        names = ['.env', 'client.env', 'config.yaml', 'config/rule_libraries.json',
                 'drama_runtime/config/settings.yaml', 'data/tools/video-review/reports/old.xlsx',
                 'data/tools/video-review/uploads/片 段.mp4', 'unknown/extra.txt']
        original = {n: (self.root / n).read_bytes() for n in names}
        self.upgrade()
        for name, value in original.items():
            self.assertEqual((self.root / name).read_bytes(), value, name)

    def test_same_version_apply_noop(self):
        _, first = self.upgrade()
        services = FakeServices(self.root)
        engine = MockEngine(self.release, self.root, services)
        result = engine.apply_update(engine.plan(), confirmed=True)
        self.assertEqual(result['status'], 'noop')
        self.assertEqual(services.stops + services.starts, 0)
        self.assertEqual(len(list((self.root / '.eva-updater/backups').iterdir())), 1)

    def test_same_version_missing_repaired(self):
        self.upgrade(); (self.root / 'backend/main.py').unlink()
        self.upgrade()
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'NEW CODE\n')

    def test_damaged_version_record_can_be_repaired_after_unknown_code_confirmation(self):
        self.upgrade()
        put(self.root, 'version.json', '{BROKEN')
        engine = MockEngine(self.release, self.root)
        self.assertEqual(engine.plan()['previous']['version_record_error'], 'corrupt')
        engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertEqual(read_json(self.root / 'version.json')['version'], '2026.10.12.1')

    def test_modified_code_requires_separate_authorization(self):
        self.upgrade(); put(self.root, 'backend/main.py', 'LOCAL EDIT')
        engine = MockEngine(self.release, self.root)
        with self.assertRaisesRegex(UpdateError, '本地修改'):
            engine.apply_update(engine.plan(), confirmed=True)
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'LOCAL EDIT')

    def test_legacy_requires_unknown_code_authorization(self):
        engine = MockEngine(self.release, self.root)
        with self.assertRaisesRegex(UpdateError, 'Legacy'):
            engine.apply_update(engine.plan(), confirmed=True)

    def test_precheck_confirmation_required(self):
        engine = MockEngine(self.release, self.root)
        with self.assertRaises(UpdateError):
            engine.apply_update(engine.plan())

    def test_downgrade_default_denied(self):
        self.upgrade()
        other = release_fixture(self.base / 'older-release', '2026.10.11.1')
        engine = MockEngine(other, self.root)
        with self.assertRaisesRegex(UpdateError, '降级'):
            engine.apply_update(engine.plan(), confirmed=True)

    def test_dependency_failure_before_stop_preserves_old(self):
        services = FakeServices(self.root, running=True)
        engine = MockEngine(self.release, self.root, services, py=True, dependency_failure=True)
        with self.assertRaisesRegex(UpdateError, '已恢复'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertEqual(services.stops, 0)
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')

    def test_missing_venv_and_node_modules_rebuilt_in_isolation(self):
        _, result = self.upgrade(py=True, npm=True)
        self.assertTrue((self.root / '.venv').is_symlink())
        self.assertTrue((self.root / '.venv/bin/python').is_file())
        self.assertTrue((self.root / 'frontend/node_modules/.bin/vite').is_file())
        self.assertEqual(result['status'], 'success')

    def test_old_environments_restored_after_health_failure(self):
        put(self.root, '.venv/bin/python', 'OLD python')
        put(self.root, 'frontend/node_modules/.bin/vite', 'OLD vite')
        engine = MockEngine(self.release, self.root, FakeServices(self.root, health_ok=False), py=True, npm=True)
        with self.assertRaises(UpdateError):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertFalse((self.root / '.venv').is_symlink())
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'OLD python')
        self.assertEqual((self.root / 'frontend/node_modules/.bin/vite').read_text(), 'OLD vite')

    def test_missing_old_environment_backup_cannot_fake_success(self):
        put(self.root, '.venv/bin/python', 'OLD python')
        engine, result = self.upgrade(py=True)
        backup = Path(result['backup'])
        shutil.rmtree(backup / 'environments/python')
        restore = MockEngine(self.release, self.root)
        with self.assertRaisesRegex(UpdateError, '原运行环境备份缺失'):
            restore.recover(backup)
        self.assertEqual(read_json(self.root / '.eva-updater/active.json')['phase'], 'recovery_required')

    def test_repeated_restore_does_not_delete_restored_environment(self):
        put(self.root, '.venv/bin/python', 'OLD python')
        _, result = self.upgrade(py=True)
        backup = Path(result['backup'])
        restore = MockEngine(self.release, self.root)
        restore.recover(backup)
        restore.recover(backup)
        self.assertEqual((self.root / '.venv/bin/python').read_text(), 'OLD python')

    def test_manual_restore_checks_shared_active_tasks_before_stopping(self):
        _, result = self.upgrade()
        services = FakeServices(self.root, running=True)
        restore = Engine(self.release, self.root, services)
        with patch('tools.eva_updater.engine.inspect_database', return_value={'active_tables': ['vr_jobs']}):
            with self.assertRaisesRegex(UpdateError, '任务正在运行'):
                restore.recover(Path(result['backup']))
        self.assertEqual(services.stops, 0)

    def test_new_health_failure_rolls_back_code(self):
        engine = MockEngine(self.release, self.root, FakeServices(self.root, health_ok=False))
        with self.assertRaisesRegex(UpdateError, '健康检查失败'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')
        self.assertFalse((self.root / 'version.json').exists())
        self.assertEqual(read_json(self.root / '.eva-updater/active.json')['phase'], 'rolled_back')

    def test_staged_file_tampering_mid_switch_refuses_and_rolls_back(self):
        engine = MockEngine(self.release, self.root)
        def tamper(name):
            put(engine.backup / 'stage', 'version.json', 'CORRUPTED STAGE')
        with self.assertRaisesRegex(UpdateError, '暂存程序 SHA-256'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True, failpoint=tamper)
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')

    def test_mid_switch_exception_rollback(self):
        engine = MockEngine(self.release, self.root)
        def fail(name):
            raise RuntimeError('MOCK_SECRET must never appear in log')
        with self.assertRaisesRegex(UpdateError, 'RuntimeError'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True, failpoint=fail)
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')
        logs = ''.join(p.read_text() for p in (self.root / '.eva-updater/logs').glob('*'))
        self.assertNotIn('MOCK_SECRET', logs)
        self.assertNotIn('MOCK-password', logs)

    def test_hard_process_exit_detected_and_recovered(self):
        script = '''from pathlib import Path
from tools.eva_updater.tests.test_updater import MockEngine
from tools.eva_updater.release import Release
import os,sys
engine=MockEngine(Release(Path(sys.argv[1])),Path(sys.argv[2]))
engine.apply_update(engine.plan(),confirmed=True,allow_modified=True,failpoint=lambda _:os._exit(73))
'''
        result = subprocess.run([sys.executable, '-c', script, str(self.release.root), str(self.root)], cwd=SOURCE,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 73, result.stderr)
        engine = MockEngine(self.release, self.root)
        with self.assertRaisesRegex(UpdateError, '意外中断'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        backup = Path(read_json(self.root / '.eva-updater/active.json')['backup'])
        result = engine.recover(backup, restore_data=True)
        self.assertEqual(result['status'], 'restored')
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')
        self.assertEqual((self.root / '.env').read_text(), 'MYSQL_PASSWORD=MOCK-password-never-live\nEXTRA=保留\n')

    def test_running_review_refuses_before_stop(self):
        services = FakeServices(self.root, active=True)
        engine = MockEngine(self.release, self.root, services)
        with self.assertRaisesRegex(UpdateError, '审核任务'):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertEqual(services.stops, 0)

    def test_foreign_port_refuses_before_stop(self):
        services = FakeServices(self.root, foreign=True)
        engine = MockEngine(self.release, self.root, services)
        with self.assertRaises(UpdateError):
            engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
        self.assertEqual(services.stops, 0)

    def test_disk_space_precheck(self):
        engine = MockEngine(self.release, self.root)
        with patch('tools.eva_updater.engine.shutil.disk_usage') as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(UpdateError, '空间不足'):
                engine.plan()

    def test_two_updaters_cannot_mutate_same_install(self):
        with install_lock(self.root):
            with self.assertRaisesRegex(UpdateError, '另一个'):
                with install_lock(self.root):
                    pass

    def test_old_uncertain_files_not_deleted(self):
        self.upgrade()
        baseline = read_json(self.root / '.eva-updater/installed-files.json')
        baseline['backend/obsolete.py'] = {'sha256': 'bad'}
        write_json(self.root / '.eva-updater/installed-files.json', baseline)
        put(self.root, 'backend/obsolete.py', 'old module')
        engine = MockEngine(self.release, self.root)
        self.assertIn('backend/obsolete.py', engine.plan()['diff']['obsolete'])
        self.assertEqual((self.root / 'backend/obsolete.py').read_text(), 'old module')

    def test_manual_rollback_preserves_later_reports(self):
        _, result = self.upgrade()
        later = put(self.root, 'data/tools/video-review/reports/later.xlsx', 'NEW REPORT')
        engine = MockEngine(self.release, self.root)
        engine.recover(Path(result['backup']))
        self.assertEqual(later.read_text(), 'NEW REPORT')
        self.assertEqual((self.root / 'backend/main.py').read_text(), 'OLD CODE\n')

    def test_corrupt_backup_fails_honestly_with_recovery_state(self):
        _, result = self.upgrade()
        backup = Path(result['backup'])
        put(backup, 'files/root/backend/main.py', 'corrupt backup')
        engine = MockEngine(self.release, self.root)
        with self.assertRaisesRegex(UpdateError, '损坏'):
            engine.recover(backup)
        self.assertEqual(read_json(self.root / '.eva-updater/active.json')['phase'], 'recovery_required')

    def test_backup_location_cannot_escape_install(self):
        engine = MockEngine(self.release, self.root)
        with self.assertRaises(UpdateError):
            engine.recover(self.base / 'external')

    def test_external_protected_data_refused(self):
        (self.root / 'uploads').symlink_to(self.base, target_is_directory=True)
        with self.assertRaises(UpdateError):
            MockEngine(self.release, self.root).plan()


class PluginTests(Base):
    def test_unknown_original_path_does_not_guess(self):
        result = choose_extension(self.root, self.release)
        self.assertIsNone(result['path'])

    def test_path_requires_confirmation(self):
        path = self.base / 'original plugin'; extension(path)
        with self.assertRaises(UpdateError):
            choose_extension(self.root, self.release, explicit=path)

    def test_standard_plugin_key_protected_even_without_explicit_selection(self):
        plugin = self.root / 'extensions/evadance-video-review'; extension(plugin)
        m = read_json(plugin / 'manifest.json'); m['key'] = 'original-identity'
        write_json(plugin / 'manifest.json', m)
        with self.assertRaisesRegex(UpdateError, '扩展 ID'):
            MockEngine(self.release, self.root).plan()
        self.assertEqual(read_json(plugin / 'manifest.json')['key'], 'original-identity')

    def test_stale_recorded_plugin_path_can_be_reselected(self):
        write_json(self.root / '.eva-updater/extension.json',
                   {'path': str(self.base / 'missing-plugin'), 'confirmed_loading_path': True})
        self.assertIsNone(choose_extension(self.root, self.release)['path'])
        replacement = self.base / 'chosen-plugin'; extension(replacement)
        result = choose_extension(self.root, self.release, explicit=replacement, confirmed=True)
        self.assertEqual(result['path'], str(replacement))

    def test_key_change_rejected(self):
        path = self.base / 'original plugin'; extension(path)
        manifest = read_json(path / 'manifest.json'); manifest['key'] = 'OLD-IDENTITY'
        write_json(path / 'manifest.json', manifest)
        with self.assertRaisesRegex(UpdateError, '扩展 ID'):
            choose_extension(self.root, self.release, explicit=path, confirmed=True)

    def test_update_same_original_path_preserves_storage_and_extra_files(self):
        plugin = self.base / 'original plugin'; extension(plugin)
        put(plugin, 'panel.js', 'OLD PANEL')
        put(plugin, 'extra-history.json', '{"history":"keep"}')
        chrome_store = put(self.base, 'chrome/Local Extension Settings/old-id/history', b'chrome.storage.local SENTINEL')
        engine = MockEngine(self.release, self.root)
        plan = engine.plan(extension_path=plugin, extension_confirmed=True)
        result = engine.apply_update(plan, confirmed=True, allow_modified=True)
        self.assertEqual(result['extension']['path'], str(plugin))
        self.assertEqual(read_json(plugin / 'manifest.json')['version'], '1.13.0')
        self.assertEqual((plugin / 'panel.js').read_text(), 'fixture-panel.js')
        self.assertIn('keep', (plugin / 'extra-history.json').read_text())
        self.assertIn(b'SENTINEL', chrome_store.read_bytes())

    def test_external_plugin_restored_on_failed_health(self):
        plugin = self.base / 'original plugin'; extension(plugin)
        put(plugin, 'panel.js', 'OLD PANEL')
        engine = MockEngine(self.release, self.root, FakeServices(self.root, health_ok=False))
        plan = engine.plan(extension_path=plugin, extension_confirmed=True)
        with self.assertRaises(UpdateError):
            engine.apply_update(plan, confirmed=True, allow_modified=True)
        self.assertEqual((plugin / 'panel.js').read_text(), 'OLD PANEL')

    def test_same_extension_no_reinstall(self):
        plugin = self.base / 'original plugin'; extension(plugin)
        engine = MockEngine(self.release, self.root)
        plan = engine.plan(extension_path=plugin, extension_confirmed=True)
        engine.apply_update(plan, confirmed=True, allow_modified=True)
        again = MockEngine(self.release, self.root)
        self.assertEqual(again.apply_update(again.plan(), confirmed=True)['status'], 'noop')

    def test_chrome_preferences_only_hints_no_writes(self):
        home = self.base / 'browser home'
        pref = home / 'Library/Application Support/Google/Chrome/Default/Preferences'
        write_json(pref, {'extensions': {'settings': {'old-id': {'path': str(self.root),
                   'manifest': {'name': 'EvaDance 视频审核', 'version': '1.12.0'}}}}})
        before = pref.read_bytes()
        result = chrome_hints(home)
        self.assertFalse(result[0]['confirmed'])
        self.assertEqual(pref.read_bytes(), before)


class DatabaseAndProcessTests(Base):
    def test_unvalidated_schema_blocks_upgrade(self):
        with self.assertRaisesRegex(UpdateError, '隔离数据库'):
            validate_database(self.release, self.root, {'schema_sha256': 'mock', 'active_tables': []})

    def test_only_exact_release_schema_attestation_accepted(self):
        path = self.root / '.eva-updater/db-validation.json'
        approval = {'release_fingerprint': self.release.fingerprint, 'schema_sha256': 'mock',
                    'isolated_test_passed': True, 'administrator': 'Mock admin', 'evidence': 'isolated test only'}
        write_json(path, approval)
        validate_database(self.release, self.root, {'schema_sha256': 'mock', 'active_tables': []})
        with self.assertRaises(UpdateError):
            validate_database(self.release, self.root, {'schema_sha256': 'different', 'active_tables': []})
        approval['release_fingerprint'] = 'wrong'; write_json(path, approval)
        with self.assertRaises(UpdateError):
            validate_database(self.release, self.root, {'schema_sha256': 'mock', 'active_tables': []})

    def test_shared_active_jobs_block_upgrade(self):
        with self.assertRaisesRegex(UpdateError, '任务正在运行'):
            validate_database(self.release, self.root, {'schema_sha256': 'mock', 'active_tables': ['vr_jobs']})

    def test_dangerous_sql_always_rejected(self):
        for sql in ('DROP TABLE users', 'TRUNCATE vr_jobs', 'CREATE DATABASE test', 'ALTER TABLE users DROP COLUMN name',
                    'GRANT ALL ON *.* TO someone', 'CALL migrate()', 'RENAME TABLE users TO old_users',
                    '/*!50000 DROP TABLE users */', 'SELECT 1; DROP TABLE users', 'SET GLOBAL read_only=0', "SELECT 1 INTO OUTFILE '/tmp/out'"):
            with self.subTest(sql=sql), self.assertRaises(UpdateError):
                sql_action(sql, {'users': {'id'}})

    def test_existing_ddl_assertions_skipped_without_query(self):
        self.assertEqual(sql_action('CREATE TABLE IF NOT EXISTS users (id INT)', {'users': {'id'}}), 'skip')
        self.assertEqual(sql_action('ALTER TABLE users ADD COLUMN id INT', {'users': {'id'}}), 'skip')
        with self.assertRaises(UpdateError):
            sql_action('CREATE TABLE IF NOT EXISTS new_table (id INT)', {'users': {'id'}})
        with self.assertRaises(UpdateError):
            sql_action('ALTER TABLE users ADD COLUMN new_field INT', {'users': {'id'}})

    def test_health_check_blocks_shared_writes(self):
        self.assertEqual(sql_action('SELECT * FROM vr_jobs', {}, read_only=True), 'execute')
        for sql in ('INSERT INTO users VALUES(1)', 'UPDATE vr_jobs SET status="failed"', 'DELETE FROM users'):
            with self.assertRaises(UpdateError):
                sql_action(sql, {}, read_only=True)

    def test_probe_sql_is_read_only_and_does_not_import_backend(self):
        self.assertNotIn('from backend', PROBE)
        for text in ('DROP ', 'ALTER ', 'CREATE ', 'DELETE ', 'UPDATE ', 'INSERT '):
            self.assertNotIn(text, PROBE)

    def test_local_sqlite_queue_blocks_without_mutation(self):
        import sqlite3
        db = self.root / 'data/drama/auth/users.db'; db.parent.mkdir(parents=True)
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE job_items (status TEXT)')
            conn.execute("INSERT INTO job_items VALUES('running')")
        before = sha256(db)
        with self.assertRaises(UpdateError):
            assert_no_local_jobs(self.root)
        self.assertEqual(sha256(db), before)

    def test_foreign_real_port_never_signaled(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); sock.listen()
            port = sock.getsockname()[1]
            services = Services(self.root, backend_port=port, frontend_port=port)
            with patch('tools.eva_updater.services.os.kill') as kill:
                with self.assertRaisesRegex(UpdateError, '其他程序'):
                    services.precheck()
                kill.assert_not_called()

    def test_unrelated_uvicorn_in_same_working_directory_is_not_eva(self):
        from tools.eva_updater.services import belongs_to_instance
        self.assertFalse(belongs_to_instance({'cwd': str(self.root), 'command': 'python -m uvicorn other.main:app'}, self.root))
        self.assertTrue(belongs_to_instance({'cwd': str(self.root), 'command': 'python -m uvicorn backend.main:app'}, self.root))

    def test_stale_pid_identity_never_signaled(self):
        fake = {'pid': 987654, 'start': 'old', 'command': 'uvicorn', 'cwd': str(self.root)}
        services = Services(self.root)
        with patch('tools.eva_updater.services.instance_processes', return_value=[fake]), \
             patch('tools.eva_updater.services.same_process', return_value=False), \
             patch('tools.eva_updater.services.listeners', return_value=[]), \
             patch('tools.eva_updater.services.os.kill') as kill:
            services.stop(); kill.assert_not_called()

    def test_health_rejects_foreign_product_and_version(self):
        services = Services(self.root)
        with patch('tools.eva_updater.services.fetch_json', return_value={'service': 'Other', 'ready': True}), \
             patch('tools.eva_updater.services.urllib.request.urlopen', side_effect=OSError):
            with self.assertRaisesRegex(UpdateError, '健康检查失败'):
                services.health(self.release, timeout=.01)


class DependencyTests(Base):
    def fake_run(self, command, **kwargs):
        command = [str(c) for c in command]
        if '-p' in command:
            return subprocess.CompletedProcess(command, 0, json.dumps({'version': '22.0.0', 'arch': 'arm64' if platform.machine() == 'arm64' else 'x64'}), '')
        return subprocess.CompletedProcess(command, 0, 'OK', '')

    @contextlib.contextmanager
    def mock_tools(self):
        native = {'version': [3, 11], 'arch': platform.machine()}
        with patch('tools.eva_updater.dependencies.python_info', return_value=native), \
             patch('tools.eva_updater.dependencies.shutil.which', side_effect=lambda name: '/mock/' + name), \
             patch('tools.eva_updater.dependencies.run', side_effect=self.fake_run):
            yield

    def test_unchanged_python_npm_not_reinstalled(self):
        put(self.root, 'frontend/node_modules/.bin/vite', 'mock')
        with self.mock_tools():
            result = dependency_plan(self.root, self.release.package)
        self.assertFalse(result['python']); self.assertFalse(result['npm'])

    def test_changed_python_rebuilt_only_python(self):
        put(self.root, 'requirements.txt', 'old-requirements')
        put(self.root, 'frontend/node_modules/.bin/vite', 'mock')
        with self.mock_tools():
            result = dependency_plan(self.root, self.release.package)
        self.assertTrue(result['python']); self.assertFalse(result['npm'])

    def test_changed_npm_lock_rebuilds_node(self):
        put(self.root, 'frontend/node_modules/.bin/vite', 'mock')
        put(self.root, 'frontend/package-lock.json', '{"old":true}')
        with self.mock_tools():
            result = dependency_plan(self.root, self.release.package)
        self.assertFalse(result['python']); self.assertTrue(result['npm'])

    def test_missing_environment_and_frontend_dependencies(self):
        with self.mock_tools(), patch('tools.eva_updater.dependencies.python_info', return_value=None), \
             patch('tools.eva_updater.dependencies.find_python', return_value='/mock/python'):
            result = dependency_plan(self.root, self.release.package)
        self.assertTrue(result['python']); self.assertTrue(result['npm'])

    def test_incompatible_python_and_architectures(self):
        self.assertFalse(valid_python({'version': [3, 9], 'arch': platform.machine()}))
        self.assertFalse(valid_python({'version': [3, 13], 'arch': platform.machine()}))
        self.assertFalse(valid_python({'version': [3, 11], 'arch': 'foreign'}))
        self.assertTrue(valid_python({'version': [3, 11], 'arch': platform.machine()}))

    def test_missing_ffmpeg_stops_without_global_install(self):
        with self.mock_tools(), patch('tools.eva_updater.dependencies.shutil.which', side_effect=lambda n: None if n == 'ffmpeg' else '/mock/' + n):
            with self.assertRaisesRegex(UpdateError, 'ffmpeg'):
                dependency_plan(self.root, self.release.package)

    def test_npm_uses_ci_and_lock_without_audit(self):
        captured = []
        def run(command, **kwargs):
            captured.append([str(c) for c in command])
            frontend = kwargs.get('cwd')
            if frontend:
                put(Path(frontend), 'node_modules/.bin/vite', 'mock')
            return self.fake_run(command, **kwargs)
        with patch('tools.eva_updater.dependencies.run', side_effect=run):
            prepare_dependencies(self.root, self.release.package,
                                 {'python': False, 'npm': True, 'npm_executable': '/mock/npm'}, 'mock-id')
        self.assertIn(['/mock/npm', 'ci', '--no-audit', '--no-fund'], captured)
        self.assertFalse(any('install' in command for command in captured))


class ActualBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.eva_updater.build_release import build
        cls.temp = tempfile.TemporaryDirectory(prefix='eva-build-test-')
        cls.base = Path(cls.temp.name).resolve()
        cls.receipt = build(SOURCE, cls.base / 'releases', '2026.10.12.900', build_time='2026-10-12T12:00:00+08:00')
        cls.release = prepare_update(Path(cls.receipt['path']), expected_sha256=cls.receipt['sha256'])

    @classmethod
    def tearDownClass(cls):
        cls.release.close(); cls.temp.cleanup()

    def test_actual_latest_plugin_and_untracked_runtime_files_packaged(self):
        self.assertEqual(self.receipt['extension_version'], read_json(SOURCE / 'extensions/evadance-video-review/manifest.json')['version'])
        for name in ('report-body.js', 'report-downloads.js', 'report-offscreen.html', 'report-offscreen.js', 'review-cache.js', 'material-identity.js'):
            self.assertEqual(sha256(SOURCE / 'extensions/evadance-video-review' / name),
                             sha256(self.release.package / 'extensions/evadance-video-review' / name))

    def test_actual_package_excludes_all_private_config_and_workstation_environments(self):
        self.assertIn('tools/xmp_broker/run.py', self.release.manifest['files'])
        self.assertIn('backend/plugins/tools_xmp_creative/broker_app.py', self.release.manifest['files'])
        self.assertNotIn('tools/xmp_broker/test_server.py', self.release.manifest['files'])
        self.assertFalse(any(name.startswith('database/manual/') for name in self.release.manifest['files']))
        for name in self.release.manifest['files']:
            self.assertFalse(protected(name), name)
            self.assertFalse(name.startswith('config/'), name)
            self.assertFalse('ffmpeg/arm64/ffmpeg' in name)
        self.assertNotIn('.env', self.release.manifest['files'])
        self.assertNotIn('client.env', self.release.manifest['files'])

    def test_actual_runtime_sql_and_drama_resources_preserved(self):
        for name in ('database/001_schema.sql', 'database/016_identity_links.sql', 'drama_runtime/web/backend/app.py',
                     'drama_runtime/slicer/render.py', 'drama_runtime/web/static/index.html', 'frontend/package-lock.json'):
            self.assertIn(name, self.release.manifest['files'])

    def test_actual_frontend_build_in_isolated_directory(self):
        root = self.base / 'actual frontend compile'
        shutil.copytree(self.release.package / 'frontend', root)
        (root / 'node_modules').symlink_to(SOURCE / 'frontend/node_modules', target_is_directory=True)
        result = subprocess.run(['npm', 'run', 'build'], cwd=root, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertTrue((root / 'dist/index.html').is_file())

    def test_actual_bundle_standalone_launchers_are_executable(self):
        for name in ('「一键升级EVA」.command', '「检查EVA版本」.command', '「恢复旧版本」.command'):
            p = self.release.root / name
            self.assertTrue(p.stat().st_mode & 0o111)
            self.assertIn('updater/cli.py', p.read_text())
            self.assertEqual(subprocess.run(['bash', '-n', str(p)], capture_output=True).returncode, 0)

    def test_client_release_launchers_use_safe_adapter(self):
        for name in ('「同事」启动EvaDance.command', '「同事」停止EvaDance.command', 'scripts/lan/client-start.sh', 'scripts/lan/client-stop.sh'):
            self.assertIn('eva_updater/cli.py', (self.release.package / name).read_text())
            self.assertNotIn('pkill', (self.release.package / name).read_text())

    def test_frozen_archive_unaffected_by_source_edits(self):
        before = sha256(Path(self.receipt['path']))
        scratch = self.base / 'scratch'; scratch.mkdir()
        put(scratch, 'new-code.py', 'subsequent edit')
        self.assertEqual(sha256(Path(self.receipt['path'])), before)

    def test_release_refuses_overwrite_same_snapshot(self):
        from tools.eva_updater.build_release import build
        with self.assertRaisesRegex(UpdateError, '拒绝覆盖'):
            build(SOURCE, self.base / 'releases', '2026.10.12.900')

    def test_real_backend_with_synthetic_mysql_and_preserved_uploads(self):
        import time
        import urllib.request
        root = self.base / 'actual runtime smoke'
        shutil.copytree(self.release.package, root)
        put(root, '.env', 'MYSQL_HOST=mock.invalid\nMYSQL_USER=mock\nMYSQL_PASSWORD=mock-only\nMYSQL_DATABASE=mock_only\n')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        python = SOURCE / '.venv/bin/python'
        harness = SOURCE / 'tools/eva_updater/tests/mock_native_runtime.py'
        log = self.base / 'mock-native-runtime.log'
        with log.open('w') as output:
            proc = subprocess.Popen([str(python), str(harness), str(root), str(port)], cwd=root,
                                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            payload = None
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health/ready', timeout=2) as response:
                        payload = json.load(response)
                    if payload.get('ready'):
                        break
                except urllib.error.HTTPError as exc:
                    payload = json.loads(exc.read())
                except OSError:
                    pass
                if payload and payload.get('initialization_failures'):
                    break
                time.sleep(.25)
            self.assertIsNotNone(payload, log.read_text()[-5000:])
            self.assertTrue(payload['ready'], payload)
            self.assertTrue(payload['ddl_guard'])
            self.assertEqual((root / 'data/tools/video-review/uploads/keep.mp4').read_bytes(), b'sentinel-upload')
            self.assertEqual((root / 'data/tools/video-review/reports/keep.xlsx').read_bytes(), b'sentinel-report')
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)

    def test_failed_initialization_rejects_business_http(self):
        import time
        import urllib.request
        import urllib.error
        root = self.base / 'failed runtime smoke'
        shutil.copytree(self.release.package, root)
        put(root, '.env', 'MYSQL_HOST=mock.invalid\nMYSQL_USER=mock\nMYSQL_DATABASE=mock_only\n')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        env = dict(os.environ, EVA_MOCK_FAIL_INIT='1')
        proc = subprocess.Popen([str(SOURCE / '.venv/bin/python'),
                                 str(SOURCE / 'tools/eva_updater/tests/mock_native_runtime.py'), str(root), str(port)],
                                cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            health = None
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health/live', timeout=1) as response:
                        health = json.load(response)
                        if health['initialization_failures']: break
                except OSError: pass
                time.sleep(.2)
            self.assertIsNotNone(health)
            self.assertFalse(health['ready'])
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/api/auth/login', data=b'{}', timeout=2)
            self.assertEqual(error.exception.code, 503)
        finally:
            if proc.poll() is None: proc.terminate()
            proc.wait(timeout=10)

    def test_secret_scanner_rejects_without_echoing_secret(self):
        from tools.eva_updater.build_release import scan_secrets
        secret = 'MOCK-PRIVATE-CREDENTIAL-LONG'
        path = put(self.base, 'accidental.py', f'api_key="{secret}"')
        with self.assertRaises(UpdateError) as ctx:
            scan_secrets(path, {secret})
        self.assertNotIn(secret, str(ctx.exception))


# A full transaction with actual isolated local HTTP servers and real lsof ownership/HTTP health.
HTTP_FIXTURE = r'''
import json,sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
root=Path(sys.argv[1]); port=int(sys.argv[2]); kind=sys.argv[3]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if kind=='backend':
            info=json.loads((root/'version.json').read_text())
            value=dict(ready=True,service='EvaDance',build_id=info['build_id'],root=str(root),ddl_guard=True)
            content=json.dumps(value).encode()
        elif self.path=='/version.json': content=(root/'frontend/public/version.json').read_bytes()
        else: content=(root/'frontend/index.html').read_bytes()
        self.send_response(200); self.end_headers(); self.wfile.write(content)
    def log_message(self,*args): pass
ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
'''


class HTTPServices(Services):
    def start(self, release=None):
        script = put(self.root, '.eva-updater/runtime/client_runtime.py', HTTP_FIXTURE)
        for kind, port, cwd in (('backend', self.backend_port, self.root), ('frontend', self.frontend_port, self.root / 'frontend')):
            p = subprocess.Popen([sys.executable, str(script), str(self.root), str(port), kind], cwd=cwd,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            self.children.append(p)

    def restart_previous(self):
        return '模拟旧服务恢复；所有隔离测试进程已停止'


class ClientSchedulePolicyRegressionTests(unittest.TestCase):
    def test_company_cron_registrars_blocked_without_changing_settings(self):
        from types import SimpleNamespace
        from tools.eva_updater.client_runtime import install_client_schedule_policy
        calls=[]
        original=lambda *a,**k:calls.append('unsafe-registry')
        row={'schedule_enabled':True,'schedule_cron':'0 7 * * *'}
        modules={
            'backend.services.job_scheduler':SimpleNamespace(upsert_cron_job=original),
            'backend.plugins.tools_data_analysis.service':SimpleNamespace(register_sync_jobs=original),
            'backend.plugins.automation_auto_push.service':SimpleNamespace(register_push_jobs=original),
            'backend.plugins.automation_scheduler.service':SimpleNamespace(register_user_jobs=original),
            'backend.plugins.tools_xmp_creative.service':SimpleNamespace(register_schedule_jobs=original,get_xc_settings_public=lambda:dict(row)),
        }
        with patch('importlib.import_module',side_effect=lambda name:modules[name]):install_client_schedule_policy()
        for module in modules.values():
            for name in vars(module):
                if name.startswith(('register_','upsert_')):getattr(module,name)()
        public=modules['backend.plugins.tools_xmp_creative.service'].get_xc_settings_public()
        self.assertEqual(calls,[]);self.assertEqual(row,{'schedule_enabled':True,'schedule_cron':'0 7 * * *'})
        self.assertEqual(public['schedule_execution'],'administrator_instance')

    def test_schedule_policy_tolerates_missing_historical_modules(self):
        from tools.eva_updater.client_runtime import install_client_schedule_policy
        with patch('importlib.import_module',side_effect=ImportError('TEST absent module')):install_client_schedule_policy()


class WatchdogSafetyRegressionTests(Base):
    def identities(self):
        supervisor={'pid':92001,'start':'TEST','cwd':str(self.root),'command':'/bin/bash '+str(self.root/'scripts/backend-watchdog.sh')}
        worker={'pid':92002,'start':'TEST','cwd':str(self.root),'command':'python -m uvicorn backend.main:app'}
        return supervisor,worker

    def test_only_verified_watchdog_gets_untrappable_stop(self):
        supervisor,worker=self.identities();live={supervisor['pid'],worker['pid']};sent=[]
        def kill(pid,sig):
            sent.append((pid,sig))
            if sig in (signal.SIGKILL,signal.SIGTERM):live.discard(pid)
        with patch('tools.eva_updater.services.instance_processes',return_value=[supervisor,worker]),patch('tools.eva_updater.services.same_process',side_effect=lambda p:p['pid'] in live),patch('tools.eva_updater.services.os.kill',side_effect=kill),patch('tools.eva_updater.services.listeners',return_value=[]):
            Services(self.root).stop()
        self.assertEqual(sent,[(92001,signal.SIGSTOP),(92001,signal.SIGKILL),(92002,signal.SIGTERM)])

    def test_stale_watchdog_identity_gets_no_signal(self):
        supervisor,_=self.identities()
        with patch('tools.eva_updater.services.instance_processes',return_value=[supervisor]),patch('tools.eva_updater.services.same_process',return_value=False),patch('tools.eva_updater.services.os.kill') as kill,patch('tools.eva_updater.services.listeners',return_value=[]):
            Services(self.root).stop();kill.assert_not_called()

    def test_watchdog_identity_rechecked_after_freeze(self):
        supervisor,_=self.identities()
        with patch('tools.eva_updater.services.instance_processes',return_value=[supervisor]),patch('tools.eva_updater.services.same_process',side_effect=[True,False]),patch('tools.eva_updater.services.os.kill') as kill:
            with self.assertRaises(UpdateError):Services(self.root).stop()
            kill.assert_called_once_with(supervisor['pid'],signal.SIGSTOP)

    def test_non_shell_watchdog_never_gets_signal(self):
        supervisor,_=self.identities();supervisor['command']='python scripts/backend-watchdog.sh'
        with patch('tools.eva_updater.services.instance_processes',return_value=[supervisor]),patch('tools.eva_updater.services.os.kill') as kill:
            with self.assertRaises(UpdateError):Services(self.root).stop()
            kill.assert_not_called()


class FullSimulationTests(Base):
    def port(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0)); return s.getsockname()[1]

    def test_full_upgrade_real_http_integrity_then_failed_upgrade_rollback(self):
        services = HTTPServices(self.root, backend_port=self.port(), frontend_port=self.port())
        engine = MockEngine(self.release, self.root, services)
        before = sha256(self.root / '.env')
        try:
            first = engine.apply_update(engine.plan(), confirmed=True, allow_modified=True)
            self.assertEqual(first['status'], 'success')
            self.assertTrue(first['health']['ready'])
            self.assertEqual(sha256(self.root / '.env'), before)
            services.stop()
            self.assertTrue(all(p.wait(timeout=5) is not None for p in services.children))
            next_release = release_fixture(self.base / 'next', '2026.10.13.1')
            failure = MockEngine(next_release, self.root, FakeServices(self.root, health_ok=False))
            with self.assertRaises(UpdateError):
                failure.apply_update(failure.plan(), confirmed=True, allow_modified=True)
            self.assertEqual(read_json(self.root / 'version.json')['version'], '2026.10.12.1')
            self.assertEqual(sha256(self.root / '.env'), before)
            self.assertEqual((self.root / 'data/tools/video-review/reports/old.xlsx').read_bytes(), b'old-excel-report')
        finally:
            for child in services.children:
                if child.poll() is None:
                    child.terminate(); child.wait(timeout=5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
