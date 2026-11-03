"""Focused regressions; real database/HTTP cases live in acceptance/real_integration.py."""
from __future__ import annotations
import ast
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse
from tools.eva_updater.client_runtime import client_permissions

SOURCE = Path(__file__).resolve().parents[3]


def functions(path, names, namespace):
    tree = ast.parse(path.read_text())
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *selected], type_ignores=[])
    ast.fix_missing_locations(module); exec(compile(module, 'isolated-config-functions', 'exec'), namespace)
    return namespace


class SharedSecretPolicyTests(unittest.TestCase):
    def test_legacy_admin_management_alias_is_read_only(self):
        original=['admin.users'];self.assertEqual(client_permissions(['admin'],original),['admin.users','eva.account.manage'])
        self.assertEqual(original,['admin.users'])
    def test_ordinary_user_gets_no_legacy_admin_alias(self):
        self.assertEqual(client_permissions(['user'],['admin.users']),['admin.users'])
    def test_new_admin_capability_unchanged(self):
        self.assertEqual(client_permissions(['admin'],['eva.account.manage']),['eva.account.manage'])
    def setUp(self):
        self.ns = functions(SOURCE/'backend/services/module_settings.py',
                            ['can_manage_shared_config', 'pick_secret', 'env_first', 'resolve_cred', 'mask_secret',
                             'is_secret_placeholder', 'should_keep_secret', 'public_secret_fields'],
                            {'os':os, 'SECRET_PLACEHOLDER':'********', '_MASK_KEEP_RE':re.compile(r'^(\*+|•+|·+|x{4,}|X{4,})$')})

    def test_only_management_capability_edits_shared_config(self):
        fn = self.ns['can_manage_shared_config']
        for user in (None, {'id':None,'permissions':['eva.account.manage']},
                     {'id':2,'permissions':['tools.video-review','tools.xmp-creative']}, {'id':2,'is_admin':True,'permissions':[]}):
            self.assertFalse(fn(user))
        self.assertTrue(fn({'id':1,'permissions':['eva.account.manage']}))

    def test_blank_or_masked_secret_keeps_database_value(self):
        for incoming in ('', None, '********', '********1234', '••••'):
            self.assertEqual(self.ns['pick_secret'](incoming, 'TEST-shared-secret', 'TEST_CONFIG_KEY'), 'TEST-shared-secret')

    def test_explicit_secret_replaces_value(self):
        self.assertEqual(self.ns['pick_secret']('TEST-new-key','TEST-old-key'), 'TEST-new-key')

    def test_database_precedes_env_without_write(self):
        with patch.dict(os.environ, {'TEST_CONFIG_KEY':'TEST-local-key'}):
            self.assertEqual(self.ns['resolve_cred']('TEST-shared-key','TEST_CONFIG_KEY'), 'TEST-shared-key')
            self.assertEqual(self.ns['resolve_cred']('','TEST_CONFIG_KEY'), 'TEST-local-key')

    def test_public_secret_only_masked(self):
        result = self.ns['public_secret_fields']('TEST-company-key')
        self.assertTrue(result['has_secret']); self.assertNotIn('TEST-company-key', result['masked'])
        self.assertEqual(self.ns['mask_secret']('key'), '********')


class LocalFFmpegTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='eva-local-ffmpeg-')
        self.root = Path(self.temp.name).resolve(); self.arch = 'arm64'
        self.ns = functions(SOURCE/'backend/plugins/tools_video_review/service.py', ['resolve_ffmpeg_dir'],
                            {'Path':Path, 'os':os, 'shutil':SimpleNamespace(which=lambda _:None),
                             'PROJECT_ROOT':self.root,'VENDOR_FFMPEG_ROOT':self.root/'vendor/ffmpeg',
                             '_host_arch':lambda:self.arch, 'ensure_project_dirs':lambda:None,
                             'ensure_project_ffmpeg':lambda:''})

    def tearDown(self): self.temp.cleanup()
    def pair(self,path):
        path.mkdir(parents=True,exist_ok=True)
        for name in ('ffmpeg','ffprobe'):
            (path/name).write_text('#!/bin/sh\nexit 0\n'); (path/name).chmod(0o755)
        return str(path)

    def test_apple_silicon_prefers_current_vendor(self):
        local=self.pair(self.root/'vendor/ffmpeg/arm64'); shared=self.pair(self.root/'admin-foreign')
        with patch.dict(os.environ, {'VIDEO_REVIEW_FFMPEG_DIR':''}): self.assertEqual(self.ns['resolve_ffmpeg_dir'](shared),local)

    def test_intel_prefers_current_vendor(self):
        self.arch='x86_64';local=self.pair(self.root/'vendor/ffmpeg/x86_64');shared=self.pair(self.root/'admin-foreign')
        with patch.dict(os.environ, {'VIDEO_REVIEW_FFMPEG_DIR':''}): self.assertEqual(self.ns['resolve_ffmpeg_dir'](shared),local)

    def test_explicit_local_env_precedes_shared(self):
        local=self.pair(self.root/'personal');self.pair(self.root/'vendor/ffmpeg/arm64')
        with patch.dict(os.environ, {'VIDEO_REVIEW_FFMPEG_DIR':local}): self.assertEqual(self.ns['resolve_ffmpeg_dir']('/missing/admin'),local)

    def test_path_tools_precede_shared(self):
        local=self.pair(self.root/'bin');shared=self.pair(self.root/'shared')
        self.ns['shutil']=SimpleNamespace(which=lambda _:local+'/ffmpeg')
        with patch.dict(os.environ, {'VIDEO_REVIEW_FFMPEG_DIR':''}): self.assertEqual(self.ns['resolve_ffmpeg_dir'](shared),local)

    def test_complete_pair_required(self):
        local=self.root/'incomplete';local.mkdir();(local/'ffmpeg').write_text('x');(local/'ffmpeg').chmod(0o755)
        fallback=self.pair(self.root/'vendor/ffmpeg/arm64')
        with patch.dict(os.environ, {'VIDEO_REVIEW_FFMPEG_DIR':str(local)}): self.assertEqual(self.ns['resolve_ffmpeg_dir'](),fallback)


class XmpBaseTests(unittest.TestCase):
    def setUp(self):
        self.default='https://xmp-open.mobvista.com'
        ns=functions(SOURCE/'backend/plugins/tools_xmp_creative/service.py',['_normalize_api_base'],
                     {'urlparse':urlparse,'DEFAULT_BASE':self.default})
        self.normalize=ns['_normalize_api_base']
    def test_default_root(self):self.assertEqual(self.normalize(''),self.default)
    def test_legacy_web_address_normalizes_without_write(self):self.assertEqual(self.normalize('https://xmp.mobvista.com/v2/media/material/list'),self.default)
    def test_api_path_removed(self):self.assertEqual(self.normalize(self.default+'/v2/media/material/list'),self.default)
    def test_url_credentials_are_not_exposed(self):self.assertEqual(self.normalize('https://TEST-user:TEST-key@example.invalid'),self.default)


if __name__ == '__main__': unittest.main()
