#!/bin/bash
# Dedicated central host only. Run after the company's existing XMP sync task.
# OFF by default. Enable explicitly on the verified authoritative sync host.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "XMP catalog import: missing central host venv" >&2
  exit 3
fi
if [ ! -d "$ROOT/data/tools/xmp-creative" ]; then
  echo "XMP catalog import: source snapshots directory missing" >&2
  exit 3
fi
if [ "${XMP_CATALOG_IMPORT_ENABLED:-0}" != "1" ]; then
  echo "XMP catalog import disabled; requires explicit XMP_CATALOG_IMPORT_ENABLED=1"
  exit 0
fi
exec "$ROOT/.venv/bin/python" "$ROOT/scripts/xmp-catalog-import.py" \
  --source-root "$ROOT/data/tools/xmp-creative" \
  --apply --confirm-host "$(hostname)"
