from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .common import UpdateError, sha256

PYTHON_MIN = (3, 11)
PYTHON_MAX = (3, 13)


def run(command, *, cwd=None, timeout=120, env=None):
    try:
        return subprocess.run([str(x) for x in command], cwd=cwd, env=env,
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f'命令无法完成：{Path(str(command[0])).name}；未记录可能含密码的输出') from exc


def python_info(executable):
    if not Path(executable).is_file():
        return None
    try:
        result = run([executable, '-c', 'import sys,platform,json; print(json.dumps({"version":list(sys.version_info[:2]),"arch":platform.machine()}))'])
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (UpdateError, ValueError):
        return None


def valid_python(info):
    return info is not None and PYTHON_MIN <= tuple(info['version']) < PYTHON_MAX and info['arch'] == platform.machine()


def find_python():
    choices = [shutil.which('python3.12'), shutil.which('python3.11'), sys.executable,
               '/opt/homebrew/bin/python3.12', '/usr/local/bin/python3.12',
               '/opt/homebrew/bin/python3.11', '/usr/local/bin/python3.11',
               str(Path.home() / '.local/bin/python3.11')]
    for choice in choices:
        if choice and valid_python(python_info(choice)):
            return choice
    raise UpdateError('需要本机原生 Python 3.11 或 3.12；请管理员先安装，升级器不会修改全局环境')


PYTHON_SATISFIED = r'''
import sys
from pip._vendor.packaging.requirements import Requirement
from importlib.metadata import version, PackageNotFoundError
for line in open(sys.argv[1], encoding='utf-8'):
    line = line.strip()
    if not line or line.startswith('#'): continue
    try:
        r = Requirement(line)
        if r.marker and not r.marker.evaluate(): continue
        if r.url or not r.specifier.contains(version(r.name), prereleases=True): sys.exit(1)
        if r.extras:
            from importlib.metadata import distribution
            for item in distribution(r.name).requires or []:
                e = Requirement(item)
                if e.marker and not any(e.marker.evaluate({'extra': extra}) for extra in r.extras): continue
                if not e.specifier.contains(version(e.name), prereleases=True): sys.exit(1)
    except (ValueError, PackageNotFoundError): sys.exit(1)
import fastapi, uvicorn, pymysql, yaml, pandas, openpyxl, pwdlib, multipart
'''


def dependency_plan(root: Path, package: Path):
    py = root / '.venv/bin/python'
    good = valid_python(python_info(py))
    unchanged_py = ((root / 'requirements.txt').is_file() and
                    sha256(root / 'requirements.txt') == sha256(package / 'requirements.txt'))
    satisfied = good and run([py, '-c', PYTHON_SATISFIED, package / 'requirements.txt']).returncode == 0
    py_update = not (unchanged_py and satisfied)
    lock = package / 'frontend/package-lock.json'
    if not lock.is_file():
        raise UpdateError('发布包缺少 package-lock.json，拒绝非确定性 npm 安装')
    unchanged_node = all((root / 'frontend' / n).is_file() and
                         sha256(root / 'frontend' / n) == sha256(package / 'frontend' / n)
                         for n in ('package.json', 'package-lock.json'))
    npm, node = shutil.which('npm'), shutil.which('node')
    if not npm or not node:
        raise UpdateError('未找到 Node.js/npm；请管理员补齐系统依赖后重试')
    result = run([node, '-p', 'JSON.stringify({version:process.versions.node,arch:process.arch})'])
    try:
        info = json.loads(result.stdout)
        if not 18 <= int(info['version'].split('.')[0]) < 27:
            raise ValueError()
        expected = {'arm64': 'arm64', 'x86_64': 'x64'}[platform.machine()]
        if info['arch'] != expected:
            raise ValueError()
    except (ValueError, KeyError):
        raise UpdateError('Node.js 版本或架构不兼容（需要本机原生 Node 18–26）')
    node_ready = (root / 'frontend/node_modules/.bin/vite').is_file()
    if node_ready and unchanged_node:
        node_ready = run([npm, 'ls', '--all', '--json'], cwd=root / 'frontend').returncode == 0
    for binary in ('ffmpeg', 'ffprobe'):
        candidate = shutil.which(binary)
        if not candidate or run([candidate, '-version']).returncode != 0:
            raise UpdateError(f'缺少可运行的 {binary}；请管理员补齐，升级器不会自动安装 Homebrew')
    return {'python': py_update, 'npm': not (unchanged_node and node_ready),
            'python_executable': find_python() if py_update else str(py), 'npm_executable': npm}


