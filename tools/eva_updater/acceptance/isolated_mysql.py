"""Opt-in test instance. No daemon/service manager or production config is used."""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import hmac
from pathlib import Path

from ..common import UpdateError, read_json, write_json


class IsolatedMySQL:
    def __init__(self, work: Path, binary: Path, port=13306):
        self.work, self.binary = work.resolve(), binary.resolve()
        self.port = int(port)
        self.datadir = self.work / 'mysql'
        self.process = None
        self.socket_dir = None
        self.credentials = None
        self.client_credentials = None
        self.identity = None

    def start(self, *, authorized=False):
        if not authorized:
            raise UpdateError('任务要求额外 MySQL 实例启动前获得授权；当前只准备脚本，不启动')
        # Fail before spawning any server if the chosen test interpreter lacks the driver.
        import pymysql
        if self.port in (3306, 33060) or not 1024 < self.port < 65535:
            raise UpdateError('测试实例不得占用默认生产 MySQL/MySQLX 端口')
        if self.datadir.exists():
            raise UpdateError('拒绝复用已有数据库目录；每次验收使用新的空目录')
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', self.port))
        self.work.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.work.chmod(0o700)
        self.datadir.mkdir(mode=0o700)
        self.socket_dir = Path(tempfile.mkdtemp(prefix='eva-mysql-'))
        self.socket_dir.chmod(0o700)
        sock = self.socket_dir / 'test.sock'
        base = self.binary.parent.parent
        log = self.work / 'private-mysql.log'
        with log.open('w') as stream:
            log.chmod(0o600)
            init = subprocess.run([str(self.binary), '--no-defaults', '--initialize-insecure',
                                   '--basedir=' + str(base), '--datadir=' + str(self.datadir),
                                   '--log-error=' + str(log)], stdout=stream, stderr=subprocess.STDOUT, timeout=120)
        if init.returncode:
            raise UpdateError('隔离 MySQL 初始化失败；未记录服务器原始输出')
        command = [str(self.binary), '--no-defaults', '--basedir=' + str(base),
                   '--datadir=' + str(self.datadir), '--port=' + str(self.port),
                   '--socket=' + str(sock), '--bind-address=127.0.0.1', '--mysqlx=0',
                   '--skip-log-bin', '--skip-name-resolve', '--local-infile=0',
                   '--secure-file-priv=NULL', '--innodb-buffer-pool-size=64M',
                   '--character-set-server=utf8mb4', '--collation-server=utf8mb4_0900_ai_ci',
                   '--pid-file=' + str(self.work / 'test-mysql.pid'), '--log-error=' + str(log)]
        with log.open('a') as stream:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream,
                                            stderr=subprocess.STDOUT, start_new_session=True)
        deadline = time.monotonic() + 40
        conn = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                conn = pymysql.connect(unix_socket=str(sock), user='root', password='', connect_timeout=1)
                break
            except Exception:
                time.sleep(.25)
        if conn is None:
            self.stop()
            raise UpdateError('隔离 MySQL 启动失败，已停止本次子进程')
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT @@server_uuid,@@datadir,@@port,@@version,@@character_set_server,@@collation_server')
                uuid, directory, port, version, charset, collation = cur.fetchone()
                if Path(directory).resolve() != self.datadir or int(port) != self.port:
                    raise UpdateError('服务实例身份不匹配，拒绝初始化任何测试数据')
                self.identity = {'server_uuid': uuid, 'datadir': str(self.datadir), 'port': self.port,
                                 'version': version, 'charset': charset, 'collation': collation,
                                 'pid': self.process.pid, 'host': '127.0.0.1'}
                password = secrets.token_urlsafe(32)
                # CREATE only in this newly initialized, identity-verified instance.
                cur.execute('CREATE USER %s@%s IDENTIFIED BY %s', ('eva_fixture_admin', '127.0.0.1', password))
                client_password = secrets.token_urlsafe(32)
                cur.execute('CREATE USER %s@%s IDENTIFIED BY %s', ('eva_test_client', '127.0.0.1', client_password))
                for database in ('eva_acceptance_legacy', 'eva_acceptance_target'):
                    cur.execute(f'GRANT ALL PRIVILEGES ON `{database}`.* TO %s@%s',
                                ('eva_fixture_admin', '127.0.0.1'))
                    cur.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON `{database}`.* TO %s@%s',
                                ('eva_test_client', '127.0.0.1'))
                conn.commit()
                self.credentials = {'host': '127.0.0.1', 'port': self.port, 'user': 'eva_fixture_admin',
                                    'password': password, 'charset': 'utf8mb4', 'autocommit': True}
                self.client_credentials = dict(self.credentials, user='eva_test_client', password=client_password,
                                               database='eva_acceptance_target')
                write_json(self.work / 'private-connection.json', self.credentials)
                write_json(self.work / 'private-client.json', self.client_credentials)
                write_json(self.work / 'instance.json', self.identity, 0o644)
        finally:
            conn.close()
        return self.identity

    def connect(self, database=None):
        if not self.identity or self.process is None or self.process.poll() is not None:
            raise UpdateError('没有已授权并运行的本次隔离实例')
        import pymysql
        values = dict(self.credentials)
        if database:
            if not database.startswith('eva_acceptance_'):
                raise UpdateError('测试库名称不在隔离前缀内')
            values['database'] = database
        conn = pymysql.connect(**values)
        with conn.cursor() as cur:
            cur.execute('SELECT @@server_uuid,@@datadir,@@port')
            uuid, datadir, port = cur.fetchone()
        if (uuid != self.identity['server_uuid'] or Path(datadir).resolve() != self.datadir
            or int(port) != self.port):
            conn.close(); raise UpdateError('实例身份改变，禁止测试写入')
        return conn

    def stop(self):
        # Only the Popen handle created by this object, never a global PID/port lookup.
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                raise UpdateError('隔离实例未能正常退出；未升级为 KILL，请管理员检查本次实例')
        if self.socket_dir and self.socket_dir.exists():
            shutil.rmtree(self.socket_dir)
        if self.identity:
            write_json(self.work / 'shutdown.json', {'stopped': self.process.poll() is not None,
                                                    'pid': self.identity['pid']}, 0o644)


