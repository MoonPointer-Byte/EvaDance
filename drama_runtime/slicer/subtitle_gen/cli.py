from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from slicer.environment import check_ffmpeg, check_python_packages
from slicer.llm_client import LLMClient
from slicer.subtitle_gen.pipeline import SubtitlePipeline, SubtitlePipelineResult
from slicer.subtitle_gen.settings import SubtitleGenSettings, load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chapter 2 subtitle generation subsystem")
    sub = parser.add_subparsers(dest="command", required=True)

    selfcheck = sub.add_parser("selfcheck", help="Check local dependencies")
    selfcheck.add_argument("--config", type=Path, default=Path("config/settings.yaml"))

    run = sub.add_parser("run", help="Generate subtitles for a folder or one video")
    run.add_argument("--input-folder", type=Path)
    run.add_argument("--video", type=Path)
    run.add_argument("--output-dir", type=Path, default=Path("outputs/subtitles"))
    run.add_argument("--work-dir", type=Path, default=Path("work/subtitle_gen"))
    run.add_argument("--config", type=Path, default=Path("config/settings.yaml"))
    run.add_argument("--episodes", help="Comma list or ranges, e.g. 1,3-5")
    run.add_argument("--include-trimmed", action="store_true", help="Include files containing '_trimmed'")
    run.add_argument("--episode", type=int, help="Episode number for --video")
    run.add_argument("--asr-engine", choices=["auto", "faster-whisper", "whisper-cpp"])
    run.add_argument("--asr-lang")
    run.add_argument("--asr-model")
    run.add_argument("--asr-device")
    run.add_argument("--asr-compute-type")
    run.add_argument("--no-vad", action="store_true")
    run.add_argument("--whisper-cpp-bin")
    run.add_argument("--whisper-cpp-model")
    run.add_argument("--whisper-cpp-vad-model")
    run.add_argument("--whisper-cpp-threads", type=int)
    run.add_argument("--faster-whisper-download-root")
    run.add_argument("--ocr-lang")
    run.add_argument("--subtitle-roi", help="bottom_20, bottom_25, bottom_30, ...")
    run.add_argument("--ocr-every-n", type=int)
    run.add_argument("--ocr-max-lines", type=int)
    run.add_argument("--ocr-min-confidence", type=float)
    run.add_argument("--require-ocr", action="store_true")
    run.add_argument("--no-llm", action="store_true")
    run.add_argument("--manual-overrides", help="JSON file with per-episode line overrides")
    run.add_argument("--ffmpeg-path")
    run.add_argument("--ffprobe-path")

    args = parser.parse_args(argv)
    if args.command == "selfcheck":
        settings = load_settings(args.config)
        return _selfcheck(settings)
    if args.command == "run":
        settings = _settings_from_args(args)
        return _run(args, settings)
    return 2


def _selfcheck(settings: SubtitleGenSettings) -> int:
    results = check_ffmpeg(settings.ffmpeg_path, settings.ffprobe_path) + check_python_packages()
    ok = True
    for result in results:
        marker = "OK" if result.ok else "MISSING"
        print(f"{marker:8} {result.name:18} {result.detail}")
        ok = ok and result.ok
    return 0 if ok else 1


def _settings_from_args(args: argparse.Namespace) -> SubtitleGenSettings:
    settings = load_settings(args.config)
    updates = {}
    for attr in [
        "asr_engine",
        "asr_lang",
        "asr_model",
        "asr_device",
        "asr_compute_type",
        "whisper_cpp_bin",
        "whisper_cpp_model",
        "whisper_cpp_vad_model",
        "whisper_cpp_threads",
        "faster_whisper_download_root",
        "ocr_lang",
        "subtitle_roi",
        "ocr_every_n",
        "ocr_max_lines",
        "ocr_min_confidence",
        "manual_overrides_file",
        "ffmpeg_path",
        "ffprobe_path",
    ]:
        value = getattr(args, attr, None)
        if value is not None:
            updates[attr] = value
    if args.no_vad:
        updates["asr_use_vad"] = False
    if args.no_llm:
        updates["use_llm_merge"] = False
    if getattr(args, "manual_overrides", None):
        updates["manual_overrides_file"] = args.manual_overrides
    return settings.model_copy(update=updates)


