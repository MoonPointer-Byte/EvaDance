from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from slicer.detection_utils import load_episode_subtitles
from slicer.models import ClipRecipe, ClipSegment, EpisodeSubtitle, SubtitleLine, VideoMeta
from slicer.process_control import run_ffmpeg
from slicer.subtitle_gen.srt_utils import reindex_lines, write_srt
from slicer.subtitle_gen.video import probe_video
from slicer.tool_paths import with_media_tool_overrides


class RenderSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    output_preset: str = "custom"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffprobe_execution_timeout_sec: float = Field(default=60.0, gt=0)
    ffmpeg_execution_timeout_sec: float = Field(default=7200.0, gt=0)
    preview_ffmpeg_execution_timeout_sec: float = Field(default=900.0, gt=0)
    media_termination_grace_sec: float = Field(default=15.0, gt=0)
    target_width: int | None = Field(default=None, ge=1)
    target_height: int | None = Field(default=None, ge=1)
    fit_mode: Literal["cover", "contain", "stretch"] = "contain"
    target_fps: int = Field(default=30, ge=1)
    video_codec: str = "libx264"
    crf: int = Field(default=20, ge=0, le=51)
    video_bitrate: str | None = None
    maxrate: str | None = None
    bufsize: str | None = None
    preset: str = "medium"
    audio_codec: str = "aac"
    audio_bitrate: str = "160k"
    normalize_audio_loudness: bool = True
    loudnorm_i: float = -16.0
    loudnorm_tp: float = -1.5
    loudnorm_lra: float = 11.0
    burn_subtitles: bool = True
    subtitle_font: str = "Hiragino Sans GB"
    subtitle_font_size: int = Field(default=42, ge=8)
    subtitle_style: str = "outline"
    subtitle_margin_v: int = Field(default=150, ge=0)
    subtitle_margin_h: int = Field(default=48, ge=0)
    subtitle_outline: int = Field(default=3, ge=0)
    subtitle_shadow: int = Field(default=0, ge=0)
    max_subtitle_chars_per_line: int = Field(default=42, ge=8)


class RenderedClipRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipe_id: str
    output_path: str
    base_video_path: str
    srt_path: str
    ass_path: str
    duration_ms: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    subtitle_count: int = Field(ge=0)
    segment_count: int = Field(ge=1)
    status: str
    command_count: int = Field(ge=0)
    warnings: list[str]


@dataclass
class RenderStageResult:
    rendered: list[RenderedClipRecord]
    output_dir: Path
    rejected_short_recipe_ids: list[str] = field(default_factory=list)
    target_clip_count: int | None = None
    shortfall_count: int = 0


def load_render_settings(path: Path = Path("config/settings.yaml")) -> RenderSettings:
    if not path.exists():
        return RenderSettings(**with_media_tool_overrides({}))
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    shared = data.get("ffmpeg") or {}
    render = data.get("render") or {}
    selected_profile = _selected_render_profile(data)
    return RenderSettings(**with_media_tool_overrides({**shared, **render, **selected_profile}))


