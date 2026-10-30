"""Safety regression fixtures. These unit tests are not real-MySQL acceptance evidence."""
from __future__ import annotations
import ast
import copy
import os
import sys
from types import SimpleNamespace
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, Mock
from tools.eva_updater.common import UpdateError, sha256, write_json
from tools.eva_updater.database import validate_approval, sql_action
from tools.eva_updater.acceptance.isolated_mysql import IsolatedMySQL, IsolatedTestContext
from tools.eva_updater.build_release import source_files
from tools.eva_updater.engine import Engine

SOURCE = Path(__file__).resolve().parents[3]


class AttestationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eva-proof-fixture-')
        self.root = Path(self.temp.name).resolve()
        self.manifest = {'database': {'approval_format': 2}}
        self.inventory = {'schema_sha256': 'fixture-schema'}
        now = datetime.now(timezone.utc)
        # Entirely synthetic validator fixtures, never written into a real installation.
        self.evidence = {'real_mysql': True, 'acceptance_passed': True, 'production_schema_match': True,
                         'release_fingerprint': 'fixture-release', 'schema_sha256': 'fixture-schema',
                         'production_schema_sha256': 'fixture-schema'}
        write_json(self.root / 'fixture.json', self.evidence)
        self.proof = {'release_fingerprint': 'fixture-release', 'schema_sha256': 'fixture-schema',
                      'isolated_test_passed': True, 'administrator': 'UNIT-TEST ONLY',
                      'administrator_confirmed': True, 'evidence': 'fixture.json',
                      'evidence_sha256': sha256(self.root / 'fixture.json'),
                      'issued_at': (now - timedelta(minutes=1)).isoformat(),
                      'expires_at': (now + timedelta(days=7)).isoformat()}
        self.save()

    def tearDown(self):
        self.temp.cleanup()

    def save(self):
        write_json(self.root / '.eva-updater/db-validation.json', self.proof)

    def validate(self):
        return validate_approval(self.manifest, 'fixture-release', self.root, self.inventory)

    def reject_field(self, key, value):
        self.proof[key] = value; self.save()
        with self.assertRaises(UpdateError): self.validate()

    def test_complete_synthetic_attestation_policy(self):
        self.assertEqual(self.validate(), self.proof)

    def test_expired_record_rejected(self):
        self.reject_field('expires_at', (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())

    def test_expired_v1_record_rejected(self):
        self.manifest = {'database': {}}
        self.reject_field('expires_at', '2020-01-01T00:00:00Z')

    def test_missing_expiry_rejected_for_v2(self):
        self.proof.pop('expires_at'); self.save()
        with self.assertRaises(UpdateError): self.validate()

    def test_naive_time_rejected(self): self.reject_field('expires_at', '2099-01-01T00:00:00')
    def test_future_issue_rejected(self): self.reject_field('issued_at', '2099-01-01T00:00:00Z')
    def test_excessive_validity_rejected(self): self.reject_field('expires_at', '2099-01-01T00:00:00Z')
    def test_admin_confirmation_required(self): self.reject_field('administrator_confirmed', False)
    def test_wrong_release_rejected(self): self.reject_field('release_fingerprint', 'other-release')
    def test_schema_change_rejected(self): self.reject_field('schema_sha256', 'different-schema')
    def test_pending_result_rejected(self): self.reject_field('isolated_test_passed', False)
    def test_missing_evidence_rejected(self): self.reject_field('evidence', 'missing.json')
    def test_evidence_hash_rejected(self): self.reject_field('evidence_sha256', 'incorrect')

    def test_changed_evidence_rejected(self):
        write_json(self.root / 'fixture.json', {'changed': True})
        with self.assertRaises(UpdateError): self.validate()

    def test_real_engine_and_production_match_required(self):
        for key, value in [('real_mysql', False), ('acceptance_passed', False),
                           ('production_schema_match', False), ('production_schema_sha256', 'other'),
                           ('release_fingerprint', 'other')]:
            record = dict(self.evidence); record[key] = value
            write_json(self.root / 'fixture.json', record)
            self.proof['evidence_sha256'] = sha256(self.root / 'fixture.json'); self.save()
            with self.subTest(key=key), self.assertRaises(UpdateError): self.validate()


class SQLPolicyTests(unittest.TestCase):
    def test_set_prefix_cannot_authorize_global_or_second_assignment(self):
        for query in ['SET AUTOCOMMIT=1, GLOBAL read_only=0', 'SET NAMES utf8mb4, GLOBAL max_connections=100',
                      'SET SESSION SQL_MODE="", @@GLOBAL.read_only=0', 'SET NAMES utf8mb4 GLOBAL read_only=0']:
            with self.subTest(query=query), self.assertRaises(UpdateError): sql_action(query, {})

    def test_single_session_setting_allowed(self):
        for query in ['SET AUTOCOMMIT = 0', 'SET NAMES utf8mb4', 'SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci',
                      "SET SESSION SQL_MODE = ''", "SET TIME_ZONE='+00:00';"]:
            self.assertEqual(sql_action(query, {}), 'execute')


class ReportDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eva-report-path-')
        self.root = Path(self.temp.name).resolve()
        tree = ast.parse((SOURCE / 'backend/plugins/tools_video_review/service.py').read_text())
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'reports_root')
        module = ast.Module(body=[function], type_ignores=[])
        def data_dir(*parts):
            path = self.root / 'data' / Path(*parts); path.mkdir(parents=True, exist_ok=True); return path
        namespace = {'Path': Path, 'os': os, 'PROJECT_ROOT': self.root, 'module_data_dir': data_dir}
        exec(compile(module, 'approved-report-function', 'exec'), namespace)
        self.reports_root = namespace['reports_root']

    def tearDown(self): self.temp.cleanup()
    def test_default_uses_local_project(self):
        with patch.dict(os.environ, {'VIDEO_REVIEW_REPORTS_DIR': ''}):
            self.assertEqual(self.reports_root(), self.root / 'data/tools/video-review/reports')
    def test_relative_override_uses_project(self):
        with patch.dict(os.environ, {'VIDEO_REVIEW_REPORTS_DIR': 'custom/reports'}):
            self.assertEqual(self.reports_root(), self.root / 'custom/reports')
    def test_absolute_override_and_existing_report_preserved(self):
        path = self.root / 'other'; path.mkdir(); report = path / 'old.xlsx'; report.write_bytes(b'history')
        with patch.dict(os.environ, {'VIDEO_REVIEW_REPORTS_DIR': str(path)}):
            self.assertEqual(self.reports_root(), path)
        self.assertEqual(report.read_bytes(), b'history')


