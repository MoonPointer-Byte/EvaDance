"""A local installation simulation with the actual candidate ZIP and legacy code.

Database/dependency/service decisions are explicitly simulated; no real app acceptance claim.
"""
from __future__ import annotations
import argparse
import json
import shutil
import tempfile
import socket
from pathlib import Path
from ..common import UpdateError, sha256, write_json, read_json
from ..release import prepare_update
from ..discovery import discover
from ..tests.test_updater import MockEngine, FakeServices, HTTPServices, legacy


def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); return s.getsockname()[1]


def run(bundle, digest, old, work):
    work = work.resolve()
    if work.exists(): raise UpdateError('模拟试点必须使用新的目录')
    work.mkdir(parents=True, mode=0o700)
    release = prepare_update(bundle, expected_sha256=digest)
    root = legacy(work / 'home/Desktop/同事 EVA 历史目录')
    # Copy only whitelisted code, never legacy .env/data/config or Git state.
    for name in release.manifest['files']:
        source = old / name
        if source.is_file() and not source.is_symlink():
            target = root / name; target.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(source, target)
    protected = ['.env', 'client.env', 'config.yaml', 'data/tools/video-review/reports/old.xlsx',
                 'data/tools/video-review/uploads/片 段.mp4']
    before = {name: sha256(root / name) for name in protected}
    code_before = sha256(root / 'backend/main.py')
    services = HTTPServices(root, backend_port=port(), frontend_port=port())
    result = {'real_mysql': False, 'real_business_acceptance': False, 'environment': 'isolated local simulation',
              'mocked': ['MySQL preflight', 'dependency installation', 'business HTTP responses'],
              'release_fingerprint': release.fingerprint, 'checks': {}}
    if release.manifest.get('database', {}).get('startup_receipt_format') == 1:
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        evidence = dict(fixture='SIMULATION ONLY - not production proof', real_mysql=True,
                        acceptance_passed=True, production_schema_match=True,
                        release_fingerprint=release.fingerprint, schema_sha256='isolated-mock',
                        production_schema_sha256='isolated-mock')
        path = root / '.eva-updater/simulation-evidence.json'
        write_json(path, evidence)
        write_json(root / '.eva-updater/db-validation.json',
                   dict(fixture='SIMULATION ONLY', release_fingerprint=release.fingerprint,
                        schema_sha256='isolated-mock', isolated_test_passed=True,
                        administrator='SIMULATION ONLY', administrator_confirmed=True,
                        evidence='.eva-updater/simulation-evidence.json', evidence_sha256=sha256(path),
                        issued_at=(now-timedelta(minutes=1)).isoformat(),
                        expires_at=(now+timedelta(days=7)).isoformat()))
        result['mocked'].append('synthetic approval fixture inside TEST directory only')
    try:
        result['checks']['discover_legacy'] = root in discover(work / 'home')
        engine = MockEngine(release, root, services)
        plan = engine.plan(); result['checks']['legacy_detected'] = plan['legacy']
        upgrade = engine.apply_update(plan, confirmed=True, allow_modified=True)
        result['checks']['upgrade_and_http_health'] = upgrade['status'] == 'success' and upgrade['health']['ready']
        result['checks']['protected_data_unchanged'] = all(sha256(root / name) == value for name, value in before.items())
        result['checks']['plugin_1_13_0'] = read_json(root / 'extensions/evadance-video-review/manifest.json')['version'] == '1.13.0'
        identity = read_json(root / '.eva-updater/installed-release.json')
        result['checks']['installed_release_identity'] = identity['release_fingerprint'] == release.fingerprint
        services.stop()
        engine.rollback_update(stop_services=False)
        result['checks']['restore_legacy_code'] = sha256(root / 'backend/main.py') == code_before and not (root / 'version.json').exists()
        result['checks']['restore_protected_data'] = all(sha256(root / name) == value for name, value in before.items())
        failure = MockEngine(release, root, FakeServices(root, health_ok=False))
        try:
            failure.apply_update(failure.plan(), confirmed=True, allow_modified=True)
            result['checks']['failed_health_automatic_rollback'] = False
        except UpdateError:
            result['checks']['failed_health_automatic_rollback'] = (sha256(root / 'backend/main.py') == code_before
                                                                   and not (root / 'version.json').exists())
        result['simulation_passed'] = all(result['checks'].values())
    finally:
        for child in services.children:
            if child.poll() is None: child.terminate(); child.wait(timeout=10)
        release.close()
        write_json(work / 'simulation.json', result, 0o644)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--legacy', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.bundle.resolve(), args.sha256, args.legacy.resolve(), args.work), ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