def run_render_stage(
    *,
    clip_recipes_path: Path,
    subtitle_dir: Path,
    video_meta_path: Path,
    output_dir: Path,
    settings: RenderSettings,
    limit: int | None = None,
    target_clip_count: int | None = None,
    min_clip_duration_sec: float = 0,
    only_auto_pass: bool = False,
    force: bool = False,
    pause_check: Callable[[], None] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> RenderStageResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    recipes = _load_recipes(clip_recipes_path)
    if only_auto_pass:
        recipes = [recipe for recipe in recipes if recipe.review_status == "auto_pass"]
    minimum_duration_ms = int(round(min_clip_duration_sec * 1000))
    rejected_short = [recipe.id for recipe in recipes if recipe.total_duration_ms < minimum_duration_ms]
    recipes = [recipe for recipe in recipes if recipe.total_duration_ms >= minimum_duration_ms]
    effective_target = target_clip_count if target_clip_count is not None else limit
    planned_count = min(len(recipes), effective_target) if effective_target is not None else len(recipes)

    subtitles = {item.episode: item for item in load_episode_subtitles(subtitle_dir)}
    video_meta = {item.episode: item for item in _load_video_meta(video_meta_path)}
    rendered: list[RenderedClipRecord] = []
    if progress_callback:
        progress_callback(0, planned_count)
    for recipe in recipes:
        if pause_check:
            pause_check()
        record = render_recipe(
            recipe=recipe,
            subtitles=subtitles,
            video_meta=video_meta,
            output_dir=output_dir,
            settings=settings,
            force=force,
        )
        if record.duration_ms < minimum_duration_ms:
            rejected_short.append(recipe.id)
        else:
            rendered.append(record)
            if progress_callback:
                progress_callback(len(rendered), planned_count)
        if pause_check:
            pause_check()
        if effective_target is not None and len(rendered) >= effective_target:
            break
    shortfall_count = max(0, (effective_target or len(rendered)) - len(rendered))
    _write_json(output_dir / "render_manifest.json", [item.model_dump() for item in rendered])
    _write_json(
        output_dir / "render_quality.json",
        {
            "min_clip_duration_sec": min_clip_duration_sec,
            "target_clip_count": effective_target,
            "generated_count": len(rendered),
            "shortfall_count": shortfall_count,
            "rejected_short_recipe_ids": rejected_short,
        },
    )
    _write_summary(
        output_dir / "render_summary.md",
        rendered,
        target_clip_count=effective_target,
        shortfall_count=shortfall_count,
        rejected_short_count=len(rejected_short),
    )
    return RenderStageResult(
        rendered=rendered,
        output_dir=output_dir,
        rejected_short_recipe_ids=rejected_short,
        target_clip_count=effective_target,
        shortfall_count=shortfall_count,
    )


def render_recipe(
    *,
    recipe: ClipRecipe,
    subtitles: dict[int, EpisodeSubtitle],
    video_meta: dict[int, VideoMeta],
    output_dir: Path,
    settings: RenderSettings,
    force: bool = False,
) -> RenderedClipRecord:
    safe_id = _safe_id(recipe.id)
    work_dir = output_dir / "work" / safe_id
    clips_dir = output_dir / "clips"
    subtitles_dir = output_dir / "subtitles"
    work_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)
    subtitles_dir.mkdir(parents=True, exist_ok=True)

    base_video_path = work_dir / f"{safe_id}_base.mp4"
    output_path = clips_dir / f"{safe_id}.mp4"
    srt_path = subtitles_dir / f"{safe_id}.srt"
    ass_path = subtitles_dir / f"{safe_id}.ass"

    clip_subtitles = build_clip_subtitles(recipe=recipe, subtitles=subtitles)
    write_srt(clip_subtitles, srt_path)
    width, height = _recipe_resolution(recipe, video_meta, settings)
    write_ass(
        lines=clip_subtitles,
        path=ass_path,
        width=width,
        height=height,
        settings=settings,
    )

    commands: list[list[str]] = []
    warnings: list[str] = []
    if force or not output_path.exists():
        segment_paths: list[Path] = []
        for index, segment in enumerate(recipe.segments, start=1):
            meta = video_meta.get(segment.episode)
            if meta is None:
                raise RuntimeError(f"Missing video metadata for episode {segment.episode}")
            segment_path = work_dir / f"segment_{index:02d}_ep{segment.episode:02d}.mp4"
            command = _segment_command(
                source_path=Path(meta.path),
                segment=segment,
                output_path=segment_path,
                settings=settings,
            )
            commands.append(command)
            if force or not segment_path.exists():
                _run(command, settings=settings, operation="render_segment")
            segment_paths.append(segment_path)

        concat_command = _concat_command(
            segment_paths=segment_paths,
            list_path=work_dir / "concat.txt",
            output_path=base_video_path,
            settings=settings,
        )
        commands.append(concat_command)
        if force or not base_video_path.exists():
            _run(concat_command, settings=settings, operation="render_concat")

        if settings.burn_subtitles:
            burn_command = _burn_subtitle_command(
                input_path=base_video_path,
                ass_path=ass_path,
                output_path=output_path,
                settings=settings,
            )
            commands.append(burn_command)
            _run(burn_command, settings=settings, operation="render_subtitle_burn")
        else:
            shutil.copy2(base_video_path, output_path)

    meta = probe_video(
        output_path,
        episode=recipe.segments[0].episode,
        ffprobe_path=settings.ffprobe_path,
        timeout_sec=settings.ffprobe_execution_timeout_sec,
        termination_grace_sec=settings.media_termination_grace_sec,
    )
    if abs(meta.duration_ms - recipe.total_duration_ms) > 1500:
        warnings.append(f"duration_mismatch_expected_{recipe.total_duration_ms}_actual_{meta.duration_ms}")
    return RenderedClipRecord(
        recipe_id=recipe.id,
        output_path=str(output_path),
        base_video_path=str(base_video_path),
        srt_path=str(srt_path),
        ass_path=str(ass_path),
        duration_ms=meta.duration_ms,
        width=meta.width,
        height=meta.height,
        subtitle_count=len(clip_subtitles),
        segment_count=len(recipe.segments),
        status="rendered",
        command_count=len(commands),
        warnings=warnings,
    )


