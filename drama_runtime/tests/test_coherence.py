import json
from pathlib import Path

from slicer.coherence import CoherenceSettings, run_coherence_stage
from slicer.models import BreakpointCandidate, EpisodeSubtitle, HookCandidate, SubtitleLine


def _subtitle(episode: int, lines: list[str]) -> EpisodeSubtitle:
    return EpisodeSubtitle(
        episode=episode,
        subtitle_missing=False,
        subtitle_source="asr_ocr_merged",
        lines=[
            SubtitleLine(index=index, start_ms=index * 1000, end_ms=index * 1000 + 500, text=text)
            for index, text in enumerate(lines, start=1)
        ],
    )


def _hook(episode: int, time_ms: int = 1000) -> HookCandidate:
    return HookCandidate(
        id=f"hook_ep{episode:02d}",
        episode=episode,
        time_ms=time_ms,
        pattern="emotion",
        matched_keywords=["betrayal"],
        hook_text="Serafina discovers the betrayal.",
        followup_text="",
        followup_tension="unknown",
        star=5,
        needs_visual_confirm=False,
        risk_flags=[],
    )


def _breakpoint(episode: int, time_ms: int = 5000) -> BreakpointCandidate:
    return BreakpointCandidate(
        id=f"bp_ep{episode:02d}",
        episode=episode,
        time_ms=time_ms,
        pattern="suspense_reveal",
        matched_keywords=["family"],
        breakpoint_text="The family betrayal is revealed.",
        star=4,
        risk_flags=[],
    )


def _write_inputs(tmp_path: Path, episodes: list[EpisodeSubtitle]) -> tuple[Path, Path, Path]:
    subtitle_dir = tmp_path / "subtitles"
    for episode in episodes:
        episode_dir = subtitle_dir / f"ep{episode.episode:02d}"
        episode_dir.mkdir(parents=True)
        (episode_dir / f"ep{episode.episode:02d}.json").write_text(
            episode.model_dump_json(indent=2),
            encoding="utf-8",
        )
    hooks_path = tmp_path / "hooks.json"
    bps_path = tmp_path / "breakpoints.json"
    hooks_path.write_text(json.dumps([_hook(1).model_dump()]), encoding="utf-8")
    bps_path.write_text(
        json.dumps([_breakpoint(1), _breakpoint(2)].copy(), default=lambda item: item.model_dump()),
        encoding="utf-8",
    )
    return subtitle_dir, hooks_path, bps_path


def test_coherence_stage_scores_single_episode_and_shared_character_pair(tmp_path: Path) -> None:
    subtitle_dir, hooks_path, bps_path = _write_inputs(
        tmp_path,
        [
            _subtitle(1, ["Serafina escapes Matteo.", "The family war begins."]),
            _subtitle(2, ["Serafina returns to the family.", "Matteo warns her about betrayal."]),
        ],
    )

    result = run_coherence_stage(
        subtitle_dir=subtitle_dir,
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=bps_path,
        output_dir=tmp_path / "coherence",
        settings=CoherenceSettings(use_llm_story_tags=False, use_llm_pair_scores=False),
    )

    by_id = {item.id: item for item in result.checks}
    assert by_id["coh_ep01_to_ep01"].coherence_score == 10
    assert by_id["coh_ep01_to_ep01"].coherence_factor == 1.0
    assert by_id["coh_ep01_to_ep02"].review_status == "auto_pass"
    assert "Serafina" in by_id["coh_ep01_to_ep02"].shared_characters
    assert (tmp_path / "coherence" / "coherence_cache.json").exists()


def test_coherence_stage_respects_max_episode_span(tmp_path: Path) -> None:
    subtitle_dir = tmp_path / "subtitles"
    for episode in [
        _subtitle(1, ["Serafina is hunted."]),
        _subtitle(7, ["A different family war starts."]),
    ]:
        episode_dir = subtitle_dir / f"ep{episode.episode:02d}"
        episode_dir.mkdir(parents=True)
        (episode_dir / f"ep{episode.episode:02d}.json").write_text(
            episode.model_dump_json(indent=2),
            encoding="utf-8",
        )
    hooks_path = tmp_path / "hooks.json"
    bps_path = tmp_path / "breakpoints.json"
    hooks_path.write_text(json.dumps([_hook(1).model_dump()]), encoding="utf-8")
    bps_path.write_text(json.dumps([_breakpoint(7).model_dump()]), encoding="utf-8")

    result = run_coherence_stage(
        subtitle_dir=subtitle_dir,
        hook_candidates_path=hooks_path,
        breakpoint_candidates_path=bps_path,
        output_dir=tmp_path / "coherence",
        settings=CoherenceSettings(max_episode_span=5, use_llm_story_tags=False, use_llm_pair_scores=False),
    )

    assert result.checks == []
