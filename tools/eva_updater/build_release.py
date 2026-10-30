from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = 'tools.eva_updater'

from . import UPDATER_VERSION
from .common import (UpdateError, object_hash, protected, read_json, regular_file,
                     sha256, version_tuple, write_json)
from .release import extension_files, prepare_update


LAUNCHER = '''#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export LANG="${LANG:-zh_CN.UTF-8}" PYTHONIOENCODING=utf-8
export PYTHONDONTWRITEBYTECODE=1
PY=""
for candidate in python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -B -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)'; then
    PY="$candidate"; break
  fi
done
if [ -z "$PY" ]; then
  echo "未找到 Python 3.9+ 升级助手运行环境。请管理员协助安装；不会自动安装系统软件。"
  read -r -p "按回车关闭..." answer
  exit 1
fi
if [ -f "$HERE/updater/cli.py" ]; then
  "$PY" -B "$HERE/updater/cli.py" ACTION --bundle "$HERE" "$@"
else
  "$PY" -B "$HERE/tools/eva_updater/cli.py" ACTION "$@"
fi
status=$?
echo ""
read -r -p "按回车关闭窗口..." answer
exit "$status"
'''


def source_files(source: Path):
    spec = read_json(source / 'tools/eva_updater/release-files.json')
    selected = set(spec['files'])
    for name in spec['roots']:
        directory = source / name
        if not directory.is_dir() or directory.is_symlink():
            raise UpdateError(f'发布根目录缺失或为链接：{name}')
        for current, dirs, files in os.walk(directory, followlinks=False):
            path = Path(current)
            dirs[:] = [d for d in dirs if not protected((path / d).relative_to(source).as_posix())
                       and (path / d).relative_to(source).as_posix() not in spec.get('excluded_roots', [])]
            for d in dirs:
                if (path / d).is_symlink():
                    raise UpdateError('发布目录含链接，拒绝跟随')
            for filename in files:
                p = path / filename
                relative = p.relative_to(source).as_posix()
                if not protected(relative) and relative not in spec.get('excluded_roots', []) and p.suffix.lower() in spec['suffixes']:
                    selected.add(relative)
    selected.update(p.relative_to(source).as_posix() for p in source.glob(spec['sql_resources']))
    for name in sorted(selected):
        if protected(name):
            raise UpdateError(f'发布白名单错误地包含受保护文件：{name}')
        regular_file(source / name)
    return sorted(selected), spec


def secret_values(source: Path):
    secrets = set()
    for path in (source / '.env', source / 'client.env', source / 'config.yaml'):
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8', errors='ignore').splitlines():
            match = re.match(r'\s*([\w]+)\s*[=:]\s*(.*)', line)
            if match and re.search(r'password|secret|api_key|token|cookie|dsn', match[1], re.I):
                value = match[2].strip().strip('"').strip("'")
                if len(value) >= 8 and not value.startswith(('#', '${')):
                    secrets.add(value)
                    if '://' in value:
                        from urllib.parse import urlparse, unquote
                        password = urlparse(value).password
                        if password and len(unquote(password)) >= 8:
                            secrets.add(unquote(password))
    return secrets


def scan_secrets(path: Path, secrets):
    if path.suffix in ('.png', '.woff', '.woff2', '.ttf', '.mp3', '.wav'):
        return
    content = path.read_text(encoding='utf-8', errors='ignore')
    if any(value in content for value in secrets) or re.search(
            r'(?:sk-(?:proj-)?[A-Za-z0-9_-]{24,}|AIza[A-Za-z0-9_-]{30,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)', content):
        raise UpdateError(f'发现疑似真实密钥/配置，拒绝发布：{path.name}（值未输出）')


