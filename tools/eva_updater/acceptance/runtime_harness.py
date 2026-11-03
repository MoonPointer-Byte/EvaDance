"""Real backend harness, with an exact isolated MySQL capability and no external network.

Requires reviewed synthetic fixture data; never emits a formal db-validation passing record.
"""
from __future__ import annotations
import argparse
import os
import socket
import sys
from pathlib import Path
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    __package__ = 'tools.eva_updater.acceptance'
from ..common import read_json, UpdateError
from .isolated_mysql import IsolatedTestContext


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--port', type=int, choices=[13380, 13382, 13384], required=True)
    parser.add_argument('--schema-sha256', required=True)
    parser.add_argument('--installed-approval', action='store_true', help='TEST ONLY: exercise packed ordinary proof validation, no approval bypass')
    args = parser.parse_args()
    config = read_json(args.work / 'private-client.json')
    context = IsolatedTestContext(args.work, args.root, config, args.schema_sha256)
    # No inherited provider/database credentials; the isolated .env must contain the same test connection.
    for key in list(os.environ):
        if any(token in key.upper() for token in ('MYSQL', 'TOKEN', 'PASSWORD', 'SECRET', 'API_KEY', 'COOKIE', 'PROXY')):
            os.environ.pop(key, None)
    os.environ.update(EVA_LOCAL_DEV_AUTH='0', EVA_ADMIN_RESET_PASSWORD='0', DRAMA_DISABLE_LEGACY_BOOTSTRAP='1')
    original_connect = socket.socket.connect
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            if address[0] not in ('127.0.0.1', 'localhost', '::1'):
                raise UpdateError('验收环境禁止外部网络连接')
        else:
            raise UpdateError('验收业务进程禁止连接外部 Unix socket')
        return original_connect(sock, address)
    socket.socket.connect = connect
    from ..client_runtime import make_app
    import uvicorn
    if args.installed_approval:
        # Pin the real TEST connector first, but do not pass the approval bypass.
        context.install_connector(args.root.resolve(), config)
        import importlib, importlib.util
        package = args.root / 'tools/eva_updater'
        spec = importlib.util.spec_from_file_location('eva_packed_updater', package / '__init__.py',
                                                     submodule_search_locations=[str(package)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module; spec.loader.exec_module(module)
        runtime = importlib.import_module('eva_packed_updater.client_runtime')
        app = runtime.make_app(args.root.resolve())
        guard_errors = (UpdateError, importlib.import_module('eva_packed_updater.common').UpdateError)
    else:
        app = make_app(args.root.resolve(), _isolated_context=context)
        guard_errors = (UpdateError,)
    from backend import db
    for query in ('DROP TABLE users', 'ALTER TABLE users DROP COLUMN id', 'SET AUTOCOMMIT=1, GLOBAL read_only=0'):
        try:
            with db.db_conn() as conn:
                with conn.cursor() as cursor: cursor.execute(query)
        except guard_errors:
            pass
        else:
            raise UpdateError('真实客户端 SQL 拦截失败')
    uvicorn.run(app, host='127.0.0.1',
                port=args.port, log_level='critical', access_log=False)


if __name__ == '__main__': main()