def _run(args: argparse.Namespace, settings: SubtitleGenSettings) -> int:
    videos = _collect_videos(
        input_folder=args.input_folder,
        video=args.video,
        episode=args.episode,
        episodes=_parse_episodes(args.episodes),
        include_trimmed=args.include_trimmed,
    )
    if not videos:
        print("No videos matched.", file=sys.stderr)
        return 1

    llm_client = None if args.no_llm else LLMClient.from_env()
    pipeline = SubtitlePipeline(
        settings=settings,
        work_root=args.work_dir,
        output_root=args.output_dir,
        llm_client=llm_client,
        require_ocr=args.require_ocr,
    )
    results: list[SubtitlePipelineResult] = []
    for i, (episode, video_path) in enumerate(videos, start=1):
        print(f"[{i}/{len(videos)}] ep{episode:02d} {video_path.name}", flush=True)
        result = pipeline.process_video(episode=episode, video_path=video_path)
        print(
            f"  -> {result.final_srt_path} "
            f"lines={len(result.episode_subtitle.lines)} status={result.quality.status} "
            f"ocr={result.quality.ocr_text_count}/{result.quality.sampled_ocr_count}",
            flush=True,
        )
        for warning in result.warnings:
            print(f"  warning: {warning}", flush=True)
        results.append(result)
    _write_summary(args.output_dir, results)
    print(f"Summary: {args.output_dir / 'summary_report.md'}")
    return 0


def _collect_videos(
    *,
    input_folder: Path | None,
    video: Path | None,
    episode: int | None,
    episodes: set[int] | None,
    include_trimmed: bool,
) -> list[tuple[int, Path]]:
    if video:
        ep = episode or _episode_from_name(video.name) or 1
        return [(ep, video)]
    if not input_folder:
        raise SystemExit("--input-folder or --video is required")
    items: list[tuple[int, Path]] = []
    for path in input_folder.glob("*.mp4"):
        if path.name.startswith("._"):
            continue
        if not include_trimmed and "trimmed" in path.stem.lower():
            continue
        ep = _episode_from_name(path.name)
        if ep is None:
            continue
        if episodes and ep not in episodes:
            continue
        items.append((ep, path))
    return sorted(items, key=lambda item: item[0])


def _episode_from_name(name: str) -> int | None:
    patterns = [
        r"(?:^|[-_\s])ep?0*(\d{1,4})(?:\D|$)",
        r"-(\d{1,4})(?:_|\.)",
    ]
    for pattern in patterns:
        match = re.search(pattern, name, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def _parse_episodes(value: str | None) -> set[int] | None:
    if not value:
        return None
    episodes: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            left, right = part.split("-", 1)
            episodes.update(range(int(left), int(right) + 1))
        else:
            episodes.add(int(part))
    return episodes


def _write_summary(output_dir: Path, results: list[SubtitlePipelineResult]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Chapter 2 Subtitle Generation Summary",
        "",
        "| Episode | Status | Lines | OCR coverage | Similarity | ASR engine | SRT |",
        "|---:|---|---:|---:|---:|---|---|",
    ]
    for result in results:
        quality = result.quality
        rel_srt = result.final_srt_path.relative_to(output_dir)
        lines.append(
            f"| {result.episode:02d} | {quality.status} | {quality.line_count} | "
            f"{quality.ocr_text_count}/{quality.sampled_ocr_count} | "
            f"{quality.avg_asr_ocr_similarity:.2f} | {result.asr_engine_used} | `{rel_srt}` |"
        )
    review = [result for result in results if result.quality.status != "pass"]
    lines.append("")
    if review:
        lines.append("## Needs Review")
        for result in review:
            lines.append(f"- ep{result.episode:02d}: " + "; ".join(result.quality.notes))
    else:
        lines.append("All processed episodes passed the configured automatic subtitle checks.")
    (output_dir / "summary_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