def build(source: Path, output: Path, version: str, *, build_time=None):
    version_tuple(version)
    source, output = source.resolve(), output.resolve()
    names, spec = source_files(source)
    secrets = secret_values(source)
    digests = {name: sha256(source / name) for name in names}
    stamp = build_time or datetime.datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
    build_id = version + '-' + object_hash(digests)[:12]
    outer_name = 'EvaDance-Upgrade-V1-' + version + '-' + build_id.rsplit('-', 1)[-1]
    output.mkdir(parents=True, exist_ok=True)
    destination = output / (outer_name + '.zip')
    if destination.exists():
        raise UpdateError('该固定快照已存在，拒绝覆盖；请使用新版本号或另一个输出目录')
    with tempfile.TemporaryDirectory(prefix='eva-build-') as directory:
        bundle = Path(directory) / outer_name
        package = bundle / 'package'
        package.mkdir(parents=True)
        for name in names:
            src = source / name
            if name not in ('.env.example', 'config.yaml.example'):
                scan_secrets(src, secrets)
            dst = package / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            if sha256(dst) != digests[name] or sha256(src) != digests[name]:
                raise UpdateError('发布过程中来源发生变化，请重新生成快照')
            if name in ('.env.example', 'config.yaml.example'):
                content = dst.read_text(encoding='utf-8')
                sanitized = []
                for line in content.splitlines():
                    match = re.match(r'(\s*[\w]+\s*[=:])\s*(.*)', line)
                    if match and re.search(r'password|secret|api_key|token|cookie|dsn', match[1], re.I):
                        line = match[1] + (' ""' if ':' in match[1] else '')
                    sanitized.append(line)
                dst.write_text('\n'.join(sanitized) + '\n', encoding='utf-8')
                scan_secrets(dst, secrets)

        # Installer resources are retained, but upgraded client launchers delegate to the guarded runtime.
        for name in ('「同事」启动EvaDance.command', '「同事」停止EvaDance.command'):
            action = 'start' if '启动' in name else 'stop'
            (package / name).write_text('''#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B "$ROOT/tools/eva_updater/cli.py" service --target "$ROOT" --service-action ACTION
'''.replace('ACTION', action), encoding='utf-8')
            (package / name).chmod(0o755)
        for name, action in (('client-start.sh', 'start'), ('client-stop.sh', 'stop')):
            wrapper = package / 'scripts/lan' / name
            wrapper.write_text('\n'.join([
                '#!/bin/bash', 'set -euo pipefail',
                'ROOT="$(cd "$(dirname "$0")/../.." && pwd)"',
                'export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"',
                'export PYTHONDONTWRITEBYTECODE=1',
                'exec python3 -B "$ROOT/tools/eva_updater/cli.py" service --target "$ROOT" --service-action ' + action, '']), encoding='utf-8')
            wrapper.chmod(0o755)
        metadata = {'product': 'EvaDance', 'version': version, 'build_id': build_id, 'build_time': stamp,
                    'platform': 'darwin', 'architectures': ['arm64', 'x86_64'],
                    'extension_version': extension_files(package / 'extensions/evadance-video-review'),
                    'minimum_updater_version': UPDATER_VERSION, 'files_manifest': '.eva-updater/installed-files.json'}
        write_json(package / 'version.json', metadata, 0o644)
        write_json(package / 'frontend/public/version.json', metadata, 0o644)
        updater = bundle / 'updater'
        updater.mkdir()
        for p in (source / 'tools/eva_updater').glob('*.py'):
            shutil.copy2(p, updater / p.name)
        for label, action in (('「一键升级EVA」.command', 'upgrade'), ('「检查EVA版本」.command', 'check'),
                              ('「恢复旧版本」.command', 'restore')):
            (bundle / label).write_text(LAUNCHER.replace('ACTION', action), encoding='utf-8')
            (bundle / label).chmod(0o755)
        shutil.copy2(source / 'docs/EVA一键升级系统使用说明.md', bundle / '使用说明.txt')
        (bundle / '插件升级说明.txt').write_text(
            f'随包插件版本 {metadata["extension_version"]}\n'
            '先在 chrome://extensions 确认原扩展 ID 和加载目录；升级时选择原目录。\n'
            '升级后在同一张扩展卡片点击重新加载，核对版本和 ID。不要移除扩展。\n'
            '保持 Chrome 用户资料及 chrome.storage.local，可保留审核去重/历史/下载设置。\n'
            '若加载目录不明，不要将新路径作为另一个扩展加载；先联系管理员。\n', encoding='utf-8')
        files = {}
        for p in sorted(package.rglob('*')):
            if p.is_file():
                name = p.relative_to(package).as_posix()
                files[name] = {'sha256': sha256(p), 'size': p.stat().st_size,
                               'mode': 0o755 if p.stat().st_mode & 0o111 else 0o644,
                               'policy': 'seed' if any(name.startswith(prefix) for prefix in spec['seed_prefixes']) else 'replace'}
        checksums = {p.relative_to(bundle).as_posix(): sha256(p) for p in sorted(bundle.rglob('*')) if p.is_file()}
        write_json(bundle / 'checksums.json', checksums, 0o644)
        ddl_files = {n: info['sha256'] for n, info in files.items()
                     if n.startswith('database/') or n.endswith('.py') and
                     re.search(r'\b(?:CREATE|ALTER|DROP|TRUNCATE)\s+(?:TABLE|DATABASE)\b',
                               (package / n).read_text(encoding='utf-8'), re.I)}
        manifest = dict(metadata, format=1, files=files, checksums_sha256=sha256(bundle / 'checksums.json'),
                        source_snapshot_sha256=object_hash(digests), database={
                            'mode': 'administrator_validated_no_ddl', 'requires_isolated_validation': True, 'approval_format': 2,
                            'startup_receipt_format': 1,
                            'ddl_source_files': ddl_files, 'schema_contract_sha256': object_hash(ddl_files)},
                        trust={'offline': 'Verify ZIP SHA-256 through an independent administrator channel.',
                               'lan': 'Require signed index verified against a separately pinned publisher key before prepare_update(origin="lan", expected_sha256=...).'})
        write_json(bundle / 'manifest.json', manifest, 0o644)
        for p in bundle.rglob('*'):
            if p.is_file():
                scan_secrets(p, secrets)
        temp_zip = output / ('.' + outer_name + '.tmp')
        try:
            with zipfile.ZipFile(temp_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for p in sorted(bundle.rglob('*')):
                    if p.is_file():
                        archive.write(p, outer_name + '/' + p.relative_to(bundle).as_posix())
            release = prepare_update(temp_zip, expected_sha256=sha256(temp_zip))
            try:
                result = {'path': str(destination), 'sha256': sha256(temp_zip), 'version': version,
                          'build_id': build_id, 'files': len(files), 'extension_version': metadata['extension_version'],
                          'release_fingerprint': release.fingerprint}
            finally:
                release.close()
            os.replace(temp_zip, destination)
        finally:
            if temp_zip.exists():
                temp_zip.unlink()
    write_json(output / (outer_name + '.receipt.json'), result, 0o644)
    (output / (outer_name + '.sha256')).write_text(result['sha256'] + '  ' + destination.name + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description='从当前工作目录生成固定 EVA 客户端发布快照；不操作 Git')
    parser.add_argument('--version', required=True)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        result = build(args.source, args.output or args.source / 'dist/releases', args.version)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except UpdateError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