def build_clip_subtitles(
    *,
    recipe: ClipRecipe,
    subtitles: dict[int, EpisodeSubtitle],
) -> list[SubtitleLine]:
    output: list[SubtitleLine] = []
    offset_ms = 0
    for segment in recipe.segments:
        episode_subtitle = subtitles.get(segment.episode)
        segment_duration = segment.end_ms - segment.start_ms
        if episode_subtitle:
            for line in episode_subtitle.lines:
                overlap_start = max(line.start_ms, segment.start_ms)
                overlap_end = min(line.end_ms, segment.end_ms)
                if overlap_end <= overlap_start:
                    continue
                output.append(
                    SubtitleLine(
                        index=len(output) + 1,
                        start_ms=offset_ms + overlap_start - segment.start_ms,
                        end_ms=offset_ms + overlap_end - segment.start_ms,
                        text=line.text,
                    )
                )
        offset_ms += segment_duration
    return reindex_lines(output)


def write_ass(
    *,
    lines: list[SubtitleLine],
    path: Path,
    width: int,
    height: int,
    settings: RenderSettings,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    border_style = 3 if settings.subtitle_style == "box" else 1
    outline = max(1, settings.subtitle_outline) if border_style == 1 else 0
    shadow = settings.subtitle_shadow
    events = [
        _ass_event(line, settings.max_subtitle_chars_per_line)
        for line in lines
        if line.end_ms > line.start_ms
    ]
    content = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: Default,{settings.subtitle_font},{settings.subtitle_font_size},&H00FFFFFF,&H00FFFFFF,"
            f"&H00000000,&H99000000,0,0,0,0,100,100,0,0,{border_style},{outline},{shadow},"
            f"2,{settings.subtitle_margin_h},{settings.subtitle_margin_h},{settings.subtitle_margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events,
    ]
    path.write_text("\n".join(content) + "\n", encoding="utf-8")


def _ass_event(line: SubtitleLine, max_chars_per_line: int) -> str:
    text = _wrap_ass_text(_escape_ass_text(line.text), max_chars_per_line)
    return f"Dialogue: 0,{_ass_time(line.start_ms)},{_ass_time(line.end_ms)},Default,,0,0,0,,{text}"


