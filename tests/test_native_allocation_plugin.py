from __future__ import annotations

import unittest

from backend.plugins.automation_native_allocation.manifest import build_manifest
from backend.plugins.automation_native_allocation.routes import native_allocation_meta
from backend.plugins.registry import collect_modules


class NativeAllocationPluginTest(unittest.TestCase):
    def test_manifest_and_meta_are_discoverable(self) -> None:
        manifest = build_manifest()
        self.assertEqual(manifest.id, "automation_native_allocation")
        self.assertEqual(manifest.modules[0]["route_path"], "/automation/native-allocation")
        self.assertIn("native-allocation", [item["code"] for item in collect_modules()])

        meta = native_allocation_meta()
        self.assertEqual(meta["mode"], "dry-run")
        self.assertFalse(meta["write_enabled"])
        self.assertEqual(meta["snapshot_date"], "2026-08-14")
        names = [t["name"] for t in (manifest.agent_tools or [])]
        self.assertIn("native_allocation.meta", names)
        self.assertIn("native_allocation.dry_run", names)


if __name__ == "__main__":
    unittest.main()
