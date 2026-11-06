"""Install a vetted XMP Broker endpoint into a colleague's local .env.

The bundle profile contains only a HTTPS origin and a public CA certificate.
Never distribute a shared database password, API token, server key, or session.
Fail closed: do not edit .env until DNS, CA integrity, verified TLS and the
authoritative service=xmp-broker/ready=true health check have all passed.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from .broker_https_readiness import assess_client, probe_https

PROFILE_NAME = "broker-profile.json"
SETTING_NAMES = (
    "XMP_SERVICE_MODE", "EVA_XMP_CENTRAL_SYNC_OWNER",
    "EVA_XMP_LEGACY_SINGLE_OWNER", "XMP_SYNC_SCHEDULE_ENABLED",
    "XMP_CENTRAL_SYNC_BASE_URL", "XMP_METADATA_BROKER_URL",
    "XMP_BROKER_CA_FILE",
)


def _valid_url(url: str) -> str:
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or not u.port or u.username or u.password:
        raise ValueError("Broker URL must be a named HTTPS origin with an explicit port")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise ValueError("Broker URL must not contain a path, credentials or parameters")
    try:
        ipaddress.ip_address(u.hostname)
    except ValueError:
        pass
    else:
        raise ValueError("Production Broker requires a stable DNS name, not an IP address")
    if not re.fullmatch(r"[a-zA-Z0-9.-]{1,253}", u.hostname) or "." not in u.hostname:
        raise ValueError("Broker DNS hostname is invalid")
    return url.rstrip("/")


def prepare(root: Path, *, check=probe_https) -> dict[str, str]:
    root = root.resolve()
    p = root / PROFILE_NAME
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or set(doc) != {"broker_url", "ca_cert", "ca_sha256"}:
        raise ValueError("Broker profile has missing or unsupported fields")
    url = _valid_url(doc["broker_url"])
    certname = doc["ca_cert"]
    if not isinstance(certname, str) or not certname.startswith("config/"):
        raise ValueError("Broker CA must live inside config/")
    certpath = (root / certname).resolve()
    if not certpath.is_relative_to(root / "config") or not certpath.is_file():
        raise ValueError("Broker CA certificate is missing or outside the bundle")
    actual = hashlib.sha256(certpath.read_bytes()).hexdigest()
    expected = doc["ca_sha256"]
    if not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected) or actual != expected:
        raise ValueError("Broker CA SHA-256 mismatch")
    env = {
        "XMP_SERVICE_MODE": "client",
        "EVA_XMP_CENTRAL_SYNC_OWNER": "0",
        "EVA_XMP_LEGACY_SINGLE_OWNER": "0",
        "XMP_SYNC_SCHEDULE_ENABLED": "0",
        "XMP_CENTRAL_SYNC_BASE_URL": url,
        "XMP_METADATA_BROKER_URL": url,
        "XMP_BROKER_CA_FILE": str(certpath),
    }
    issues = assess_client(env)
    if issues:
        raise ValueError("; ".join(issues))
    health = check(url, str(certpath))
    if health.get("service") != "xmp-broker" or health.get("ready") is not True:
        raise ValueError("Broker HTTPS endpoint is not ready")
    return env


def install(root: Path, *, check=probe_https) -> dict[str, str]:
    settings = prepare(root, check=check)
    target = root / ".env"
    if not target.is_file():
        raise ValueError("Client .env must be created before the Broker is configured")
    original = target.read_text(encoding="utf-8")
    preserved = []
    for line in original.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in SETTING_NAMES and not line.lstrip().startswith("#"):
            continue
        preserved.append(line)
    preserved.extend(f"{key}={json.dumps(value)}" for key, value in settings.items())
    new_data = "\n".join(preserved) + "\n"
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, prefix=".broker-env-",
        delete=False
    ) as stream:
        pending = Path(stream.name)
        stream.write(new_data)
    try:
        os.chmod(pending, 0o600)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    try:
        settings = prepare(args.root) if args.verify_only else install(args.root)
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"XMP Broker 配置阻断：{exc}")
        return 2
    print("XMP Broker HTTPS 校验通过：", settings["XMP_CENTRAL_SYNC_BASE_URL"])
    print("已配置双地址与 CA；不会在同事电脑启动中央同步调度")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
