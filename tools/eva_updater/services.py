from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import time
import urllib.request
import urllib.error
from pathlib import Path

from .common import UpdateError, read_json, write_json
from .dependencies import run

TOKENS = ('uvicorn', 'vite', 'backend-watchdog.sh', 'npm run dev', 'web.backend.worker', 'drama-worker', 'client_runtime.py')


def process_identity(pid):
    if int(pid) <= 1 or int(pid) == os.getpid():
        return None
    result = run(['ps', '-p', str(pid), '-o', 'uid=', '-o', 'lstart=', '-o', 'command='], timeout=5)
    fields = result.stdout.strip().split(None, 6)
    if result.returncode or len(fields) < 7 or int(fields[0]) != os.getuid():
        return None
    cwd_result = run(['lsof', '-a', '-p', str(pid), '-d', 'cwd', '-Fn'], timeout=5)
    cwd = next((line[1:] for line in cwd_result.stdout.splitlines() if line.startswith('n')), None)
    return {'pid': int(pid), 'start': ' '.join(fields[1:6]), 'command': fields[6], 'cwd': cwd}


def same_process(identity):
    now = process_identity(identity['pid'])
    return now is not None and now == identity


def listeners(port):
    result = run(['lsof', '-nP', '-tiTCP:' + str(port), '-sTCP:LISTEN'], timeout=5)
    if result.returncode not in (0, 1):
        raise UpdateError('无法确定端口占用者，拒绝操作')
    return [int(x) for x in result.stdout.split() if x.isdigit()]


def belongs_to_instance(identity, root: Path):
    command, cwd = identity['command'], identity['cwd']
    if cwd not in (str(root), str(root / 'frontend')):
        return False
    runtime = str(root / '.eva-updater/runtime/client_runtime.py')
    if runtime in command:
        return True
    if cwd == str(root):
        return (('uvicorn' in command and 'backend.main:app' in command)
                or 'scripts/backend-watchdog.sh' in command
                or 'web.backend.worker' in command or 'scripts/drama-worker' in command)
    return ('npm run dev' in command or 'node_modules/.bin/vite' in command
            or 'node_modules/vite/bin/vite.js' in command)


def watchdog_shell(identity, root: Path):
    """Only an actual shell directly running this root's known watchdog script."""
    executable, _, arguments = identity['command'].partition(' ')
    if identity['cwd'] != str(root) or Path(executable).name not in ('bash', 'sh', 'zsh', 'dash'):
        return False
    candidates = (str(root / 'scripts/backend-watchdog.sh'), './scripts/backend-watchdog.sh',
                  'scripts/backend-watchdog.sh')
    return any(arguments == path or arguments.startswith(path + ' ') for path in candidates)


def instance_processes(root: Path):
    root = root.resolve()
    output = run(['ps', '-axo', 'pid=', '-o', 'command=']).stdout
    result = []
    for line in output.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not any(t in parts[1] for t in TOKENS):
            continue
        identity = process_identity(int(parts[0]))
        if identity and belongs_to_instance(identity, root):
            result.append(identity)
    return result


def assert_no_local_jobs(root: Path):
    for db in (root / 'data').rglob('*.db') if (root / 'data').is_dir() else []:
        try:
            with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ('jobs', 'job_items'):
                    if table not in tables:
                        continue
                    cols = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
                    if 'status' in cols and conn.execute(f"SELECT COUNT(*) FROM {table} WHERE status IN ('queued','running','retry_wait','interrupted','uploading')").fetchone()[0]:
                        raise UpdateError('检测到本地后台任务尚未结束，请等待完成后升级')
        except sqlite3.Error as exc:
            raise UpdateError('本地任务数据库无法只读检查，请管理员确认任务已结束') from exc


