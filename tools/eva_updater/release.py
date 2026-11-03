from __future__ import annotations

import shutil
import stat
import tempfile
import unicodedata
import zipfile
from pathlib import Path

from .common import (UpdateError, object_hash, protected, read_json, regular_file,
                     relative_path, safe_path, sha256, version_tuple)

MAX_TOTAL = 512 * 1024 * 1024
MAX_FILES = 12000


def extension_files(root: Path):
    m = read_json(root / 'manifest.json')
    if m.get('manifest_version') != 3 or 'EvaDance' not in m.get('name', ''):
        raise UpdateError('不是 EVA 视频审核扩展')
    required = {'manifest.json', m['background']['service_worker'], m['options_ui']['page']}
    required.update(m.get('icons', {}).values())
    for entry in m.get('content_scripts', []):
        required.update(entry.get('js', [])); required.update(entry.get('css', []))
    for entry in m.get('web_accessible_resources', []):
        required.update(p for p in entry['resources'] if '*' not in p)
    # These modules are loaded dynamically/importScripts and were untracked in the source checkout.
    required.update({'panel.html', 'panel.js', 'panel.css', 'review-cache.js', 'report-body.js',
                     'report-downloads.js', 'report-offscreen.html', 'report-offscreen.js', 'options.js'})
    for name in required:
        regular_file(safe_path(root, name))
    return m['version']


class Release:
    def __init__(self, root: Path, temporary=None):
        self.root = root.resolve()
        self.temporary = temporary
        self.manifest = read_json(self.root / 'manifest.json')
        self.checksums = read_json(self.root / 'checksums.json')
        self.verify()

    @property
    def package(self):
        return self.root / 'package'

    @property
    def fingerprint(self):
        return object_hash(self.manifest)

    def verify(self):
        m = self.manifest
        if m.get('product') != 'EvaDance' or m.get('format') != 1:
            raise UpdateError('发布包格式不受支持')
        version_tuple(m['version'])
        if m.get('checksums_sha256') != sha256(self.root / 'checksums.json'):
            raise UpdateError('发布包校验清单损坏')
        if self.checksums.get('manifest.json'):
            raise UpdateError('发布清单不允许循环校验')
        actual = set()
        total = 0
        for path in self.root.rglob('*'):
            if path.is_symlink():
                raise UpdateError('发布包不允许符号链接')
            if path.is_file():
                actual.add(path.relative_to(self.root).as_posix())
                total += path.stat().st_size
        if total > MAX_TOTAL or len(actual) > MAX_FILES:
            raise UpdateError('发布包超过安全大小限制')
        if actual != set(self.checksums) | {'checksums.json', 'manifest.json'}:
            raise UpdateError('发布包含未登记文件或缺少文件')
        for name, digest in self.checksums.items():
            path = safe_path(self.root, name)
            regular_file(path)
            if sha256(path) != digest:
                raise UpdateError(f'发布文件 SHA-256 校验失败：{name}')
        records = m.get('files', {})
        if not records or not {'backend/main.py', 'requirements.txt', 'frontend/package.json'} <= set(records):
            raise UpdateError('发布包缺少平台核心文件')
        if set('package/' + name for name in records) != {n for n in self.checksums if n.startswith('package/')}:
            raise UpdateError('平台文件清单与发布内容不一致')
        for name, info in records.items():
            relative_path(name)
            if protected(name) or info['sha256'] != self.checksums['package/' + name]:
                raise UpdateError(f'发布包试图覆盖受保护内容：{name}')
            if info.get('mode') not in (0o644, 0o755):
                raise UpdateError('发布文件权限不安全')
            if info.get('policy', 'replace') not in ('replace', 'seed'):
                raise UpdateError('未知文件保护策略')
        if read_json(self.package / 'version.json')['build_id'] != m['build_id']:
            raise UpdateError('平台版本记录与发布包不一致')
        if extension_files(self.package / 'extensions/evadance-video-review') != m['extension_version']:
            raise UpdateError('插件版本记录不一致')

    def close(self):
        if self.temporary:
            self.temporary.cleanup()


def prepare_update(source: Path, *, expected_sha256=None, origin='local') -> Release:
    source = Path(source)
    if origin != 'local' and not expected_sha256:
        raise UpdateError('局域网包必须提供由可信渠道/签名索引验证的 SHA-256')
    if source.is_dir():
        if origin != 'local':
            raise UpdateError('远程来源必须是已验证的 ZIP')
        return Release(source)
    if expected_sha256 and sha256(source) != expected_sha256:
        raise UpdateError('ZIP 的可信 SHA-256 不匹配')
    temp = tempfile.TemporaryDirectory(prefix='eva-release-')
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
                raise UpdateError('ZIP 超过安全大小限制')
            seen = set()
            for item in infos:
                name = item.filename.rstrip('/')
                relative_path(name)
                normalized = unicodedata.normalize('NFC', name).casefold()
                if normalized in seen:
                    raise UpdateError('ZIP 含重复或大小写冲突路径')
                seen.add(normalized)
                kind = stat.S_IFMT(item.external_attr >> 16)
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or item.flag_bits & 1:
                    raise UpdateError('ZIP 含非法链接/特殊文件/加密文件')
                dest = safe_path(Path(temp.name), name)
                if item.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as src, dest.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
                    os_mode = (item.external_attr >> 16) & 0o111
                    dest.chmod(0o755 if os_mode else 0o644)
        roots = list(Path(temp.name).iterdir())
        if len(roots) != 1 or not roots[0].is_dir():
            raise UpdateError('ZIP 必须仅包含一个发布目录')
        return Release(roots[0], temp)
    except (OSError, ValueError, zipfile.BadZipFile, KeyError) as exc:
        temp.cleanup()
        raise UpdateError('发布包损坏或格式错误') from exc
    except BaseException:
        temp.cleanup()
        raise


def installed_version(root: Path):
    path = root / 'version.json'
    if not path.is_file():
        return {'version': 'Legacy', 'build_id': None}
    try:
        info = read_json(path)
    except UpdateError:
        return {'version': 'Legacy', 'build_id': None, 'version_record_error': 'corrupt'}
    if info.get('product') != 'EvaDance':
        raise UpdateError('安装版本记录不是 EvaDance')
    version_tuple(info['version'])
    return info


def check_update(release: Release, root: Path):
    previous = installed_version(root)
    baseline_path = root / '.eva-updater/installed-files.json'
    baseline = read_json(baseline_path) if baseline_path.is_file() else {}
    result = {key: [] for key in ('added', 'missing', 'changed', 'unchanged', 'modified', 'preserved', 'obsolete')}
    for name, record in release.manifest['files'].items():
        path = safe_path(root, name)
        old = baseline.get(name)
        if record.get('policy') == 'seed' and path.exists():
            result['preserved'].append(name)
            continue
        if path.exists() and not path.is_file():
            raise UpdateError(f'程序文件被目录占用：{name}')
        digest = sha256(path) if path.is_file() else None
        if digest == record['sha256']:
            result['unchanged'].append(name)
        elif digest is None:
            result['missing' if old else 'added'].append(name)
        else:
            result['changed'].append(name)
        if digest and old and digest != old['sha256']:
            result['modified'].append(name)
    # Unknown/obsolete files are reported, never deleted.
    result['obsolete'] = sorted(set(baseline) - set(release.manifest['files']))
    return {'previous': previous, 'target': release.manifest['version'], 'diff': result,
            'legacy': previous['version'] == 'Legacy',
            'downgrade': previous['version'] != 'Legacy' and
                         version_tuple(previous['version']) > version_tuple(release.manifest['version'])}
