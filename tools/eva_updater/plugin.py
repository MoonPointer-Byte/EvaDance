from __future__ import annotations

from pathlib import Path

from .common import UpdateError, read_json, safe_path, sha256


def choose_extension(root: Path, release, *, explicit=None, confirmed=False):
    standard_manifest = root / 'extensions/evadance-video-review/manifest.json'
    if standard_manifest.is_file():
        existing = read_json(standard_manifest)
        incoming = read_json(release.package / 'extensions/evadance-video-review/manifest.json')
        if existing.get('key') != incoming.get('key'):
            raise UpdateError('原项目内插件 manifest key 不同；为保护扩展 ID 拒绝覆盖，请管理员提供兼容身份的发布包')
    recorded = root / '.eva-updater/extension.json'
    selected = Path(explicit).expanduser() if explicit else None
    if selected is None and recorded.is_file():
        data = read_json(recorded)
        if data.get('confirmed_loading_path'):
            candidate = Path(data['path'])
            if candidate.is_dir() and not candidate.is_symlink():
                selected = candidate
    if selected is None:
        return {'path': None, 'status': 'manual_reload_required', 'needs_update': False, 'version': release.manifest['extension_version']}
    # The actual Chrome loading path must be confirmed; never guess from the EVA folder.
    if explicit and not confirmed:
        raise UpdateError('需在 chrome://extensions 确认原加载路径后，才能安全更新插件原目录')
    if selected.is_symlink() or not selected.is_dir():
        raise UpdateError('旧插件目录不存在或为链接，无法安全更新')
    old = read_json(selected / 'manifest.json')
    new = read_json(release.package / 'extensions/evadance-video-review/manifest.json')
    if 'EvaDance' not in old.get('name', '') or old.get('manifest_version') != 3:
        raise UpdateError('所选目录不是 EVA 原插件')
    if old.get('key') != new.get('key'):
        raise UpdateError('插件 manifest key 变化可能改变扩展 ID，拒绝自动更新')
    selected = selected.resolve()
    migration=root/'.eva-updater/git-migration.json'
    if migration.is_file() and selected.is_relative_to(Path(read_json(migration)['source']).resolve()):
        raise UpdateError('插件仍加载自原Git仓库；不能修改该原仓库或迁移加载路径，请管理员制定保持扩展ID的独立方案')
    if selected == release.root or selected.is_relative_to(release.root):
        raise UpdateError('不能将升级包目录作为旧插件加载路径')
    if selected.is_relative_to(root.resolve()) and selected != root.resolve() / 'extensions/evadance-video-review':
        raise UpdateError('项目内非标准插件目录需先由管理员确认；避免覆盖程序/数据目录')
    for name in release.manifest['files']:
        prefix = 'extensions/evadance-video-review/'
        if name.startswith(prefix):
            safe_path(selected, name[len(prefix):])
    needs_update = False
    for name, record in release.manifest['files'].items():
        prefix = 'extensions/evadance-video-review/'
        if name.startswith(prefix):
            path = safe_path(selected, name[len(prefix):])
            needs_update = needs_update or not path.is_file() or sha256(path) != record['sha256']
    return {'path': str(selected), 'status': 'reload_same_extension', 'needs_update': needs_update,
            'previous_version': old['version'], 'version': new['version']}


def chrome_hints(home=None):
    """Optional read-only hint list. No Chrome preference edits or storage access."""
    home = Path(home or Path.home())
    base = home / 'Library/Application Support/Google/Chrome'
    hints = []
    for profile in [base / 'Default', *sorted(base.glob('Profile *'))]:
        path = profile / 'Preferences'
        if not path.is_file():
            continue
        try:
            settings = read_json(path).get('extensions', {}).get('settings', {})
            for extension_id, info in settings.items():
                m = info.get('manifest', {})
                if 'EvaDance' in m.get('name', '') and info.get('path'):
                    hints.append({'profile': profile.name, 'id': extension_id, 'path': info['path'],
                                  'version': m.get('version'), 'confirmed': False})
        except UpdateError:
            continue
    return hints
