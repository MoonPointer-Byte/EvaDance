from __future__ import annotations

import os
from pathlib import Path

from .common import UpdateError, read_json, write_json


def state_dir(home=None) -> Path:
    return Path(home or Path.home()) / 'Library/Application Support/EvaDanceUpdater'


def is_install(path: Path) -> bool:
    # Content identity, not directory name. A damaged modern installation may lack main.py.
    if not path.is_dir() or path.is_symlink():
        return False
    structure = (path / 'backend').is_dir() and (path / 'frontend').is_dir() and (path / 'scripts').is_dir()
    if not structure:
        return False
    try:
        version = read_json(path / 'version.json') if (path / 'version.json').is_file() else {}
        if version.get('product') == 'EvaDance':
            return True  # A modern installation can be discovered even with damaged/missing core files.
    except UpdateError:
        pass
    try:
        frontend = read_json(path / 'frontend/package.json')
    except UpdateError:
        return False
    return (frontend.get('name') == 'evadance-frontend'
            and (path / 'backend/main.py').is_file() and (path / 'requirements.txt').is_file())


def remember(path: Path, home=None):
    write_json(state_dir(home) / 'installation.json', {'path': str(path.resolve())})


def discover(home=None, extra_roots=(), max_depth=3, limit=4000, excluded=()):
    home = Path(home or Path.home())
    found = set()
    excluded = [Path(p).resolve() for p in excluded]
    def add(path):
        path = path.resolve()
        if any(path.is_relative_to(p) for p in excluded):
            return
        if is_install(path):
            found.add(path)
    record = state_dir(home) / 'installation.json'
    if record.is_file():
        try:
            add(Path(read_json(record)['path']))
        except (UpdateError, KeyError, TypeError):
            pass
    roots = [home / name for name in ('Desktop', 'Downloads', 'Documents')] + list(extra_roots)
    visited = 0
    for root in roots:
        root = Path(root).expanduser()
        if not root.is_dir() or root.is_symlink():
            continue
        for current, dirs, _ in os.walk(root, followlinks=False):
            visited += 1
            if visited > limit:
                break
            path = Path(current)
            if any(path.resolve().is_relative_to(p) for p in excluded):
                dirs[:] = []
                continue
            if is_install(path):
                add(path)
                dirs[:] = []
                continue
            depth = len(path.relative_to(root).parts)
            dirs[:] = [] if depth >= max_depth else [d for d in dirs if not d.startswith('.')
                         and d not in {'Library', 'node_modules', 'data', 'vendor'}
                         and not (path / d).is_symlink()]
    # Even a remembered valid path cannot hide another common-directory installation.
    return sorted(found, key=str)


def select_install(candidates, choose, folder):
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        selected = choose(candidates)
    else:
        selected = folder()
    if selected is None:
        raise UpdateError('已取消选择安装目录')
    selected = Path(selected).expanduser().resolve()
    if not is_install(selected):
        raise UpdateError('所选目录不符合 EVA 项目特征；请选含 backend/frontend 的项目根目录')
    return selected
