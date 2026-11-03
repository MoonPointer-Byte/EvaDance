from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = Path(__file__).resolve().parent.name

from .common import UpdateError, compatible, read_json
from .database import inspect_database, validate_database
from .discovery import discover, is_install, remember, select_install
from .engine import Engine, install_lock
from .plugin import chrome_hints
from .release import check_update, prepare_update
from .services import Services


def confirm(message):
    print(message, flush=True)
    if sys.platform == 'darwin':
        script = '''on run argv
 display dialog (item 1 of argv) with title "EVA 一键升级助手" buttons {"取消", "继续"} default button "取消" cancel button "取消"
end run'''
        return subprocess.run(['osascript', '-e', script, message], capture_output=True).returncode == 0
    return input('输入 y 继续，其他输入取消：').strip().lower() == 'y'


def folder(prompt='请选择原 EVA 安装目录'):
    if sys.platform == 'darwin':
        script = '''on run argv
 return POSIX path of (choose folder with prompt (item 1 of argv))
end run'''
        result = subprocess.run(['osascript', '-e', script, prompt], capture_output=True, text=True)
        return Path(result.stdout.strip()) if result.returncode == 0 else None
    value = input(prompt + '：').strip()
    return Path(value) if value else None


def choose(candidates):
    print('找到多个 EVA 安装目录，必须选择目标：')
    for index, path in enumerate(candidates, 1):
        print(f'  {index}. {path}')
    try:
        value = int(input('输入序号，0 取消：'))
        return candidates[value - 1] if 1 <= value <= len(candidates) else None
    except ValueError:
        return None


def get_target(args, release=None):
    if args.target:
        result = Path(args.target).expanduser().resolve()
        if not is_install(result):
            raise UpdateError('指定目录不是 EVA 安装根目录')
        return result
    excluded = [release.root] if release else []
    candidates = discover(excluded=excluded)
    target = select_install(candidates, choose, folder)
    remember(target)
    return target


def bundle_source(args):
    if args.bundle:
        return Path(args.bundle).expanduser()
    source = Path(__file__).resolve().parents[2]
    options = sorted((source / 'dist/releases').glob('EvaDance-Upgrade-V1-*.zip'), key=lambda p: p.stat().st_mtime, reverse=True)
    if len(options) == 1:
        return options[0]
    if options:
        selected = choose(options)
        if selected:
            return selected
    raise UpdateError('请先解压管理员发来的升级包，双击其中的入口；开发者可使用 --bundle 指定 ZIP/目录')


def summary(plan, release, target):
    diff = plan['diff']
    print(f'安装目录：{target}\n当前版本：{plan["previous"]["version"]}\n升级版本：{plan["target"]}'
          f'\n插件版本：{release.manifest["extension_version"]}')
    print(f'新增 {len(diff["added"])}；缺失 {len(diff["missing"])}；更新 {len(diff["changed"])}；'
          f'未变化 {len(diff["unchanged"])}；本地修改 {len(diff["modified"])}；保留 {len(diff["preserved"])}')
    print(f'依赖：Python {"需准备" if plan["dependencies"]["python"] else "复用"}，'
          f'npm {"需准备" if plan["dependencies"]["npm"] else "复用"}')
    print('环境配置与本地素材、历史报告：保留；不明旧文件：保留。')
    if plan['legacy']:
        print('Legacy 没有可靠旧哈希，无法区别历史代码与人工修改；全部被替换代码会先备份。')
    if diff['modified']:
        print('本地修改文件：\n' + '\n'.join('  ' + n for n in diff['modified']))