class Services:
    def __init__(self, root: Path, *, backend_port=8000, frontend_port=5173):
        self.root = root.resolve()
        self.backend_port, self.frontend_port = backend_port, frontend_port
        self.previous_processes = []
        self.children = []

    def precheck(self):
        if not shutil_which_lsof():
            raise UpdateError('需要 macOS lsof 才能安全识别进程')
        processes = instance_processes(self.root)
        if any('backend-watchdog.sh' in p['command'] and not watchdog_shell(p, self.root) for p in processes):
            raise UpdateError('看门狗不是可识别的目标 shell，拒绝自动停止，请管理员核实启动方式')
        owned = {p['pid'] for p in processes}
        for port in (self.backend_port, self.frontend_port):
            if any(pid not in owned for pid in listeners(port)):
                raise UpdateError(f'端口 {port} 被其他程序占用；不会结束该进程')
        if any('worker' in p['command'].lower() and 'watchdog' not in p['command'] for p in processes):
            raise UpdateError('此实例运行管理员/短剧 Worker；V1 仅升级同事客户端，请先由管理员安排维护')
        assert_no_local_jobs(self.root)
        # Legacy applications lack an ingress maintenance gate. Refuse any established HTTP
        # connection rather than guessing whether an upload is finished. Close EVA/extension tabs.
        for port in (self.backend_port, self.frontend_port):
            active = run(['lsof', '-nP', '-tiTCP:' + str(port), '-sTCP:ESTABLISHED'])
            if active.stdout.strip():
                raise UpdateError('检测到 EVA 活跃连接/上传，请关闭 EVA 页面及审核插件，等待任务完成后升级')
        self.previous_processes = processes
        return processes

    def stop(self):
        processes = instance_processes(self.root)
        if any('backend-watchdog.sh' in p['command'] and not watchdog_shell(p, self.root) for p in processes):
            raise UpdateError('看门狗进程身份类型不明确，拒绝发送停止信号')
        # Bash can run EXIT traps after SIGUSR1 too. Historical watchdog traps perform
        # broad pkill/port kills. Freeze and re-verify only the exact watchdog shell,
        # then use the untrappable signal for that supervisor. Never KILL business
        # processes: they receive TERM and a drain deadline, without escalation.
        supervisors = [p for p in processes if watchdog_shell(p, self.root)]
        for p in supervisors:
            if same_process(p):
                os.kill(p['pid'], signal.SIGSTOP)
                if not same_process(p):
                    raise UpdateError('暂停后看门狗身份改变，拒绝继续停止；未向未知进程发送信号')
                os.kill(p['pid'], signal.SIGKILL)
        workers = [p for p in processes if p not in supervisors]
        # Stop Vite/npm parent after the backend; no process-group or port-wide signals.
        workers.sort(key=lambda p: 'uvicorn' not in p['command'])
        for p in workers:
            if same_process(p):
                os.kill(p['pid'], signal.SIGTERM)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not any(same_process(p) for p in processes):
                break
            time.sleep(.25)
        else:
            raise UpdateError('目标 EVA 未能安全退出；未强制结束，请稍后重试')
        if listeners(self.backend_port) or listeners(self.frontend_port):
            raise UpdateError('停止后端口仍被占用，拒绝切换')

    def start(self, release=None):
        for port in (self.backend_port, self.frontend_port):
            if listeners(port):
                raise UpdateError(f'端口 {port} 仍被占用，拒绝启动')
        env = os.environ.copy()
        env.pop('PYTHONPATH', None); env.pop('PYTHONHOME', None)
        for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
            env.pop(key, None)
        env.update(PYTHONDONTWRITEBYTECODE='1', EVA_ENV_FILE=str(self.root / '.env'), EVA_UPDATER_ROOT=str(self.root), DRAMA_DISABLE_LEGACY_BOOTSTRAP='1',
                   EVA_ADMIN_RESET_PASSWORD='0', EVA_UPDATER_BACKEND_PORT=str(self.backend_port))
        runtime = self.root / '.eva-updater/runtime/client_runtime.py'
        if not runtime.is_file():
            raise UpdateError('缺少独立安全启动适配器，请通过升级包恢复入口运行')
        # Never persist raw business output that might contain provider credentials.
        # The runtime adapter records only error types/step names in runtime-status.json.
        with open(os.devnull, 'w') as output:
            for command, cwd in (([str(self.root / '.venv/bin/python'), '-B', str(runtime)], self.root),
                                 (['npm', 'run', 'dev', '--', '--host', '127.0.0.1', '--port',
                                   str(self.frontend_port), '--strictPort'], self.root / 'frontend')):
                proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                        stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
                self.children.append(proc)
                identities = [process_identity(p.pid) for p in self.children]
                write_json(self.root / '.eva-updater/services.json', {'processes': [i for i in identities if i]})
        return True

    def health(self, release, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                payload = fetch_json(f'http://127.0.0.1:{self.backend_port}/api/health/ready')
                with urllib.request.urlopen(f'http://127.0.0.1:{self.frontend_port}/version.json', timeout=2) as response:
                    front = json.load(response)
                with urllib.request.urlopen(f'http://127.0.0.1:{self.frontend_port}/', timeout=2) as response:
                    html = response.read().decode('utf-8')
                current = read_json(self.root / 'version.json')
                if (payload.get('ready') is True and payload.get('service') == 'EvaDance'
                    and payload.get('build_id') == current['build_id']
                    and payload.get('root') == str(self.root)
                    and front.get('build_id') == current['build_id']
                    and 'EvaDance' in html and payload.get('ddl_guard') is True):
                    owned = {p['pid'] for p in instance_processes(self.root)}
                    if all(listeners(port) and all(p in owned for p in listeners(port))
                           for port in (self.backend_port, self.frontend_port)):
                        return payload
            except (OSError, ValueError, UpdateError):
                pass
            if any(p.poll() is not None for p in self.children):
                break
            time.sleep(.5)
        detail = ''
        status_file = self.root / '.eva-updater/runtime-status.json'
        if status_file.is_file():
            status = read_json(status_file)
            detail = '；初始化：' + ','.join(status.get('failures', [])) if status.get('failures') else ''
            if status.get('error_type'):
                detail += '；启动异常类型：' + status['error_type']
        raise UpdateError('新版 EVA 健康检查失败（版本/实例/数据库/初始化/前端身份未全部通过）' + detail)

    def restart_previous(self):
        # Old code is restored. Never call its unsafe shell scripts or automatic DB migration.
        if self.previous_processes:
            self.start()
            return '旧程序已通过安全适配器尝试启动；请检查页面和日志，未声称旧版健康通过'
        return '原先未运行服务；旧程序已恢复，保持停止状态'


def fetch_json(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=3) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            return json.load(exc)
        raise


def shutil_which_lsof():
    import shutil
    return shutil.which('lsof')
