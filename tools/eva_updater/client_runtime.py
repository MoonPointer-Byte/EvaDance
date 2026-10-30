"""Client-only bootstrap adapter. Business source modules remain unchanged.

Run from the permanent private runtime copy, also used when old code is restored.
Never execute legacy startup events that migrate MySQL or purge local uploads.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = Path(__file__).resolve().parent.name

from .common import UpdateError, read_json, write_json
from .database import sql_action, SCHEMA_QUERIES, schema_digest, validate_startup_approval


def client_permissions(roles, permissions):
    """Preserve the authority of an existing EVA administrator after a capability rename."""
    result = set(permissions)
    if 'admin' in roles and 'admin.users' in result:
        result.add('eva.account.manage')
    return sorted(result)


def install_client_schedule_policy():
    """Shared cron jobs run on the existing administrator instance, once.

    Keep shared settings and manual local jobs intact. No database write and no
    production scheduler modification; this applies only inside this client process.
    """
    import importlib
    def no_local_registration(*args, **kwargs):
        return None
    targets = {
        'backend.services.job_scheduler': ('upsert_cron_job',),
        'backend.plugins.tools_data_analysis.service': ('register_sync_jobs',),
        'backend.plugins.automation_auto_push.service': ('register_push_jobs',),
        'backend.plugins.automation_scheduler.service': ('register_user_jobs',),
        'backend.plugins.tools_xmp_creative.service': ('register_schedule_jobs',),
    }
    for name, functions in targets.items():
        try: module = importlib.import_module(name)
        except ImportError: continue  # Historical releases can lack a module.
        for function in functions:
            if hasattr(module, function): setattr(module, function, no_local_registration)
    try:
        xc = importlib.import_module('backend.plugins.tools_xmp_creative.service')
        original = xc.get_xc_settings_public
        def shared_schedule_settings():
            return dict(original(), schedule_execution='administrator_instance')
        xc.get_xc_settings_public = shared_schedule_settings
    except (ImportError, AttributeError):
        pass


def make_app(root: Path, *, _isolated_context=None):
    import asyncio
    import hashlib
    import json
    import threading
    from contextlib import asynccontextmanager
    import pymysql
    from starlette.responses import JSONResponse

    sys.path.insert(0, str(root))
    from project_env import load_dotenv
    load_dotenv(root / '.env')
    os.environ['EVA_ADMIN_RESET_PASSWORD'] = '0'
    os.environ['DRAMA_DISABLE_LEGACY_BOOTSTRAP'] = '1'
    from backend import db
    from backend.auth import service as auth

    if _isolated_context is not None:
        # This module is excluded from every shipped client. No CLI/environment bypass exists.
        from .acceptance.isolated_mysql import IsolatedTestContext
        if not isinstance(_isolated_context, IsolatedTestContext):
            raise UpdateError('无效的隔离测试上下文')
        _isolated_context.install_connector(root, db.mysql_settings())

    # Capture the current schema before enabling the SQL guard, using SELECT only.
    inventory = {}
    with db.db_conn() as conn:
        with conn.cursor() as cursor:
            for label, query in SCHEMA_QUERIES.items():
                cursor.execute(query)
                result = cursor.fetchall()
                inventory[label] = [[str(v) if v is not None else None for v in row.values()] for row in result]
                if label == 'columns':
                    rows = result
    schema = schema_digest(inventory)
    identity = root / '.eva-updater/installed-release.json'
    if _isolated_context is not None:
        _isolated_context.validate_schema(schema)
        contract = None
    elif identity.is_file():
        contract = read_json(identity)
    elif not (root / 'version.json').exists():
        # Legacy recovery has no version metadata. Retain the validated contract from the failed transaction.
        active = read_json(root / '.eva-updater/active.json')
        backup = Path(active['backup']).resolve()
        if not backup.is_relative_to((root / '.eva-updater/backups').resolve()):
            raise UpdateError('恢复兼容性契约不在本机备份目录')
        contract = read_json(backup / 'new-installed-release.json')
        proof = read_json(root / '.eva-updater/db-validation.json')
        evidence = Path(proof.get('evidence', ''))
        if not evidence.is_absolute():
            evidence = root / evidence
        if (contract['manifest'].get('database', {}).get('approval_format', 1) >= 2
            and read_json(evidence).get('legacy_compatibility_passed') is not True):
            raise UpdateError('兼容性证明未覆盖 Legacy 恢复启动')
    else:
        raise UpdateError('缺少已安装发布身份，拒绝客户端启动；请管理员通过升级事务安装')
    if contract is not None:
        validate_startup_approval(contract['manifest'], contract['release_fingerprint'], root, {'schema_sha256': schema})
    columns = {}
    for row in rows:
        columns.setdefault(row['TABLE_NAME'], set()).add(row['COLUMN_NAME'])
    original = pymysql.cursors.Cursor.execute
    initialized = threading.Event()
    maintenance = root / '.eva-updater/maintenance'
    legacy_config_policy = False

    def guarded(cursor, query, args=None):
        sql = query.decode() if isinstance(query, bytes) else query
        try:
            action = sql_action(sql, columns, read_only=not initialized.is_set() or maintenance.exists())
        except UpdateError:
            if _isolated_context is not None: _isolated_context.observe_sql(sql, 'rejected')
            raise
        if legacy_config_policy:
            import re
            if (re.match(r'\s*UPDATE\s+`?vr_settings`?\s+SET\s+ffmpeg_dir\s*=', sql, re.I)
                or re.match(r'\s*UPDATE\s+`?xc_settings`?\s+SET\s+api_base\s*=', sql, re.I)):
                # Old clients auto-fill an empty shared path with their own workstation path.
                # They can resolve local FFmpeg without persisting this assertion.
                action = 'skip'
        if _isolated_context is not None: _isolated_context.observe_sql(sql, action)
        if action == 'skip':
            cursor._rows = []; cursor.rowcount = 0; cursor.lastrowid = 0
            return 0
        return original(cursor, query, args)
    pymysql.cursors.Cursor.execute = guarded
    db._SCHEMA_READY = True
    auth._READY = True  # Admin validates/seeds auth in isolation; never reset roles/passwords on clients.
    original_permissions = auth._roles_and_permissions
    def read_permissions(cursor, user_id):
        roles, permissions = original_permissions(cursor, user_id)
        return roles, client_permissions(roles, permissions)
    auth._roles_and_permissions = read_permissions

    try:
        from backend.plugins.drama_platform import runtime
        original_merge = runtime.merge_runtime_config_defaults
        runtime.merge_runtime_config_defaults = lambda template, target: False if target.exists() else original_merge(template, target)
    except ImportError:
        pass  # Historical releases did not embed Drama.
    install_client_schedule_policy()
    from backend.main import app as native
    from backend.services import module_settings
    legacy_config_policy = not hasattr(module_settings, 'require_shared_config_manager')
    state = {'ready': False, 'failures': []}

    def initialize():
        try:
            try:
                from backend.startup import _steps
                steps = _steps()
            except ImportError:
                steps = []
            from backend.plugins.tools_video_review import service as vr
            replacements = {
                'auth_schema': lambda: None,
                'platform_migration': lambda: None,
                'video_review': lambda: (vr.ensure_vr_settings(), vr.ensure_project_dirs()),
                'video_review_workspace': lambda: None,
                'video_review_loadtest_cleanup': lambda: None,
            }
            try:
                from backend.plugins.tools_video_edit import service as ve
                replacements['video_edit'] = lambda: (ve.ensure_project_dirs(), ve._ensure_tables())
                from backend.plugins.tools_subtitle_extract import service as se
                replacements['subtitle_extract'] = se.ensure_se_settings
                from backend.plugins.tools_xmp_creative import service as xc
                replacements['xmp_creative'] = lambda: (xc.ensure_xc_settings(), xc.register_schedule_jobs())
            except ImportError:
                pass
            for name, operation in steps:
                try:
                    replacements.get(name, operation)()
                except Exception:
                    state['failures'].append(name)  # No raw exception or credentials.
            if not steps:  # Legacy rollback starts with read-only connectivity plus schema guard.
                vr.ensure_project_dirs()
            state['ready'] = not state['failures']
        except Exception:
            state['failures'].append('initialization')
        finally:
            if state['ready']:
                initialized.set()
            write_json(root / '.eva-updater/runtime-status.json',
                       {'ready': state['ready'], 'failures': state['failures']})

    @asynccontextmanager
    async def lifespan(_):
        thread = threading.Thread(target=initialize, daemon=True)
        thread.start()
        yield
        for name in ('tools_video_review', 'tools_video_edit'):
            try:
                service = __import__('backend.plugins.' + name + '.service', fromlist=['shutdown_runners'])
                if hasattr(service, 'shutdown_runners'):
                    service.shutdown_runners(reason='updater_client_shutdown')
            except Exception:
                pass
        if _isolated_context is not None: _isolated_context.save_sql_audit()
    native.router.lifespan_context = lifespan

    class ClientApp:
        def __init__(self):
            self.requests = 0

        async def __call__(self, scope, receive, send):
            if scope['type'] == 'http':
                path = scope['path']
                if path in ('/api/health/ready', '/api/health/live', '/api/health'):
                    version_path = root / 'version.json'
                    version = read_json(version_path) if version_path.is_file() else {'build_id': 'Legacy', 'version': 'Legacy'}
                    mysql_ok = False
                    try:
                        await asyncio.to_thread(db.ping)
                        mysql_ok = True
                    except Exception:
                        pass
                    ready = state['ready'] and mysql_ok
                    payload = {'service': 'EvaDance', 'alive': True, 'ready': ready,
                               'root': str(root), 'build_id': version['build_id'], 'version': version['version'],
                               'ddl_guard': True, 'client_mode': True, 'shared_schedules_local': False, 'active_requests': self.requests,
                               'initialization_failures': state['failures'], 'mysql': mysql_ok}
                    return await JSONResponse(payload, status_code=200 if path != '/api/health/ready' or ready else 503)(scope, receive, send)
                if maintenance.exists() or not state['ready']:
                    return await JSONResponse({'detail': 'EVA 正在维护，请稍后重试'}, status_code=503)(scope, receive, send)
                if (legacy_config_policy and scope['method'] not in ('GET', 'HEAD', 'OPTIONS')
                    and any(path == prefix or path.startswith(prefix + '/') for prefix in (
                        '/api/tools/video-review/settings', '/api/tools/xmp-creative/settings'))):
                    from starlette.requests import Request
                    token = Request(scope).cookies.get(auth.SESSION_COOKIE)
                    user = await asyncio.to_thread(auth.user_from_token, token)
                    permissions = (user or {}).get('permissions', [])
                    allowed = (user and user.get('id') is not None and (
                        'eva.account.manage' in permissions or
                        (user.get('is_admin') and 'admin.users' in permissions)))
                    if not allowed:
                        return await JSONResponse({'detail': '公司共享配置仅管理员可修改；修改会影响所有同事'}, status_code=403)(scope, receive, send)
                self.requests += 1
                try:
                    return await native(scope, receive, send)
                finally:
                    self.requests -= 1
            return await native(scope, receive, send)
    return ClientApp()


if __name__ == '__main__':
    import uvicorn
    selected_root = Path(os.environ['EVA_UPDATER_ROOT']).resolve()
    try:
        uvicorn.run(make_app(selected_root), host='127.0.0.1',
                    port=int(os.environ.get('EVA_UPDATER_BACKEND_PORT', '8000')), log_level='warning')
    except BaseException as exc:
        write_json(selected_root / '.eva-updater/runtime-status.json',
                   {'ready': False, 'error_type': type(exc).__name__})
        raise SystemExit(1)