def _segment_command(
    *,
    source_path: Path,
    segment: ClipSegment,
    output_path: Path,
    settings: RenderSettings,
) -> list[str]:
    duration_s = max(0.001, (segment.end_ms - segment.start_ms) / 1000)
    command = [
        settings.ffmpeg_path,
        "-y",
        "-ss",
        f"{segment.start_ms / 1000:.3f}",
        "-i",
        str(source_path),
        "-t",
        f"{duration_s:.3f}",
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        _video_filter(settings),
    ]
    if settings.normalize_audio_loudness:
        command.extend(
            [
                "-af",
                f"loudnorm=I={settings.loudnorm_i}:TP={settings.loudnorm_tp}:LRA={settings.loudnorm_lra}",
            ]
        )
    command.extend(
        [
            "-r",
            str(settings.target_fps),
            "-vsync",
            "cfr",
            "-c:v",
            settings.video_codec,
            "-preset",
            settings.preset,
            *_video_quality_args(settings),
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            settings.audio_codec,
            "-b:a",
            settings.audio_bitrate,
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    )
    return command


def _concat_command(
    *,
    segment_paths: list[Path],
    list_path: Path,
    output_path: Path,
    settings: RenderSettings,
) -> list[str]:
    list_path.write_text(
        "".join(f"file '{_concat_escape(path.resolve())}'\n" for path in segment_paths),
        encoding="utf-8",
    )
    return [
        settings.ffmpeg_path,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _burn_subtitle_command(
    *,
    input_path: Path,
    ass_path: Path,
    output_path: Path,
    settings: RenderSettings,
) -> list[str]:
    return [
        settings.ffmpeg_path,
        "-y",
        "-i",
        str(input_path),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        f"{_video_filter(settings)},ass={ass_path.as_posix()}",
        "-c:v",
        settings.video_codec,
        "-preset",
        settings.preset,
        *_video_quality_args(settings),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def _recipe_resolution(recipe: ClipRecipe, video_meta: dict[int, VideoMeta], settings: RenderSettings) -> tuple[int, int]:
    if settings.target_width and settings.target_height:
        return settings.target_width, settings.target_height
    for segment in recipe.segments:
        meta = video_meta.get(segment.episode)
        if meta:
            return meta.width, meta.height
    return 720, 1280


def _selected_render_profile(data: dict[str, Any]) -> dict[str, Any]:
    presets = data.get("render_presets") or {}
    if not isinstance(presets, dict):
        return {}
    selected = str(presets.get("selected", "") or "").strip()
    profiles = presets.get("profiles") or {}
    if not selected or not isinstance(profiles, dict):
        return {}
    profile = profiles.get(selected)
    if not isinstance(profile, dict):
        return {}
    allowed = set(RenderSettings.model_fields)
    values = {key: value for key, value in profile.items() if key in allowed}
    values["output_preset"] = selected
    return values


def _video_filter(settings: RenderSettings) -> str:
    filters = [f"fps={settings.target_fps}"]
    if settings.target_width and settings.target_height:
        width = int(settings.target_width)
        height = int(settings.target_height)
        if settings.fit_mode == "stretch":
            filters.append(f"scale={width}:{height}")
        elif settings.fit_mode == "contain":
            filters.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease")
            filters.append(f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black")
        else:
            filters.append(f"scale={width}:{height}:force_original_aspect_ratio=increase")
            filters.append(f"crop={width}:{height}")
    filters.append("setsar=1")
    return ",".join(filters)


def _video_quality_args(settings: RenderSettings) -> list[str]:
    args: list[str] = []
    if settings.video_bitrate:
        args.extend(["-b:v", settings.video_bitrate])
        if settings.maxrate:
            args.extend(["-maxrate", settings.maxrate])
        if settings.bufsize:
            args.extend(["-bufsize", settings.bufsize])
    else:
        args.extend(["-crf", str(settings.crf)])
    return args


def _load_recipes(path: Path) -> list[ClipRecipe]:
    return [ClipRecipe(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _load_video_meta(path: Path) -> list[VideoMeta]:
    return [VideoMeta(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_summary(
    path: Path,
    rendered: list[RenderedClipRecord],
    *,
    target_clip_count: int | None = None,
    shortfall_count: int = 0,
    rejected_short_count: int = 0,
) -> None:
    lines = [
        "# Render Stage Summary",
        "",
        f"- Rendered clips: {len(rendered)}",
        f"- Target clips: {target_clip_count if target_clip_count is not None else 'not set'}",
        f"- Shortfall: {shortfall_count}",
        f"- Rejected for short duration: {rejected_short_count}",
        f"- Clips with warnings: {sum(1 for item in rendered if item.warnings)}",
        "",
        "| Clip | Duration | Size | Subtitles | Segments | Warnings |",
        "|---|---:|---|---:|---:|---|",
    ]
    for item in rendered:
        lines.append(
            f"| {item.recipe_id} | {item.duration_ms / 1000:.1f}s | {item.width}x{item.height} | "
            f"{item.subtitle_count} | {item.segment_count} | {', '.join(item.warnings)} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run(command: list[str], *, settings: RenderSettings, operation: str) -> None:
    run_ffmpeg(
        command,
        timeout_sec=settings.ffmpeg_execution_timeout_sec,
        termination_grace_sec=settings.media_termination_grace_sec,
        operation=operation,
        source_path=_command_input_path(command),
        output_path=command[-1] if command else None,
    )


def _command_input_path(command: list[str]) -> str | None:
    try:
        return command[command.index("-i") + 1]
    except (ValueError, IndexError):
        return None


def _safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:180]


def _ass_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours, remainder = divmod(ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    centiseconds = int(round(millis / 10))
    if centiseconds == 100:
        seconds += 1
        centiseconds = 0
    if seconds == 60:
        minutes += 1
        seconds = 0
    if minutes == 60:
        hours += 1
        minutes = 0
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", r"\{").replace("}", r"\}")


def _wrap_ass_text(text: str, max_chars_per_line: int) -> str:
    words = text.split()
    if not words:
        return text
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= max_chars_per_line:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
    if current:
        lines.append(current)
    return r"\N".join(lines)


def _concat_escape(path: Path) -> str:
    return str(path).replace("'", "'\\''")
