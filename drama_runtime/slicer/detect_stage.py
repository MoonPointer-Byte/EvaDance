from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from slicer.breakpoint_detector import BreakpointDetector
from slicer.detection_utils import load_episode_subtitles
from slicer.hook_detector import HookDetector
from slicer.models import BreakpointCandidate, HookCandidate


@dataclass
class DetectStageResult:
    hooks: list[HookCandidate]
    breakpoints: list[BreakpointCandidate]
    output_dir: Path


def run_detect_stage(
    *,
    subtitle_dir: Path,
    output_dir: Path,
    hook_rules_path: Path,
    breakpoint_rules_path: Path,
    pause_check: Callable[[], None] | None = None,
) -> DetectStageResult:
    if pause_check:
        pause_check()
    subtitles = load_episode_subtitles(subtitle_dir)
    hook_detector = HookDetector(hook_rules_path)
    breakpoint_detector = BreakpointDetector(breakpoint_rules_path)
    hooks: list[HookCandidate] = []
    breakpoints: list[BreakpointCandidate] = []
    for episode_subtitle in subtitles:
        if pause_check:
            pause_check()
        hooks.extend(hook_detector.detect_episode(episode_subtitle))
        breakpoints.extend(breakpoint_detector.detect_episode(episode_subtitle))
        if pause_check:
            pause_check()

    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "hook_candidates.json", [item.model_dump() for item in hooks])
    _write_json(output_dir / "breakpoint_candidates.json", [item.model_dump() for item in breakpoints])
    _write_summary(output_dir / "detect_summary.md", hooks, breakpoints)
    return DetectStageResult(hooks=hooks, breakpoints=breakpoints, output_dir=output_dir)


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_summary(path: Path, hooks: list[HookCandidate], breakpoints: list[BreakpointCandidate]) -> None:
    lines = [
        "# Detect Stage Summary",
        "",
        f"- Hook candidates: {len(hooks)}",
        f"- Breakpoint candidates: {len(breakpoints)}",
        "",
        "## Top Hooks",
        "",
        "| Star | Episode | Time | Pattern | Text | Risk |",
        "|---:|---:|---:|---|---|---|",
    ]
    for item in sorted(hooks, key=lambda hook: (-hook.star, hook.episode, hook.time_ms))[:30]:
        lines.append(
            f"| {item.star} | {item.episode:02d} | {item.time_ms / 1000:.2f}s | "
            f"{item.pattern} | {item.hook_text} | {', '.join(item.risk_flags)} |"
        )
    lines.extend(
        [
            "",
            "## Top Breakpoints",
            "",
            "| Star | Episode | Time | Pattern | Text | Risk |",
            "|---:|---:|---:|---|---|---|",
        ]
    )
    for item in sorted(breakpoints, key=lambda bp: (-bp.star, bp.episode, bp.time_ms))[:30]:
        lines.append(
            f"| {item.star} | {item.episode:02d} | {item.time_ms / 1000:.2f}s | "
            f"{item.pattern} | {item.breakpoint_text} | {', '.join(item.risk_flags)} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
