"""Read-only EVA client -> XMP Broker HTTPS readiness gate.

No session cookies, credentials, paid API requests, DDL, or production writes.
The authoritative /api/health/live response must say service=xmp-broker, ready=true.
A trusted hostname (not a DHCP address) and default/explicit CA verification are required.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import ssl
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPSHandler, ProxyHandler


def assess_client(env: dict[str, str], *, resolver=socket.getaddrinfo,
                  cert_exists=lambda p: p.is_file()) -> list[str]:
    issues: list[str] = []
    if env.get("XMP_SERVICE_MODE", "").strip().lower() != "client":
        issues.append("EVA main backend must be XMP_SERVICE_MODE=client, not broker")
    if env.get("EVA_XMP_CENTRAL_SYNC_OWNER", "").strip().lower() in ("1", "true", "yes"):
        issues.append("EVA main backend cannot be a central sync owner")
    lookup = env.get("XMP_METADATA_BROKER_URL", "").strip().rstrip("/")
    manual = env.get("XMP_CENTRAL_SYNC_BASE_URL", "").strip().rstrip("/")
    if not lookup or lookup != manual:
        issues.append("material lookup and manual sync must point to the same trusted Broker")
    for label, raw in (("metadata", lookup), ("manual", manual)):
        try:
            u = urlsplit(raw)
            if (u.scheme != "https" or not u.hostname or not u.port or u.username
                    or u.password or u.query or u.fragment or u.path not in ("", "/")):
                issues.append(f"{label} URL must be an HTTPS origin with explicit port, no credentials or path")
                continue
            try:
                ipaddress.ip_address(u.hostname)
            except ValueError:
                pass
            else:
                issues.append(f"{label} URL uses numeric IP; obtain stable internal DNS before production")
                continue
            try:
                resolver(u.hostname, u.port, type=socket.SOCK_STREAM)
            except (OSError, ValueError):
                issues.append(f"{label} Broker hostname does not resolve on this client")
        except (ValueError, TypeError):
            issues.append(f"{label} Broker URL is malformed")
    ca = env.get("XMP_BROKER_CA_FILE", "").strip()
    if ca and (not Path(ca).expanduser().is_absolute() or not cert_exists(Path(ca).expanduser())):
        issues.append("XMP_BROKER_CA_FILE must be an existing absolute CA certificate file")
    return list(dict.fromkeys(issues))


def probe_https(base: str, cafile: str = "") -> dict:
    context = ssl.create_default_context(cafile=cafile or None)
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    request = Request(base.rstrip("/") + "/api/health/live",
                      headers={"Accept": "application/json"}, method="GET")
    with opener.open(request, timeout=7) as response:
        if response.status != 200:
            raise RuntimeError("Broker returned non-200 health")
        raw = response.read(4096)
    reply = json.loads(raw)
    if (not isinstance(reply, dict) or reply.get("service") != "xmp-broker"
            or reply.get("ready") is not True):
        raise RuntimeError("TLS endpoint is not an approved ready XMP Broker")
    return {"tls_verified": True, "service": "xmp-broker", "ready": True}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--env-only", action="store_true", help="no HTTPS request")
    args = p.parse_args()
    from project_env import load_dotenv
    load_dotenv()
    env = dict(os.environ)
    issues = assess_client(env)
    verified = False
    if not issues and not args.env_only:
        try:
            probe_https(env["XMP_METADATA_BROKER_URL"], env.get("XMP_BROKER_CA_FILE", ""))
            verified = True
        except Exception as exc:
            issues.append(f"verified HTTPS /api/health/live probe failed ({type(exc).__name__})")
    if args.env_only and not issues:
        issues.append("TLS probe was skipped: cannot approve production client route")
    result = {
        "client_broker_tls_readiness": "BLOCKED" if issues else "PASS",
        "verified_broker_ready": verified,
        "blockers": issues,
        "never_safe_to_direct_git_pull": True,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