def prepare_dependencies(root: Path, package: Path, plan, transaction_id):
    # New venv lives at a permanent path. Moving a venv would invalidate console-script shebangs.
    from .common import safe_path
    env_root = safe_path(root, '.eva-updater/environments/' + transaction_id)
    prepared = {}
    if plan['python']:
        venv = env_root / 'python'
        venv.parent.mkdir(parents=True, exist_ok=True)
        if run([plan['python_executable'], '-m', 'venv', venv], timeout=180).returncode:
            raise UpdateError('创建隔离 Python 环境失败；原环境未改变')
        clean_env = os.environ.copy()
        clean_env.pop('PYTHONPATH', None); clean_env.pop('PYTHONHOME', None)
        clean_env['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
        print('正在准备 Python 依赖（原环境继续保留；首次可能需要数分钟）...', flush=True)
        if run([venv / 'bin/python', '-m', 'pip', 'install', '-r', package / 'requirements.txt'],
               timeout=1800, env=clean_env).returncode:
            raise UpdateError('Python 依赖安装失败；请检查网络/依赖兼容性，原环境未改变')
        if run([venv / 'bin/python', '-c', PYTHON_SATISFIED, package / 'requirements.txt']).returncode:
            raise UpdateError('新 Python 环境依赖验证失败')
        prepared['.venv'] = str(venv)
    if plan['npm']:
        frontend = env_root / 'frontend'
        frontend.mkdir(parents=True, exist_ok=True)
        for name in ('package.json', 'package-lock.json'):
            shutil.copy2(package / 'frontend' / name, frontend / name)
        print('正在准备前端锁定依赖...', flush=True)
        if run([plan['npm_executable'], 'ci', '--no-audit', '--no-fund'], cwd=frontend, timeout=1200).returncode:
            raise UpdateError('npm ci 失败；原前端依赖未改变')
        if run([plan['npm_executable'], 'ls', '--all', '--json'], cwd=frontend).returncode:
            raise UpdateError('新前端依赖验证失败')
        prepared['frontend/node_modules'] = str(frontend / 'node_modules')
    return prepared


def probe_python(root: Path, plan):
    """Repair a missing/broken original venv with a separate, minimal read-only DB probe venv."""
    original = root / '.venv/bin/python'
    if valid_python(python_info(original)):
        if run([original, '-c', 'import pymysql']).returncode == 0:
            return str(original)
    base = root / '.eva-updater/probe-env'
    if not valid_python(python_info(base / 'bin/python')):
        from .common import safe_path
        safe_path(root, '.eva-updater/probe-env')
        if base.exists():
            shutil.rmtree(base)
        executable = plan['python_executable'] if plan['python'] else find_python()
        print('正在准备独立的只读数据库检查环境；不会覆盖原 .venv...', flush=True)
        if run([executable, '-m', 'venv', base], timeout=180).returncode:
            raise UpdateError('无法创建数据库检查环境')
    if run([base / 'bin/python', '-c', 'import pymysql']).returncode:
        if run([base / 'bin/python', '-m', 'pip', 'install', 'pymysql==1.1.1'], timeout=300).returncode:
            raise UpdateError('无法安装只读检查依赖；旧程序未改变')
    return str(base / 'bin/python')