class IsolatedTestContext:
    """In-process acceptance bootstrap, excluded from client ZIPs, never a formal approval."""
    def __init__(self, work: Path, root: Path, config: dict, schema: str):
        self.work, self.root = work.resolve(), root.resolve()
        self.config, self.schema = dict(config), schema
        self.identity = read_json(self.work / 'instance.json')
        if (self.identity.get('host') != '127.0.0.1' or self.identity.get('port') != 13306
            or Path(self.identity['datadir']).resolve() != self.work / 'mysql'
            or not self.root.is_relative_to(self.work / 'apps') or (self.root / '.git').exists()
            or not self.config.get('database', '').startswith('eva_acceptance_')
            or self.config.get('user') != 'eva_test_client'):
            raise UpdateError('隔离测试上下文必须绑定本次专用实例/账号/目录')

    def install_connector(self, root: Path, config: dict):
        import pymysql
        expected = self.config
        def check(values):
            for key in ('host', 'port', 'user', 'database'):
                if values.get(key) != expected.get(key):
                    raise UpdateError('隔离测试连接配置不匹配；禁止连接其他数据库')
            if not hmac.compare_digest(str(values.get('password', '')), str(expected.get('password', ''))):
                raise UpdateError('隔离测试账号凭据不匹配')
            if values.get('unix_socket'):
                raise UpdateError('客户端测试只允许绑定端口的 TCP 连接')
        if root.resolve() != self.root:
            raise UpdateError('隔离测试应用目录不匹配')
        check(config)
        original = pymysql.connect
        def connect(*args, **kwargs):
            if args:
                raise UpdateError('隔离测试不接受匿名位置连接参数')
            check(kwargs)
            connection = original(**kwargs)
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT @@server_uuid AS uuid,@@datadir AS directory,@@port AS port')
                    row = cursor.fetchone()
                    if isinstance(row, dict): row = (row['uuid'], row['directory'], row['port'])
                    if (row[0] != self.identity['server_uuid']
                        or Path(row[1]).resolve() != self.work / 'mysql' or int(row[2]) != 13306):
                        raise UpdateError('隔离测试服务器身份不匹配')
                return connection
            except BaseException:
                connection.close(); raise
        pymysql.connect = connect

    def validate_schema(self, schema):
        if schema != self.schema:
            raise UpdateError('隔离测试结构与本次审查过的测试快照不匹配')

    def observe_sql(self, sql, action):
        from collections import Counter
        if not hasattr(self, 'sql_counts'): self.sql_counts = Counter()
        verb = str(sql).strip().split(None, 1)[0].upper() if str(sql).strip() else 'EMPTY'
        self.sql_counts[action + ':' + verb] += 1

    def save_sql_audit(self):
        write_json(self.work / (self.root.name + '-sql-audit.json'), dict(getattr(self, 'sql_counts', {})), 0o644)
