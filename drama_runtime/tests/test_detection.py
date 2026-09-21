from pathlib import Path

from slicer.breakpoint_detector import BreakpointDetector
from slicer.hook_detector import HookDetector
from slicer.models import EpisodeSubtitle, SubtitleLine


def _episode() -> EpisodeSubtitle:
    return EpisodeSubtitle(
        episode=1,
        subtitle_missing=False,
        subtitle_source="asr_ocr_merged",
        lines=[
            SubtitleLine(index=1, start_ms=1000, end_ms=2000, text="You are dead."),
            SubtitleLine(index=2, start_ms=7000, end_ms=8500, text="Drop the gun!"),
            SubtitleLine(index=3, start_ms=9000, end_ms=11000, text="There's a rat in the family!"),
        ],
    )


def test_hook_detector_finds_emotion_and_visual_gap() -> None:
    detector = HookDetector(Path("config/rules/hook_rules.yaml"))
    hooks = detector.detect_episode(_episode())
    assert any(hook.pattern == "emotion" and hook.star == 5 for hook in hooks)
    assert any(hook.pattern == "visual" and hook.needs_visual_confirm for hook in hooks)


def test_breakpoint_detector_uses_dialogue_end_plus_air_gap() -> None:
    detector = BreakpointDetector(Path("config/rules/breakpoint_rules.yaml"))
    breakpoints = detector.detect_episode(_episode())
    bp = next(item for item in breakpoints if item.breakpoint_text == "Drop the gun!")
    assert bp.matched_keywords == ["drop the gun"]
    assert bp.time_ms == 8800


def test_detectors_preserve_keyword_group_strengths(tmp_path: Path) -> None:
    hook_rules = tmp_path / "hook_rules.yaml"
    breakpoint_rules = tmp_path / "breakpoint_rules.yaml"
    hook_rules.write_text(
        """
patterns:
  emotion:
    star: 5
    keywords:
    - top hook
    keyword_groups:
      "2":
      - backup hook
  supernatural:
    star: 5
    keywords: []
  identity:
    star: 4
    keywords: []
  visual:
    star: 4
    silence_gap_ms: 3000
    needs_visual_confirm: true
  suspense:
    star: 3
    keywords: []
strong_tension_keywords: []
weak_tension_keywords: []
""",
        encoding="utf-8",
    )
    breakpoint_rules.write_text(
        """
patterns:
  sudden_action:
    star: 5
    keywords: []
  identity_expose:
    star: 4
    keywords:
    - top break
    keyword_groups:
      "1":
      - backup break
  suspense_reveal:
    star: 3
    keywords: []
  relation_shift:
    star: 2
    keywords: []
false_positive: []
""",
        encoding="utf-8",
    )
    episode = EpisodeSubtitle(
        episode=1,
        subtitle_missing=False,
        subtitle_source="asr_ocr_merged",
        lines=[
            SubtitleLine(index=1, start_ms=1000, end_ms=2000, text="backup hook"),
            SubtitleLine(index=2, start_ms=3000, end_ms=4000, text="backup break"),
        ],
    )

    hooks = HookDetector(hook_rules).detect_episode(episode)
    breakpoints = BreakpointDetector(breakpoint_rules).detect_episode(episode)

    assert hooks[0].star == 2
    assert hooks[0].matched_keywords == ["backup hook"]
    assert breakpoints[0].star == 1
    assert breakpoints[0].matched_keywords == ["backup break"]
