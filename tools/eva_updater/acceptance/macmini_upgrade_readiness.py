"""Read-only gate for updating a legacy EVA Mac mini to the single-owner XMP stack.

Never initializes a schema, alters production state or prints credentials.
A passing preflight is necessary but not sufficient: backup restore, staged
service switch and human acceptance remain mandatory.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
from pathlib import Path
from typing import Mapping


def assess_environment(env: Mapping[str, str], hostname: str, *, data_exists=None) -> list[str]:
    issues: list[str] = []
    if env.get("XMP_SERVICE_MODE", "").strip().lower() != "broker":
        issues.append("XMP_SERVICE_MODE must be broker on the designated central host")
    if env.get("EVA_XMP_CENTRAL_SYNC_OWNER", "").strip().lower() not in ("1", "true", "yes"):
        issues.append("EVA_XMP_CENTRAL_SYNC_OWNER must be enabled for the central EVA API")
    if env.get("XMP_SYNC_SCHEDULE_ENABLED", "").strip() != "1":
        issues.append("XMP_SYNC_SCHEDULE_ENABLED must equal 1 to preserve 07:00 cron")
    if not env.get("XMP_SERVICE_NODE_ID", "").strip():
        issues.append("XMP_SERVICE_NODE_ID must name the designated host")
    if not hostname:
        issues.append("cannot resolve machine hostname")
    writer = env.get("XMP_SYNC_MYSQL_USER", "").strip()
    if not writer or not env.get("XMP_SYNC_MYSQL_PASSWORD"):
        issues.append("dedicated XMP writer credentials required")
    if writer and writer == env.get("MYSQL_USER", "").strip():
        issues.append("dedicated XMP writer must differ from the normal EVA database account")
    path = env.get("XMP_BROKER_DATA_DIR", "").strip()
    if not path or not Path(path).expanduser().is_absolute():
        issues.append("XMP_BROKER_DATA_DIR must be a stable absolute path")
    elif data_exists is not None and not data_exists(Path(path).expanduser()):
        issues.append("configured XMP_BROKER_DATA_DIR does not exist on this host")
    return issues


def inspect_database(env: Mapping[str, str]) -> list[str]:
    from backend.db import connect
    from backend.plugins.tools_xmp_creative import broker_policy, sync_lease
    issues: list[str] = []
    # All statements are SELECT; never create, migrate, change schedule or acquire lease.
    try:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT schedule_enabled,schedule_cron,folder_type FROM xc_settings WHERE id=1")
                row = cursor.fetchone()
                if not row or int(row["schedule_enabled"]) != 1 or str(row["schedule_cron"]).strip() != "0 7 * * *":
                    issues.append("xc_settings does not retain enabled 07:00 schedule")
                if row and int(row["folder_type"]) != 2:
                    issues.append("XMP scope is not the enterprise material catalog")
                cursor.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()")
                tables = {r["table_name"] for r in cursor.fetchall()}
                for needed in ("xc_jobs", "xc_material_catalog", "vr_jobs"):
                    if needed not in tables:
                        issues.append(f"required existing production table absent: {needed}")
                cursor.execute("SELECT trigger_name FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND trigger_name IN ('eva_xmp_job_insert_gate','eva_xmp_job_update_gate')")
                triggers = {r["trigger_name"] for r in cursor.fetchall()}
                for needed in ("eva_xmp_job_insert_gate", "eva_xmp_job_update_gate"):
                    if needed not in triggers:
                        issues.append(f"XMP legacy writer gate not installed: {needed}")
                if env.get("EVA_SHARED_XMP_REVIEW_REGISTRY", "").lower() in ("1", "true", "yes"):
                    if "vr_xmp_review_registry" not in tables:
                        issues.append("shared review feature enabled without additive registry migration 029")
    except Exception as exc:
        issues.append(f"production read-only schema probe failed ({type(exc).__name__})")

    try:
        owner = sync_lease.controller().check_owner(broker_policy.node(), broker_policy.host())
        if not owner.get("enabled") or int(owner.get("gate_revision") or 0) != 1:
            issues.append("single-owner control row is disabled or gate revision unapproved")
    except Exception as exc:
        issues.append(f"single-owner control and writer lease not ready ({type(exc).__name__})")
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-only", action="store_true", help="check configuration without any database connections")
    args = parser.parse_args()
    from project_env import load_dotenv
    load_dotenv()
    env = dict(os.environ)
    issues = assess_environment(env, socket.gethostname().lower().rstrip("."), data_exists=lambda p: p.is_dir())
    if not issues and not args.env_only:
        issues.extend(inspect_database(env))
    result = {
        "safe_to_direct_pull": False,
        "configuration_preflight": "BLOCKED" if issues else "PASS",
        "blockers": issues,
        "manual_acceptance_required": [
            "verified restorable production MySQL and files backup",
            "drain old XMP workers and apply lease/gate migrations in approved maintenance window",
            "verify isolated broker client access, ownership, 07:00 job registration and rollback",
            "confirm no duplicate paid video review and validate XMP catalog reconciliation",
        ],
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
