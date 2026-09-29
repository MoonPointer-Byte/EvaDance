from backend.plugins.registry import PluginManifest


def build_manifest() -> PluginManifest:
    # Kept as an inert compatibility package so old imports do not break.
    # The complete stable workbench now lives in the first-class drama_platform plugin.
    return PluginManifest(id="tools_drama_workbench")