class IsolationPreparationTests(unittest.TestCase):
    def test_external_report_directory_requires_backup_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'client'; root.mkdir()
            (root / '.env').write_text('VIDEO_REVIEW_REPORTS_DIR=/outside/eva-reports\n')
            with self.assertRaises(UpdateError): Engine(None, root, services=object()).protected_paths()

    def test_relative_report_directory_is_protected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'client'; root.mkdir()
            (root / '.env').write_text('VIDEO_REVIEW_REPORTS_DIR=private-report-output\n')
            paths = Engine(None, root, services=object()).protected_paths()
            self.assertIn('private-report-output', paths)

    def test_extra_mysql_requires_explicit_authorization(self):
        with tempfile.TemporaryDirectory() as directory, patch('subprocess.Popen') as popen:
            instance = IsolatedMySQL(Path(directory), Path('/not/a/server'))
            with self.assertRaisesRegex(UpdateError, '授权'): instance.start()
            popen.assert_not_called(); self.assertFalse(instance.datadir.exists())

    def test_test_tools_excluded_from_client_release(self):
        files, spec = source_files(SOURCE)
        self.assertFalse(any(name.startswith('tools/eva_updater/acceptance/') for name in files))

    def test_isolated_context_rejects_production_and_wrong_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory).resolve(); root = work / 'apps/new'; root.mkdir(parents=True)
            write_json(work / 'instance.json', {'host': '127.0.0.1', 'port': 13306,
                                               'datadir': str(work / 'mysql'), 'server_uuid': 'fixture'})
            cfg = {'host': '127.0.0.1', 'port': 13306, 'user': 'eva_test_client',
                   'database': 'eva_acceptance_fixture', 'password': 'UNIT-TEST ONLY'}
            ctx = IsolatedTestContext(work, root, cfg, 'fixture-schema')
            with self.assertRaises(UpdateError): ctx.validate_schema('other')
            for key, value in [('host', 'production.example'), ('port', 3306), ('user', 'root'),
                               ('database', 'tool_platform'), ('password', 'different')]:
                candidate = dict(cfg); candidate[key] = value
                connect = Mock()
                with self.subTest(key=key), patch.dict(sys.modules, {'pymysql': SimpleNamespace(connect=connect)}):
                    with self.assertRaises(UpdateError): ctx.install_connector(root, candidate)
                    connect.assert_not_called()


if __name__ == '__main__': unittest.main()