def service(args):
    root = Path(args.target).resolve()
    if (root/'.git').exists():
        raise UpdateError('Git项目只能通过独立迁移入口控制切换；不向原仓库写服务状态或执行旧启动')
    services = Services(root)
    with install_lock(root):
        if args.service_action == 'stop':
            # Read-only global and local task checks before stopping; never call old kill scripts.
            inventory = inspect_database(root, str(root / '.venv/bin/python'))
            if inventory['active_tables']:
                raise UpdateError('检测到当前有审核任务正在运行，请等待完成后停止')
            (root / '.eva-updater/maintenance').touch(mode=0o600)
            try:
                services.precheck()
                services.stop()
            finally:
                (root / '.eva-updater/maintenance').unlink(missing_ok=True)
            print('已安全停止本机 EVA；未操作 MySQL。')
        else:
            from .services import instance_processes
            if instance_processes(root):
                print('此安装已有服务运行；请在浏览器检查 http://127.0.0.1:5173')
                return 0
            active = root / '.eva-updater/active.json'
            if active.is_file() and read_json(active)['phase'] not in ('committed', 'rolled_back'):
                raise UpdateError('升级未完成，请先恢复旧版本')
            services.precheck()
            services.start()
            if (root / 'version.json').is_file():
                try:
                    services.health(None)
                except BaseException:
                    services.stop()
                    raise
            print('EVA 已启动：http://127.0.0.1:5173')
            subprocess.run(['open', 'http://127.0.0.1:5173'], capture_output=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='EVA Dance 一键升级助手 V1')
    parser.add_argument('action', choices=['check', 'upgrade', 'restore', 'service', 'db-template', 'plugin-hints'])
    parser.add_argument('--bundle')
    parser.add_argument('--target')
    parser.add_argument('--sha256', help='管理员通过独立可信渠道提供的 ZIP SHA-256')
    parser.add_argument('--yes', action='store_true', help='明确确认；本地修改/降级仍需各自授权')
    parser.add_argument('--allow-local-changes', action='store_true')
    parser.add_argument('--allow-downgrade', action='store_true')
    parser.add_argument('--extension-path')
    parser.add_argument('--extension-path-confirmed', action='store_true')
    parser.add_argument('--backup')
    parser.add_argument('--restore-data', action='store_true', help='只在中断恢复时恢复备份数据；常规历史恢复保留当前数据')
    parser.add_argument('--service-action', choices=['start', 'stop'], default='start')
    args = parser.parse_args(argv)
    release = None
    print('================================\nEVA Dance 一键升级助手 V1\n================================', flush=True)
    try:
        if args.action == 'plugin-hints':
            print(json.dumps(chrome_hints(), ensure_ascii=False, indent=2))
            return 0
        if args.action == 'service':
            if not args.target:
                raise UpdateError('安全服务控制需要 --target')
            return service(args)
        release = prepare_update(bundle_source(args), expected_sha256=args.sha256)
        import platform
        compatible(release.manifest, sys.platform, platform.machine())
        target = get_target(args, release)
        if (target / '.git').exists() and args.action in ('check','upgrade','restore'):
            from .git_migration import Migration
            migration=Migration(release,target)
            if args.action=='restore':
                print(json.dumps(migration.restore(),ensure_ascii=False,indent=2));return 0
            plan=migration.plan()
            print('检测到Git旧客户端，将使用独立迁移；原仓库不覆盖。\n原目录：'+plan['source']+'\n新目录：'+plan['destination'])
            print('需要保留的数据/配置：'+', '.join(plan['preserved']))
            print('需要业务审核的本地文件：'+', '.join(plan['local_code']))
            print('迁移材料/审核清单：'+str(migration.control))
            if args.action=='check':return 0
            if not args.yes and not confirm('将保留原Git仓库，使用独立正式目录。\n先核实业务差异、正式证明及共享任务，再安全停止仅此电脑的旧服务并切换。\n失败不自动执行旧初始化脚本。是否继续？'):
                print('已取消；原Git项目和服务未切换。');return 0
            result=migration.run(confirmed=True)
            print(json.dumps(result,ensure_ascii=False,indent=2));return 0
        engine = Engine(release, target)
        if args.action == 'db-template':
            plan = engine.dependencies()
            from .dependencies import probe_python
            inventory = inspect_database(target, probe_python(target, plan))
            template = {'release_fingerprint': release.fingerprint,
                        'schema_sha256': inventory['schema_sha256'], 'isolated_test_passed': False,
                        'administrator': '', 'administrator_confirmed': False, 'evidence': '',
                        'evidence_sha256': '', 'issued_at': '', 'expires_at': '',
                        'notes': '只读生成模板，不代表兼容性测试已通过；需真实 MySQL 测试、生产结构一致性证据和管理员确认'}
            print(json.dumps(template, ensure_ascii=False, indent=2))
            return 0
        if args.action == 'restore':
            paths = sorted((target / '.eva-updater/backups').glob('*/transaction.json'), reverse=True)
            backup = Path(args.backup) if args.backup else (choose([p.parent for p in paths]) if len(paths) > 1
                                                          else paths[0].parent if paths else None)
            if not backup:
                raise UpdateError('没有找到恢复点')
            interrupted = read_json(backup / 'transaction.json')['phase'] not in ('committed', 'rolled_back')
            if not args.yes and not confirm(f'恢复点：{backup}\n将恢复旧程序。共享 MySQL 不会回滚。\n继续恢复？'):
                print('已取消。'); return 0
            result = engine.recover(backup, restore_data=args.restore_data or interrupted)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print('旧版文件已恢复。请验证页面；这不代表共享数据库已回滚。')
            return 0
        plan = engine.plan(extension_path=args.extension_path, extension_confirmed=args.extension_path_confirmed)
        summary(plan, release, target)
        if args.action == 'check':
            print(f'发布指纹：{release.fingerprint}\n管理员兼容性门槛：未提供有效记录时，升级会被拦截。')
            return 0
        engine.precheck(plan)
        if (plan['legacy'] or plan['diff']['modified']) and not args.allow_local_changes:
            if args.yes or not confirm('旧程序存在本地修改，或没有可靠历史哈希。\n将先备份所有被替换代码，再更新。是否同意？'):
                raise UpdateError('未授权覆盖本地修改/Legacy 未知程序文件')
            args.allow_local_changes = True
        if plan['downgrade'] and not args.allow_downgrade:
            if args.yes or not confirm('本次是降级。需管理员确认旧程序兼容当前数据库。是否继续？'):
                raise UpdateError('降级已取消')
            args.allow_downgrade = True
        if not args.extension_path and not plan['extension']['path'] and not args.yes:
            if confirm('插件要保持原扩展 ID 与历史记录。\n请先在 chrome://extensions 确认原加载路径。\n是否现在选择该原目录同步升级？取消则仅升级 EVA，插件稍后人工处理。'):
                selected = folder('选择 chrome://extensions 中确认的 EVA 原插件加载目录')
                if selected:
                    plan = engine.plan(extension_path=selected, extension_confirmed=True)
                    engine.precheck(plan)
        if not args.yes and not confirm(f'预检查通过。\n安装：{target}\n{plan["previous"]["version"]} → {plan["target"]}\n'
                                       '将停止此 EVA、建立备份并升级。配置/报告保留。\n是否开始升级？'):
            print('已取消；程序和服务未切换。'); return 0
        result = engine.apply_update(plan, confirmed=True, allow_modified=args.allow_local_changes,
                                     allow_downgrade=args.allow_downgrade)
        if result['status'] == 'noop':
            print(result['message']); return 0
        print(f'EVA 升级成功！\n{result["previous"]} → {result["version"]}\n安装：{result["root"]}\n'
              f'耗时：{result["seconds"]} 秒\n恢复点：{result["backup"]}\n打开：http://127.0.0.1:5173\n'
              f'插件：{result["extension"]["status"]}；在原扩展卡片重新加载并核对版本/ID。')
        subprocess.run(['open', 'http://127.0.0.1:5173'], capture_output=True)
        return 0
    except (UpdateError, KeyboardInterrupt) as exc:
        print(f'未完成升级：{str(exc) if isinstance(exc, UpdateError) else "用户取消"}', file=sys.stderr)
        print('需要恢复时：保留此升级包，双击「恢复旧版本」；详细说明见 使用说明.txt。', file=sys.stderr)
        return 1
    except Exception as exc:
        print(f'未完成操作：{type(exc).__name__}；未记录可能含密码的异常详情。请管理员查看使用说明。', file=sys.stderr)
        return 1
    finally:
        if release:
            release.close()


if __name__ == '__main__':
    raise SystemExit(main())
